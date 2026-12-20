"""Fase 2: CSV de muestras y mapeo confirmado (genera data/dataset_3857.csv)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import select

from ..geo.crs import to_3857
from ..geo.mapping import INVERTED_X, INVERTED_Y, detect_xy_mapping
from ..models import ColumnMapping, Dataset, Shape
from ..security import safe_name
from . import activate_only, advance_phase, json_dumps, log_action, read_table, records_json
from .column_groups import detect_groups, validate_groups

MB = 1024 * 1024


def shape_bbox(session, project_id: int):
    shp = session.execute(select(Shape).where(Shape.project_id == project_id,
                                              Shape.is_active.is_(True))).scalars().first()
    return tuple(json.loads(shp.bbox_3857_json)) if shp else None


def _inside_pct(x: np.ndarray, y: np.ndarray, bbox) -> float | None:
    if bbox is None:
        return None
    minx, miny, maxx, maxy = bbox
    ok = (x >= minx) & (x <= maxx) & (y >= miny) & (y <= maxy)
    return float(np.count_nonzero(ok) / max(len(x), 1))


def propose(df: pd.DataFrame, bbox, is_grid: bool = False):
    """Propuesta de mapeo (XY, SRS, objetivo) más grupos de columnas detectados."""
    p = detect_xy_mapping(df, bbox)
    det = detect_groups(df, p.x_col, p.y_col, p.target_col)
    p.groups = det["groups"]
    p.group_warnings = det["warnings"]
    p.ranges = det["ranges"]
    return p


def ingest_csv(session, storage, project, src_path: Path, original_name: str,
               max_csv_mb: int, user_email: str | None = None):
    """Copia el CSV a raw/, lo registra como dataset activo y propone el mapeo."""
    size = Path(src_path).stat().st_size
    if size > max_csv_mb * MB:
        raise ValueError(f"El CSV supera el límite de {max_csv_mb} MB")
    storage.ensure()
    dest = storage.path("raw", safe_name(original_name))
    shutil.copyfile(src_path, dest)
    df = read_table(dest)
    if df.shape[1] < 2 or df.empty:
        raise ValueError("El CSV necesita al menos dos columnas y una fila de datos")
    proposal = propose(df, shape_bbox(session, project.id))
    ds = Dataset(project_id=project.id, filename=original_name, stored_path=storage.rel(dest),
                 n_rows=int(len(df)), n_cols=int(df.shape[1]), columns_json=json_dumps(list(df.columns)),
                 sep=",", preview_json=records_json(df), is_active=False)
    session.add(ds)
    session.flush()
    activate_only(session, Dataset, project.id, ds.id)
    log_action(session, project, user_email, "subir_csv", f"{original_name} ({len(df)} filas)")
    return ds, proposal


def save_dataset_mapping(session, storage, project, dataset: Dataset, payload: dict,
                         user_email: str | None = None) -> dict:
    """Valida el mapeo, reproyecta a 3857 y escribe data/dataset_3857.csv. Avanza a fase datos."""
    df = read_table(storage.abs(dataset.stored_path))
    x_col, y_col = str(payload.get("x_col", "")), str(payload.get("y_col", ""))
    epsg = int(payload.get("epsg", 3857))
    target = payload.get("target_col") or None
    if epsg not in (3857, 4326):
        raise ValueError("El SRS debe ser EPSG:3857 o EPSG:4326")
    for c in (x_col, y_col):
        if c not in df.columns:
            raise ValueError(f"La columna '{c}' no existe en el CSV")
        if not pd.api.types.is_numeric_dtype(df[c]):
            raise ValueError(f"La columna '{c}' no es numérica")
    if x_col == y_col:
        raise ValueError("X e Y deben ser columnas distintas")
    if target is not None:
        if target not in df.columns or not pd.api.types.is_numeric_dtype(df[target]):
            raise ValueError("La variable objetivo debe ser una columna numérica existente")
        if target in (x_col, y_col):
            raise ValueError("La variable objetivo no puede ser una coordenada")

    raw_features = [c for c in (payload.get("feature_cols") or [])
                    if c not in ("x", "y", x_col, y_col, target)]
    for c in raw_features:
        if c not in df.columns or not pd.api.types.is_numeric_dtype(df[c]):
            raise ValueError(f"La variable predictora '{c}' no es numérica o no existe")
    if target is None and not raw_features:
        raise ValueError("Seleccione al menos una variable predictora")

    xs, ys = to_3857(df[x_col].to_numpy(float), df[y_col].to_numpy(float), epsg)
    pct = _inside_pct(xs, ys, shape_bbox(session, project.id))
    rest = [c for c in df.columns if c not in (x_col, y_col)]
    out = pd.DataFrame({"x": xs, "y": ys})
    for c in rest:
        out[c] = df[c].to_numpy()
    out_path = storage.path("data", "dataset_3857.csv")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(out_path, index=False)

    inverted = bool(INVERTED_X.match(x_col.lower()) or INVERTED_Y.match(y_col.lower()))
    features = ["x", "y"] + raw_features
    det = detect_groups(df, x_col, y_col, target)
    groups = validate_groups(payload.get("column_groups"), df.columns, x_col, y_col, target, det)
    if dataset.mapping is not None:
        session.delete(dataset.mapping)
        session.flush()
    session.add(ColumnMapping(dataset_id=dataset.id, x_col=x_col, y_col=y_col, target_col=target,
                              feature_cols_json=json_dumps(features), epsg=epsg,
                              names_inverted=inverted, pct_inside=pct, confirmed=True,
                              column_groups_json=json_dumps(groups),
                              groups_confirmed=bool(payload.get("column_groups"))))
    dataset.n_rows = int(len(out))
    advance_phase(project, "datos")
    log_action(session, project, user_email, "confirmar_mapeo",
               f"X={x_col} Y={y_col} EPSG={epsg} objetivo={target}")
    return {"n_rows": int(len(out)), "pct_inside": pct, "names_inverted": inverted,
            "warning": (pct is not None and pct < 0.9), "groups_warnings": det["warnings"]}
