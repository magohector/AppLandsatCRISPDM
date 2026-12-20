"""Editor del pipeline gráfico en el navegador (sprint 4, §7 y §8.1).

Playwright con /usr/bin/google-chrome y un servidor werkzeug en vivo (127.0.0.1). Se bloquea toda petición externa.
Marker `e2e`; se omite si falta Chrome. Guarda capturas en docs/capturas_sprint4/.
"""
import os
import threading
from pathlib import Path

import pytest

from gmaps_stub import CHROME_ARGS
from sqlalchemy import select
from werkzeug.serving import make_server

from app.extensions import db
from app.models import Preparation
from helpers import make_grid, make_project, put_graph, upload_and_map, upload_shape
from test_routes_pipeline import reg_graph

pytestmark = pytest.mark.e2e
CHROME = Path(os.environ.get("CHROME_PATH", "/usr/bin/google-chrome"))
CAPTURES = Path(__file__).resolve().parents[2] / "docs" / "capturas_sprint4"
REG, CLF = "regresion", "clasificacion"
H = "X-CSRF-Token"
REG_TYPES = {"landsat/" + k for k in ("fuente", "variables", "nulos", "atipicos", "escalador", "particion",
                                      "estimador", "busqueda", "evaluacion", "validacion", "kriging", "publicacion")}

