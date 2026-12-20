"""Mapas publicados (/p/<slug>): sin autenticación, solo lectura y sin rutas de disco ni correos."""
from __future__ import annotations

import os

from flask import Blueprint, abort, current_app, jsonify, render_template, request, send_file, url_for
from sqlalchemy import select

from ..extensions import db
from ..models import Deployment, Shape
from ..services.deployment import legend_for
from ..storage import ProjectStorage
from ._common import fail
from ._predict import form_json, predict_csv_json, predict_json, rate_limited, sample_json

bp = Blueprint("public", __name__, url_prefix="/p")
FORMATS = {"png": "png_path", "tif3857": "tif3857_path", "tif4326": "tif4326_path", "kmz": "kmz_path"}


def _published(slug: str) -> Deployment:
    dep = db.session.execute(select(Deployment).where(Deployment.slug == slug)).scalars().first()
    if dep is None or not dep.published or dep.status != "done":
        abort(404)
    return dep


def _predict_allowed(dep: Deployment):
    if not dep.allow_public_predict:
        return jsonify(ok=False, error="La predicción pública no está habilitada"), 403
    return None


def _storage(dep: Deployment) -> ProjectStorage:
    return ProjectStorage.for_project(current_app.config["PROJECTS_DIR"], dep.project_id)


def overlay_version(dep: Deployment) -> int:
    try:
        return int(os.path.getmtime(_storage(dep).abs(dep.png_path)))
    except (OSError, TypeError):
        return 0


@bp.get("/<slug>")
def page(slug: str):
    dep = _published(slug)
    return render_template("public/map.html", dep=dep, legend=legend_for(dep),
                           overlay_url=url_for("public.overlay", slug=slug, v=overlay_version(dep)))


@bp.get("/<slug>/meta.json")
def meta(slug: str):
    dep = _published(slug)
    return jsonify({
        "title": dep.title, "description": dep.description, "units": dep.units,
        "vmin": dep.vmin, "vmax": dep.vmax, "bounds_4326": dep.bounds_4326,
        "legend": legend_for(dep), "task_type": dep.task_type, "discrete": dep.task_type == "clasificacion",
        "classes": dep.classes, "opacity": dep.opacity,
        "allow_predict": bool(dep.allow_public_predict),
        "point_style": dep.point_style,
        "downloads": [f for f, attr in FORMATS.items() if getattr(dep, attr)],
    })


@bp.get("/<slug>/overlay.png")
def overlay(slug: str):
    dep = _published(slug)
    resp = send_file(_storage(dep).abs(dep.png_path), mimetype="image/png")
    resp.headers["Cache-Control"] = "public, max-age=3600"
    return resp


@bp.get("/<slug>/geojson")
def geojson(slug: str):
    dep = _published(slug)
    shape = db.session.execute(select(Shape).where(Shape.project_id == dep.project_id,
                                                   Shape.is_active.is_(True))).scalars().first()
    if shape is None:
        abort(404)
    return send_file(_storage(dep).abs(shape.geojson_path), mimetype="application/json")


@bp.get("/<slug>/download/<fmt>")
def download(slug: str, fmt: str):
    if fmt not in FORMATS:
        abort(404)
    dep = _published(slug)
    rel = getattr(dep, FORMATS[fmt])
    if not rel:
        abort(404)
    return send_file(_storage(dep).abs(rel), as_attachment=True,
                     download_name=f"{slug}.{rel.rsplit('.', 1)[-1]}")


@bp.get("/<slug>/sample")
def sample(slug: str):
    dep = _published(slug)
    limited = rate_limited(dep, "sample", current_app.config["PUBLIC_SAMPLE_PER_MIN"])
    if limited is not None:
        return limited
    return sample_json(dep, request.args.get("lat"), request.args.get("lon"))


@bp.get("/<slug>/predict-form")
def predict_form(slug: str):
    dep = _published(slug)
    denied = _predict_allowed(dep)
    if denied is not None:
        return denied
    return form_json(dep)


@bp.post("/<slug>/predict")
def predict(slug: str):
    dep = _published(slug)
    denied = _predict_allowed(dep)
    if denied is not None:
        return denied
    limited = rate_limited(dep, "predict", current_app.config["PUBLIC_PREDICT_PER_MIN"])
    if limited is not None:
        return limited
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return fail("El cuerpo debe ser JSON válido")
    return predict_json(dep, body)


@bp.post("/<slug>/predict-csv")
def predict_csv(slug: str):
    dep = _published(slug)
    denied = _predict_allowed(dep)
    if denied is not None:
        return denied
    limited = rate_limited(dep, "predict", current_app.config["PUBLIC_PREDICT_PER_MIN"])
    if limited is not None:
        return limited
    return predict_csv_json(dep, public=True)
