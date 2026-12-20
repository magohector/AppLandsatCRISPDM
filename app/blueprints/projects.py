"""Fase 1 (Negocio) y CRUD de proyectos."""
from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for
from sqlalchemy import func, select

from ..auth_jwt import current_email
from ..extensions import db
from ..models import AuditLog, Dataset, Deployment, ModelRun, Project, Shape
from ..constants import TASK_TYPES
from ..security import admin_required
from ..services import log_action
from ..services.projects import set_task_type
from ._common import fail, get_project, json_body, ok, storage_for

bp = Blueprint("projects", __name__)


def _form_values() -> dict:
    f = request.form
    return {
        "name": (f.get("name") or "").strip(),
        "target_name": (f.get("target_name") or "").strip(),
        "units": (f.get("units") or "").strip(),
        "territory": (f.get("territory") or "").strip(),
        "description": (f.get("description") or "").strip(),
        "task_type": f.get("task_type") if f.get("task_type") in TASK_TYPES else "regresion",
    }


@bp.get("/")
@admin_required
def index():
    show_archived = request.args.get("archivados") == "1"
    query = select(Project).order_by(Project.created_at.desc())
    if not show_archived:
        query = query.where(Project.archived.is_(False))
    projects = db.session.execute(query).scalars().all()
    return render_template("projects/index.html", projects=projects, show_archived=show_archived)


@bp.route("/projects/new", methods=["GET", "POST"])
@admin_required
def create():
    values = _form_values() if request.method == "POST" else {}
    if request.method == "POST":
        if not values["name"]:
            flash("El nombre del proyecto es obligatorio.", "danger")
        elif db.session.execute(select(Project).where(Project.name == values["name"])).scalars().first():
            flash("Ya existe un proyecto con ese nombre.", "danger")
        else:
            project = Project(phase="negocio", **values)
            project.task_type = values["task_type"]
            db.session.add(project)
            db.session.flush()
            storage_for(project).ensure()
            log_action(db.session, project, _email(), "crear_proyecto", project.name)
            db.session.commit()
            flash("Proyecto creado.", "success")
            return redirect(url_for("projects.detail", pid=project.id))
    return render_template("projects/form.html", project=None, values=values)


@bp.route("/projects/<int:pid>/edit", methods=["GET", "POST"])
@admin_required
def edit(pid: int):
    project = get_project(pid)
    if request.method == "POST":
        values = _form_values()
        clash = db.session.execute(select(Project).where(Project.name == values["name"],
                                                         Project.id != pid)).scalars().first()
        if not values["name"]:
            flash("El nombre del proyecto es obligatorio.", "danger")
        elif clash:
            flash("Ya existe otro proyecto con ese nombre.", "danger")
        else:
            new_type = values.pop("task_type")
            info = set_task_type(db.session, project, new_type, _email())
            for k, v in values.items():
                setattr(project, k, v)
            log_action(db.session, project, _email(), "editar_proyecto", project.name)
            db.session.commit()
            flash("Proyecto actualizado.", "success")
            if info["deselected"]:
                flash("El modelo seleccionado era de otro tipo de tarea y se deseleccionó.", "warning")
            return redirect(url_for("projects.detail", pid=pid))
    return render_template("projects/form.html", project=project, values=None)


@bp.post("/projects/<int:pid>/task-type")
@admin_required
def change_task_type(pid: int):
    project = get_project(pid)
    new_type = json_body().get("task_type")
    if new_type not in TASK_TYPES:
        return fail("Tipo de tarea no válido")
    info = set_task_type(db.session, project, new_type, _email())
    db.session.commit()
    return ok(task_type=project.task_type, changed=info["changed"], deselected=info["deselected"])


@bp.post("/projects/<int:pid>/archive")
@admin_required
def archive(pid: int):
    project = get_project(pid)
    project.archived = not project.archived
    log_action(db.session, project, _email(), "archivar" if project.archived else "desarchivar", project.name)
    db.session.commit()
    flash("Proyecto archivado. Los mapas publicados siguen accesibles." if project.archived
          else "Proyecto restaurado.", "info")
    return redirect(url_for("projects.index"))


@bp.get("/projects/<int:pid>")
@admin_required
def detail(pid: int):
    project = get_project(pid)
    counts = {
        "datasets": project.datasets.count(),
        "modelos": project.model_runs.count(),
        "mapas": db.session.execute(select(func.count()).select_from(Deployment).where(
            Deployment.project_id == pid, Deployment.status == "done")).scalar(),
        "shapes": project.shapes.count(),
    }
    bitacora = db.session.execute(select(AuditLog).where(AuditLog.project_id == pid)
                                  .order_by(AuditLog.created_at.desc()).limit(20)).scalars().all()
    active_shape = db.session.execute(select(Shape).where(Shape.project_id == pid,
                                                          Shape.is_active.is_(True))).scalars().first()
    active_dataset = db.session.execute(select(Dataset).where(Dataset.project_id == pid,
                                                              Dataset.is_active.is_(True))).scalars().first()
    selected = db.session.get(ModelRun, project.selected_model_id) if project.selected_model_id else None
    return render_template("projects/fase1_negocio.html", project=project, counts=counts, bitacora=bitacora,
                           active_shape=active_shape, active_dataset=active_dataset, selected=selected)


def _email() -> str | None:
    return current_email()
