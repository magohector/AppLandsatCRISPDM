"""Estilo de puntos en la publicación: publish, endpoint point-style, página pública, meta.json y API (sprint 4, §6.5)."""
import json
import re
import uuid

import pytest

from app.extensions import db
from app.models import Deployment, ModelRun
from app.services.map_style import DEFAULT_POINT_STYLES

PREDICTIONS_DEFAULT = DEFAULT_POINT_STYLES["predictions"]


def _project(client) -> int:
    resp = client.post("/projects/new", data={"name": f"Estilo {uuid.uuid4().hex[:8]}", "target_name": "value",
                                              "units": "u", "csrf_token": client.csrf})
    assert resp.status_code == 302, resp.data[:200]
    return int(resp.headers["Location"].rstrip("/").split("/")[-1])


def _deployment(app, pid: int, published: bool = False, style: str | None = None, status: str = "done") -> tuple:
    """Crea un despliegue directamente en BD (sin kriging). Devuelve (did, slug)."""
    slug = "e" + uuid.uuid4().hex[:8]
    with app.app_context():
        mr = ModelRun(project_id=pid, origin="manual", kernel="rbf", status="ok")
        db.session.add(mr)
        db.session.flush()
        dep = Deployment(project_id=pid, model_run_id=mr.id, source="predicted", status=status, title="Mapa de prueba",
                         vmin=0.0, vmax=1.0, published=published, slug=slug, point_style_json=style,
                         task_type="regresion")
        db.session.add(dep)
        db.session.commit()
        return dep.id, slug


def _state(app, did: int) -> dict:
    with app.app_context():
        db.session.expire_all()
        dep = db.session.get(Deployment, did)
        return {"published": dep.published, "slug": dep.slug, "style_json": dep.point_style_json,
                "style": dep.point_style}


def _headers(client) -> dict:
    return {"X-CSRF-Token": client.csrf}


def _publish(client, pid, did, body):
    return client.post(f"/projects/{pid}/despliegue/{did}/publish", json=body, headers=_headers(client))


def _point_style(client, pid, did, body, headers=None):
    return client.post(f"/projects/{pid}/despliegue/{did}/point-style", json=body,
                       headers=_headers(client) if headers is None else headers)


def _page_point_style(html: str) -> dict:
    m = re.search(r"pointStyle: (\{[^\n]*\}),", html)
    assert m, "la página pública no declara pointStyle"
    return json.loads(m.group(1))


def test_publish_saves_valid_point_style(admin, app):
    pid = _project(admin)
    did, _ = _deployment(app, pid)
    resp = _publish(admin, pid, did, {"title": "Mapa", "point_style": {"size": 30, "color": "#aabbcc"}})
    assert resp.status_code == 200, resp.get_json()
    state = _state(app, did)
    assert state["published"] is True
    assert state["style"]["size"] == 30
    assert state["style"]["color"] == "#AABBCC"
    assert state["style"]["shape"] == "pin"          # las claves no enviadas toman el defecto de predictions


def test_publish_rejects_invalid_style_400(admin, app):
    pid = _project(admin)
    did, _ = _deployment(app, pid)
    resp = _publish(admin, pid, did, {"title": "Mapa", "point_style": {"shape": "hexagono"}})
    assert resp.status_code == 400
    assert resp.get_json()["error"] == ("Forma no válida: hexagono. Use: circle, square, triangle, diamond, star, "
                                        "cross, pin")
    assert _state(app, did)["published"] is False     # la validación va antes de publicar


def test_publish_without_style_keeps_null(admin, app):
    pid = _project(admin)
    did, _ = _deployment(app, pid)
    assert _publish(admin, pid, did, {"title": "Sin estilo"}).status_code == 200
    state = _state(app, did)
    assert state["published"] is True
    assert state["style_json"] is None
    assert state["style"] == PREDICTIONS_DEFAULT


