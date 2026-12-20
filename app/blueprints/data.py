"""Fase 2 (Datos): CSV, mapeo, shape, malla y activación. Los gráficos se piden a /api."""
from __future__ import annotations

from pathlib import Path

from flask import Blueprint, current_app, render_template, request
from sqlalchemy import select

from ..auth_jwt import current_email
from ..extensions import db
from ..models import Dataset, Grid, Shape
from ..security import admin_required, allowed_file
from ..services import activate_only, read_table
from ..services.column_groups import detect_groups, load_groups
from ..services.datasets import ingest_csv, propose, save_dataset_mapping, shape_bbox
from ..services.grids import generate_grid_in_shape, ingest_grid_csv, save_grid_mapping
from ..services.shapes import ingest_shape
from ._common import fail, get_project, json_body, ok, save_upload_tmp, storage_for

bp = Blueprint("data", __name__, url_prefix="/projects/<int:pid>/datos")
GRID_WARN = 250_000


def _email():
    return current_email()


def _active(pid: int, model):
    return db.session.execute(select(model).where(model.project_id == pid,
                                                  model.is_active.is_(True))).scalars().first()


@bp.get("")
@admin_required
def page(pid: int):
    project = get_project(pid)
    storage = storage_for(project)
    dataset = _active(pid, Dataset)
    shape = _active(pid, Shape)
    grid = _active(pid, Grid)
    numeric, sel, proposal = [], None, None
    if dataset is not None:
        raw = read_table(storage.abs(dataset.stored_path))
        numeric = [c for c in raw.columns if str(raw[c].dtype).startswith(("int", "float"))]
        if dataset.mapping is not None:
            m = dataset.mapping
            sel = {"x_col": m.x_col, "y_col": m.y_col, "epsg": m.epsg, "target_col": m.target_col,
                   "feature_cols": [c for c in m.feature_cols if c not in ("x", "y")],
                   "names_inverted": m.names_inverted, "pct_inside": m.pct_inside, "confirmed": m.confirmed}
            names = {"x": m.x_col, "y": m.y_col}
            loaded = load_groups(storage, m)
            sel["groups"] = {names.get(k, k): g for k, g in loaded["groups"].items()}
            sel["groups_confirmed"] = bool(m.groups_confirmed)
            sel["group_warnings"] = loaded["warnings"]
            sel["ranges"] = detect_groups(raw, m.x_col, m.y_col, m.target_col)["ranges"]
        else:
            proposal = propose(raw, shape_bbox(db.session, pid)).to_dict()
            sel = {"x_col": proposal["x_col"], "y_col": proposal["y_col"], "epsg": proposal["epsg"],
                   "target_col": proposal["target_col"],
                   "feature_cols": [c for c in proposal["feature_cols"] if c not in ("x", "y")],
                   "names_inverted": proposal["names_inverted"], "pct_inside": proposal["pct_inside"],
                   "confirmed": False}
            sel["warnings"] = proposal["warnings"]
            sel["groups"] = proposal["groups"]
            sel["groups_confirmed"] = False
            sel["group_warnings"] = proposal["group_warnings"]
            sel["ranges"] = proposal["ranges"]
    grid_mapping = grid.mapping if grid is not None else None
    return render_template("data/fase2_datos.html", project=project, dataset=dataset, numeric=numeric,
                           sel=sel, shape=shape, grid=grid, grid_mapping=grid_mapping,
                           max_csv_mb=current_app.config["MAX_CSV_MB"])


@bp.post("/csv")
@admin_required
def upload_csv(pid: int):
    project = get_project(pid)
    f = request.files.get("file")
    if f is None or not f.filename:
        return fail("Seleccione un archivo CSV")
    if not allowed_file(f.filename, "csv"):
        return fail("Solo se admiten archivos .csv")
    tmp = save_upload_tmp(f, ".csv")
    try:
        ds, proposal = ingest_csv(db.session, storage_for(project), project, tmp, f.filename,
                                  current_app.config["MAX_CSV_MB"], _email())
        db.session.commit()
    except ValueError as exc:
        db.session.rollback()
        return fail(str(exc))
    finally:
        tmp.unlink(missing_ok=True)
    return ok(dataset_id=ds.id, n_rows=ds.n_rows, n_cols=ds.n_cols, columns=ds.columns,
              preview=ds.preview, proposal=proposal.to_dict())