sync_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def live(module_app, module_admin):
    """Proyectos de regresión y de clasificación con datos, y servidor en vivo."""
    if not CHROME.exists():
        pytest.skip("Chrome no disponible en " + str(CHROME))
    c = module_admin
    pid = make_project(c, REG, "Editor pipeline regresión")
    upload_and_map(c, pid)
    upload_shape(c, pid)
    make_grid(c, pid, 8000)
    cid = make_project(c, CLF, "Editor pipeline clasificación")
    upload_and_map(c, cid)
    server = make_server("127.0.0.1", 0, module_app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield {"base": f"http://127.0.0.1:{server.server_port}", "pid": pid, "cid": cid, "client": c,
           "app": module_app, "token": c.get_cookie("access_token").value}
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


def _open(browser, live, path, width=1536, height=864, dialog=None):
    context = browser.new_context(viewport={"width": width, "height": height})
    context.route("**/*", _only_local)
    context.add_cookies([{"name": "access_token", "value": live["token"], "url": live["base"]}])
    page = context.new_page()
    errors = []
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("dialog", dialog or (lambda d: d.accept()))
    page.goto(live["base"] + path, wait_until="domcontentloaded")
    return context, page, errors


def _editor(browser, live, pid):
    context, page, errors = _open(browser, live, f"/projects/{pid}/pipeline")
    page.wait_for_function("() => document.getElementById('pl-version').textContent.length > 0", timeout=30000)
    return context, page, errors


def _snapshot(page):
    return page.evaluate("""() => {
        const d = PagePipeline.state.graph.serialize();
        return {
          nodes: d.nodes.map(n => ({id: n.id, type: n.type, properties: n.properties}))
                        .sort((a, b) => a.id - b.id),
          links: d.links
        };
    }""")


def _types(page):
    return page.evaluate("() => PagePipeline.state.graph._nodes.map(n => n.type).sort()")


def _version(live, pid):
    return live["client"].get(f"/projects/{pid}/pipeline/graph").get_json()["version"]


# Sustituye al antiguo botón "Agregar nodo" (#pl-add, retirado en B4): cambia la posición del primer nodo.
_MOVE_FIRST = "() => { const n = PagePipeline.state.graph._nodes[0]; n.pos = [n.pos[0] + 40, n.pos[1] + 10]; }"


def _toast(page, text, timeout=15000):
    page.get_by_text(text, exact=False).first.wait_for(timeout=timeout)


def test_editor_registers_only_landsat_types(browser, live):
    context, page, errors = _editor(browser, live, live["pid"])
    try:
        registered = page.evaluate("() => Object.keys(LiteGraph.registered_node_types)")
        assert set(registered) == REG_TYPES, sorted(registered)
        assert len(registered) == 12   # sprint 11: 12 tipos en regresión (sin discretizador), incluye publicacion
        cats = page.evaluate("() => LiteGraph.getNodeTypesCategories()")
        assert [c for c in cats if c] == ["landsat"], cats
        assert page.evaluate("() => !LiteGraph.registered_node_types['landsat/discretizador']")
        assert errors == [], errors
    finally:
        context.close()


def test_add_menu_lists_only_landsat_category(browser, live):
    context, page, errors = _editor(browser, live, live["pid"])
    try:
        values = page.eval_on_selector_all("[data-palette-node]",
                                           "els => els.map(e => 'landsat/' + e.dataset.paletteNode)")
        assert values and all(v.startswith("landsat/") for v in values), values
        assert len(values) == 12   # sprint 11: 12 tipos en regresión
    finally:
        context.close()


def test_regression_has_no_discretizer_clf_has(browser, live):
    context, page, _ = _editor(browser, live, live["cid"])
    try:
        assert page.evaluate("() => !!LiteGraph.registered_node_types['landsat/discretizador']")
        assert page.evaluate("() => PagePipeline.state.task") == CLF
    finally:
        context.close()
    context, page, _ = _editor(browser, live, live["pid"])
    try:
        assert page.evaluate("() => PagePipeline.state.task") == REG
    finally:
        context.close()


def test_invalid_connection_rejected(browser, live):
    context, page, _ = _editor(browser, live, live["pid"])
    try:
        linked = page.evaluate("""() => {
            const g = PagePipeline.state.graph;
            const a = LiteGraph.createNode('landsat/fuente');
            const b = LiteGraph.createNode('landsat/evaluacion');
            g.add(a); g.add(b);
            return a.connect(0, b, 0) !== null;
        }""")
        assert linked is False
        cyc = page.evaluate("""() => {
            const g = PagePipeline.state.graph;
            const a = LiteGraph.createNode('landsat/variables');
            const b = LiteGraph.createNode('landsat/nulos');
            g.add(a); g.add(b);
            a.connect(0, b, 0);
            return b.connect(0, a, 0) !== null;
        }""")
        assert cyc is False
    finally:
        context.close()


def test_generate_from_forms_validate_save_reload_identical(browser, live):
    context, page, errors = _editor(browser, live, live["pid"])
    try:
        page.click("#pl-template")
        page.wait_for_function("() => PagePipeline.state.graph._nodes.length > 0", timeout=15000)
        page.click("#pl-validate")
        page.wait_for_function("() => document.getElementById('pl-error-list').textContent.includes('válido')")
        page.click("#pl-save")
        _toast(page, "Grafo guardado")
        before = _snapshot(page)
        page.reload(wait_until="domcontentloaded")
        page.wait_for_function("() => document.getElementById('pl-version').textContent.length > 0", timeout=30000)
        assert _snapshot(page) == before
        assert page.locator("#pl-dirty").is_hidden()
        assert errors == [], errors
    finally:
        context.close()


def test_conflict_modal_on_stale_version(browser, live):
    context, stale, _ = _editor(browser, live, live["pid"])
    fresh = context.new_page()
    fresh.on("dialog", lambda d: d.accept())
    fresh.goto(live["base"] + f"/projects/{live['pid']}/pipeline", wait_until="domcontentloaded")
    fresh.wait_for_function("() => document.getElementById('pl-version').textContent.length > 0", timeout=30000)
    try:
        fresh.evaluate(_MOVE_FIRST)
        fresh.click("#pl-save")
        _toast(fresh, "Grafo guardado")
        stale.evaluate(_MOVE_FIRST)
        stale.click("#pl-save")
        stale.wait_for_selector("#pl-conflict-modal.show", timeout=15000)
        stale.click("#pl-conflict-reload")
        stale.wait_for_function("() => !document.getElementById('pl-conflict-modal').classList.contains('show')")
    finally:
        context.close()


def test_run_colors_nodes_green(browser, live):
    c = live["client"]
    pid = live["pid"]
    put_graph(c, pid, reg_graph(kriging=True), version=_version(live, pid))
    context, page, errors = _editor(browser, live, pid)
    try:
        page.click("#pl-run")
        page.wait_for_selector("#pl-run-modal.show", timeout=15000)
        page.click("#pl-run-confirm")
        page.wait_for_function("() => PagePipeline.state.running === true", timeout=15000)
        page.wait_for_function("() => PagePipeline.state.running === false", timeout=600000)
        colors = page.evaluate("() => PagePipeline.state.graph._nodes.map(n => n.boxcolor)")
        assert colors and all(col == "#48B283" for col in colors), colors
        statuses = page.evaluate("() => PagePipeline.state.graph._nodes.map(n => n.pipelineStatus)")
        assert set(statuses) == {"done"}, statuses
        with live["app"].app_context():
            preps = db.session.execute(select(Preparation.id).where(Preparation.project_id == pid)).scalars().all()
        assert len(preps) >= 1
        CAPTURES.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(CAPTURES / "editor_ejecutado.png"), full_page=True)
        assert errors == [], errors
    finally:
        context.close()


