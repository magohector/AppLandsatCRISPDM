"""Fase 4 (Modelado): manual (síncrono), búsqueda aleatoria (job), importación y reentrenos."""
from __future__ import annotations

import json
import math
from pathlib import Path

from flask import Blueprint, render_template, request
from sqlalchemy import select

from ..auth_jwt import current_email
from ..extensions import db
from ..constants import TASK_CLF
from ..ml.estimators import PARAM_USAGE
from ..ml.search import SCORINGS_CLF
from ..models import Job, ModelRun, Preparation
from ..ml import tuning as tn
from ..ml.compose import CATALOG, GROUP_LABELS
from ..ml.kernels import COMPOSITE, MLP
from ..ml.mlp import ACTIVATIONS, DEFAULTS as MLP_DEFAULTS, SOLVERS
from ..options import (ALGORITHMS, SCALERS, SCORING_LABELS, grids_for as _grids, kernels_for, parse_gamma as _parse_gamma)
from ..security import admin_required
from ..services.pipeline_graph import pipeline_saved
from ..services.prep_service import active_preparation
from ..services.training import delete_model, import_search_results, retrain, train_manual
from ._common import fail, get_project, json_body, model_dict, ok, save_upload_tmp, storage_for, submit_job
from ..jobs.tasks import task_search, task_tuning
from ..services.kernel_specs import composite_options, kernel_choice

bp = Blueprint("model", __name__, url_prefix="/projects/<int:pid>/modelado")


def _email():
    return current_email()


@bp.get("")
@admin_required
def page(pid: int):
    project = get_project(pid)
    runs = db.session.execute(select(ModelRun).where(ModelRun.project_id == pid,
                                                     ModelRun.task_type == project.task_type)
                              .order_by(ModelRun.id.desc())).scalars().all()
    preps = db.session.execute(select(Preparation).where(Preparation.project_id == pid,
                                                         Preparation.task_type == project.task_type)
                               .order_by(Preparation.version.desc())).scalars().all()
    jobs = db.session.execute(select(Job).where(Job.project_id == pid, Job.kind == "search")
                              .order_by(Job.id.desc()).limit(5)).scalars().all()
    clf = project.task_type == TASK_CLF
    tunings = db.session.execute(select(Job).where(Job.project_id == pid, Job.kind == "tuning", Job.status == "done")
                                 .order_by(Job.id.desc()).limit(20)).scalars().all()
    by_group = [(GROUP_LABELS[g], [k for k in kernels_for(project.task_type) if CATALOG[k][0] == g]) for g in GROUP_LABELS]
    return render_template("model/fase4_modelado.html", project=project, runs=runs, preps=preps,
                           pipeline_saved=pipeline_saved(db.session, project),
                           active_prep=active_preparation(db.session, pid, project.task_type), jobs=jobs,
                           scalers=SCALERS, kernels=sorted(_grids(project.task_type)), param_usage=PARAM_USAGE,
                           task=project.task_type, scoring_opts=[(k, SCORING_LABELS[k]) for k in SCORINGS_CLF],
                           algorithms=ALGORITHMS, kernel_groups=by_group, composites=composite_options(db.session, pid),
                           mlp=MLP_DEFAULTS, activations=ACTIVATIONS, solvers=SOLVERS, methods=tn.METHODS,
                           trials=tn.TRIALS, tunings=tunings,
                           default_kernels=["rbf", "radial_basic"] if clf else ["rbf"])


