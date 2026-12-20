"""Fase 6 (Despliegue): kriging en segundo plano, descargas y publicación por slug."""
from __future__ import annotations

import shutil

from flask import Blueprint, abort, render_template, send_file
from sqlalchemy import select

import json

from ..auth_jwt import current_email
from ..constants import TASK_CLF
from ..extensions import db
from ..models import Deployment, Grid, Job, ModelRun, Shape
from ..jobs.tasks import task_kriging
from ..options import VARIOGRAMS
from ..security import admin_required
from ..services import log_action
from ..services.publication import UNCHANGED, publish_deployment
from ..services.map_style import dump_style, merge_style
from ..services.pipeline_graph import pipeline_saved
from ..services.deployment import DEFAULT_OPACITY, _check_opacity, create_deployments, render_layers
from ..services.layers import load_layer
from ._common import fail, get_project, json_body, ok, storage_for, submit_job

bp = Blueprint("deploy", __name__, url_prefix="/projects/<int:pid>/despliegue")
FORMATS = {"png": "png_path", "tif3857": "tif3857_path", "tif4326": "tif4326_path", "kmz": "kmz_path"}


def _deployment_or_404(pid: int, did: int) -> Deployment:
    dep = db.session.get(Deployment, did)
    if dep is None or dep.project_id != pid:
        abort(404)
    return dep


def _palette_from(dep: Deployment) -> list[tuple[int, int, int]] | None:
    if dep.task_type != TASK_CLF or not dep.classes_json:
        return None
    return [tuple(int(h[i:i + 2], 16) for i in (1, 3, 5)) for h in json.loads(dep.classes_json)["colors"]]


def _active(pid: int, model):
    return db.session.execute(select(model).where(model.project_id == pid,
                                                  model.is_active.is_(True))).scalars().first()


@bp.get("")
@admin_required
def page(pid: int):
    project = get_project(pid)
    selected = db.session.get(ModelRun, project.selected_model_id) if project.selected_model_id else None
    deps = db.session.execute(select(Deployment).where(Deployment.project_id == pid,
                                                       Deployment.task_type == project.task_type)
                              .order_by(Deployment.id.desc())).scalars().all()
    jobs = db.session.execute(select(Job).where(Job.project_id == pid, Job.kind == "kriging")
                              .order_by(Job.id.desc()).limit(5)).scalars().all()
    legacy = any(d.opacity is None and d.status == "done" for d in deps)
    return render_template("deploy/fase6_despliegue.html", project=project, selected=selected,
                           pipeline_saved=pipeline_saved(db.session, project),
                           deployments=deps, jobs=jobs, grid=_active(pid, Grid),
                           shape=_active(pid, Shape), variograms=VARIOGRAMS, task=project.task_type,
                           legacy_opacity=legacy, default_opacity=DEFAULT_OPACITY)


@bp.post("/kriging")
@admin_required
def kriging(pid: int):
    project = get_project(pid)
    body = json_body()
    if project.selected_model_id is None:
        return fail("Seleccione primero un modelo en Evaluación")
    model = db.session.get(ModelRun, project.selected_model_id)
    if model is None or not model.model_path:
        return fail("El modelo seleccionado no tiene archivo entrenado")
    if model.task_type != project.task_type:
        return fail("El modelo seleccionado es de otro tipo de tarea")
    if _active(pid, Shape) is None or _active(pid, Grid) is None:
        return fail("Se requieren un shape y una malla activos")
    sources = [s for s in body.get("sources", ["predicted"]) if s in ("predicted", "original")]
    if not sources:
        return fail("Seleccione al menos una capa: predicho u original")
    variogram = body.get("variogram_model", "spherical")
    if variogram not in VARIOGRAMS:
        return fail("Modelo de variograma no válido")
    nlags = max(5, min(int(body.get("nlags", 450)), 1000))
    block = max(500, min(int(body.get("block_size", 5000)), 50_000))
    try:
        opacity = _check_opacity(body.get("opacity", DEFAULT_OPACITY))
        deps = create_deployments(db.session, project, model, sources, variogram, nlags, block,
                                  current_email(), opacity=opacity)
        db.session.flush()
        ids = [d.id for d in deps]
        job = submit_job(project, "kriging", {"sources": sources, "variogram_model": variogram,
                                              "nlags": nlags, "block_size": block},
                         task_kriging, {"deployment_ids": ids})
        for d in deps:
            d.job_id = job.id
        db.session.commit()
    except ValueError as exc:
        db.session.rollback()
        return fail(str(exc))
    return ok(job_id=job.id, deployment_ids=ids), 202


