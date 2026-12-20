"""Pantalla completa en mapas y editor (sprint 5, §3 y H4/H12).

Playwright con Chrome del sistema y servidor en vivo. Las pruebas usan el modo de respaldo solo CSS
(se quita `requestFullscreen` antes de cargar la página), así son deterministas en Chrome sin cabeza.
Las peticiones externas se abortan (CHROME_ARGS evita el tráfico de segundo plano). Marker `e2e`.
"""
import os
import threading
from pathlib import Path

import pytest
from sqlalchemy import select
from werkzeug.serving import make_server

from app.extensions import db
from app.models import Deployment, Preparation
from gmaps_stub import CHROME_ARGS, GMAPS_STUB
from helpers import (make_grid, make_project, publish_dep, run_prep, train_one, upload_and_map, upload_shape,
                     wait_job)

pytestmark = pytest.mark.e2e
CHROME = Path(os.environ.get("CHROME_PATH", "/usr/bin/google-chrome"))
H = "X-CSRF-Token"
VIEW = (1536, 864)
NO_NATIVE_FS = "if (Element.prototype.requestFullscreen) { delete Element.prototype.requestFullscreen; }"

sync_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def live(module_app, module_admin):
    """Proyecto con datos y editor, y proyecto con mapa de despliegue publicado; servidor en vivo."""
    if not CHROME.exists():
        pytest.skip("Chrome no disponible en " + str(CHROME))
    c = module_admin
    pid = make_project(c, "regresion", "Pantalla completa")
    upload_and_map(c, pid)
    upload_shape(c, pid)
    make_grid(c, pid, 8000)
    run_prep(c, pid)
    with module_app.app_context():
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


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch(executable_path=str(CHROME), args=CHROME_ARGS)
        yield b
        b.close()


def _only_local(route):
    if route.request.url.startswith("http://127.0.0.1:"):
        route.continue_()
    else:
        route.abort()


def _open(browser, live, path, admin=True):
    context = browser.new_context(viewport={"width": VIEW[0], "height": VIEW[1]})
    context.route("**/*", _only_local)
    context.add_init_script(NO_NATIVE_FS)
    context.add_init_script(GMAPS_STUB)
    if admin:
        context.add_cookies([{"name": "access_token", "value": live["token"], "url": live["base"]}])
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("dialog", lambda d: d.accept())
    page.goto(live["base"] + path, wait_until="domcontentloaded")
    return context, page, errors


def _datos(browser, live):
    context, page, errors = _open(browser, live, f"/projects/{live['pid']}/datos")
    page.click("#tab-mapa")
    page.wait_for_function("() => window.__gmStub && window.__gmStub.maps.length > 0", timeout=30000)
    return context, page, errors


def _box_covers_view(page, selector):
    box = page.locator(selector).bounding_box()
    return abs(box["width"] - VIEW[0]) <= 2 and abs(box["height"] - VIEW[1]) <= 2, box


def test_fullscreen_toggle_map_datos(browser, live):
    context, page, errors = _datos(browser, live)
    try:
        page.click("#map-data-fs .fs-btn")
        assert "is-fullscreen" in page.get_attribute("#map-data-fs", "class")
        assert page.evaluate("() => document.body.classList.contains('has-fullscreen')")
        ok, box = _box_covers_view(page, "#map-data-fs")
        assert ok, box
        page.click("#map-data-fs .fs-btn")
        assert "is-fullscreen" not in page.get_attribute("#map-data-fs", "class")
        assert not page.evaluate("() => document.body.classList.contains('has-fullscreen')")
        assert errors == [], errors
    finally:
        context.close()


def test_fullscreen_esc_exits(browser, live):
    context, page, errors = _datos(browser, live)
    try:
        page.click("#map-data-fs .fs-btn")
        page.keyboard.press("Escape")
        page.wait_for_function("() => !document.getElementById('map-data-fs').classList.contains('is-fullscreen')",
                               timeout=3000)
        assert not page.evaluate("() => document.body.classList.contains('has-fullscreen')")
        assert errors == [], errors
    finally:
        context.close()


def test_fullscreen_aria_pressed_and_icon(browser, live):
    context, page, errors = _datos(browser, live)
    try:
        btn = "#map-data-fs .fs-btn"
        assert page.get_attribute(btn, "aria-pressed") == "false"
        page.click(btn)
        assert page.get_attribute(btn, "aria-pressed") == "true"
        assert page.get_attribute(btn, "title") == "Salir de pantalla completa"
        assert page.locator(btn + " i.fa-compress").count() == 1
        page.click(btn)
        assert page.get_attribute(btn, "aria-pressed") == "false"
        assert page.get_attribute(btn, "title") == "Pantalla completa"
        assert page.locator(btn + " i.fa-expand").count() == 1
        assert errors == [], errors
    finally:
        context.close()


