"""Fase 2: malla de interpolación (CSV con mapeo o generada dentro del polígono)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
from sqlalchemy import select

from ..geo.crs import to_3857
from ..geo.grid import detect_spacing, generate_grid
from ..geo.mapping import detect_xy_mapping
from ..geo.shapes import load_polygon
from ..models import ColumnMapping, Grid, Shape
from ..security import safe_name
from . import json_dumps, log_action, read_table

MAX_RECOMMENDED = 250_000
MAX_POINTS = 1_000_000


def _write_npz(storage, x: np.ndarray, y: np.ndarray) -> Path:
    path = storage.path("grid", "grid_3857.npz")
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, x=np.asarray(x, dtype=np.float64), y=np.asarray(y, dtype=np.float64))
    return path


def _replace_grids(session, project_id: int) -> None:
    for old in session.execute(select(Grid).where(Grid.project_id == project_id)).scalars().all():
        session.delete(old)
    session.flush()


def _spacing_fields(x, y) -> dict:
    sp = detect_spacing(x, y)
    return {"n_points": int(len(x)), "dx": sp["dx"], "dy": sp["dy"], "nx": sp["nx"], "ny": sp["ny"],
            "bbox_3857_json": json_dumps([float(np.min(x)), float(np.min(y)), float(np.max(x)), float(np.max(y))])}


def ingest_grid_csv(session, storage, project, src_path: Path, original_name: str,
                    shape_bbox, user_email: str | None = None):
    """Sube una malla CSV y propone mapeo (is_grid=True). Confirmar con save_grid_mapping."""
    storage.ensure()
    raw = storage.path("raw", "grid_" + safe_name(original_name))
    shutil.copyfile(src_path, raw)
    df = read_table(raw)
    proposal = detect_xy_mapping(df, shape_bbox, is_grid=True)
    x, y = to_3857(df[proposal.x_col].to_numpy(float), df[proposal.y_col].to_numpy(float), proposal.epsg)
    npz = _write_npz(storage, x, y)
    _replace_grids(session, project.id)
    grid = Grid(project_id=project.id, origin="upload", filename=original_name,
                stored_path=storage.rel(npz), is_active=True, **_spacing_fields(x, y))
    session.add(grid)
    session.flush()
    session.add(ColumnMapping(grid_id=grid.id, x_col=proposal.x_col, y_col=proposal.y_col, target_col=None,
                              feature_cols_json="[]", epsg=proposal.epsg,
                              names_inverted=bool(proposal.names_inverted), pct_inside=proposal.pct_inside,
                              confirmed=False))
    log_action(session, project, user_email, "subir_malla", f"{original_name} ({len(x)} puntos)")
    return grid, proposal, str(raw.name)


def save_grid_mapping(session, storage, project, grid: Grid, payload: dict) -> None:
    raw_name = "grid_" + safe_name(grid.filename or "malla.csv")
    df = read_table(storage.path("raw", raw_name))
    x_col, y_col = str(payload.get("x_col", "")), str(payload.get("y_col", ""))
    epsg = int(payload.get("epsg", 3857))
    for c in (x_col, y_col):
        if c not in df.columns or not np.issubdtype(df[c].dtype, np.number):
            raise ValueError(f"La columna '{c}' no es numérica o no existe")
    if epsg not in (3857, 4326):
        raise ValueError("El SRS debe ser EPSG:3857 o EPSG:4326")
    x, y = to_3857(df[x_col].to_numpy(float), df[y_col].to_numpy(float), epsg)
    npz = _write_npz(storage, x, y)
    grid.stored_path = storage.rel(npz)
    for k, v in _spacing_fields(x, y).items():
        setattr(grid, k, v)
    mapping = grid.mapping
    if mapping is None:
        mapping = ColumnMapping(grid_id=grid.id, x_col=x_col, y_col=y_col, feature_cols_json="[]")
        session.add(mapping)
    mapping.x_col, mapping.y_col, mapping.epsg = x_col, y_col, epsg
    mapping.confirmed = True
    log_action(session, project, None, "confirmar_mapeo_malla", f"X={x_col} Y={y_col} EPSG={epsg}")


def generate_grid_in_shape(session, storage, project, shape: Shape, resolution_m: float,
                           user_email: str | None = None) -> tuple[Grid, bool]:
    """Genera malla regular dentro del polígono activo. Devuelve (grid, advertencia_tamaño)."""
    if resolution_m is None or float(resolution_m) <= 0:
        raise ValueError("La resolución debe ser un número positivo en metros")
    poly = load_polygon(storage.abs(shape.polygon_path))
    x, y = generate_grid(poly, dx=float(resolution_m), max_points=MAX_POINTS)
    npz = _write_npz(storage, x, y)
    _replace_grids(session, project.id)
    grid = Grid(project_id=project.id, origin="generated", filename=f"generada_{int(resolution_m)}m",
                stored_path=storage.rel(npz), is_active=True, **_spacing_fields(x, y))
    session.add(grid)
    log_action(session, project, user_email, "generar_malla", f"{resolution_m} m, {len(x)} puntos")
    return grid, len(x) > MAX_RECOMMENDED


def load_grid_xy(storage, grid: Grid) -> tuple[np.ndarray, np.ndarray]:
    with np.load(storage.abs(grid.stored_path), allow_pickle=False) as npz:
        return npz["x"].astype(np.float64), npz["y"].astype(np.float64)
