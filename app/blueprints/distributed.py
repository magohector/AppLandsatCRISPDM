"""Módulo 3: procesamiento distribuido del TFM (§4.1.3, Ec. 25-30) y dataset R3 de entrada al pipeline."""
from __future__ import annotations

import io
import json
import re
from datetime import date

from flask import Blueprint, Response, current_app, render_template, request
from sqlalchemy import select

from ..auth_jwt import current_email
from ..distributed import fragment as fr
from ..distributed import csv_input, irradiance
from ..distributed.job import list_runs, r3_frame, run_index
from ..extensions import db
from ..jobs.runner import distributed_runner
from ..jobs.tasks import task_distributed
from ..models import Job
from ..reflectance import pgstore
from ..security import admin_required
from ..series.catalog import SENSORS, base_of
from ..services import log_action
from ..services import read_table
from ..services.datasets import shape_bbox
from ._common import (fail, get_project, jobs_state, json_body, ok, page_arg, save_upload_tmp, slice_page,
                      storage_for)

bp = Blueprint("distributed", __name__, url_prefix="/projects/<int:pid>/distribuido")

JOB_KIND = "distributed"
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SATS = {"landsat7": "Landsat 7", "modis": "MODIS"}
SERIES = {f"serie:{k}": v[0] for k, v in SENSORS.items()}        # sprint 12: escenas cargadas una a una
RUNS_PER_PAGE = 8
SOURCES = ("sintetica", "csv")


def _cfg() -> dict:
    return pgstore.pg_config(current_app.config)


def _profile(sat: str):
    try:
        return fr.server_profile(_cfg(), sat), None
    except Exception as exc:          # sin configuración, sin base o sin conexión
        return None, pgstore._short(exc)


def _state(pid: int) -> dict:
    cfg = _cfg()
    pg = pgstore.status(cfg, pid)
    index = []
    if pg.get("configured"):
        for sat in SATS:
            index += run_index(cfg, sat, pid)
    index.sort(reverse=True)
    part, meta = slice_page(index, page_arg("runs_page"), RUNS_PER_PAGE)
    detail = {}
    for sat in SATS:
        for r in list_runs(cfg, sat, pid, [i for _, s, i in part if s == sat]):
            r.pop("perfil", None)
            detail[(sat, r["id"])] = r
    runs = [detail[(s, i)] for _, s, i in part if (s, i) in detail]
    return {"pg": pg, "runs": runs, "runs_meta": meta, **jobs_state(pid, JOB_KIND),
            "irradiance": csv_input.info(storage_for(get_project(pid)))}


@bp.get("")
@admin_required
def page(pid: int):
    project = get_project(pid)
    return render_template("distributed/distribuido.html", project=project, sats=SATS, series=SERIES,
                           target_n=irradiance.TARGET_N, **_state(pid))


@bp.get("/status")
@admin_required
def status(pid: int):
    get_project(pid)
    st = _state(pid)
    return ok(**st, running=st["jobs_running"] + st["jobs_queued"])


@bp.post("/irradiancia")
@admin_required
def irradiance_upload(pid: int):
    """CSV con la irradiancia medida: coordenadas y valor por estación. Reemplaza al anterior."""
    project = get_project(pid)
    f = request.files.get("file")
    if f is None or not f.filename:
        return fail("Seleccione el CSV con la irradiancia")
    if not f.filename.lower().endswith((".csv", ".txt")):
        return fail("El archivo debe ser .csv")
    cols = {k: (request.form.get(k) or "").strip() or None for k in ("x_col", "y_col", "value_col", "epsg")}
    tmp = save_upload_tmp(f, ".csv")
    try:
        limit = int(current_app.config.get("MAX_CSV_MB", 200))
        if tmp.stat().st_size > limit * 1024 * 1024:
            return fail(f"El CSV supera el límite de {limit} MB")
        cols["epsg"] = int(cols["epsg"]) if cols["epsg"] else None
        meta = csv_input.save(storage_for(project), read_table(tmp), shape_bbox(db.session, pid), f.filename, **cols)
    except ValueError as exc:               # incluye los errores de lectura de pandas
        return fail(f"No se pudo usar el CSV: {exc}")
    finally:
        tmp.unlink(missing_ok=True)
    log_action(db.session, project, current_email(), "distribuido", f"irradiancia CSV {f.filename} ({meta['n']} estaciones)")
    db.session.commit()
    return ok(irradiance=meta)


@bp.delete("/irradiancia")
@admin_required
def irradiance_delete(pid: int):
    csv_input.delete(storage_for(get_project(pid)))
    return ok(irradiance=None)


