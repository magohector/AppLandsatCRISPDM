"""Estilo de puntos en el navegador (sprint 4, §1 y §8.1).

Playwright con /usr/bin/google-chrome y un servidor werkzeug en vivo. Google Maps se simula con un script inyectado
antes de cualquier otro (add_init_script): los marcadores se dibujan como SVG proyectados sobre el contenedor, así
las capturas muestran los puntos con su estilo. Marker `e2e`; se omite si falta Chrome.
Capturas en docs/capturas_sprint4/ (datos_estilo_puntos.png, mapa_publico_estilo.png).
"""
import os
import threading
from pathlib import Path

import pytest
from sqlalchemy import select
from werkzeug.serving import make_server

from app.extensions import db
from app.models import Deployment, Preparation
from gmaps_stub import GMAPS_STUB, CHROME_ARGS
from helpers import make_grid, make_project, run_prep, train_one, upload_and_map, upload_shape, wait_job

pytestmark = pytest.mark.e2e
CHROME = Path(os.environ.get("CHROME_PATH", "/usr/bin/google-chrome"))
CAPTURES = Path(__file__).resolve().parents[2] / "docs" / "capturas_sprint4"
H = "X-CSRF-Token"
PUBLISHED_STYLE = {"shape": "star", "size": 26, "opacity": 0.9, "stroke": True, "color": None}

sync_api = pytest.importorskip("playwright.sync_api")

