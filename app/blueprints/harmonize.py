"""Sprint 10: armonización. Une las características de las imágenes de dos satélites (malla común y ajuste lineal por
banda, adaptado de HLS) en un dataset nuevo para Preparación y Modelado. También admite dos datasets del proyecto."""
from __future__ import annotations

import math
from datetime import datetime

from flask import Blueprint, abort, current_app, render_template, send_file
from sqlalchemy import select

from ..auth_jwt import current_email
from ..extensions import db
from ..harmonize.core import MODES, SENSORS
from ..harmonize.images import available
from ..harmonize.job import eligible, load_result, run_dir
from ..jobs.tasks import task_harmonize
from ..models import Job, Shape
from ..security import admin_required
from ..services import log_action
from ._common import fail, get_project, jobs_state, json_body, ok, submit_job

bp = Blueprint("harmonize", __name__, url_prefix="/projects/<int:pid>/armonizacion")
JOB_KIND = "harmonize"


def _state(pid: int) -> dict:
    shape = db.session.execute(select(Shape.id).where(Shape.project_id == pid, Shape.is_active.is_(True))).first()
    return {"datasets": eligible(db.session, pid), "images": available(db.session, pid), "has_shape": shape is not None,
            **jobs_state(pid, JOB_KIND)}


@bp.get("")
@admin_required
def page(pid: int):
    project = get_project(pid)
    return render_template("harmonize/armonizacion.html", project=project, sensors=SENSORS, **_state(pid))


@bp.get("/status")
@admin_required
def status(pid: int):
    get_project(pid)
    st = _state(pid)
    return ok(**st, running=st["jobs_running"] + st["jobs_queued"])


def _image_params(pid: int, body: dict) -> dict:
    """Origen = imágenes descargadas: dos satélites, periodo opcional y dataset opcional con la variable objetivo."""
    st = _state(pid)
    sats = {i["satellite"] for i in st["images"]}
    s_ref, s_oth = str(body.get("sensor_ref") or ""), str(body.get("sensor_other") or "")
    if s_ref not in sats or s_oth not in sats:
        raise ValueError("Elija dos satélites con escenas descargadas en Satélite")
    if s_ref == s_oth:
        raise ValueError("Elija dos satélites diferentes")
    if not st["has_shape"]:
        raise ValueError("El proyecto no tiene un shape activo (fase Datos): se necesita para delimitar el área")
    dates = []
    for key in ("date_from", "date_to"):
        v = str(body.get(key) or "").strip()
        try:
            dates.append(datetime.strptime(v, "%Y-%m-%d").strftime("%Y-%m-%d") if v else None)
        except ValueError:
            raise ValueError("Las fechas deben tener el formato AAAA-MM-DD") from None
    if all(dates) and dates[0] > dates[1]:
        raise ValueError("La fecha final es anterior a la inicial")
    target = body.get("target_id") or None
    if target is not None:
        if str(target) not in {str(d["id"]) for d in st["datasets"] if d["target"]}:
            raise ValueError("El dataset de la variable objetivo no es válido")
        target = int(target)
    return {"sensor_ref": s_ref, "sensor_other": s_oth, "date_from": dates[0], "date_to": dates[1], "target_id": target}


def _dataset_params(pid: int, body: dict) -> dict:
    valid = {d["id"]: d for d in eligible(db.session, pid)}
    try:
        ref_id, other_id = int(body.get("ref_id")), int(body.get("other_id"))
    except (TypeError, ValueError):
        raise ValueError("Elija el dataset de referencia y el dataset que se ajusta") from None
    if ref_id == other_id:
        raise ValueError("Elija dos datasets diferentes")
    for i in (ref_id, other_id):
        if i not in valid:
            raise ValueError(f"Dataset {i} sin mapeo confirmado o de otro proyecto")
    targets = {valid[i]["target"] for i in (ref_id, other_id)} - {None, ""}
    if len(targets) > 1:
        raise ValueError("Los datasets deben tener la misma variable objetivo")
    s_ref, s_oth = str(body.get("sensor_ref") or ""), str(body.get("sensor_other") or "")
    if s_ref not in SENSORS or s_oth not in SENSORS:
        raise ValueError("Indique el satélite de cada dataset")
    if s_ref == s_oth:
        raise ValueError("Los datasets deben ser de satélites diferentes")
    return {"ref_id": ref_id, "other_id": other_id, "sensor_ref": s_ref, "sensor_other": s_oth}


