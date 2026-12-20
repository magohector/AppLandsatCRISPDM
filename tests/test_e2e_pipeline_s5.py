"""Editor del pipeline, sprint 5 (B4): iconos, zonas de conexión, cursor, desconexión, paleta, atajos y acordeón.

Playwright con Chrome del sistema y servidor en vivo (127.0.0.1). Todo host externo se aborta (`_only_local`).
Marker `e2e`; se omite si falta Chrome. Selección con `-k "palette or tool or slot or cursor or menu or props or icons or shortcuts"`.
"""
import pytest

from helpers import wait_job
from test_routes_pipeline import reg_graph
from test_e2e_pipeline import _editor, _toast, _version, browser, live  # noqa: F401  (fixtures y ayudantes compartidos)

pytestmark = pytest.mark.e2e


def _ed(browser, live, pid):
    """Editor con el lienzo visible en la ventana (las coordenadas de ratón deben caer dentro del viewport)."""
    context, page, errors = _editor(browser, live, pid)
    page.locator("#pl-canvas").scroll_into_view_if_needed()
    return context, page, errors

# Coordenadas de pantalla de un slot (entrada `in` o salida `out`) del nodo con id dado.
_SLOT_SCREEN = """([id, kind, idx]) => {
    const c = PagePipeline.state.canvas;
    const n = PagePipeline.state.graph.getNodeById(id);
    const p = n.getConnectionPos(kind === 'in', idx);
    const r = c.canvas.getBoundingClientRect();
    return {x: r.left + (p[0] + c.ds.offset[0]) * c.ds.scale, y: r.top + (p[1] + c.ds.offset[1]) * c.ds.scale};
}"""

# Punto medio de la curva de un enlace (coordenadas de pantalla).
_LINK_MID_SCREEN = """(linkId) => {
    const c = PagePipeline.state.canvas;
    const g = PagePipeline.state.graph;
    const l = g.links[linkId];
    const a = g.getNodeById(l.origin_id).getConnectionPos(false, l.origin_slot);
    const b = g.getNodeById(l.target_id).getConnectionPos(true, l.target_slot);
    const r = c.canvas.getBoundingClientRect();
    const x = (a[0] + b[0]) / 2, y = (a[1] + b[1]) / 2;
    return {x: r.left + (x + c.ds.offset[0]) * c.ds.scale, y: r.top + (y + c.ds.offset[1]) * c.ds.scale};
}"""

_NODE_CENTER_SCREEN = """(id) => {
    const c = PagePipeline.state.canvas;
    const n = PagePipeline.state.graph.getNodeById(id);
    const r = c.canvas.getBoundingClientRect();
    const x = n.pos[0] + n.size[0] / 2, y = n.pos[1] - 12;
    return {x: r.left + (x + c.ds.offset[0]) * c.ds.scale, y: r.top + (y + c.ds.offset[1]) * c.ds.scale};
}"""

_NODE_BY_TYPE = "(t) => { const n = PagePipeline.state.graph._nodes.find(x => x.type === t); return n ? n.id : null; }"
_LINK_COUNT = "() => Object.keys(PagePipeline.state.graph.links).length"
_LINK_IDS = "() => Object.keys(PagePipeline.state.graph.links).map(Number)"
_CANVAS_CURSOR = "() => document.getElementById('pl-canvas').style.cursor"


def _screen(page, js, arg):
    return page.evaluate(js, arg)


def _hover(page, point):
    page.mouse.move(point["x"], point["y"], steps=2)
    page.wait_for_timeout(60)


def _first_link(page):
    return page.evaluate(_LINK_IDS)[0]


def test_palette_click_adds_node(browser, live):
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        page.evaluate("() => { const n = PagePipeline.state.graph._nodes.find(x => x.type === 'landsat/nulos');"
                      " PagePipeline.state.graph.remove(n); }")
        before = page.evaluate("() => PagePipeline.state.graph._nodes.length")
        page.click("[data-palette-node='nulos']")
        assert page.evaluate("() => PagePipeline.state.graph._nodes.length") == before + 1
        assert page.evaluate(_NODE_BY_TYPE, "landsat/nulos") is not None
        assert errors == [], errors
    finally:
        context.close()


