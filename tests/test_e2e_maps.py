"""Mapas en el navegador (sprint 3, §3.6): altura correcta del contenedor del mapa en escritorio y móvil.

Playwright con /usr/bin/google-chrome y un servidor werkzeug en vivo. Se aborta toda petición que no vaya a
127.0.0.1, así que la API de Google Maps falla (esperado) y el mapa no se dibuja; por eso se simula el
`position: relative` que Google Maps añade al div. Marker `e2e`; se omite si falta Playwright o Chrome.
"""
import os
import threading
from pathlib import Path

import pytest

from gmaps_stub import CHROME_ARGS
from sqlalchemy import select
from werkzeug.serving import make_server

from app.extensions import db
from app.models import Deployment
from helpers import (make_grid, make_project, publish_dep, run_prep, train_one, upload_and_map, upload_shape,
                     wait_job)

pytestmark = pytest.mark.e2e
CHROME = Path(os.environ.get("CHROME_PATH", "/usr/bin/google-chrome"))
H = "X-CSRF-Token"
VIEWPORTS = [(1536, 864), (390, 844)]

sync_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def live(module_app, module_admin):
    """Proyecto con mapa publicado y servidor en vivo en 127.0.0.1 (puerto libre)."""
    if not CHROME.exists():
        pytest.skip("Chrome no disponible en " + str(CHROME))
    c = module_admin
    pid = make_project(c, "regresion", "Mapas en navegador")
    upload_and_map(c, pid)
    upload_shape(c, pid)
    make_grid(c, pid, 8000)
    run_prep(c, pid)
    with module_app.app_context():
        from app.models import Preparation

        prep_id = db.session.execute(select(Preparation.id).where(Preparation.project_id == pid)
                                     .order_by(Preparation.id.desc())).scalars().first()
    model = train_one(c, pid, preparation_id=prep_id, kernel="rbf")
    c.post(f"/projects/{pid}/evaluacion/select", json={"model_id": model["id"]}, headers={H: c.csrf})
    r = c.post(f"/projects/{pid}/despliegue/kriging",
               json={"sources": ["predicted"], "variogram_model": "spherical", "nlags": 20, "block_size": 5000},
               headers={H: c.csrf})
    status, log = wait_job(module_app, r.get_json()["job_id"])
    assert status == "done", log
    with module_app.app_context():
        did = db.session.execute(select(Deployment.id).where(Deployment.project_id == pid)
                                 .order_by(Deployment.id.desc())).scalars().first()
    slug = publish_dep(c, pid, did, allow_public_predict=True)["slug"]

    server = make_server("127.0.0.1", 0, module_app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield {"base": f"http://127.0.0.1:{server.server_port}", "pid": pid, "slug": slug,
           "token": c.get_cookie("access_token").value}
    server.shutdown()


def _only_local(route):
    url = route.request.url
    if url.startswith("http://127.0.0.1:"):
        route.continue_()
    else:
        route.abort()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch(executable_path=str(CHROME), args=CHROME_ARGS)
        yield b
        b.close()


def _open(browser, live, width, height, path, admin=False):
    context = browser.new_context(viewport={"width": width, "height": height})
    context.route("**/*", _only_local)
    if admin:
        context.add_cookies([{"name": "access_token", "value": live["token"], "url": live["base"]}])
    page = context.new_page()
    errors = []
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.goto(live["base"] + path, wait_until="domcontentloaded")
    page.wait_for_timeout(800)
    return context, page, errors


def _unexpected(errors):
    """Quita los errores esperados por el bloqueo de Google Maps y de recursos externos."""
    ignored = ("ERR_FAILED", "maps.googleapis", "Google Maps", "net::ERR", "Failed to load resource")
    return [e for e in errors if not any(tok in e for tok in ignored)]


@pytest.mark.parametrize("width,height", VIEWPORTS)
def test_public_map_height(browser, live, width, height):
    context, page, errors = _open(browser, live, width, height, f"/p/{live['slug']}")
    try:
        page.evaluate("document.getElementById('public-map').style.position = 'relative'")
        box = page.locator("#public-map").bounding_box()
        assert box is not None and box["height"] > 300, box
        assert box["width"] >= 0.9 * width
        if width >= 1000:
            assert box["height"] >= 0.5 * height
        assert _unexpected(errors) == [], errors
    finally:
        context.close()


@pytest.mark.parametrize("width,height", VIEWPORTS)
def test_admin_deploy_map_height(browser, live, width, height):
    context, page, errors = _open(browser, live, width, height, f"/projects/{live['pid']}/despliegue", admin=True)
    try:
        page.evaluate("document.getElementById('map-deploy').style.position = 'relative'")
        box = page.locator("#map-deploy").bounding_box()
        assert box is not None and box["height"] > 300, box
        assert _unexpected(errors) == [], errors
    finally:
        context.close()
