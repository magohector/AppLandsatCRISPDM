"""Módulo 2: composición del conjunto de imágenes, preprocesamiento y reflectancia en PostgreSQL
(una base por satélite). Sigue la rama satelital de la Figura 1 del artículo."""
from __future__ import annotations

import io
import json
import re

from flask import Blueprint, Response, abort, current_app, render_template, request, send_file
from sqlalchemy import select

from ..auth_jwt import current_email
from ..extensions import db
from ..jobs.runner import reflectance_runner
from ..jobs.tasks import task_reflectance
from ..models import Job, SatelliteScene, Shape
from ..reflectance import pgstore
from ..reflectance.job import PERIODS, set_dir
from ..reflectance.preprocess import ACCA, group_scenes, recipe_for
from ..security import admin_required
from ..services import log_action
from ._common import fail, get_project, jobs_state, json_body, ok, page_arg, paginate, slice_page
from .satellite import scenes_by_satellite

bp = Blueprint("reflectance", __name__, url_prefix="/projects/<int:pid>/reflectancia")

JOB_KIND = "reflectance"
SCENES_PER_PAGE = 15
SETS_PER_PAGE = 3       # cada conjunto muestra dos imágenes
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SET_RE = re.compile(r"^(landsat7|modis)_[0-9-]{4,10}(_\w+)?$")
IMAGES = {"escenas.png", "compuesto.png", "compuesto.tif"}


def _cfg() -> dict:
    return pgstore.pg_config(current_app.config)


def _has_shape(pid: int) -> bool:
    return db.session.execute(select(Shape.id).where(Shape.project_id == pid, Shape.is_active.is_(True))).first() is not None


def _scene_rows(pid: int):
    return db.session.execute(select(SatelliteScene).where(SatelliteScene.project_id == pid)
                              .order_by(SatelliteScene.acquired_at.desc())).scalars().all()


def _annotate(rows, sets: list[dict]) -> list[dict]:
    """Escenas con su estado: si se pueden procesar, por qué no, y en qué conjunto quedaron."""
    in_set = {e["item_id"]: s["nombre"] for s in sets for e in (s.get("escenas") or [])}
    out = []
    for r in rows:
        try:
            recipe = recipe_for(r.satellite, r.product)
            lacking = [a for a in recipe.required if a not in r.assets]
            note = ("Faltan bandas: " + ", ".join(lacking)) if lacking else ""
        except ValueError:
            lacking, note = ["*"], "Producto sin preprocesamiento (solo Landsat 7 C2 L2 y MODIS MOD09A1/Q1)"
        out.append({"id": r.id, "satellite": r.satellite, "product": r.product, "item_id": r.item_id,
                    "acquired": r.acquired_at.strftime("%Y-%m-%d") if r.acquired_at else "",
                    "cloud_cover": r.cloud_cover, "ready": not lacking, "note": note, "set": in_set.get(r.item_id, "")})
    return out


def _stmt(pid: int, satellite: str):
    stmt = select(SatelliteScene).where(SatelliteScene.project_id == pid)
    if satellite:
        stmt = stmt.where(SatelliteScene.satellite == satellite)
    return stmt.order_by(SatelliteScene.acquired_at.desc(), SatelliteScene.id.desc())


def _scenes_page(pid: int, sets: list[dict]) -> dict:
    """Una página de escenas (?satellite=…&page=N)."""
    groups = scenes_by_satellite(pid)
    sat = request.args.get("satellite") or ""
    if sat not in {g["key"] for g in groups}:
        sat = ""
    rows, meta = paginate(_stmt(pid, sat), page_arg(), SCENES_PER_PAGE)
    return {"groups": groups, "satellite": sat, "meta": meta, "scenes": _annotate(rows, sets)}


def _state(pid: int) -> dict:
    sets = pgstore.list_sets(_cfg(), pid)
    ssat = request.args.get("sets_satellite") or ""
    shown = [s for s in sets if s["satellite"] == ssat] if ssat else sets
    part, meta = slice_page(shown, page_arg("sets_page"), SETS_PER_PAGE)
    return {"scenes": _scenes_page(pid, sets), "sets": part, "sets_meta": meta, **jobs_state(pid, JOB_KIND),
            "pg": pgstore.status(_cfg(), pid), "has_shape": _has_shape(pid)}


@bp.get("/escenas")
@admin_required
def scenes(pid: int):
    get_project(pid)
    return ok(**_scenes_page(pid, pgstore.list_sets(_cfg(), pid)))


@bp.get("/escenas/ids")
@admin_required
def scene_ids(pid: int):
    """Ids de todas las escenas procesables del filtro (no solo de la página visible). ?pending=1: sin conjunto."""
    get_project(pid)
    items = _annotate(db.session.execute(_stmt(pid, request.args.get("satellite") or "")).scalars(),
                      pgstore.list_sets(_cfg(), pid))
    pending = request.args.get("pending") == "1"
    return ok(ids=[s["id"] for s in items if s["ready"] and not (pending and s["set"])])


