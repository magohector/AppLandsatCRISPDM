"""Helpers compartidos por los blueprints: respuestas JSON, serialización, lanzamiento de jobs."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from flask import current_app, jsonify, request
from sqlalchemy import func, select

from ..extensions import db
from ..jobs.runner import job_runner
from ..models import Job, Project
from ..storage import ProjectStorage


def get_project(pid: int) -> Project:
    return db.get_or_404(Project, pid)


def storage_for(project: Project) -> ProjectStorage:
    return ProjectStorage.for_project(current_app.config["PROJECTS_DIR"], project.id)


def ok(**data):
    return jsonify(ok=True, **data)


def fail(message: str, code: int = 400):
    return jsonify(ok=False, error=message), code


def json_body() -> dict:
    return request.get_json(silent=True) or {}


def save_upload_tmp(file_storage, suffix: str) -> Path:
    fd, name = tempfile.mkstemp(suffix=suffix)
    import os

    os.close(fd)
    file_storage.save(name)
    return Path(name)


def model_dict(m) -> dict:
    return {
        "id": m.id,
        "origin": m.origin,
        "scaler": m.scaler_name,
        "kernel": m.kernel_label,
        "algorithm": m.algorithm,
        "extra": m.extra,
        "params": m.params,
        "cv_mean": m.cv_mean,
        "cv_std": m.cv_std,
        "r2": m.r2,
        "mae": m.mae,
        "rmse": m.rmse,
        "medae": m.medae,
        "r2_train": m.r2_train,
        "fit_seconds": m.fit_seconds,
        "is_selected": bool(m.is_selected),
        "has_model": bool(m.model_path),
        "status": m.status,
        "error_msg": m.error_msg,
        "preparation_id": m.preparation_id,
        "task_type": m.task_type,
        "cv_scoring": m.cv_scoring,
        "accuracy": m.accuracy,
        "balanced_accuracy": m.balanced_accuracy,
        "f1_macro": m.f1_macro,
        "f1_weighted": m.f1_weighted,
        "roc_auc_macro": m.roc_auc_macro,
        "pr_auc_macro": m.pr_auc_macro,
        "accuracy_train": m.accuracy_train,
        "has_metrics": bool(m.metrics_path),
    }


def job_dict(j: Job) -> dict:
    log_lines = (j.log or "").splitlines()
    seconds = None
    if j.started_at and j.finished_at:
        seconds = (j.finished_at - j.started_at).total_seconds()
    return {
        "id": j.id,
        "kind": j.kind,
        "status": j.status,
        "progress": j.progress,
        "done_units": j.done_units,
        "total_units": j.total_units,
        "message": j.message,
        "log_tail": log_lines[-30:],
        "result": json.loads(j.result_json or "{}"),
        "started_at": j.started_at.isoformat() if j.started_at else None,
        "finished_at": j.finished_at.isoformat() if j.finished_at else None,
        "seconds": seconds,
        "cancel_requested": bool(j.cancel_requested),
    }


def page_arg(name: str = "page") -> int:
    """Número de página de la URL (desde 1); un valor no válido equivale a la primera."""
    try:
        return max(1, min(int(request.args.get(name, 1)), 1_000_000))
    except (TypeError, ValueError):
        return 1


def page_meta(total: int, page: int, per_page: int) -> dict:
    """Datos para el paginador; si la página pedida ya no existe (se borraron filas) se usa la última."""
    pages = max(1, -(-total // per_page))
    page = min(page, pages)
    return {"page": page, "pages": pages, "per_page": per_page, "total": total,
            "first": (page - 1) * per_page + 1 if total else 0, "last": min(page * per_page, total)}


def paginate(stmt, page: int, per_page: int):
    """Ejecuta un select ordenado trayendo solo la página pedida. Devuelve (filas, meta)."""
    total = db.session.execute(select(func.count()).select_from(stmt.order_by(None).subquery())).scalar() or 0
    meta = page_meta(total, page, per_page)
    rows = db.session.execute(stmt.limit(per_page).offset((meta["page"] - 1) * per_page)).scalars().all()
    return rows, meta


def slice_page(items: list, page: int, per_page: int):
    meta = page_meta(len(items), page, per_page)
    start = (meta["page"] - 1) * per_page
    return items[start:start + per_page], meta


JOBS_PER_PAGE = 8
ACTIVE_STATES = ("pending", "running")


def jobs_state(pid: int, kind: str) -> dict:
    """Página de trabajos de un módulo (?jobs_page=N) y conteos sobre todos, no solo sobre la página visible."""
    rows, meta = paginate(select(Job).where(Job.project_id == pid, Job.kind == kind).order_by(Job.id.desc()),
                          page_arg("jobs_page"), JOBS_PER_PAGE)
    counts = dict(db.session.execute(select(Job.status, func.count()).where(
        Job.project_id == pid, Job.kind == kind, Job.status.in_(ACTIVE_STATES)).group_by(Job.status)).all())
    last_done = db.session.execute(select(func.max(Job.id)).where(Job.project_id == pid, Job.kind == kind,
                                                                  Job.status == "done")).scalar()
    return {"jobs": [{**job_dict(j), "params": json.loads(j.params_json or "{}")} for j in rows], "jobs_meta": meta,
            "jobs_running": counts.get("running", 0), "jobs_queued": counts.get("pending", 0), "last_done": last_done}


def submit_job(project: Project, kind: str, params: dict, fn, extra: dict) -> Job:
    """Crea la fila Job, confirma y la envía al ejecutor en segundo plano."""
    job = Job(project_id=project.id, kind=kind, status="pending", params_json=json.dumps(params),
              message="En cola")
    db.session.add(job)
    db.session.commit()
    ctx = {"db_url": job_runner.db_url, "projects_dir": job_runner.projects_dir,
           "project_id": project.id, **extra}
    job_runner.submit(fn, job.id, ctx)
    return job