def test_palette_drag_drop_adds_node(browser, live):
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        page.evaluate("() => { const n = PagePipeline.state.graph._nodes.find(x => x.type === 'landsat/nulos');"
                      " PagePipeline.state.graph.remove(n); }")
        box = page.locator("#pl-canvas-wrap").bounding_box()
        page.drag_and_drop("[data-palette-node='nulos']", "#pl-canvas-wrap",
                           target_position={"x": box["width"] * 0.8, "y": box["height"] * 0.7})
        assert page.evaluate(_NODE_BY_TYPE, "landsat/nulos") is not None
        assert errors == [], errors
    finally:
        context.close()


def test_palette_unique_node_blocked(browser, live):
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        before = page.evaluate("() => PagePipeline.state.graph._nodes.length")
        page.click("[data-palette-node='fuente']")
        _toast(page, "Solo se permite un nodo")
        assert page.evaluate("() => PagePipeline.state.graph._nodes.length") == before
        assert page.evaluate("() => PagePipeline.state.graph._nodes.filter(x => x.type === 'landsat/fuente').length") == 1
    finally:
        context.close()


def test_tool_hand_pans(browser, live):
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        page.click("[data-tool='hand']")
        assert page.get_attribute("[data-tool='hand']", "aria-pressed") == "true"
        box = page.locator("#pl-canvas").bounding_box()
        # Centro del lienzo: la esquina inferior derecha queda bajo los avisos (toast-host).
        x0, y0 = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        before = page.evaluate("() => PagePipeline.state.canvas.ds.offset.slice()")
        page.mouse.move(x0, y0)
        page.mouse.down()
        page.mouse.move(x0 + 120, y0 + 30, steps=6)
        page.mouse.up()
        after = page.evaluate("() => PagePipeline.state.canvas.ds.offset.slice()")
        assert after[0] - before[0] > 50 and after[1] - before[1] > 10, (before, after)
        assert errors == [], errors
    finally:
        context.close()


def test_tool_cut_removes_link(browser, live):
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        link = _first_link(page)
        before = page.evaluate(_LINK_COUNT)
        page.click("[data-tool='cut']")
        point = _screen(page, _LINK_MID_SCREEN, link)
        page.mouse.click(point["x"], point["y"])
        _toast(page, "Conexión eliminada")
        assert page.evaluate(_LINK_COUNT) == before - 1
        assert errors == [], errors
    finally:
        context.close()


def test_shortcuts_v_h_x_del(browser, live):
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        page.click("#pl-canvas")
        page.keyboard.press("h")
        assert page.get_attribute("[data-tool='hand']", "aria-pressed") == "true"
        page.keyboard.press("x")
        assert page.get_attribute("[data-tool='cut']", "aria-pressed") == "true"
        page.keyboard.press("v")
        assert page.get_attribute("[data-tool='select']", "aria-pressed") == "true"
        link = _first_link(page)
        before = page.evaluate(_LINK_COUNT)
        point = _screen(page, _LINK_MID_SCREEN, link)
        page.mouse.click(point["x"], point["y"])
        page.keyboard.press("Delete")
        assert page.evaluate(_LINK_COUNT) == before - 1
        assert errors == [], errors
    finally:
        context.close()


