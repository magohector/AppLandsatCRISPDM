"""Serie de escenas (sprint 12): carga en PostgreSQL de todas las escenas Landsat y MODIS de un periodo."""
from __future__ import annotations

import json
from datetime import date

from flask import Blueprint, Response, current_app, render_template, request
from sqlalchemy import select

from ..auth_jwt import current_email
from ..extensions import db
from ..jobs.runner import series_runner
from ..jobs.tasks import task_series
from ..models import Job, Shape
from ..reflectance import pgstore
from ..security import admin_required
from ..series import store as pg
from ..series.catalog import BASES, SENSORS, base_of
from ..series.job import MIN_FREE_GB, PILOT, free_gb
from ..series.scene import READ_MODES
from ..services import log_action
from ._common import fail, get_project, json_body, ok, page_arg, page_meta

bp = Blueprint("series", __name__, url_prefix="/projects/<int:pid>/escenas")

JOB_KIND = "series"
PER_PAGE = 20
ACTIONS = {"catalogo": "Actualizar el catálogo", "piloto": "Cargar un piloto", "completa": "Cargar todas las pendientes"}
DEFAULTS = {"d0": "2020-01-01", "d1": "2025-12-31", "cloud": 60.0, "cover": 2.0, "lectura": "completa"}
STATES = {"catalogada": "Pendiente", "cargada": "Cargada", "vacia": "Sin puntos despejados", "error": "Con error"}


def _cfg() -> dict:
    return pgstore.pg_config(current_app.config)


def _day(v, label: str) -> str:
    try:
        return date.fromisoformat(str(v)).isoformat()
    except ValueError:
        raise ValueError(f"{label}: use el formato AAAA-MM-DD") from None


def _num(v, label: str, lo: float, hi: float) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        x = float("nan")
    if not lo <= x <= hi:
        raise ValueError(f"{label} debe estar entre {lo:g} y {hi:g}")
    return x


def _filter(pid: int, raw: dict) -> dict:
    d0, d1 = _day(raw.get("d0") or DEFAULTS["d0"], "Desde"), _day(raw.get("d1") or DEFAULTS["d1"], "Hasta")
    if d0 > d1:
        raise ValueError("La fecha inicial es posterior a la final")
    sensors = raw.get("sensors")
    sensors = [s for s in SENSORS if s in (sensors if sensors is not None else SENSORS)]
    if not sensors:
        raise ValueError("Elija al menos un sensor")
    mode = raw.get("lectura") or DEFAULTS["lectura"]
    if mode not in READ_MODES:
        raise ValueError("Tipo de lectura no válido")
    return {"pid": pid, "d0": d0, "d1": d1, "sensors": sensors, "lectura": mode,
            "cloud": _num(raw.get("cloud", DEFAULTS["cloud"]), "Nubes", 0, 100),
            "cover": _num(raw.get("cover", DEFAULTS["cover"]), "Cobertura", 0, 100)}


def _last(pid: int) -> dict:
    """Filtro del último trabajo, para abrir la página tal como se dejó."""
    job = db.session.execute(select(Job).where(Job.project_id == pid, Job.kind == JOB_KIND).order_by(Job.id.desc())).scalars().first()
    try:
        return _filter(pid, json.loads(job.params_json)["filtro"]) if job else _filter(pid, {})
    except (ValueError, KeyError, TypeError):
        return _filter(pid, {})


def _active(pid: int) -> int | None:
    return db.session.execute(select(Job.id).where(Job.project_id == pid, Job.kind == JOB_KIND, Job.status.in_(("pending", "running")))
                              ).scalars().first()


def _state(flt: dict) -> dict:
    cfg = _cfg()
    miss = pgstore.missing(cfg)
    return {"faltan": miss, "libre_gb": round(free_gb(current_app.config["PROJECTS_DIR"]), 1), "minimo_gb": MIN_FREE_GB,
            **({"sensores": [], "meses": [], "bases": {}} if miss else pg.state(cfg, flt))}


@bp.get("")
@admin_required
def page(pid: int):
    project = get_project(pid)
    flt = _last(pid)
    has_shape = db.session.execute(select(Shape.id).where(Shape.project_id == pid, Shape.is_active.is_(True))).first() is not None
    return render_template("series/escenas.html", project=project, sensors={k: v[0] for k, v in SENSORS.items()}, flt=flt,
                           actions=ACTIONS, read_modes=READ_MODES, states=STATES, has_shape=has_shape, pilot=PILOT,
                           active_job=_active(pid), state=_state(flt))