@bp.post("/manual")
@admin_required
def manual(pid: int):
    project = get_project(pid)
    body = json_body()
    prep = db.session.get(Preparation, int(body.get("preparation_id") or 0))
    if prep is None or prep.project_id != pid:
        return fail("Preparación no encontrada", 404)
    if prep.task_type != project.task_type:
        return fail("La preparación es de otro tipo de tarea")
    kernel = str(body.get("kernel", "")).strip()
    scaler = str(body.get("scaler_name", "none"))
    clf = project.task_type == TASK_CLF
    if body.get("algorithm") == "mlp":
        kernel, params = MLP, dict(body.get("mlp") or {})
        if scaler not in ("minmax", "standard"):
            return fail("Elija el escalador minmax o standard: el MLP necesita variables en una escala comparable")
        return _train(project, prep, scaler, kernel, params)
    try:
        kernel, params = kernel_choice(db.session, pid, kernel)
    except ValueError as exc:
        return fail(str(exc))
    if kernel != COMPOSITE and kernel not in kernels_for(project.task_type):
        return fail("Kernel no disponible para este tipo de tarea")
    for key in ("C", "gamma", "coef0", "degree", "epsilon"):
        if key in body and body[key] not in (None, ""):
            if key == "epsilon" and clf or kernel == COMPOSITE and key in ("gamma", "coef0", "degree"):
                continue
            try:
                params[key] = _parse_gamma(body[key]) if key == "gamma" else float(body[key])
            except (TypeError, ValueError):
                return fail(f"{key} debe ser un número")
    if kernel == "rquadratic" and not params.get("coef0", 0) > 0:
        return fail("rquadratic necesita coef0 mayor que 0: con 0 la matriz es la identidad y el modelo no generaliza")
    if "degree" in params:
        params["degree"] = int(params["degree"])
    if clf and body.get("class_weight") == "balanced":
        params["class_weight"] = "balanced"
    return _train(project, prep, scaler, kernel, params)


def _train(project, prep, scaler: str, kernel: str, params: dict):
    try:
        run = train_manual(db.session, storage_for(project), project, prep, scaler, kernel, params,
                           origin="manual", user_email=_email())
        db.session.commit()
    except ValueError as exc:
        db.session.rollback()
        return fail(str(exc))
    except Exception as exc:  # error numérico del ajuste: se informa sin tumbar la app
        db.session.rollback()
        return fail(f"No se pudo entrenar el modelo: {exc}")
    return ok(model=model_dict(run))


@bp.post("/search")
@admin_required
def search(pid: int):
    project = get_project(pid)
    body = json_body()
    prep = db.session.get(Preparation, int(body.get("preparation_id") or 0))
    if prep is None or prep.project_id != pid:
        return fail("Preparación no encontrada", 404)
    if prep.task_type != project.task_type:
        return fail("La preparación es de otro tipo de tarea")
    clf = project.task_type == TASK_CLF
    scalers = [s for s in body.get("scalers", []) if s in SCALERS]
    kernels = [k for k in body.get("kernels", []) if k in _grids(project.task_type)]
    if not scalers or not kernels:
        return fail("Seleccione al menos un escalador y un kernel")
    scoring = body.get("scoring") or ("accuracy" if clf else "r2")
    if clf and scoring not in SCORINGS_CLF:
        return fail("Métrica de validación no válida")
    class_weight = "balanced" if clf and body.get("class_weight") == "balanced" else None
    n_iter = max(1, min(int(body.get("n_iter", 10)), 100))
    cv = max(2, min(int(body.get("cv", 5)), 10))
    params = {"scalers": scalers, "kernels": kernels, "n_iter": n_iter, "cv": cv, "prep_id": prep.id}
    ctx = {"prep_id": prep.id, "scalers": scalers, "kernels": kernels, "n_iter": n_iter, "cv": cv,
           "task": project.task_type, "scoring": scoring if clf else None, "class_weight": class_weight}
    job = submit_job(project, "search", params, task_search, ctx)
    return ok(job_id=job.id), 202