def test_slot_hit_zone_wide(browser, live):
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        nid = page.evaluate(_NODE_BY_TYPE, "landsat/variables")
        point = _screen(page, _SLOT_SCREEN, [nid, "in", 0])
        # 10 px a la derecha y 8 px abajo del centro del slot: dentro de la zona nueva (28 x 24), fuera de la antigua (40 x 10).
        hit = page.evaluate("""([id, x, y]) => {
            const c = PagePipeline.state.canvas; const n = PagePipeline.state.graph.getNodeById(id);
            const r = c.canvas.getBoundingClientRect();
            const gx = (x - r.left) / c.ds.scale - c.ds.offset[0], gy = (y - r.top) / c.ds.scale - c.ds.offset[1];
            return c.isOverNodeInput(n, gx, gy, null);
        }""", [nid, point["x"] + 10, point["y"] + 8])
        assert hit == 0
        miss = page.evaluate("""([id, x, y]) => {
            const c = PagePipeline.state.canvas; const n = PagePipeline.state.graph.getNodeById(id);
            const r = c.canvas.getBoundingClientRect();
            const gx = (x - r.left) / c.ds.scale - c.ds.offset[0], gy = (y - r.top) / c.ds.scale - c.ds.offset[1];
            return c.isOverNodeInput(n, gx, gy, null);
        }""", [nid, point["x"] + 20, point["y"]])
        assert miss == -1
        assert errors == [], errors
    finally:
        context.close()


def test_cursor_over_slot_link_node(browser, live):
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        nid = page.evaluate(_NODE_BY_TYPE, "landsat/variables")
        _hover(page, _screen(page, _SLOT_SCREEN, [nid, "in", 0]))
        assert page.evaluate(_CANVAS_CURSOR) == "crosshair"
        link = _first_link(page)
        _hover(page, _screen(page, _LINK_MID_SCREEN, link))
        assert page.evaluate(_CANVAS_CURSOR) == "pointer"
        _hover(page, _screen(page, _NODE_CENTER_SCREEN, nid))
        assert page.evaluate(_CANVAS_CURSOR) == "move"
        assert errors == [], errors
    finally:
        context.close()


def test_link_context_menu_desconectar(browser, live):
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        link = _first_link(page)
        before = page.evaluate(_LINK_COUNT)
        point = _screen(page, _LINK_MID_SCREEN, link)
        page.mouse.click(point["x"], point["y"], button="right")
        menu = page.locator(".litecontextmenu .litemenu-entry", has_text="Desconectar")
        menu.first.wait_for(timeout=5000)
        menu.first.click()
        assert page.evaluate(_LINK_COUNT) == before - 1
        assert errors == [], errors
    finally:
        context.close()


def test_slot_context_menu_spanish(browser, live):
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        nid = page.evaluate(_NODE_BY_TYPE, "landsat/fuente")
        point = _screen(page, _SLOT_SCREEN, [nid, "out", 0])
        page.mouse.click(point["x"], point["y"], button="right")
        page.locator(".litecontextmenu .litemenu-entry").first.wait_for(timeout=5000)
        texts = page.locator(".litecontextmenu .litemenu-entry").all_inner_texts()
        assert texts == ["Desconectar"], texts
        page.locator(".litecontextmenu .litemenu-entry").first.click()
        assert page.evaluate("() => (PagePipeline.state.graph.getNodeById(%d).outputs[0].links || []).length" % nid) == 0
    finally:
        context.close()


def test_node_context_menu_title(browser, live):
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        nid = page.evaluate(_NODE_BY_TYPE, "landsat/variables")
        point = _screen(page, _NODE_CENTER_SCREEN, nid)
        page.mouse.click(point["x"], point["y"], button="right")
        page.locator(".litecontextmenu .litemenu-title").wait_for(timeout=5000)
        title = page.locator(".litecontextmenu .litemenu-title").inner_text()
        assert title == "Selección de variables", title
        texts = page.locator(".litecontextmenu .litemenu-entry").all_inner_texts()
        assert "Propiedades" in texts and "Desconectar todo" in texts and "Eliminar" in texts, texts
    finally:
        context.close()