def test_beforeunload_when_dirty(browser, live):
    dialogs = []

    def handle(d):
        dialogs.append(d.type)
        d.dismiss()

    context, page, _ = _open(browser, live, f"/projects/{live['pid']}/pipeline", dialog=handle)
    try:
        page.wait_for_function("() => document.getElementById('pl-version').textContent.length > 0", timeout=30000)
        page.evaluate("() => { const n = PagePipeline.state.graph._nodes[0]; n.pos = [n.pos[0] + 300, n.pos[1]]; }")
        page.wait_for_function("() => !document.getElementById('pl-dirty').hidden", timeout=5000)
        try:
            page.reload(wait_until="commit", timeout=5000)
        except Exception:
            pass
        page.wait_for_timeout(500)
    finally:
        context.close()
    assert "beforeunload" in dialogs, dialogs


def test_canvas_height_and_template_nodes(browser, live):
    context, page, errors = _editor(browser, live, live["pid"])
    try:
        box = page.locator("#pl-canvas-wrap").bounding_box()
        assert box is not None and box["height"] >= 480, box
        canvas_h = page.evaluate("() => document.getElementById('pl-canvas').height")
        assert canvas_h >= 480, canvas_h
        assert page.locator("#pl-props [data-node]").count() >= 1
        assert errors == [], errors
    finally:
        context.close()


def test_no_console_errors(browser, live):
    context, page, errors = _editor(browser, live, live["cid"])
    try:
        page.click("#pl-validate")
        page.wait_for_timeout(800)
        assert errors == [], errors
    finally:
        context.close()


def test_validation_node_takes_model_and_dataset(browser, live):
    """Sprint 11: al agregar Validación quedan conectadas sus dos entradas, y la cadena principal sigue igual."""
    context, page, errors = _editor(browser, live, live["pid"])
    try:
        page.click("#pl-template")                                # cadena completa desde los formularios
        page.wait_for_function("() => PagePipeline.state.graph._nodes.length >= 8")
        page.evaluate("() => { const g = PagePipeline.state.graph; g._nodes.filter(n => n.type === 'landsat/validacion').forEach(n => g.remove(n)); }")
        page.click("[data-palette-node='validacion']")
        inputs = page.evaluate("""() => {
            const g = PagePipeline.state.graph, v = g._nodes.find(n => n.type === 'landsat/validacion');
            return v.inputs.map(i => [i.name, i.link === null ? null : g.getNodeById(g.links[i.link].origin_id).type]);
        }""")
        assert inputs == [["modelo", "landsat/evaluacion"], ["dataset", "landsat/fuente"]], inputs
        page.click("#pl-arrange")
        if os.environ.get("CAPTURAS") == "1":
            out = Path(__file__).resolve().parents[1] / "docs" / "capturas_sprint11"
            out.mkdir(parents=True, exist_ok=True)
            page.wait_for_timeout(500)
            page.screenshot(path=str(out / "06_pipeline_validacion.png"))
        assert errors == [], errors
    finally:
        context.close()