@bp.get("")
@admin_required
def page(pid: int):
    project = get_project(pid)
    return render_template("reflectance/reflectancia.html", project=project, periods=PERIODS, acca=ACCA,
                           res_m=current_app.config.get("RF_GRID_M", 450), **_state(pid))


@bp.post("/plan")
@admin_required
def plan(pid: int):
    """Vista previa del algoritmo de composición: qué conjuntos se formarían con las escenas elegidas."""
    get_project(pid)
    try:
        ids, period = _ids_period(pid, json_body())
    except ValueError as exc:
        return fail(str(exc))
    rows = [r for r in _scene_rows(pid) if r.id in ids]
    groups = group_scenes(rows, period)
    return ok(sets=[{"nombre": k, "escenas": [{"item_id": s.item_id, "fecha": s.acquired_at.strftime("%Y-%m-%d"),
                                                "nubes": s.cloud_cover} for s in v]} for k, v in groups.items()])


def _ids_period(pid: int, body: dict):
    period = body.get("period") or "auto"
    if period not in PERIODS:
        raise ValueError("Periodo de composición no válido")
    try:
        ids = sorted({int(i) for i in body.get("scene_ids") or []})
    except (TypeError, ValueError):
        raise ValueError("Lista de escenas no válida")
    if not ids:
        raise ValueError("Elija al menos una escena")
    ready = {s["id"] for s in _annotate(_scene_rows(pid), []) if s["ready"]}
    bad = [i for i in ids if i not in ready]
    if bad:
        raise ValueError(f"Escenas no procesables o de otro proyecto: {bad[:10]}")
    return ids, period


@bp.post("/run")
@admin_required
def run(pid: int):
    project = get_project(pid)
    cfg = _cfg()
    if pgstore.missing(cfg):
        return fail("Configure PostgreSQL en .env: " + ", ".join(pgstore.missing(cfg)))
    if not _has_shape(pid):
        return fail("El proyecto necesita un shape activo (fase Datos) para recortar el área de estudio")
    try:
        ids, period = _ids_period(pid, json_body())
    except ValueError as exc:
        return fail(str(exc))
    res_m = float(current_app.config.get("RF_GRID_M", 450))
    params = {"scene_ids": ids, "period": period, "res_m": res_m}
    job = Job(project_id=pid, kind=JOB_KIND, status="pending", params_json=json.dumps(params), message="En cola")
    db.session.add(job)
    log_action(db.session, project, current_email(), "reflectancia", f"{len(ids)} escenas, periodo {period}")
    db.session.commit()
    ctx = {"db_url": reflectance_runner.db_url, "projects_dir": reflectance_runner.projects_dir,
           "project_id": pid, **params, "config": cfg}     # credenciales solo en memoria (ctx)
    reflectance_runner.submit(task_reflectance, job.id, ctx)
    return ok(job_id=job.id), 202


@bp.post("/init-db")
@admin_required
def init_db(pid: int):
    """Crea (si no existen) las bases landsat y modis con las tablas conjunto y reflectancia y sus vistas."""
    get_project(pid)
    try:
        out = pgstore.ensure_databases(_cfg())
    except pgstore.PgError as exc:
        return fail(str(exc))
    return ok(databases=out, pg=pgstore.status(_cfg(), pid))


@bp.get("/status")
@admin_required
def status(pid: int):
    get_project(pid)
    st = _state(pid)
    return ok(**st, running=st["jobs_running"] + st["jobs_queued"])


@bp.get("/conjuntos/<name>/<fname>")
@admin_required
def set_file(pid: int, name: str, fname: str):
    get_project(pid)
    if not SET_RE.match(name) or fname not in IMAGES:
        abort(404)
    path = set_dir(current_app.config["PROJECTS_DIR"], pid, name) / fname
    if not path.exists():
        abort(404)
    return send_file(path, mimetype="image/png" if fname.endswith(".png") else "image/tiff",
                     as_attachment=fname.endswith(".tif"), download_name=f"{name}_{fname}", max_age=0)


@bp.get("/export.csv")
@admin_required
def export(pid: int):
    """Promedio por punto de la malla en el periodo: x, y (EPSG:3857), band1..band7, n_datos."""
    get_project(pid)
    sat = request.args.get("satellite", "landsat7")
    d0, d1 = request.args.get("date_from") or None, request.args.get("date_to") or None
    if sat not in pgstore.SATELLITE_DB_KEY:
        return fail("Satélite no válido")
    if any(d and not DATE_RE.match(d) for d in (d0, d1)):
        return fail("Fechas con formato AAAA-MM-DD")
    try:
        df = pgstore.export_mean(_cfg(), sat, pid, d0, d1)
    except pgstore.PgError as exc:
        return fail(str(exc))
    except Exception as exc:
        return fail(f"No se pudo leer PostgreSQL: {pgstore._short(exc)}")
    if df.empty:
        return fail("No hay datos para ese filtro", 404)
    buf = io.StringIO()
    df.drop(columns=["punto_id"]).to_csv(buf, index=False)
    name = f"{'landsat' if sat == 'landsat7' else 'modis'}_reflectancia_p{pid}.csv"
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