@pytest.fixture(scope="module")
def live(module_app, module_admin):
    """Proyecto con kriging, mapa publicado con estilo propio para las predicciones y servidor en vivo."""
    if not CHROME.exists():
        pytest.skip("Chrome no disponible en " + str(CHROME))
    c = module_admin
    pid = make_project(c, "regresion", "Estilo de puntos")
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
    body = {"title": "Mapa de prueba", "description": "", "allow_public_predict": True,
            "point_style": PUBLISHED_STYLE}
    out = c.post(f"/projects/{pid}/despliegue/{did}/publish", json=body, headers={H: c.csrf}).get_json()
    assert out and out["ok"], out

    server = make_server("127.0.0.1", 0, module_app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield {"base": f"http://127.0.0.1:{server.server_port}", "pid": pid, "did": did, "slug": out["slug"],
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


def _open(browser, live, path, admin=True, width=1536, height=864):
    context = browser.new_context(viewport={"width": width, "height": height})
    context.route("**/*", _only_local)
    context.add_init_script(GMAPS_STUB)
    if admin:
        context.add_cookies([{"name": "access_token", "value": live["token"], "url": live["base"]}])
    page = context.new_page()
    errors = []
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(live["base"] + path, wait_until="domcontentloaded")
    return context, page, errors


def _datos(browser, live):
    context, page, errors = _open(browser, live, f"/projects/{live['pid']}/datos")
    page.click("#tab-mapa")
    try:
        page.wait_for_function("() => window.__gmStub && window.__gmStub.markers.some(m => m.map)", timeout=30000)
    except Exception:
        diag = page.evaluate("() => ({maps: window.__gmStub ? window.__gmStub.maps.length : -1, "
                             "mapsReady: !!(window.google && window.google.maps), "
                             "mapData: (document.getElementById('map-data') || {}).innerHTML || null})")
        raise AssertionError(f"no se dibujaron marcadores: {diag} errores={errors}")
    return context, page, errors


def _reload_datos(page):
    page.reload(wait_until="domcontentloaded")
    page.click("#tab-mapa")
    page.wait_for_function("() => window.__gmStub && window.__gmStub.markers.some(m => m.map)", timeout=30000)


def _attached(page):
    return page.evaluate("() => window.__gmStub.markers.filter(m => m.map).map(m => m.icon)")


def _path_of(page, shape):
    return page.evaluate("(s) => window.Maps.SHAPES[s]", shape)


def test_default_marker_sizes_and_shapes(browser, live):
    """Estilo por defecto. La malla de este proyecto tiene 505 puntos (< umbral): sigue con marcadores; la malla
    completa usa canvas (tests/test_e2e_grid_canvas.py)."""
    context, page, errors = _datos(browser, live)
    try:
        defaults = page.evaluate("""() => ({
            samples: PointStyle.defaults('samples'), grid: PointStyle.defaults('grid'),
            eval: PointStyle.defaults('eval'), predictions: PointStyle.defaults('predictions')
        })""")
        assert (defaults["samples"]["shape"], defaults["samples"]["size"]) == ("circle", 12)
        assert (defaults["grid"]["shape"], defaults["grid"]["size"]) == ("square", 6)
        assert (defaults["eval"]["shape"], defaults["eval"]["size"]) == ("circle", 12)
        assert (defaults["predictions"]["shape"], defaults["predictions"]["size"]) == ("pin", 22)
        page.check("#map-grid")
        page.wait_for_function("() => window.__gmStub.markers.some(m => m.map && m.icon.scale === 3)", timeout=15000)
        icons = _attached(page)
        assert icons, "no se dibujó ningún marcador"
        for ic in icons:
            assert ic["scale"] in (6, 3), ic["scale"]
        circles = [ic for ic in icons if ic["path"] == 0]
        squares = [ic for ic in icons if ic["path"] == _path_of(page, "square")]
        assert circles and all(ic["scale"] == 6 for ic in circles)
        assert squares and all(ic["scale"] == 3 for ic in squares)
        assert errors == [], errors
    finally:
        context.close()


def test_style_change_live_and_persists_after_reload(browser, live):
    context, page, errors = _datos(browser, live)
    try:
        page.click("#ps-btn-map-data")
        page.wait_for_selector(".point-style-menu", state="visible")
        page.eval_on_selector("#ps-size-map-data", """(el) => {
            el.value = '20'; el.dispatchEvent(new Event('input', { bubbles: true })); }""")
        page.click(".point-style-menu [data-ps-shape='square']")
        square = _path_of(page, "square")
        page.wait_for_function("""(sq) => window.__gmStub.markers.some(m => m.map && m.icon.path === sq
                                    && m.icon.scale === 10)""", arg=square, timeout=10000)
        saved = page.evaluate("() => PointStyle.get('samples')")
        assert saved["size"] == 20 and saved["shape"] == "square"
        _reload_datos(page)
        assert page.evaluate("() => PointStyle.get('samples')")["size"] == 20
        assert any(ic["path"] == square and ic["scale"] == 10 for ic in _attached(page))
        assert errors == [], errors
    finally:
        context.close()


def test_reset_restores_defaults(browser, live):
    context, page, errors = _datos(browser, live)
    try:
        page.evaluate("() => PointStyle.set('samples', { size: 30, shape: 'star' })")
        page.click("#ps-btn-map-data")
        page.wait_for_selector(".point-style-menu", state="visible")
        page.click(".point-style-menu [data-ps='reset']")
        page.wait_for_function("() => PointStyle.get('samples').size === 12")
        assert page.evaluate("() => PointStyle.get('samples').shape") == "circle"
        assert page.evaluate("() => PointStyle.get('samples').size") == 12
        assert errors == [], errors
    finally:
        context.close()


def test_corrupt_localstorage_does_not_break(browser, live):
    context, page, errors = _datos(browser, live)
    try:
        key = page.evaluate("() => 'landsat.mapStyle.v1.u' + (window.APP.userId === null ? 'anon' : window.APP.userId)")
        page.evaluate("(k) => localStorage.setItem(k, '{no es json')", key)
        _reload_datos(page)
        assert page.evaluate("() => PointStyle.get('samples').size") == 12
        assert len(_attached(page)) > 0
        assert errors == [], errors
    finally:
        context.close()


def test_style_is_per_user_key(browser, live):
    context, page, errors = _datos(browser, live)
    try:
        page.evaluate("() => PointStyle.set('samples', { size: 18 })")
        keys = page.evaluate("() => Object.keys(localStorage).filter(k => k.indexOf('landsat.mapStyle.v1.') === 0)")
        uid = page.evaluate("() => window.APP.userId")
        assert uid is not None
        assert keys == ["landsat.mapStyle.v1.u" + str(uid)], keys
        assert errors == [], errors
    finally:
        context.close()


def test_public_map_uses_published_style(browser, live):
    context, page, errors = _open(browser, live, f"/p/{live['slug']}", admin=False)
    try:
        page.wait_for_function("() => window.__gmStub && window.__gmStub.maps.length > 0", timeout=30000)
        assert page.evaluate("() => window.PUBLIC.pointStyle.shape") == "star"
        page.click("#mt-mode-predict")
        page.evaluate("() => window.__gmStub.maps[0].__emit('click', "
                      "{ latLng: { lat: () => 1.2, lng: () => -77.5 } })")
        page.wait_for_function("() => window.__gmStub.markers.some(m => m.map)", timeout=10000)
        icon = _attached(page)[-1]
        assert icon["path"] == _path_of(page, "star")
        assert icon["scale"] == PUBLISHED_STYLE["size"] / 2
        assert errors == [], errors
    finally:
        context.close()


def test_setstyle_500_points_under_300ms(browser, live):
    context, page, errors = _datos(browser, live)
    try:
        ms = page.evaluate("""() => {
            const map = window.__gmStub.maps[0];
            const pts = [];
            for (let i = 0; i < 500; i++) {
                pts.push({ lat: 1.2 + (i % 25) * 0.02, lng: -78.2 + Math.floor(i / 25) * 0.02, v: i });
            }
            const layer = Maps.addPoints(map, pts, { style: PointStyle.get('samples') });
            const t0 = performance.now();
            layer.setStyle({ size: 20, shape: 'star' });
            return performance.now() - t0;
        }""")
        assert ms < 300, ms
        assert errors == [], errors
    finally:
        context.close()


def test_no_console_errors(browser, live):
    context, page, errors = _datos(browser, live)
    try:
        page.click("#ps-btn-map-data")
        page.wait_for_selector(".point-style-menu", state="visible")
        page.click(".point-style-menu [data-ps='reset']")
        page.wait_for_timeout(300)
        assert errors == [], errors
    finally:
        context.close()


def test_capturas_estilo_puntos(browser, live):
    """Capturas para la documentación: control abierto en Datos con formas grandes y mapa público con estilo."""
    CAPTURES.mkdir(parents=True, exist_ok=True)
    context, page, errors = _datos(browser, live)
    try:
        page.click("#ps-btn-map-data")
        page.wait_for_selector(".point-style-menu", state="visible")
        page.eval_on_selector("#ps-size-map-data", """(el) => {
            el.value = '30'; el.dispatchEvent(new Event('input', { bubbles: true })); }""")
        page.click(".point-style-menu [data-ps-shape='star']")
        star = _path_of(page, "star")
        page.wait_for_function("""(sh) => window.__gmStub.markers.some(m => m.map && m.icon.path === sh
                                    && m.icon.scale === 15)""", arg=star, timeout=10000)
        page.wait_for_timeout(300)
        page.screenshot(path=str(CAPTURES / "datos_estilo_puntos.png"), full_page=True)
        assert errors == [], errors
    finally:
        context.close()
    context, page, errors = _open(browser, live, f"/p/{live['slug']}", admin=False)
    try:
        page.wait_for_function("() => window.__gmStub && window.__gmStub.maps.length > 0", timeout=30000)
        page.click("#mt-mode-predict")
        page.evaluate("() => window.__gmStub.maps[0].__emit('click', "
                      "{ latLng: { lat: () => 1.2, lng: () => -77.5 } })")
        page.wait_for_function("() => window.__gmStub.markers.some(m => m.map)", timeout=10000)
        page.wait_for_timeout(300)
        page.screenshot(path=str(CAPTURES / "mapa_publico_estilo.png"), full_page=True)
        assert errors == [], errors
    finally:
        context.close()