def test_drag_from_connected_input_detaches(browser, live):
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        nid = page.evaluate(_NODE_BY_TYPE, "landsat/variables")
        before = page.evaluate(_LINK_COUNT)
        start = _screen(page, _SLOT_SCREEN, [nid, "in", 0])
        page.mouse.move(start["x"], start["y"])
        page.mouse.down()
        page.mouse.move(start["x"] - 200, start["y"] + 260, steps=8)
        page.mouse.up()
        assert page.evaluate(_LINK_COUNT) == before - 1
        assert errors == [], errors
    finally:
        context.close()


def test_props_accordion_all_nodes(browser, live):
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        n_nodes = page.evaluate("() => PagePipeline.state.graph._nodes.length")
        assert page.locator("#pl-props [data-node]").count() == n_nodes
        nid = page.evaluate(_NODE_BY_TYPE, "landsat/escalador")
        page.click(f"#pl-props [data-node='{nid}'] .pl-prop-head")
        assert page.locator("#pl-props .pl-prop-item.is-selected").count() == 1
        assert page.get_attribute(f"#pl-props [data-node='{nid}'] .pl-prop-head", "aria-expanded") == "true"
        assert errors == [], errors
    finally:
        context.close()


def test_icons_drawn_and_boxcolor_status(browser, live):
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        page.wait_for_function("() => window.PipelineNodes.fontReady()", timeout=15000)
        icons = page.evaluate("() => PagePipeline.state.catalog.types.map(t => [t.key, t.icon, t.glyph, t.phase])")
        assert all(i and g and ph for _k, i, g, ph in icons), icons
        color = page.evaluate("""() => {
            const n = PagePipeline.state.graph._nodes[0];
            window.PipelineNodes.setStatus(n, 'done', 'ok');
            return n.boxcolor;
        }""")
        assert color == "#48B283"
        assert errors == [], errors
    finally:
        context.close()


def _run_button(page, nid):
    """Expande el nodo en el acordeón y devuelve su botón «Ejecutar nodo»."""
    page.click(f"#pl-props [data-node='{nid}'] .pl-prop-head")
    return page.locator(f"#pl-props [data-node='{nid}'] .pl-node-run")


def test_node_run_sync_shows_summary(browser, live):
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        nid = page.evaluate(_NODE_BY_TYPE, "landsat/fuente")
        _run_button(page, nid).click()
        page.wait_for_function("() => PagePipeline.state.graph.getNodeById(%d).pipelineStatus === 'done'" % nid,
                               timeout=120000)
        assert page.evaluate("() => PagePipeline.state.graph.getNodeById(%d).pipelineStatus" % nid) == "done"
        assert errors == [], errors
    finally:
        context.close()


def test_node_run_job_progress(browser, live):
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        nid = page.evaluate(_NODE_BY_TYPE, "landsat/particion")
        _run_button(page, nid).click()
        page.wait_for_function("() => PagePipeline.state.graph.getNodeById(%d).pipelineStatus === 'done'" % nid,
                               timeout=120000)
        assert page.locator(f"#pl-props [data-node='{nid}'] .pl-prop-status[data-status='done']").count() == 1
        assert errors == [], errors
    finally:
        context.close()


def test_stale_marker_after_edit(browser, live):
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        nid = page.evaluate(_NODE_BY_TYPE, "landsat/variables")
        _run_button(page, nid).click()
        page.wait_for_function("() => PagePipeline.state.graph.getNodeById(%d).pipelineStatus === 'done'" % nid,
                               timeout=120000)
        page.wait_for_function("() => PagePipeline.state.stale !== undefined && "
                               "PagePipeline.state.stale[%d] === false" % nid, timeout=15000)
        page.evaluate("""(id) => {
            const n = PagePipeline.state.graph.getNodeById(id);
            n.properties.feature_cols = n.properties.feature_cols.slice(1);
            PagePipeline.refreshStale();
        }""", nid)
        page.wait_for_selector(f"#pl-props [data-node='{nid}'].is-stale", timeout=15000)
        assert page.locator(f"#pl-props [data-node='{nid}'] .pl-stale-badge").is_visible()
        assert errors == [], errors
    finally:
        context.close()


