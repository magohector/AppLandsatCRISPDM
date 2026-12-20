"""Fase 3 (Preparación): formulario, ejecución versionada y activación de versiones."""
from __future__ import annotations

from flask import Blueprint, render_template
from sqlalchemy import select

from ..auth_jwt import current_email
from ..extensions import db
from ..constants import TASK_CLF
from ..ml.prepare import NULL_STRATEGIES, OUTLIER_STRATEGIES, SCALER_NAMES
from ..models import Preparation
from ..options import DISCRETIZE_STRATEGIES
from ..security import admin_required
from ..services import activate_only
from ..services.pipeline_graph import pipeline_saved
from ..services.prep_service import active_dataset, active_preparation, run_preparation
from ._common import fail, get_project, json_body, ok, storage_for

bp = Blueprint("prep", __name__, url_prefix="/projects/<int:pid>/preparacion")


@bp.get("")
@admin_required
def page(pid: int):
    project = get_project(pid)
    ds = active_dataset(db.session, pid)
    versions = db.session.execute(select(Preparation).where(Preparation.project_id == pid,
                                                            Preparation.task_type == project.task_type)
                                  .order_by(Preparation.version.desc())).scalars().all()
    mapping = ds.mapping if ds is not None else None
    features = mapping.feature_cols if mapping is not None else []
    target = mapping.target_col if mapping is not None else None
    groups = {}
    if mapping is not None:
        from ..services.column_groups import ordered_groups, load_groups
        loaded = load_groups(storage_for(project), mapping)
        groups = {"feature_groups": ordered_groups(loaded["groups"], features + [target] if target else features),
                  "groups_confirmed": bool(mapping.groups_confirmed)}
    return render_template("prep/fase3_preparacion.html", project=project, dataset=ds, features=features,
                           target=target, versions=versions, null_opts=NULL_STRATEGIES,
                           active_prep=active_preparation(db.session, pid, project.task_type),
                           pipeline_saved=pipeline_saved(db.session, project),
                           outlier_opts=OUTLIER_STRATEGIES, scaler_opts=SCALER_NAMES,
                           task=project.task_type, n_classes_default=4,
                           strategies=DISCRETIZE_STRATEGIES,
                           feature_groups=groups.get("feature_groups", []),
                           groups_confirmed=groups.get("groups_confirmed", False))


@bp.post("")
@admin_required
def run(pid: int):
    project = get_project(pid)
    try:
        prep = run_preparation(db.session, storage_for(project), project, json_body(),
                               current_email())
        db.session.commit()
    except ValueError as exc:
        db.session.rollback()
        return fail(str(exc))
    extra = {}
    if prep.task_type == TASK_CLF:
        extra = {"n_classes": prep.n_classes, "edges": prep.class_edges, "labels": prep.class_labels,
                 "counts": prep.class_counts}
    return ok(version=prep.version, task_type=prep.task_type, n_before=prep.n_rows_before,
              n_after=prep.n_rows_after, n_train=prep.n_train, n_test=prep.n_test,
              n_null_removed=prep.n_null_removed, n_outliers_removed=prep.n_outliers_removed, **extra)


@bp.post("/<int:prep_id>/activate")
@admin_required
def activate(pid: int, prep_id: int):
    get_project(pid)
    project = get_project(pid)
    prep = db.session.get(Preparation, prep_id)
    if prep is None or prep.project_id != pid:
        return fail("Versión no encontrada", 404)
    if prep.task_type != project.task_type:
        return fail("La versión es de otro tipo de tarea")
    activate_only(db.session, Preparation, pid, prep.id)
    db.session.commit()
    return ok(version=prep.version)
