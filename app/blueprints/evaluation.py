"""Fase 5 (Evaluación): tabla comparativa, selección del modelo. Los gráficos se piden a /api."""
from __future__ import annotations

from flask import Blueprint, render_template
from sqlalchemy import select as sa_select

from ..auth_jwt import current_email
from ..extensions import db
from ..models import ModelRun
from ..security import admin_required
from ..services.training import select_model
from ._common import fail, get_project, json_body, model_dict, ok, storage_for

bp = Blueprint("evaluation", __name__, url_prefix="/projects/<int:pid>/evaluacion")


@bp.get("")
@admin_required
def page(pid: int):
    project = get_project(pid)
    runs = db.session.execute(sa_select(ModelRun).where(ModelRun.project_id == pid,
                                                     ModelRun.status == "ok",
                                                     ModelRun.task_type == project.task_type)
                              .order_by(ModelRun.id)).scalars().all()
    selected = db.session.get(ModelRun, project.selected_model_id) if project.selected_model_id else None
    return render_template("evaluation/fase5_evaluacion.html", project=project, task=project.task_type,
                           runs=[model_dict(r) for r in runs],
                           selected=model_dict(selected) if selected else None)


@bp.post("/select")
@admin_required
def select_run(pid: int):
    project = get_project(pid)
    run = db.session.get(ModelRun, int(json_body().get("model_id", 0)))
    if run is None or run.project_id != pid:
        return fail("Modelo no encontrado", 404)
    try:
        select_model(db.session, project, run, current_email())
        db.session.commit()
    except ValueError as exc:
        db.session.rollback()
        return fail(str(exc))
    return ok(model=model_dict(run))