def test_publicacion_node_publishes(browser, live):
    c, pid = live["client"], live["pid"]
    graph = reg_graph()
    kid = next(n["id"] for n in graph["nodes"] if n["type"] == "landsat/kriging")
    pub_id = max(n["id"] for n in graph["nodes"]) + 1
    graph["nodes"].append({"id": pub_id, "type": "landsat/publicacion", "pos": [600, 80],
                           "properties": {"titulo": "Mapa e2e", "descripcion": "", "fuente": "predicted",
                                          "permitir_prediccion_publica": False, "mantener_url": True,
                                          "forma": "pin", "tamano": 22, "opacidad": 1.0, "borde": True,
                                          "color": ""}})
    graph["links"].append([9997, kid, 0, pub_id, 0, "mapa"])
    r = c.put(f"/projects/{pid}/pipeline/graph", json={"graph": graph, "version": _version(live, pid)},
              headers={"X-CSRF-Token": c.csrf})
    assert r.status_code == 200, r.get_json()
    run = c.post(f"/projects/{pid}/pipeline/run", json={"graph": graph, "version": _version(live, pid)},
                 headers={"X-CSRF-Token": c.csrf})
    assert run.status_code == 202, run.get_json()
    status, _ = wait_job(live["app"], run.get_json()["job_id"])
    assert status == "done"
    context, page, errors = _ed(browser, live, pid)
    try:
        _run_button(page, pub_id).click()
        _toast(page, "Publicado: /p/")
        assert errors == [], errors
    finally:
        context.close()


def _open_results(page, nid):
    """Expande el nodo en el acordeón y abre «Ver resultados»."""
    page.click(f"#pl-props [data-node='{nid}'] .pl-prop-head")
    page.locator(f"#pl-props [data-node='{nid}'] .pl-node-results").click()
    page.wait_for_selector("#pl-results-modal.show", timeout=15000)


def test_results_modal_fuente_table(browser, live):
    """«Ver resultados» abre el modal con la tabla de estadísticos y se cierra sin dejar gráficos (sección 11.2)."""
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        page.evaluate("() => PagePipeline.save()")   # los resultados pertenecen al grafo guardado
        page.wait_for_function("() => PagePipeline.state.version > 0", timeout=30000)
        nid = page.evaluate(_NODE_BY_TYPE, "landsat/fuente")
        _open_results(page, nid)
        page.wait_for_selector("#pl-results-body table", timeout=30000)
        assert page.inner_text("#pl-results-title").startswith("Resultados")
        assert page.locator("#pl-results-body tbody tr").count() > 0
        page.click("#pl-results-modal [data-bs-dismiss='modal']")
        page.wait_for_function("() => document.getElementById('pl-results-body').innerHTML === ''", timeout=15000)
        assert errors == [], errors
    finally:
        context.close()


def test_results_button_only_for_nodes_with_results(browser, live):
    """El botón solo aparece en los tipos con has_results (sección 11.2): «Nulos» no lo tiene."""
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        nid = page.evaluate(_NODE_BY_TYPE, "landsat/nulos")
        page.click(f"#pl-props [data-node='{nid}'] .pl-prop-head")
        assert page.locator(f"#pl-props [data-node='{nid}'] .pl-node-results").count() == 0
        assert errors == [], errors
    finally:
        context.close()


# ---------------------------------------------------------------- correcciones de revisión del sprint 5

_OVERLAP_PAIRS = """() => {
    const ns = PagePipeline.state.graph._nodes;
    const rect = n => [n.pos[0], n.pos[1] - 30, n.pos[0] + n.size[0], n.pos[1] + n.size[1]];
    const out = [];
    for (let i = 0; i < ns.length; i++) {
        for (let j = i + 1; j < ns.length; j++) {
            const a = rect(ns[i]), b = rect(ns[j]);
            if (a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3]) out.push([ns[i].id, ns[j].id]);
        }
    }
    return out;
}"""