def _tuning_cfg(project, body: dict) -> dict:
    """Valida el formulario de la búsqueda. Lanza ValueError con el mensaje para el usuario."""
    task = project.task_type

    def num(key, lo, hi, default, cast=int):
        v = body.get(key, default)
        try:
            v = cast(default if v in (None, "") else v)
        except (TypeError, ValueError):
            raise ValueError(f"{key}: escriba un número") from None
        if not (math.isfinite(v) and lo <= v <= hi):
            raise ValueError(f"{key} debe estar entre {lo:g} y {hi:g}")
        return v

    algorithm = str(body.get("algorithm") or "svm")
    if algorithm not in dict(ALGORITHMS):
        raise ValueError("Algoritmo no válido")
    methods = [m for m in tn.METHODS if m in (body.get("methods") or [])]
    if not methods:
        raise ValueError("Elija al menos un método de búsqueda")
    scalers = [s for s in ("minmax", "standard") if s in (body.get("scalers") or [])]
    if not scalers:
        raise ValueError("Elija al menos un escalador")
    kernels, specs, meta = [], {}, {}
    if algorithm == "svm":
        for k in dict.fromkeys(str(v) for v in body.get("kernels") or []):
            name, extra = kernel_choice(db.session, project.id, k)
            if name == COMPOSITE:
                specs[k], meta[k] = extra["kernel_spec"], extra["kernel_name"]
            elif k not in kernels_for(task):
                raise ValueError("Kernel no disponible para este tipo de tarea")
            kernels.append(k)
        if not kernels:
            raise ValueError("Elija al menos un kernel")
    scoring = str(body.get("scoring") or tn.SCORES[task][0])
    if scoring not in tn.SCORES[task]:
        raise ValueError("Métrica de validación no válida")
    scheme = str(body.get("scheme") or "espacial")
    if scheme not in ("espacial", "aleatoria"):
        raise ValueError("Esquema de validación no válido")
    return {"algorithm": algorithm, "methods": methods, "scalers": scalers, "kernels": kernels, "specs": specs,
            "spec_meta": meta, "scoring": scoring, "scheme": scheme, "block_km": num("block_km", 1, 200, 20, float),
            "cv": num("cv", 2, 10, 5), "n_trials": num("n_trials", tn.TRIALS[0], tn.TRIALS[1], tn.TRIALS[2]),
            "seed": num("seed", 0, 2147483000, 2025), "repeats": tn.SEEDS_REPEAT if body.get("repeat") else 1,
            "max_minutes": num("max_minutes", 0, 1440, 0, float),
            "class_weight": "balanced" if task == TASK_CLF and body.get("class_weight") == "balanced" else None}


@bp.post("/tune")
@admin_required
def tune(pid: int):
    """Búsqueda aleatoria, genética o bayesiana en segundo plano (sprint 12)."""
    project = get_project(pid)
    body = json_body()
    prep = db.session.get(Preparation, int(body.get("preparation_id") or 0))
    if prep is None or prep.project_id != pid:
        return fail("Preparación no encontrada", 404)
    if prep.task_type != project.task_type:
        return fail("La preparación es de otro tipo de tarea")
    try:
        cfg = _tuning_cfg(project, body)
    except ValueError as exc:
        return fail(str(exc))
    shown = {k: v for k, v in cfg.items() if k != "specs"}
    job = submit_job(project, "tuning", {**shown, "prep_id": prep.id}, task_tuning,
                     {"prep_id": prep.id, "cfg": cfg, "user_email": _email()})
    return ok(job_id=job.id), 202


@bp.get("/tuning/<int:job_id>")
@admin_required
def tuning_result(pid: int, job_id: int):
    project = get_project(pid)
    job = db.session.get(Job, job_id)
    path = storage_for(project).path("models", f"tuning_{job_id}.json")
    if job is None or job.project_id != pid or job.kind not in ("tuning", "pipeline", "pipeline_node") or not path.exists():
        return fail("La búsqueda no existe o no terminó", 404)
    return ok(result=json.loads(path.read_text(encoding="utf-8")))


@bp.post("/import")
@admin_required
def import_csv(pid: int):
    project = get_project(pid)
    f = request.files.get("file")
    if f is None or not f.filename:
        return fail("Seleccione el archivo regresor_search.csv")
    tmp = save_upload_tmp(f, ".csv")
    try:
        runs = import_search_results(db.session, storage_for(project), project,
                                     active_preparation(db.session, pid, project.task_type), tmp, _email())
        db.session.commit()
    except (ValueError, KeyError) as exc:
        db.session.rollback()
        return fail(f"No se pudo importar el CSV: {exc}")
    finally:
        tmp.unlink(missing_ok=True)
    return ok(rows=[model_dict(r) for r in runs])


@bp.post("/<int:mid>/retrain")
@admin_required
def retrain_model(pid: int, mid: int):
    project = get_project(pid)
    run = db.session.get(ModelRun, mid)
    prep = active_preparation(db.session, pid, project.task_type)
    if run is None or run.project_id != pid:
        return fail("Modelo no encontrado", 404)
    if prep is None:
        return fail("Cree una preparación antes de reentrenar")
    try:
        retrain(db.session, storage_for(project), project, run, prep)
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        return fail(f"No se pudo reentrenar: {exc}")
    return ok(model=model_dict(run))


@bp.post("/<int:mid>/delete")
@admin_required
def delete(pid: int, mid: int):
    project = get_project(pid)
    run = db.session.get(ModelRun, mid)
    if run is None or run.project_id != pid:
        return fail("Modelo no encontrado", 404)
    delete_model(db.session, storage_for(project), project, run)
    db.session.commit()
    return ok()
