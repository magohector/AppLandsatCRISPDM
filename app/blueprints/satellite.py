"""Módulo 1: descarga de imágenes satelitales por periodo, en segundo plano, y catálogo gestionable
(proveedor → producto → satélite)."""
from __future__ import annotations

import json
from pathlib import Path

from flask import Blueprint, abort, current_app, render_template, request
from sqlalchemy import func, select

from ..auth_jwt import current_email
from ..extensions import db
from ..jobs.runner import download_runner
from ..jobs.tasks import task_satellite_download
from ..models import Job, SatelliteScene, Shape
from ..satellite.catalog import (AUTH, catalog_tree, delete_item, resolve, satellite_labels, save_item,
                                 seed_catalog)
from ..satellite.providers import Provider, ProviderError, missing_credentials
from ..satellite.resources import snapshot
from ..security import admin_required
from ..services import log_action
from ._common import fail, get_project, jobs_state, json_body, ok, page_arg, paginate

bp = Blueprint("satellite", __name__, url_prefix="/projects/<int:pid>/satelital")

JOB_KIND = "sat_download"
CRED_KEYS = ("PC_SUBSCRIPTION_KEY", "EARTHDATA_TOKEN", "CDSE_USER", "CDSE_PASSWORD", "SAT_HTTP_TIMEOUT")
PREVIEW_MAX = 50
SCENES_PER_PAGE = 15
LEVELS = ("provider", "product", "satellite")


def _config() -> dict:
    """Credenciales y tiempos para el worker. Solo viajan en ctx (memoria), nunca en params_json."""
    return {k: current_app.config.get(k) for k in CRED_KEYS}


def download_root(pid: int) -> Path:
    custom = current_app.config.get("SAT_DOWNLOAD_DIR")
    return Path(custom) / str(pid) if custom else Path(current_app.config["PROJECTS_DIR"]) / str(pid) / "satellite"


def _shape_bbox(pid: int):
    shape = db.session.execute(select(Shape).where(Shape.project_id == pid, Shape.is_active.is_(True))).scalars().first()
    return [round(float(v), 6) for v in shape.bbox_4326] if shape and shape.bbox_4326_json else None


def _params(pid: int, body: dict) -> dict:
    """Valida el formulario. Lanza ValueError con un mensaje para el usuario."""
    entry = resolve(db.session, body.get("provider") or "planetary", body.get("product"), body.get("satellite"))
    prod = entry["product"]
    valid = {b for b, _ in prod["bands"]}
    bands = [b for b in (body.get("bands") or prod["default_bands"]) if b in valid]
    if not bands:
        raise ValueError("Elija al menos una banda")
    bbox = body.get("bbox") or _shape_bbox(pid)
    if not bbox:
        raise ValueError("Defina el área de trabajo: cargue el shapefile (.zip, o .shp, .shx, .dbf y .prj)")
    try:
        w, s, e, n = [float(v) for v in bbox]
    except (TypeError, ValueError):
        raise ValueError("El bbox debe tener 4 números: oeste, sur, este, norte")
    if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
        raise ValueError("bbox inválido: se espera oeste < este y sur < norte, en grados (EPSG:4326)")
    max_cloud = body.get("max_cloud")
    if max_cloud in ("", None):
        max_cloud = None
    else:
        max_cloud = float(max_cloud)
        if not 0 <= max_cloud <= 100:
            raise ValueError("La nubosidad máxima debe estar entre 0 y 100")
    tope = int(current_app.config.get("SAT_MAX_SCENES", 200))
    max_scenes = int(body.get("max_scenes") or 20)
    if not 1 <= max_scenes <= tope:
        raise ValueError(f"Escenas máximas: entre 1 y {tope} (SAT_MAX_SCENES)")
    date_from, date_to = (body.get("date_from") or "").strip(), (body.get("date_to") or "").strip()
    if not date_from or not date_to:
        raise ValueError("Indique la fecha inicial y la final")
    if date_to < date_from:
        raise ValueError("La fecha final es anterior a la inicial")
    return {"satellite": entry["satellite"]["key"], "product": prod["key"], "provider": entry["provider"]["key"],
            "bands": bands,
            "bbox": [w, s, e, n], "max_cloud": max_cloud, "max_scenes": max_scenes,
            "date_from": date_from, "date_to": date_to}


