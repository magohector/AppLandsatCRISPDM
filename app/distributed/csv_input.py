"""Irradiancia medida que el usuario carga en CSV para R2 (Ec. 26), en lugar de la sintética.

El archivo se normaliza a x, y (EPSG:3857) y value, y queda en el proyecto: irradiancia/estaciones.csv y meta.json.
Al ejecutar una corrida cada estación pasa al centro de la celda de la malla que la contiene, porque R3 = R1 ⋈ R2 une
por coordenadas exactas.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

MIN_STATIONS = 10
CSV_SEED = -1            # valor de `semilla` que identifica en PostgreSQL las filas cargadas desde el CSV
VALUE_RE = re.compile(r"^(value|valor|irradianc\w*|irradiaci\w*|ghi|radiaci\w*|rad_?solar)", re.I)


def _dir(storage) -> Path:
    return storage.path("irradiancia")


def info(storage) -> dict | None:
    """Resumen del CSV cargado, o None."""
    meta = _dir(storage) / "meta.json"
    if not meta.exists() or not csv_path(storage).exists():
        return None
    return json.loads(meta.read_text(encoding="utf-8"))


def csv_path(storage) -> Path:
    return _dir(storage) / "estaciones.csv"


def normalize(df: pd.DataFrame, bbox, x_col=None, y_col=None, value_col=None, epsg=None) -> tuple[pd.DataFrame, dict]:
    """Detecta o valida las columnas. Devuelve (x, y, value en EPSG:3857, columnas usadas)."""
    from app.geo.crs import to_3857
    from app.geo.mapping import detect_xy_mapping

    if df.empty or df.shape[1] < 3:
        raise ValueError("El CSV necesita al menos tres columnas (dos coordenadas y la irradiancia) y filas de datos")
    for c in (x_col, y_col, value_col):
        if c and c not in df.columns:
            raise ValueError(f"La columna «{c}» no existe en el CSV")
    p = detect_xy_mapping(df, bbox)
    x_col, y_col = x_col or p.x_col, y_col or p.y_col
    if not x_col or not y_col:
        raise ValueError("No se reconocieron las columnas de coordenadas: elíjalas en «Columna X» y «Columna Y»")
    if not value_col:
        named = [c for c in df.columns if VALUE_RE.match(str(c).strip()) and c not in (x_col, y_col)]
        value_col = named[0] if named else p.target_col
    if not value_col or value_col in (x_col, y_col) or x_col == y_col:
        raise ValueError("No se reconoció la columna de irradiancia: elíjala en «Columna de irradiancia»")
    num = df[[x_col, y_col, value_col]].apply(pd.to_numeric, errors="coerce").replace([np.inf, -np.inf], np.nan)
    ok = num.notna().all(axis=1)
    num = num[ok]
    if len(num) < MIN_STATIONS:
        raise ValueError(f"Se necesitan al menos {MIN_STATIONS} estaciones con coordenadas e irradiancia numéricas "
                         f"(el CSV tiene {len(num)})")
    if (num[value_col] < 0).any():
        raise ValueError("La irradiancia no puede ser negativa")
    if not epsg:
        epsg = p.epsg if (p.x_col, p.y_col) == (x_col, y_col) and p.epsg else (
            4326 if num[x_col].abs().max() <= 180 and num[y_col].abs().max() <= 90 else 3857)
    if int(epsg) not in (3857, 4326):
        raise ValueError("Las coordenadas deben estar en EPSG:4326 (grados) o EPSG:3857 (metros)")
    x, y = to_3857(num[x_col].to_numpy(float), num[y_col].to_numpy(float), int(epsg))
    out = pd.DataFrame({"x": x, "y": y, "value": num[value_col].to_numpy(float)})
    if not np.isfinite(out.to_numpy()).all():
        raise ValueError("Hay coordenadas fuera de rango: revise el sistema de coordenadas y el orden de X e Y")
    return out, {"x_col": x_col, "y_col": y_col, "value_col": value_col, "epsg": int(epsg), "descartadas": int((~ok).sum())}


def save(storage, df: pd.DataFrame, bbox, filename: str, **cols) -> dict:
    out, used = normalize(df, bbox, **cols)
    d = _dir(storage)
    d.mkdir(parents=True, exist_ok=True)
    out.to_csv(csv_path(storage), index=False)
    inside = None
    if bbox is not None:
        inside = int((out.x.between(bbox[0], bbox[2]) & out.y.between(bbox[1], bbox[3])).sum())
    meta = {"archivo": filename, "n": int(len(out)), **used, "dentro_del_area": inside,
            "min": round(float(out.value.min()), 2), "max": round(float(out.value.max()), 2),
            "media": round(float(out.value.mean()), 2), "cargado": datetime.now().strftime("%Y-%m-%d %H:%M")}
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return meta


def delete(storage) -> None:
    for p in (csv_path(storage), _dir(storage) / "meta.json"):
        p.unlink(missing_ok=True)


def snap(stations: pd.DataFrame, px, py, cell_m: float) -> tuple[pd.DataFrame, int, int]:
    """Lleva cada estación al punto de la malla cuya celda la contiene y promedia las que comparten celda.
    Devuelve (x, y, value), estaciones fuera de la malla y estaciones promediadas con otra."""
    from scipy.spatial import cKDTree

    pts = np.column_stack([np.asarray(px, float), np.asarray(py, float)])
    q = stations[["x", "y"]].to_numpy(float)
    _, idx = cKDTree(pts).query(q, p=np.inf, distance_upper_bound=cell_m / 2 * (1 + 1e-6))
    hit = idx < len(pts)
    df = pd.DataFrame({"i": idx[hit], "value": stations["value"].to_numpy(float)[hit]}).groupby("i", as_index=False).mean()
    out = pd.DataFrame({"x": pts[df.i, 0], "y": pts[df.i, 1], "value": df.value})
    return out, int((~hit).sum()), int(hit.sum() - len(out))