# Centro del botón de ejecutar de la barra de título (coordenadas de pantalla): ancho del nodo menos 17, y -15.
_RUN_BUTTON_SCREEN = """(id) => {
    const c = PagePipeline.state.canvas;
    const n = PagePipeline.state.graph.getNodeById(id);
    const r = c.canvas.getBoundingClientRect();
    const x = n.pos[0] + n.size[0] - 17, y = n.pos[1] - 15;
    return {x: r.left + (x + c.ds.offset[0]) * c.ds.scale, y: r.top + (y + c.ds.offset[1]) * c.ds.scale};
}"""

_LINKS_JSON = "() => Object.values(PagePipeline.state.graph.links).map(l => [l.origin_id, l.origin_slot, l.target_id, l.target_slot])"


def _click_at(page, p):
    page.mouse.click(p["x"], p["y"])
    page.wait_for_timeout(120)


def test_results_estimador_scatter_has_samples(browser, live):
    """«Ver resultados» del estimador: el gráfico real frente a predicho recibe las muestras (serie con > 0 puntos)."""
    c, pid = live["client"], live["pid"]
    graph = reg_graph()
    r = c.put(f"/projects/{pid}/pipeline/graph", json={"graph": graph, "version": _version(live, pid)},
              headers={"X-CSRF-Token": c.csrf})
    assert r.status_code == 200, r.get_json()
    run = c.post(f"/projects/{pid}/pipeline/run", json={"graph": graph, "version": _version(live, pid)},
                 headers={"X-CSRF-Token": c.csrf})
    assert run.status_code == 202, run.get_json()
    status, _ = wait_job(live["app"], run.get_json()["job_id"])
    assert status == "done"
    context, page, errors = _ed(browser, live, pid)
    try:
        nid = page.evaluate(_NODE_BY_TYPE, "landsat/estimador")
        _open_results(page, nid)
        page.wait_for_selector("#pl-results-body .highcharts-container", timeout=30000)
        n = page.evaluate("""() => {
            const body = document.getElementById('pl-results-body');
            const ch = Highcharts.charts.find(c => c && body.contains(c.renderTo) &&
                                                 c.series.some(s => s.name === 'Prueba'));
            if (!ch) return -1;
            return ch.series.filter(s => s.name === 'Entrenamiento' || s.name === 'Prueba')
                            .reduce((a, s) => a + s.data.length, 0);
        }""")
        assert n > 0, n
        assert errors == [], errors
    finally:
        context.close()


def test_title_run_button_runs_node_without_moving_it(browser, live):
    """El botón de ejecutar de la barra de título lanza el nodo (misma acción que el menú) y tiene cursor pointer."""
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        page.evaluate("() => PagePipeline.fitView()")
        nid = page.evaluate(_NODE_BY_TYPE, "landsat/fuente")
        page.evaluate("(id) => PipelineNodes.setStatus(PagePipeline.state.graph.getNodeById(id), 'pending', 'x')", nid)
        pos_before = page.evaluate("(id) => PagePipeline.state.graph.getNodeById(id).pos.slice()", nid)
        p = page.evaluate(_RUN_BUTTON_SCREEN, nid)
        _hover(page, p)
        assert page.evaluate(_CANVAS_CURSOR) == "pointer"
        _click_at(page, p)
        page.wait_for_function("() => PagePipeline.state.graph.getNodeById(%d).pipelineStatus === 'done'" % nid,
                               timeout=120000)
        assert page.evaluate("(id) => PagePipeline.state.graph.getNodeById(id).pos.slice()", nid) == pos_before
        assert errors == [], errors
    finally:
        context.close()


def test_tool_buttons_have_title_and_connect_tool_exists(browser, live):
    """Todas las herramientas de la paleta tienen etiqueta accesible y tooltip; «Conectar» existe."""
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        titles = page.evaluate("() => Array.from(document.querySelectorAll('.pl-tool')).map(b => [b.dataset.tool || b.id, b.title, b.getAttribute('aria-label')])")
        assert titles and all(t[1] and t[2] for t in titles), titles
        assert any(t[0] == "connect" for t in titles), titles
        assert errors == [], errors
    finally:
        context.close()