def test_point_style_endpoint_updates_without_republish(admin, app):
    pid = _project(admin)
    did, slug = _deployment(app, pid, published=True)
    resp = _point_style(admin, pid, did, {"point_style": {"size": 18, "shape": "star"}})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["ok"] is True and body["point_style"]["size"] == 18 and body["point_style"]["shape"] == "star"
    state = _state(app, did)
    assert state["published"] is True and state["slug"] == slug   # no se republica
    assert state["style"]["size"] == 18


def test_point_style_null_resets(admin, app):
    pid = _project(admin)
    did, _ = _deployment(app, pid, published=True)
    assert _point_style(admin, pid, did, {"point_style": {"size": 18}}).status_code == 200
    resp = _point_style(admin, pid, did, {"point_style": None})
    assert resp.status_code == 200
    assert resp.get_json()["point_style"] == PREDICTIONS_DEFAULT
    assert _state(app, did)["style_json"] is None


def test_point_style_invalid_400_and_csrf_required(admin, app):
    pid = _project(admin)
    did, _ = _deployment(app, pid, published=True)
    resp = _point_style(admin, pid, did, {"point_style": {"size": 99}})
    assert resp.status_code == 400
    assert resp.get_json()["error"] == "El tamaño debe ser un entero entre 4 y 40"
    resp = _point_style(admin, pid, did, {})
    assert resp.status_code == 400 and resp.get_json()["error"] == "Falta point_style"
    resp = _point_style(admin, pid, did, {"point_style": {"size": 18}}, headers={})
    assert resp.status_code == 400                    # sin X-CSRF-Token no se guarda nada
    assert _state(app, did)["style_json"] is None


def test_point_style_other_project_404(admin, app):
    pid_a = _project(admin)
    pid_b = _project(admin)
    did, _ = _deployment(app, pid_a, published=True)
    resp = _point_style(admin, pid_b, did, {"point_style": {"size": 18}})
    assert resp.status_code == 404
    assert _state(app, did)["style_json"] is None


def test_public_page_has_point_style_default(admin, app):
    pid = _project(admin)
    did, slug = _deployment(app, pid, published=True)
    resp = admin.get(f"/p/{slug}")
    assert resp.status_code == 200
    assert _page_point_style(resp.get_data(as_text=True)) == PREDICTIONS_DEFAULT


def test_public_page_inherits_published_style(admin, app):
    pid = _project(admin)
    did, slug = _deployment(app, pid)
    assert _publish(admin, pid, did, {"title": "Mapa", "point_style": {"shape": "star", "size": 30}}).status_code == 200
    resp = admin.get(f"/p/{slug}")
    style = _page_point_style(resp.get_data(as_text=True))
    assert style["shape"] == "star" and style["size"] == 30


def test_public_meta_includes_point_style(admin, app):
    pid = _project(admin)
    did, slug = _deployment(app, pid)
    _publish(admin, pid, did, {"title": "Mapa", "point_style": {"size": 26}})
    meta = admin.get(f"/p/{slug}/meta.json").get_json()
    assert meta["point_style"]["size"] == 26
    assert set(meta["point_style"]) == {"shape", "size", "opacity", "stroke", "color"}


def test_api_meta_includes_point_style(admin, app):
    pid = _project(admin)
    did, _ = _deployment(app, pid, style=json.dumps({"shape": "cross", "size": 14, "opacity": 0.5,
                                                     "stroke": False, "color": None}))
    resp = admin.get(f"/api/deployments/{did}/meta")
    assert resp.status_code == 200
    data = resp.get_json()
    meta = data.get("data", data)
    assert meta["point_style"] == {"shape": "cross", "size": 14, "opacity": 0.5, "stroke": False, "color": None}


def test_legacy_deployment_null_style_renders(admin, app):
    pid = _project(admin)
    did, slug = _deployment(app, pid, published=True, style=None)
    resp = admin.get(f"/p/{slug}")
    assert resp.status_code == 200
    assert _page_point_style(resp.get_data(as_text=True)) == PREDICTIONS_DEFAULT
