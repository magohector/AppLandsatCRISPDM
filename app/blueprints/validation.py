"""Sprint 9: validación del modelado sobre R3. Compara fuentes (Landsat, MODIS) con el mismo SVR y las mismas
particiones de estaciones; validación cruzada aleatoria vs. espacial por bloques; prueba pareada de Wilcoxon."""
from __future__ import annotations

import json

from flask import Blueprint, abort, current_app, render_template, send_file
from sqlalchemy import select

from ..auth_jwt import current_email
from ..extensions import db
from ..jobs.tasks import task_validation
from ..ml.kernels import canonical_name
from ..models import Job, ModelRun
from ..security import admin_required
from ..services import log_action
from ..validation.job import (DEFAULT_BLOCKS_KM, DEFAULT_MODEL, eligible, exp_dir, load_result, model_input,
                              models_available)
from ._common import fail, get_project, jobs_state, json_body, ok, submit_job

bp = Blueprint("validation", __name__, url_prefix="/projects/<int:pid>/validacion")
JOB_KIND = "validation"


def _state(pid: int) -> dict:
    return {"datasets": eligible(db.session, pid), "models": models_available(db.session, pid), **jobs_state(pid, JOB_KIND)}


@bp.get("")
@admin_required
def page(pid: int):
    project = get_project(pid)
    return render_template("validation/validacion.html", project=project, model=DEFAULT_MODEL,
                           blocks=DEFAULT_BLOCKS_KM, **_state(pid))


@bp.get("/status")
@admin_required
def status(pid: int):
    get_project(pid)
    st = _state(pid)
    return ok(**st, running=st["jobs_running"] + st["jobs_queued"])


def _params(pid: int, body: dict) -> dict:
    try:
        ids = sorted({int(i) for i in body.get("dataset_ids") or []})
    except (TypeError, ValueError):
        raise ValueError("Lista de datasets no válida")
    valid = {d["id"]: d for d in eligible(db.session, pid)}
    if not ids:
        raise ValueError("Elija al menos un dataset")
    bad = [i for i in ids if i not in valid]
    if bad:
        raise ValueError(f"Datasets sin mapeo confirmado o de otro proyecto: {bad}")
    if len({valid[i]["target"] for i in ids}) > 1:
        raise ValueError("Los datasets deben tener la misma variable objetivo")

    def num(key, lo, hi, default, cast=float, value=None):
        v = body.get(key, default) if value is None else value
        try:
            v = cast(v)
        except (TypeError, ValueError):
            raise ValueError(f"{key}: valor numérico") from None
        if not lo <= v <= hi:
            raise ValueError(f"{key}: entre {lo} y {hi}")
        return v

    blocks = body.get("block_sizes_km", DEFAULT_BLOCKS_KM)
    if not isinstance(blocks, list) or len(blocks) > 8:
        raise ValueError("Tamaños de bloque: lista de hasta 8 valores en km")
    blocks = sorted({num("bloque (km)", 0.5, 500, None, value=b) for b in blocks})
    common = {"dataset_ids": ids, "k": num("k", 2, 20, 5, int), "seed": num("seed", 0, 2 ** 31 - 1, 2025, int),
              "block_sizes_km": blocks, "buffer_km": num("buffer_km", 0, 200, 0),
              "auto_block": bool(body.get("auto_block", True)), "paired": bool(body.get("paired", True))}
    if body.get("model_id"):                       # modelo entrenado del proyecto
        try:
            run = db.session.get(ModelRun, int(body["model_id"]))
        except (TypeError, ValueError):
            run = None
        if run is None or run.project_id != pid or run.status != "ok" or run.task_type != "regresion":
            raise ValueError("El modelo elegido no existe o no es de regresión")
        entrada = model_input(db.session, run)
        for i in ids:
            cols = set(valid[i]["features"]) | {"x", "y"}
            lacking = [c for c in entrada["feature_cols"] or [] if c not in cols]
            if lacking:
                raise ValueError(f"«{valid[i]['filename']}» no tiene las variables del modelo #{run.id}: "
                                 + ", ".join(lacking))
        return {**common, **entrada}
    m = body.get("model") or {}
    try:
        kernel = canonical_name(str(m.get("kernel", DEFAULT_MODEL["kernel"])))
    except Exception:
        raise ValueError("Kernel no válido") from None
    scaler = str(m.get("scaler", DEFAULT_MODEL["scaler"]))
    if scaler not in ("minmax", "standard", "normalizer", "none"):
        raise ValueError("Escalador no válido")
    model = {"scaler": scaler, "kernel": kernel,
             "C": num("C", 1e-4, 1e6, None, value=m.get("C", DEFAULT_MODEL["C"])),
             "gamma": num("gamma", 1e-6, 1e4, None, value=m.get("gamma", DEFAULT_MODEL["gamma"])),
             "epsilon": num("epsilon", 0, 100, None, value=m.get("epsilon", DEFAULT_MODEL["epsilon"]))}
    return {**common, "model": model}


@bp.post("/run")
@admin_required
def run(pid: int):
    project = get_project(pid)
    try:
        params = _params(pid, json_body())
    except ValueError as exc:
        return fail(str(exc))
    log_action(db.session, project, current_email(), "validacion",
               f"datasets {params['dataset_ids']}, k={params['k']}, bloques {params['block_sizes_km']} km")
    job = submit_job(project, JOB_KIND, params, task_validation, params)
    return ok(job_id=job.id), 202


def _own_job(pid: int, job_id: int) -> Job:
    job = db.session.get(Job, job_id)
    if job is None or job.project_id != pid or job.kind != JOB_KIND:
        abort(404)
    return job


@bp.get("/experimentos/<int:job_id>")
@admin_required
def result(pid: int, job_id: int):
    get_project(pid)
    _own_job(pid, job_id)
    r = load_result(current_app.config["PROJECTS_DIR"], pid, job_id)
    if r is None:
        return fail("El experimento aún no tiene resultados", 404)
    return ok(resultado=r)


@bp.get("/experimentos/<int:job_id>/oof.csv")
@admin_required
def oof(pid: int, job_id: int):
    get_project(pid)
    _own_job(pid, job_id)
    p = exp_dir(current_app.config["PROJECTS_DIR"], pid, job_id) / "oof.csv"
    if not p.exists():
        abort(404)
    return send_file(p, mimetype="text/csv", as_attachment=True,
                     download_name=f"validacion_exp{job_id}_predicciones_fuera_de_pliegue.csv", max_age=0)