def test_connect_tool_links_first_output_to_first_compatible_input(browser, live):
    """Conectar: origen y destino compatibles crean el enlace salida 0 -> primera entrada compatible."""
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        page.evaluate("() => PagePipeline.fitView()")
        fuente = page.evaluate(_NODE_BY_TYPE, "landsat/fuente")
        atip = page.evaluate(_NODE_BY_TYPE, "landsat/atipicos")
        page.evaluate("(id) => PipelineNodes.disconnectNode(PagePipeline.state.graph.getNodeById(id))", fuente)
        page.click("[data-tool='connect']")
        assert page.get_attribute("[data-tool='connect']", "aria-pressed") == "true"
        _click_at(page, page.evaluate(_NODE_CENTER_SCREEN, fuente))
        _click_at(page, page.evaluate(_NODE_CENTER_SCREEN, atip))
        links = page.evaluate(_LINKS_JSON)
        assert [fuente, 0, atip, 0] in links, links
        assert errors == [], errors
    finally:
        context.close()


def test_connect_tool_warns_on_incompatible_types(browser, live):
    """Conectar entre tipos incompatibles (datos -> particion) no crea enlace y avisa."""
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        page.evaluate("() => PagePipeline.fitView()")
        fuente = page.evaluate(_NODE_BY_TYPE, "landsat/fuente")
        est = page.evaluate(_NODE_BY_TYPE, "landsat/estimador")
        page.evaluate("(id) => PipelineNodes.disconnectNode(PagePipeline.state.graph.getNodeById(id))", fuente)
        before = page.evaluate(_LINKS_JSON)
        page.click("[data-tool='connect']")
        _click_at(page, page.evaluate(_NODE_CENTER_SCREEN, fuente))
        _click_at(page, page.evaluate(_NODE_CENTER_SCREEN, est))
        _toast(page, "Tipos incompatibles")
        assert page.evaluate(_LINKS_JSON) == before
        assert errors == [], errors
    finally:
        context.close()


def test_connect_tool_escape_cancels_pending_origin(browser, live):
    """Esc con un origen elegido cancela: vuelve a Seleccionar y el siguiente clic no crea enlace."""
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        page.evaluate("() => PagePipeline.fitView()")
        fuente = page.evaluate(_NODE_BY_TYPE, "landsat/fuente")
        atip = page.evaluate(_NODE_BY_TYPE, "landsat/atipicos")
        page.evaluate("(id) => PipelineNodes.disconnectNode(PagePipeline.state.graph.getNodeById(id))", fuente)
        before = page.evaluate(_LINKS_JSON)
        page.click("[data-tool='connect']")
        _click_at(page, page.evaluate(_NODE_CENTER_SCREEN, fuente))
        page.evaluate("() => document.getElementById('pl-canvas').focus()")
        page.keyboard.press("Escape")
        assert page.get_attribute("[data-tool='select']", "aria-pressed") == "true"
        _click_at(page, page.evaluate(_NODE_CENTER_SCREEN, atip))
        assert page.evaluate(_LINKS_JSON) == before
        assert errors == [], errors
    finally:
        context.close()


def test_palette_add_never_covers_existing_node(browser, live):
    """Con la vista centrada en Fuente, añadir Publicación desde la paleta no la deja encima de Fuente (captura 01)."""
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        page.evaluate("""() => {
            const g = PagePipeline.state.graph;
            g._nodes.filter(n => n.type === 'landsat/publicacion').forEach(n => g.remove(n));
        }""")
        fuente = page.evaluate(_NODE_BY_TYPE, "landsat/fuente")
        page.evaluate("(id) => PagePipeline.focusNode(id)", fuente)
        page.click("[data-palette-node='publicacion']")
        new_id = page.evaluate(_NODE_BY_TYPE, "landsat/publicacion")
        pairs = [p for p in page.evaluate(_OVERLAP_PAIRS) if new_id in p]
        assert pairs == [], pairs
        assert errors == [], errors
    finally:
        context.close()