@bp.post("/mapping")
@admin_required
def mapping(pid: int):
    project = get_project(pid)
    body = json_body()
    storage = storage_for(project)
    try:
        if body.get("dataset_id"):
            ds = db.session.get(Dataset, int(body["dataset_id"]))
            if ds is None or ds.project_id != pid:
                return fail("Dataset no encontrado", 404)
            result = save_dataset_mapping(db.session, storage, project, ds, body, _email())
        elif body.get("grid_id"):
            grid = db.session.get(Grid, int(body["grid_id"]))
            if grid is None or grid.project_id != pid:
                return fail("Malla no encontrada", 404)
            save_grid_mapping(db.session, storage, project, grid, body)
            result = {}
        else:
            return fail("Indique dataset_id o grid_id")
        db.session.commit()
    except ValueError as exc:
        db.session.rollback()
        return fail(str(exc))
    return ok(**result)


@bp.post("/shape")
@admin_required
def upload_shape(pid: int):
    project = get_project(pid)
    files = [f for f in request.files.getlist("files") if f and f.filename]
    if not files:
        return fail("Seleccione un .zip o los archivos .shp, .shx, .dbf y .prj")
    epsg_raw = (request.form.get("epsg") or "").strip()
    try:
        epsg = int(epsg_raw) if epsg_raw else None
    except ValueError:
        return fail("El EPSG debe ser un número entero")
    tmps, pairs = [], []
    for f in files:
        tmp = save_upload_tmp(f, Path(f.filename).suffix.lower() or ".bin")
        tmps.append(tmp)
        pairs.append((f.filename, tmp))
    try:
        shape, info = ingest_shape(db.session, storage_for(project), project, pairs, epsg, _email())
        db.session.commit()
    except ValueError as exc:
        db.session.rollback()
        return fail(str(exc))
    finally:
        for t in tmps:
            t.unlink(missing_ok=True)
    return ok(shape_id=shape.id, area_km2=info["area_km2"], bbox_4326=info["bbox_4326"],
              source_epsg=shape.source_epsg)


@bp.post("/grid/upload")
@admin_required
def upload_grid(pid: int):
    project = get_project(pid)
    f = request.files.get("file")
    if f is None or not f.filename:
        return fail("Seleccione un archivo CSV de malla")
    if not allowed_file(f.filename, "csv"):
        return fail("Solo se admiten archivos .csv")
    tmp = save_upload_tmp(f, ".csv")
    try:
        grid, proposal, _ = ingest_grid_csv(db.session, storage_for(project), project, tmp, f.filename,
                                            shape_bbox(db.session, pid), _email())
        db.session.commit()
    except ValueError as exc:
        db.session.rollback()
        return fail(str(exc))
    finally:
        tmp.unlink(missing_ok=True)
    return ok(grid_id=grid.id, n_points=grid.n_points, dx=grid.dx, dy=grid.dy, nx=grid.nx, ny=grid.ny,
              proposal=proposal.to_dict())


@bp.post("/grid/generate")
@admin_required
def generate_grid(pid: int):
    project = get_project(pid)
    body = json_body()
    shape = _active(pid, Shape)
    if shape is None:
        return fail("Defina primero el shape del área de estudio")
    try:
        grid, too_big = generate_grid_in_shape(db.session, storage_for(project), project, shape,
                                               float(body.get("resolution_m", 0)), _email())
        db.session.commit()
    except (ValueError, TypeError) as exc:
        db.session.rollback()
        return fail(str(exc))
    warning = (f"La malla tiene más de {GRID_WARN:,} puntos; el kriging tardará más.".replace(",", ".")
               if too_big else None)
    return ok(grid_id=grid.id, n_points=grid.n_points, dx=grid.dx, dy=grid.dy, nx=grid.nx, ny=grid.ny,
              warning=warning)


@bp.post("/activate")
@admin_required
def activate(pid: int):
    get_project(pid)
    body = json_body()
    kind = body.get("kind")
    model = {"dataset": Dataset, "shape": Shape, "grid": Grid}.get(kind)
    if model is None:
        return fail("Tipo no válido")
    row = db.session.get(model, int(body.get("id", 0)))
    if row is None or row.project_id != pid:
        return fail("Elemento no encontrado", 404)
    activate_only(db.session, model, pid, row.id)
    db.session.commit()
    return ok()