def _launch(project, params: dict) -> Job:
    free = snapshot(download_root(project.id))["disk_free_gb"]
    minimo = float(current_app.config.get("SAT_MIN_FREE_GB", 2))
    if free < minimo:
        raise ValueError(f"Espacio libre insuficiente en el servidor: {free} GB (mínimo {minimo:g} GB)")
    job = Job(project_id=project.id, kind=JOB_KIND, status="pending", params_json=json.dumps(params),
              message="En cola")
    db.session.add(job)
    log_action(db.session, project, current_email(), "descarga_satelital",
               f"{params['satellite']}/{params['product']} {params['date_from']}→{params['date_to']}")
    db.session.commit()
    entry = resolve(db.session, params["provider"], params["product"], params["satellite"])
    ctx = {"db_url": download_runner.db_url, "project_id": project.id, **params, "entry": entry, "config": _config(),
           "download_root": str(download_root(project.id)), "min_free_gb": minimo}
    download_runner.submit(task_satellite_download, job.id, ctx)
    return job


def scenes_by_satellite(pid: int) -> list[dict]:
    """Número de escenas descargadas de cada satélite (pestañas de Satélite y Reflectancia)."""
    labels = satellite_labels(db.session)
    rows = db.session.execute(select(SatelliteScene.satellite, func.count()).where(SatelliteScene.project_id == pid)
                              .group_by(SatelliteScene.satellite).order_by(SatelliteScene.satellite)).all()
    return [{"key": k, "label": labels.get(k, k), "n": n} for k, n in rows]


def _scenes(pid: int) -> dict:
    """Una página de escenas, opcionalmente de un solo satélite (?satellite=…&page=N)."""
    groups = scenes_by_satellite(pid)
    labels = {g["key"]: g["label"] for g in groups}
    sat = request.args.get("satellite") or ""
    stmt = select(SatelliteScene).where(SatelliteScene.project_id == pid)
    if sat in labels:
        stmt = stmt.where(SatelliteScene.satellite == sat)
    else:
        sat = ""
    rows, meta = paginate(stmt.order_by(SatelliteScene.acquired_at.desc(), SatelliteScene.id.desc()), page_arg(),
                          SCENES_PER_PAGE)
    return {"groups": groups, "satellite": sat, "meta": meta, "scenes": [
            {"id": r.id, "satellite": r.satellite, "satellite_label": labels.get(r.satellite, r.satellite),
             "product": r.product, "provider": r.provider,
             "item_id": r.item_id, "platform": r.platform, "cloud_cover": r.cloud_cover,
             "acquired": r.acquired_at.strftime("%Y-%m-%d") if r.acquired_at else "",
             "bands": sorted(r.assets), "mb": round(sum(a.get("bytes") or 0 for a in r.assets.values()) / 2**20, 1),
             "status": r.status, "folder": r.folder} for r in rows]}


def _workers() -> dict:
    info = dict(current_app.config.get("SAT_WORKERS_INFO") or {})
    info["workers"] = download_runner.workers
    return info


def _catalog() -> dict:
    """Listas dependientes para la página, con las credenciales que faltan por proveedor."""
    tree = catalog_tree(db.session)
    for p in tree:
        p["missing"] = missing_credentials(p["auth"], current_app.config) if p["auth"] in AUTH else []
    return {"providers": tree, "auth": {k: v["label"] for k, v in AUTH.items()}}


@bp.get("")
@admin_required
def page(pid: int):
    project = get_project(pid)
    return render_template("satellite/descarga.html", project=project, catalog=_catalog(),
                           shape_bbox=_shape_bbox(pid), workers=_workers(),
                           jobs=jobs_state(pid, JOB_KIND), scenes=_scenes(pid),
                           download_dir=str(download_root(pid)),
                           max_scenes=current_app.config.get("SAT_MAX_SCENES", 200))