@bp.get("/<int:did>/download/<fmt>")
@admin_required
def download(pid: int, did: int, fmt: str):
    if fmt not in FORMATS:
        abort(404)
    dep = _deployment_or_404(pid, did)
    rel = getattr(dep, FORMATS[fmt])
    if dep.status != "done" or not rel:
        abort(404)
    storage = storage_for(dep.project)
    slug = f"{dep.project.name.replace(' ', '_')}_{dep.source}.{rel.rsplit('.', 1)[-1]}"
    return send_file(storage.abs(rel), as_attachment=True, download_name=slug)


@bp.post("/<int:did>/publish")
@admin_required
def publish(pid: int, did: int):
    """Solo traduce HTTP: la lógica vive en services.publication.publish_deployment (sección 10.3)."""
    project = get_project(pid)
    dep = _deployment_or_404(pid, did)
    if dep.status != "done":
        return fail("El mapa aún no está listo para publicar")
    body = json_body()
    try:
        out = publish_deployment(
            db.session, project, dep,
            title=body.get("title"),
            description=body["description"] if "description" in body else UNCHANGED,
            allow_public_predict=body.get("allow_public_predict") if "allow_public_predict" in body else UNCHANGED,
            point_style=body["point_style"] if "point_style" in body else UNCHANGED,
            user_email=current_email())
    except ValueError as exc:   # el estilo se valida antes de mutar: no hay cambios que deshacer
        return fail(str(exc))
    db.session.commit()
    return ok(url=out["url"], slug=out["slug"])


@bp.post("/<int:did>/point-style")
@admin_required
def point_style(pid: int, did: int):
    """Guarda el estilo de los marcadores públicos sin republicar el mapa (null restablece el defecto)."""
    project = get_project(pid)
    dep = _deployment_or_404(pid, did)
    body = json_body()
    if "point_style" not in body:
        return fail("Falta point_style")
    try:
        dep.point_style_json = None if body["point_style"] is None else dump_style(merge_style("predictions", body["point_style"]))
    except ValueError as exc:
        db.session.rollback()
        return fail(str(exc))
    log_action(db.session, project, current_email(), "estilo_puntos", dep.slug or str(dep.id))
    db.session.commit()
    return ok(point_style=dep.point_style)


@bp.post("/<int:did>/allow-public-predict")
@admin_required
def allow_public_predict(pid: int, did: int):
    project = get_project(pid)
    dep = _deployment_or_404(pid, did)
    body = json_body()
    dep.allow_public_predict = bool(body.get("allow"))
    log_action(db.session, project, current_email(), "predicción_pública",
               f"{dep.slug or dep.id}: {dep.allow_public_predict}")
    db.session.commit()
    return ok(allow_public_predict=dep.allow_public_predict)


@bp.post("/<int:did>/regenerate")
@admin_required
def regenerate(pid: int, did: int):
    """Vuelve a generar PNG/GeoTIFF/KMZ con otra opacidad, sin repetir el kriging."""
    project = get_project(pid)
    dep = _deployment_or_404(pid, did)
    if dep.status != "done":
        return fail("El mapa aún no está listo", 400)
    body = json_body()
    raw = body.get("opacity", dep.opacity if dep.opacity is not None else DEFAULT_OPACITY)
    try:
        op = _check_opacity(raw)
    except (TypeError, ValueError):
        return fail("La opacidad debe estar entre 0,1 y 1", 400)
    storage = storage_for(project)
    try:
        layer = load_layer(storage, dep, db.session)
    except ValueError as exc:
        db.session.rollback()
        return fail(str(exc), 400)
    palette = _palette_from(dep)
    render_layers(storage, dep, layer, dep.vmin, dep.vmax, op, name=dep.title or project.name, palette=palette)
    log_action(db.session, project, current_email(), "regenerar_capas", f"mapa {dep.id} opacidad {op}")
    db.session.commit()
    return ok(opacity=dep.opacity, overlay_url=f"/api/deployments/{dep.id}/overlay.png")


@bp.post("/<int:did>/unpublish")
@admin_required
def unpublish(pid: int, did: int):
    project = get_project(pid)
    dep = _deployment_or_404(pid, did)
    dep.published = False
    log_action(db.session, project, current_email(), "despublicar_mapa", dep.slug or "")
    db.session.commit()
    return ok()


@bp.post("/<int:did>/delete")
@admin_required
def delete(pid: int, did: int):
    project = get_project(pid)
    dep = _deployment_or_404(pid, did)
    if dep.status == "running":
        return fail("No se puede borrar mientras el kriging se ejecuta")
    shutil.rmtree(storage_for(project).path("kriging", str(dep.id)), ignore_errors=True)
    db.session.delete(dep)
    db.session.commit()
    return ok()