def test_fullscreen_redraws_canvas_layer(browser, live):
    context, page, errors = _datos(browser, live)
    try:
        page.evaluate("""() => {
            const map = window.__gmStub.maps[0];
            const lat = [], lng = [];
            for (let i = 0; i < 1200; i++) { lat.push(1.0 + (i % 40) * 0.01); lng.push(-77.5 + Math.floor(i / 40) * 0.01); }
            window.__lienzo = window.Maps.addPointLayer(map, { lat: lat, lng: lng, v: null }, { layer: "prueba" });
        }""")
        page.wait_for_function("() => window.__lienzo.renderer() === 'canvas'", timeout=10000)
        before = page.evaluate("() => window.__lienzo.stats().draws")
        page.click("#map-data-fs .fs-btn")
        page.wait_for_function(f"() => window.__lienzo.stats().draws > {before}", timeout=5000)
        page.click("#map-data-fs .fs-btn")
        page.wait_for_function(f"() => window.__lienzo.stats().draws > {before + 1}", timeout=5000)
        assert errors == [], errors
    finally:
        context.close()


def test_fullscreen_pipeline_editor_modal_visible(browser, live):
    context, page, errors = _open(browser, live, f"/projects/{live['pid']}/pipeline")
    try:
        page.wait_for_selector("#pl-canvas", state="attached", timeout=30000)
        page.click("#pl-editor .fs-btn")
        assert "is-fullscreen" in page.get_attribute("#pl-editor", "class")
        page.evaluate("() => bootstrap.Modal.getOrCreateInstance(document.getElementById('pl-run-modal')).show()")
        page.wait_for_selector("#pl-run-modal.show", timeout=5000)
        page.wait_for_timeout(400)
        visible = page.evaluate("""() => {
            const m = document.querySelector('#pl-run-modal .modal-content').getBoundingClientRect();
            const hit = document.elementFromPoint(m.left + m.width / 2, m.top + m.height / 2);
            return !!hit && !!hit.closest('#pl-run-modal');
        }""")
        assert visible, "el modal quedo tapado por la pantalla completa del editor"
        assert errors == [], errors
    finally:
        context.close()


def test_fullscreen_context_menu_above(browser, live):
    context, page, errors = _open(browser, live, f"/projects/{live['pid']}/pipeline")
    try:
        page.wait_for_selector("#pl-canvas", state="attached", timeout=30000)
        page.click("#pl-editor .fs-btn")
        result = page.evaluate("""() => {
            const menu = document.createElement('div');
            menu.className = 'litecontextmenu';
            menu.style.cssText = 'position:fixed;left:400px;top:300px;width:200px;height:120px;background:#fff';
            document.body.appendChild(menu);
            const hit = document.elementFromPoint(500, 360);
            const z = getComputedStyle(menu).zIndex;
            menu.remove();
            return { z: z, top: !!hit && (hit === menu || menu.contains(hit)) };
        }""")
        assert result["z"] == "1060", result
        assert result["top"], "el menu contextual queda debajo de la pantalla completa"
        assert errors == [], errors
    finally:
        context.close()


def test_fullscreen_public_page(browser, live):
    context, page, errors = _open(browser, live, f"/p/{live['slug']}", admin=False)
    try:
        page.wait_for_selector("#public-main .fs-btn", timeout=15000)
        page.click("#public-main .fs-btn")
        assert "is-fullscreen" in page.get_attribute("#public-main", "class")
        ok, box = _box_covers_view(page, "#public-main")
        assert ok, box
        assert errors == [] or all("ERR" in e or "Google" in e or "maps" in e for e in errors), errors
    finally:
        context.close()


def test_fullscreen_button_docked_in_map_controls(browser, live):
    """Corrección S5.1: el botón vive en los controles del mapa (junto a Mapa/Satélite), no superpuesto."""
    context, page, errors = _open(browser, live, f"/p/{live['slug']}", admin=False)
    try:
        page.wait_for_selector("#public-map .gm-fs-control .fs-btn", timeout=15000)
        assert page.locator("#public-main > .fs-overlay").count() == 0
        page.click("#public-map .gm-fs-control .fs-btn")
        assert "is-fullscreen" in page.get_attribute("#public-main", "class")
    finally:
        context.close()
    context, page, errors = _datos(browser, live)
    try:
        page.wait_for_selector("#map-data .gm-fs-control .fs-btn", timeout=15000)
        assert page.locator("#map-data-fs > .fs-overlay").count() == 0
    finally:
        context.close()


def test_public_panel_collapse_and_persist(browser, live):
    """Corrección S5.1: el panel derecho del mapa público se pliega y se recuerda al recargar."""
    context, page, errors = _open(browser, live, f"/p/{live['slug']}", admin=False)
    try:
        page.wait_for_selector("#public-panel-close", timeout=15000)
        assert page.is_visible("#public-panel")
        page.click("#public-panel-close")
        assert not page.is_visible("#public-panel")
        assert page.is_visible("#public-panel-open")
        page.reload()
        page.wait_for_selector("#public-panel-open", state="visible", timeout=15000)
        assert not page.is_visible("#public-panel")
        page.click("#public-panel-open")
        assert page.is_visible("#public-panel")
        assert page.get_attribute("#public-panel-close", "aria-expanded") == "true"
    finally:
        context.close()