@bp.post("/search")
@admin_required
def search(pid: int):
    """Vista previa: qué escenas se descargarían (no descarga nada)."""
    get_project(pid)
    try:
        params = _params(pid, json_body())
        entry = resolve(db.session, params["provider"], params["product"], params["satellite"])
        provider = Provider(params["provider"], _config(), spec=entry["provider"])
        scenes = provider.search(params["satellite"], params["product"], params["bbox"], params["date_from"],
                                 params["date_to"], params["max_cloud"], params["bands"], params["max_scenes"], entry)
    except (ValueError, ProviderError) as exc:
        return fail(str(exc))
    return ok(total=len(scenes), files=sum(len(s.assets) for s in scenes),
              scenes=[s.to_dict() for s in scenes[:PREVIEW_MAX]], params=params)


@bp.post("/download")
@admin_required
def download(pid: int):
    project = get_project(pid)
    try:
        params = _params(pid, json_body())
        entry = resolve(db.session, params["provider"], params["product"], params["satellite"])
        miss = missing_credentials(entry["provider"]["auth"], current_app.config)
        if miss:
            raise ValueError(f"Faltan credenciales en .env: {', '.join(miss)}")
        job = _launch(project, params)
    except (ValueError, ProviderError) as exc:
        return fail(str(exc))
    return ok(job_id=job.id, workers=download_runner.workers), 202


@bp.post("/jobs/<int:jid>/retry")
@admin_required
def retry(pid: int, jid: int):
    """Relanza con los mismos parámetros: los archivos completos se saltan (reanudar)."""
    project = get_project(pid)
    old = db.session.get(Job, jid)
    if old is None or old.project_id != pid or old.kind != JOB_KIND:
        return fail("Descarga no encontrada", 404)
    if old.status in ("pending", "running"):
        return fail("Esa descarga sigue en curso")
    try:
        job = _launch(project, _params(pid, json.loads(old.params_json or "{}")))
    except (ValueError, ProviderError) as exc:
        return fail(str(exc))
    return ok(job_id=job.id), 202


@bp.get("/status")
@admin_required
def status(pid: int):
    get_project(pid)
    st = jobs_state(pid, JOB_KIND)
    return ok(**st, running=st["jobs_running"], queued=st["jobs_queued"], workers=_workers(),
              resources=snapshot(download_root(pid)))


@bp.get("/escenas")
@admin_required
def scenes(pid: int):
    get_project(pid)
    return ok(**_scenes(pid))


# ------------------------------------------------------------------ catálogo gestionable
@bp.get("/catalogo")
@admin_required
def catalog(pid: int):
    get_project(pid)
    return ok(**_catalog())


def _save(pid: int, level: str, item_id: int | None):
    project = get_project(pid)
    if level not in LEVELS:
        abort(404)
    try:
        row = save_item(db.session, level, json_body(), item_id)
        log_action(db.session, project, current_email(), "catalogo_satelital",
                   f"{'editar' if item_id else 'agregar'} {level} {row.key}")
        db.session.commit()
    except LookupError as exc:
        db.session.rollback()
        return fail(str(exc), 404)
    except ValueError as exc:
        db.session.rollback()
        return fail(str(exc))
    return ok(id=row.id, key=row.key, **_catalog())


@bp.post("/catalogo/<level>")
@admin_required
def catalog_add(pid: int, level: str):
    return _save(pid, level, None)


@bp.put("/catalogo/<level>/<int:item_id>")
@admin_required
def catalog_edit(pid: int, level: str, item_id: int):
    return _save(pid, level, item_id)


@bp.delete("/catalogo/<level>/<int:item_id>")
@admin_required
def catalog_delete(pid: int, level: str, item_id: int):
    """Quita el elemento y sus dependientes de las listas. Las escenas descargadas no se tocan."""
    project = get_project(pid)
    if level not in LEVELS:
        abort(404)
    try:
        label = delete_item(db.session, level, item_id)
    except LookupError as exc:
        return fail(str(exc), 404)
    log_action(db.session, project, current_email(), "catalogo_satelital", f"eliminar {level} {label}")
    db.session.commit()
    return ok(label=label, **_catalog())


@bp.post("/catalogo/restaurar")
@admin_required
def catalog_restore(pid: int):
    """Agrega lo que falte de la base por defecto, sin tocar lo agregado o editado."""
    get_project(pid)
    added = seed_catalog(db.session, only_if_empty=False)
    return ok(added=added, **_catalog())