@bp.get("/resumen")
@admin_required
def summary(pid: int):
    get_project(pid)
    raw = {k: request.args[k] for k in ("d0", "d1", "cloud", "cover", "lectura") if request.args.get(k)}
    if request.args.get("sensors"):
        raw["sensors"] = request.args["sensors"].split(",")
    try:
        return ok(state=_state(_filter(pid, raw)))
    except ValueError as exc:
        return fail(str(exc))


@bp.post("/run")
@admin_required
def run(pid: int):
    project, body, cfg = get_project(pid), json_body(), _cfg()
    action = body.get("accion")
    if action not in ACTIONS:
        return fail("Acción no válida")
    if pgstore.missing(cfg):
        return fail("Configure PostgreSQL en .env: " + ", ".join(pgstore.missing(cfg)))
    if db.session.execute(select(Shape.id).where(Shape.project_id == pid, Shape.is_active.is_(True))).first() is None:
        return fail("El proyecto necesita un shape activo (fase Datos) para saber qué escenas lo cubren")
    if _active(pid):
        return fail("Ya hay una carga de escenas en curso en este proyecto", 409)
    try:
        flt = _filter(pid, body)
    except ValueError as exc:
        return fail(str(exc))
    if action == "completa":
        rows = {r["sensor"]: r for r in pg.state(cfg, flt)["sensores"]}
        lack = [SENSORS[s][0] for s in flt["sensors"] if not (rows.get(s) or {}).get("bytes_escena")]
        if lack:
            return fail("Cargue antes el piloto: sin él no se puede estimar el tráfico de " + ", ".join(lack))
        if body.get("confirmar") is not True:
            return fail("Confirme la carga completa")
    params = {"accion": action, "filtro": flt}
    job = Job(project_id=pid, kind=JOB_KIND, status="pending", params_json=json.dumps(params), message="En cola")
    db.session.add(job)
    log_action(db.session, project, current_email(), "escenas", f"{ACTIONS[action]} {flt['d0']} a {flt['d1']}, nubes ≤ {flt['cloud']:g} %")
    db.session.commit()
    ctx = {"db_url": series_runner.db_url, "projects_dir": series_runner.projects_dir, "project_id": pid, **params,
           "res_m": float(current_app.config.get("RF_GRID_M", 450)), "config": cfg,      # credenciales solo en memoria
           "pc_key": current_app.config.get("PC_SUBSCRIPTION_KEY")}
    series_runner.submit(task_series, job.id, ctx)
    return ok(job_id=job.id), 202


@bp.get("/lista")
@admin_required
def listing(pid: int):
    get_project(pid)
    base, sensor, status = request.args.get("base", "landsat7"), request.args.get("sensor") or None, request.args.get("estado") or None
    if base not in BASES or (sensor and sensor not in SENSORS) or (status and status not in STATES):
        return fail("Filtro no válido")
    if sensor:
        base = base_of(sensor)
    if pgstore.missing(_cfg()):
        return ok(escenas=[], meta=page_meta(0, 1, PER_PAGE))
    try:
        rows, total = pg.scenes_page(_cfg(), base, pid, sensor, status, page_arg(), PER_PAGE)
    except Exception as exc:
        return fail(f"No se pudo leer PostgreSQL: {pgstore._short(exc)}")
    return ok(escenas=rows, meta=page_meta(total, page_arg(), PER_PAGE))


@bp.get("/promedio.csv")
@admin_required
def export(pid: int):
    """Promedio por punto de un sensor en el periodo, con las columnas de un dataset de la app."""
    get_project(pid)
    sensor = request.args.get("sensor")
    if sensor not in SENSORS:
        return fail("Sensor no válido")
    try:
        d0, d1 = _day(request.args.get("d0") or DEFAULTS["d0"], "Desde"), _day(request.args.get("d1") or DEFAULTS["d1"], "Hasta")
        parts = pg.export_csv(_cfg(), pid, sensor, d0, d1)
        first = next(parts, b"")                                 # los errores salen aquí, antes de empezar la respuesta
        second = next(parts, None)
    except ValueError as exc:
        return fail(str(exc))
    except Exception as exc:
        return fail(f"No se pudo leer PostgreSQL: {pgstore._short(exc)}")
    if second is None and first.count(b"\n") <= 1:
        return fail("No hay datos de ese sensor en el periodo", 404)

    def body():
        yield first
        if second is not None:
            yield second
        yield from parts

    return Response(body(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{sensor}_{d0}_{d1}.csv"'})