def test_arrange_twelve_nodes_no_overlap(browser, live):
    """«Ordenar» con los 12 tipos de clasificación: ningún par de nodos se solapa."""
    context, page, errors = _ed(browser, live, live["cid"])
    try:
        page.evaluate("() => { const g = PagePipeline.state.graph; g._nodes.slice().forEach(n => g.remove(n)); }")
        for key in ("fuente", "variables", "nulos", "atipicos", "escalador", "discretizador", "particion",
                    "estimador", "busqueda", "evaluacion", "kriging", "publicacion"):
            page.click(f"[data-palette-node='{key}']")
        assert page.evaluate("() => PagePipeline.state.graph._nodes.length") == 12
        page.click("#pl-arrange")
        assert page.evaluate(_OVERLAP_PAIRS) == []
        assert errors == [], errors
    finally:
        context.close()


def test_saved_overlapping_positions_are_separated_on_load(browser, live):
    """Grafo guardado con Publicación en [0, 0] (sobre Fuente): al abrir el editor se reubica y queda «sin guardar»."""
    c, pid = live["client"], live["pid"]
    graph = reg_graph()
    kid = next(n["id"] for n in graph["nodes"] if n["type"] == "landsat/kriging")
    pub_id = max(n["id"] for n in graph["nodes"]) + 1
    graph["nodes"].append({"id": pub_id, "type": "landsat/publicacion", "pos": [0, 0],
                           "properties": {"titulo": "Mapa solapado", "descripcion": "", "fuente": "predicted",
                                          "permitir_prediccion_publica": False, "mantener_url": True,
                                          "forma": "pin", "tamano": 22, "opacidad": 1.0, "borde": True,
                                          "color": ""}})
    graph["links"].append([9996, kid, 0, pub_id, 0, "mapa"])
    r = c.put(f"/projects/{pid}/pipeline/graph", json={"graph": graph, "version": _version(live, pid)},
              headers={"X-CSRF-Token": c.csrf})
    assert r.status_code == 200, r.get_json()
    context, page, errors = _ed(browser, live, pid)
    try:
        assert page.evaluate(_OVERLAP_PAIRS) == []
        assert page.evaluate("(id) => PagePipeline.state.graph.getNodeById(id).pos.slice()", pub_id) != [0, 0]
        assert page.evaluate("() => PagePipeline.state.snapshot === null")
        assert errors == [], errors
    finally:
        context.close()


def test_node_title_drawn_once_visible(browser, live):
    """Corrección: el título de cada nodo se pinta una sola vez en un color visible (no duplicado por LiteGraph)."""
    context, page, errors = _ed(browser, live, live["pid"])
    try:
        page.wait_for_function("() => window.PipelineNodes.fontReady()", timeout=15000)
        res = page.evaluate("""() => {
            const titles = new Set(PagePipeline.state.graph._nodes.map(n => n.title));
            const seen = {};
            const proto = CanvasRenderingContext2D.prototype;
            const orig = proto.fillText;
            proto.fillText = function (t, x, y) {
                const s = String(t);
                if (titles.has(s)) {
                    const c = String(this.fillStyle);
                    const transparent = /rgba\\(0,\\s*0,\\s*0,\\s*0\\)/.test(c) || c === 'rgba(0, 0, 0, 0)' || this.globalAlpha === 0;
                    if (!transparent) seen[s] = (seen[s] || 0) + 1;
                }
                return orig.apply(this, arguments);
            };
            const cv = PagePipeline.state.canvas;
            cv.draw(true, true);
            proto.fillText = orig;
            return {titles: Array.from(titles), seen};
        }""")
        assert res["titles"], res
        for t in res["titles"]:
            assert res["seen"].get(t) == 1, res
        assert errors == [], errors
    finally:
        context.close()