def _params(pid: int, body: dict) -> dict:
    source = str(body.get("source") or "imagenes")
    if source not in ("imagenes", "datasets"):
        raise ValueError("Origen no válido")
    params = _image_params(pid, body) if source == "imagenes" else _dataset_params(pid, body)

    def num(key, label, lo, hi, default, cast=float):
        v = body.get(key)
        try:
            v = cast(default if v is None or v == "" else v)
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f"{label}: valor numérico") from None
        if not math.isfinite(v) or not lo <= v <= hi:
            raise ValueError(f"{label}: entre {lo:g} y {hi:g}")
        return v

    cell = num("cell_m", "Celda (m)", 0, 50_000, 0)
    if 0 < cell < 10:
        raise ValueError("Celda (m): 0 (automática) o entre 10 y 50000")
    if source == "imagenes":
        coarse = max(SENSORS[params[k]]["pixel_m"] for k in ("sensor_ref", "sensor_other"))
        cell = cell or coarse
        if cell < coarse:
            raise ValueError(f"Celda (m): no puede ser menor que el píxel más grueso ({coarse:g} m)")
    combine = str(body.get("combine") or "conjunto")
    if combine not in MODES:
        raise ValueError("Modo de unión no válido")
    only_common = bool(body.get("only_common", True))
    if only_common and combine == "referencia":
        raise ValueError("Con solo celdas coincidentes use el promedio: si manda la referencia, el resultado sería la "
                         "referencia sin cambios")
    cfg = {"cell_m": cell, "min_coverage": num("min_coverage_pct", "Cobertura mínima (%)", 0, 100, 50) / 100,
           "holdout": num("holdout_pct", "Reserva para validar (%)", 10, 50, 30) / 100,
           "block_m": num("block_km", "Bloque de validación (km)", 0, 200, 20) * 1000,
           "seed": num("seed", "Semilla", 0, 2 ** 31 - 1, 2025, int), "combine": combine,
           "only_common": only_common,
           "keep_extra": bool(body.get("keep_extra", False))}
    return {"source": source, **params, "cfg": cfg}


@bp.post("/run")
@admin_required
def run(pid: int):
    project = get_project(pid)
    try:
        params = _params(pid, json_body())
    except ValueError as exc:
        return fail(str(exc))
    log_action(db.session, project, current_email(), "armonizacion",
               f"{params['source']}: {params['sensor_ref']} + {params['sensor_other']}, unión {params['cfg']['combine']}")
    job = submit_job(project, JOB_KIND, params, task_harmonize,
                     {**params, "user_email": current_email()})
    return ok(job_id=job.id), 202


def _own_job(pid: int, job_id: int) -> None:
    get_project(pid)
    job = db.session.get(Job, job_id)
    if job is None or job.project_id != pid or job.kind != JOB_KIND:
        abort(404)


@bp.get("/resultados/<int:job_id>")
@admin_required
def result(pid: int, job_id: int):
    _own_job(pid, job_id)
    r = load_result(current_app.config["PROJECTS_DIR"], pid, job_id)
    if r is None:
        return fail("La armonización aún no tiene resultados", 404)
    return ok(resultado=r)


@bp.get("/resultados/<int:job_id>/celdas.csv")
@admin_required
def cells(pid: int, job_id: int):
    _own_job(pid, job_id)
    p = run_dir(current_app.config["PROJECTS_DIR"], pid, job_id) / "celdas.csv"
    if not p.exists():
        abort(404)
    return send_file(p, mimetype="text/csv", as_attachment=True,
                     download_name=f"armonizacion_{job_id}_celdas.csv", max_age=0)


@bp.get("/resultados/<int:job_id>/dataset.csv")
@admin_required
def dataset(pid: int, job_id: int):
    from ..models import Dataset
    from ._common import storage_for

    _own_job(pid, job_id)
    r = load_result(current_app.config["PROJECTS_DIR"], pid, job_id)
    ds = db.session.get(Dataset, r["dataset_id"]) if r else None
    if ds is None or ds.project_id != pid or ds.filename != r["dataset"]:
        abort(404)
    p = storage_for(get_project(pid)).abs(ds.stored_path)
    if not p.exists():
        abort(404)
    return send_file(p, mimetype="text/csv", as_attachment=True, download_name=ds.filename, max_age=0)