@bp.get("/perfil")
@admin_required
def profile(pid: int):
    """Recursos del equipo y configuración de PostgreSQL que limitan el número de procesos."""
    get_project(pid)
    try:
        sat, _ = _origin(request.args.get("satellite"))
    except ValueError as exc:
        return fail(str(exc))
    prof, err = _profile(sat)
    if err:
        return fail(err)
    return ok(perfil=prof, candidatos=fr.candidates(prof))


def _origin(value: str | None) -> tuple[str, str | None]:
    """(base, sensor): «landsat7» son los conjuntos de Reflectancia; «serie:landsat8», la serie de escenas."""
    value = value or "landsat7"
    if value in SATS:
        return value, None
    if value in SERIES:
        sensor = value.split(":")[1]
        return base_of(sensor), sensor
    raise ValueError("Satélite no válido")


def _params(body: dict) -> dict:
    sat, sensor = _origin(body.get("satellite"))
    d0, d1 = body.get("date_from") or None, body.get("date_to") or None
    for d in (d0, d1):
        if d:
            try:
                if not DATE_RE.match(str(d)):
                    raise ValueError
                date.fromisoformat(str(d))
            except ValueError:
                raise ValueError("Fechas con formato AAAA-MM-DD") from None
    if d0 and d1 and d0 > d1:
        raise ValueError("La fecha inicial es posterior a la final")
    procs = body.get("processes", "auto")
    if procs != "auto":
        try:
            procs = int(procs)
        except (TypeError, ValueError):
            raise ValueError("Procesos: un número entre 1 y 64, o auto")
        if not 1 <= procs <= 64:
            raise ValueError("Procesos: un número entre 1 y 64, o auto")

    def num(key, lo, hi, default):
        v = body.get(key, default)
        try:
            v = int(v)
        except (TypeError, ValueError):
            raise ValueError(f"{key}: número entero")
        if not lo <= v <= hi:
            raise ValueError(f"{key}: entre {lo} y {hi}")
        return v

    source = body.get("source") or "sintetica"
    if source not in SOURCES:
        raise ValueError("Origen de la irradiancia no válido")
    return {"satellite": sat, "sensor": sensor, "source": source, "date_from": d0, "date_to": d1, "processes": procs,
            "repeats": num("repeats", 1, 10, 3), "max_processes": num("max_processes", 1, 64, 16),
            "stations": num("stations", 10, 100000, irradiance.TARGET_N), "seed": num("seed", 0, 2 ** 31 - 1, 2019),
            "regenerate": bool(body.get("regenerate"))}


@bp.post("/run")
@admin_required
def run(pid: int):
    project = get_project(pid)
    cfg = _cfg()
    if pgstore.missing(cfg):
        return fail("Configure PostgreSQL en .env: " + ", ".join(pgstore.missing(cfg)))
    try:
        params = _params(json_body())
    except ValueError as exc:
        return fail(str(exc))
    if params["source"] == "csv" and csv_input.info(storage_for(project)) is None:
        return fail("Cargue primero el CSV con la irradiancia")
    busy = db.session.execute(select(Job.id).where(Job.project_id == pid, Job.kind == JOB_KIND,
                                                   Job.status.in_(("pending", "running")))).first()
    if busy:
        return fail("Ya hay un procesamiento distribuido en curso en este proyecto")
    job = Job(project_id=pid, kind=JOB_KIND, status="pending", params_json=json.dumps(params), message="En cola")
    db.session.add(job)
    log_action(db.session, project, current_email(), "distribuido",
               f"{params['sensor'] or params['satellite']}, procesos {params['processes']}, irradiancia {params['source']}")
    db.session.commit()
    ctx = {"db_url": distributed_runner.db_url, "projects_dir": distributed_runner.projects_dir, "project_id": pid,
           **params, "config": cfg, "user_email": current_email(),
           "irradiance_csv": str(csv_input.csv_path(storage_for(project))),
           "res_m": current_app.config.get("RF_GRID_M", 450),
           "max_csv_mb": current_app.config.get("MAX_CSV_MB", 200)}       # credenciales solo en memoria
    distributed_runner.submit(task_distributed, job.id, ctx)
    return ok(job_id=job.id), 202


@bp.get("/corridas/<sat>/<int:run_id>.csv")
@admin_required
def r3_csv(pid: int, sat: str, run_id: int):
    """R3 de una corrida: latitude, longitude, band1..band7, value e indicador de irradiancia sintética."""
    get_project(pid)
    if sat not in SATS:
        return fail("Satélite no válido")
    try:
        df = r3_frame(_cfg(), sat, pid, run_id)
    except ValueError as exc:
        return fail(str(exc), 404)
    except pgstore.PgError as exc:
        return fail(str(exc))
    tag = "sintetica" if df["irradiancia_sintetica"].all() else "irradiancia_csv"
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    return Response(buf.getvalue(), mimetype="text/csv", headers={
        "Content-Disposition": f'attachment; filename="r3_{sat}_corrida{run_id}_{tag}.csv"'})
