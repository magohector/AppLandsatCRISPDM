"""Malla completa en canvas (sprint 5, secciones 1 y 14.2-14.3, HU-S5-M1 y M3).

Malla real insumos/narino/gridNarinio.csv (109 747 puntos) subida con upload_grid_csv (EPSG:3857). Google Maps se
simula con tests/gmaps_stub.py. Marker `e2e`; se omite si falta Chrome. Los tiempos medidos se imprimen: ejecutar
con -s para verlos. Umbrales de la sección 14.3 (CA1-CA6).
"""
import os
import statistics
import threading
from pathlib import Path

import pytest
from werkzeug.serving import make_server

from gmaps_stub import GMAPS_STUB, CHROME_ARGS
from helpers import make_project, upload_and_map, upload_grid_csv, upload_shape

CHROME = Path(os.environ.get("CHROME_PATH", "/usr/bin/google-chrome"))
N_GRID = 109747
H = "X-CSRF-Token"
sync_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def grid_live(module_app, module_admin):
    """Proyecto con la malla completa (109 747 puntos), muestras y contorno, y servidor en vivo."""
    c = module_admin
    pid = make_project(c, "regresion", "Malla completa en canvas")
    upload_and_map(c, pid)
    upload_shape(c, pid)
    upload_grid_csv(c, pid)
    server = make_server("127.0.0.1", 0, module_app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield {"base": f"http://127.0.0.1:{server.server_port}", "pid": pid, "client": c,
           "token": c.get_cookie("access_token").value}
    server.shutdown()


@pytest.fixture(scope="module")
def browser():
    if not CHROME.exists():
        pytest.skip("Chrome no disponible en " + str(CHROME))
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch(executable_path=str(CHROME),
                              args=CHROME_ARGS + ["--enable-precise-memory-info", "--js-flags=--expose-gc"])
        yield b
        b.close()


def _only_local(route):
    if route.request.url.startswith("http://127.0.0.1:"):
        route.continue_()
    else:
        route.abort()


def _open(browser, live):
    context = browser.new_context(viewport={"width": 1536, "height": 864})
    context.route("**/*", _only_local)
    context.add_init_script(GMAPS_STUB)
    context.add_cookies([{"name": "access_token", "value": live["token"], "url": live["base"]}])
    page = context.new_page()
    errors = []
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(live["base"] + f"/projects/{live['pid']}/datos", wait_until="domcontentloaded")
    page.click("#tab-mapa")
    page.wait_for_function("() => window.__gmStub && window.__gmStub.maps.length > 0", timeout=30000)
    return context, page, errors


def _grid_on(page):
    page.check("#map-grid")
    page.wait_for_function(
        f"() => {{ const l = Maps.registry(window.__gmStub.maps[0]).layers; return l.length > 0 && l[0].count() === {N_GRID}; }}",
        timeout=180000)


def _stats(page):
    return page.evaluate("() => Maps.registry(window.__gmStub.maps[0]).layers[0].stats()")


def _point(page, i):
    return page.evaluate(f"() => Maps.registry(window.__gmStub.maps[0]).layers[0].latLngAt({i})")


def _emit(page, name, lat, lng):
    page.evaluate(f"() => window.__gmStub.maps[0].__emit('{name}', "
                  f"{{ latLng: new google.maps.LatLng({lat!r}, {lng!r}) }})")


def _grid_info(page):
    return page.evaluate("""() => {
        const infos = window.__gmStub.infos.filter(i => i.isOpen && String(i.content).indexOf('Malla') >= 0);
        return infos.length ? { content: infos[infos.length - 1].content } : null;
    }""")


# ---------------------------------------------------------------- funcionalidad
@pytest.mark.e2e
def test_grid_109747_uses_canvas_renderer(browser, grid_live):
    context, page, errors = _open(browser, grid_live)
    try:
        page.wait_for_function("() => window.__gmStub.markers.length > 0", timeout=60000)
        page.wait_for_timeout(800)   # la capa de muestras (marcadores) termina de dibujarse
        markers_before = page.evaluate("() => window.__gmStub.markers.length")
        _grid_on(page)
        markers_after = page.evaluate("() => window.__gmStub.markers.length")
        stats = _stats(page)
        assert stats["renderer"] == "canvas" and stats["n"] == N_GRID and stats["drawn"] > 0
        assert markers_after == markers_before, "la malla no debe crear marcadores (CA7)"
        assert page.text_content("#map-grid-count") == "109 747 puntos"
        assert errors == [], errors
    finally:
        context.close()


@pytest.mark.e2e
def test_below_threshold_uses_markers(browser, grid_live):
    context, page, errors = _open(browser, grid_live)
    try:
        res = page.evaluate("""() => {
            const map = window.__gmStub.maps[0];
            const mk = (n) => ({ lat: Array.from({ length: n }, (_, i) => 1.0 + i * 1e-4),
                                 lng: Array.from({ length: n }, (_, i) => -77.5 + i * 1e-4), v: null });
            const small = Maps.addPointLayer(map, mk(999), { layer: "umbral-999" });
            const big = Maps.addPointLayer(map, mk(1000), { layer: "umbral-1000" });
            const out = [small.renderer(), small.count(), big.renderer(), big.count()];
            small.destroy();
            big.destroy();
            return out;
        }""")
        assert res == ["marker", 999, "canvas", 1000], res
        assert errors == [], errors
    finally:
        context.close()


@pytest.mark.e2e
def test_click_on_point_opens_info(browser, grid_live):
    context, page, errors = _open(browser, grid_live)
    try:
        _grid_on(page)
        pt = _point(page, 5000)
        _emit(page, "click", pt["lat"], pt["lng"])
        page.wait_for_timeout(200)
        info = _grid_info(page)
        assert info is not None, "no se abrió el InfoWindow del punto"
        assert f"{pt['lat']:.5f}" in info["content"] and f"{pt['lng']:.5f}" in info["content"]
        assert errors == [], errors
    finally:
        context.close()


@pytest.mark.e2e
def test_click_priority_canvas_over_map(browser, grid_live):
    """Un clic sobre un punto del canvas no consulta /sample; fuera de la tolerancia sí (control)."""
    context, page, errors = _open(browser, grid_live)
    requests = []
    try:
        _grid_on(page)
        page.evaluate("""() => { window.Maps.enableClickInfo(window.__gmStub.maps[0], {
            url: '/__sonda_clic__', targetName: 'Valor', units: '' }); }""")
        page.on("request", lambda r: requests.append(r.url) if "__sonda_clic__" in r.url else None)
        pt = _point(page, 5000)
        _emit(page, "click", pt["lat"], pt["lng"])
        page.wait_for_timeout(400)
        assert requests == [], requests
        _emit(page, "click", 0.5, -79.9)
        page.wait_for_timeout(400)
        assert len(requests) == 1, requests
        assert errors == [] or all("404" in e for e in errors), errors
    finally:
        context.close()


@pytest.mark.e2e
def test_cursor_pointer_over_point(browser, grid_live):
    context, page, errors = _open(browser, grid_live)
    try:
        _grid_on(page)
        pt = _point(page, 7000)
        _emit(page, "mousemove", pt["lat"], pt["lng"])
        page.wait_for_function("() => window.__gmStub.maps[0].options.draggableCursor === 'pointer'", timeout=5000)
        _emit(page, "mousemove", 0.5, -79.9)
        page.wait_for_function("() => window.__gmStub.maps[0].options.draggableCursor === null", timeout=5000)
        assert errors == [], errors
    finally:
        context.close()


@pytest.mark.e2e
def test_pan_reposition_only_no_full_redraw(browser, grid_live):
    context, page, errors = _open(browser, grid_live)
    try:
        _grid_on(page)
        before = _stats(page)
        page.evaluate("""() => { const m = window.__gmStub.maps[0];
            for (let i = 0; i < 30; i++) m.__panBy(i % 2 ? -10 : 10, i % 4 < 2 ? 6 : -6); }""")
        after = _stats(page)
        assert after["draws"] == before["draws"], (before["draws"], after["draws"])
        assert after["repositions"] - before["repositions"] == 30
        assert errors == [], errors
    finally:
        context.close()


@pytest.mark.e2e
def test_zoom_full_redraw(browser, grid_live):
    context, page, errors = _open(browser, grid_live)
    try:
        _grid_on(page)
        before = _stats(page)["draws"]
        z = page.evaluate("() => window.__gmStub.maps[0].getZoom()")
        page.evaluate(f"() => window.__gmStub.maps[0].__setZoom({z + 1})")
        page.wait_for_timeout(200)
        assert _stats(page)["draws"] - before == 1
        assert errors == [], errors
    finally:
        context.close()


@pytest.mark.e2e
def test_resize_redraw(browser, grid_live):
    context, page, errors = _open(browser, grid_live)
    try:
        _grid_on(page)
        before = _stats(page)["draws"]
        page.evaluate("() => { document.getElementById('map-data').style.width = '900px'; }")
        page.wait_for_timeout(400)
        assert _stats(page)["draws"] - before == 1
        assert errors == [], errors
    finally:
        context.close()


# ---------------------------------------------------------------- rendimiento (sección 14.3)
@pytest.mark.e2e
def test_perf_ca1_first_paint(browser, grid_live):
    context, page, errors = _open(browser, grid_live)
    try:
        page.evaluate("""() => { window.__ca1 = null;
            window.addEventListener('pointlayer:ready', (e) => {
                if (e.detail.n === 109747 && window.__ca1 === null) window.__ca1 = { t: performance.now(), ms: e.detail.ms };
            }); }""")
        t0 = page.evaluate("() => performance.now()")
        page.check("#map-grid")
        page.wait_for_function("() => window.__ca1 !== null", timeout=180000)
        t1, ms = page.evaluate("() => [window.__ca1.t, window.__ca1.ms]")
        total = t1 - t0
        print(f"\nCA1 primer dibujo fetch->pointlayer:ready = {total:.0f} ms (dibujo {ms:.1f} ms)")
        assert total <= 1500, total
    finally:
        context.close()


@pytest.mark.e2e
def test_perf_ca2_draw_reposition(browser, grid_live):
    """draw() del overlay sin movimiento del mapa: solo reposiciona, no repinta (CA2, mediana de 30 y maximo)."""
    context, page, errors = _open(browser, grid_live)
    try:
        _grid_on(page)
        res = page.evaluate("""() => {
            const m = window.__gmStub.maps[0], L = Maps.registry(m).layers[0];
            const ov = m.overlays.find((o) => {
                const d0 = L.stats().draws, r0 = L.stats().repositions;
                o.draw();
                return L.stats().repositions === r0 + 1 && L.stats().draws === d0;
            });
            if (!ov) return null;
            const d0 = L.stats().draws, r0 = L.stats().repositions;
            const times = [];
            for (let i = 0; i < 30; i++) {
                const t0 = performance.now();
                ov.draw();
                times.push(performance.now() - t0);
            }
            return { times: times, draws: L.stats().draws - d0, repos: L.stats().repositions - r0 };
        }""")
        assert res is not None, "no se encontro el overlay de la capa"
        assert res["draws"] == 0 and res["repos"] == 30, res
        med, mx = statistics.median(res["times"]), max(res["times"])
        print(f"\nCA2 draw() solo-reposicion: mediana {med:.3f} ms, maximo {mx:.3f} ms (30 llamadas, "
              f"0 repintados completos)")
        assert med <= 2, res["times"]
        assert mx <= 10, res["times"]
    finally:
        context.close()


@pytest.mark.e2e
def test_perf_ca3_pan_frame(browser, grid_live):
    context, page, errors = _open(browser, grid_live)
    try:
        _grid_on(page)
        draws = []
        for k in range(5):
            ms = page.evaluate(f"""() => new Promise((res, rej) => {{
                const t = setTimeout(() => rej(new Error('sin pointlayer:ready; stats=' +
                    JSON.stringify(Maps.registry(window.__gmStub.maps[0]).layers[0].stats()))), 15000);
                window.addEventListener('pointlayer:ready', (e) => {{ clearTimeout(t); res(e.detail.ms); }}, {{ once: true }});
                const m = window.__gmStub.maps[0];
                m.__panBy({1 if k % 2 == 0 else -1} * 0.6 * m.el.clientWidth, 0);
            }})""")
            draws.append(ms)
        med = statistics.median(draws)
        print(f"\nCA3 redibujado completo tras pan largo (5 medidas): mediana {med:.1f} ms, maximo {max(draws):.1f} ms")
        assert med <= 400, draws
    finally:
        context.close()


@pytest.mark.e2e
def test_perf_ca4_hit_test(browser, grid_live):
    """hitTest: mediana de 200 consultas (CA4); el indice se construye en la primera consulta."""
    context, page, errors = _open(browser, grid_live)
    try:
        _grid_on(page)
        res = page.evaluate("""() => {
            const m = window.__gmStub.maps[0], L = Maps.registry(m).layers[0];
            const S = Math.pow(2, m.getZoom());   // mismo convenio que point_canvas.js: wx en unidades de 256 px
            const wx = (lng) => (lng + 180) / 360 * 256;
            const wy = (lat) => { const s = Math.sin(lat * Math.PI / 180); return (0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * 256; };
            const pts = [];
            for (let k = 0; k < 200; k++) {
                const ll = L.latLngAt(Math.floor(Math.random() * L.count()));
                pts.push([wx(ll.lng) * S, wy(ll.lat) * S]);
            }
            const t0 = performance.now();
            L.hitTest(0, 0);
            const build = performance.now() - t0;
            let found = 0;
            const times = [];
            for (const [px, py] of pts) {
                const t1 = performance.now();
                if (L.hitTest(px, py) >= 0) found += 1;
                times.push(performance.now() - t1);
            }
            return { build: build, times: times, found: found };
        }""")
        med = statistics.median(res["times"])
        print(f"\nCA4 hitTest: mediana {med:.4f} ms por consulta (200 consultas), "
              f"construccion del indice {res['build']:.1f} ms, aciertos {res['found']}/200")
        assert med <= 1, med
        assert res["found"] == 200
    finally:
        context.close()


def test_perf_ca5_payload_gzip_size(grid_live):
    c = grid_live["client"]
    url = f"/api/projects/{grid_live['pid']}/geo/points?source=grid&format=columns&max=0"
    gz = c.get(url, headers={"Accept-Encoding": "gzip"})
    plain = c.get(url)
    print(f"\nCA5 carga de la malla: sin comprimir {len(plain.data) / 1e6:.2f} MB; "
          f"con gzip {len(gz.data) / 1e6:.3f} MB")
    assert gz.headers.get("Content-Encoding") == "gzip"
    import gzip as _gzip
    assert _gzip.decompress(gz.data) == plain.data, "el gzip debe descomprimir al mismo JSON"
    assert len(gz.data) <= 2.5 * 1024 * 1024


@pytest.mark.e2e
def test_perf_ca6_memory(browser, grid_live):
    context, page, errors = _open(browser, grid_live)
    try:
        if page.evaluate("() => !performance.memory") :
            pytest.skip("performance.memory no disponible")
        page.evaluate("() => { if (window.gc) window.gc(); }")
        before = page.evaluate("() => performance.memory.usedJSHeapSize")
        _grid_on(page)
        page.evaluate("() => { if (window.gc) window.gc(); }")
        after = page.evaluate("() => performance.memory.usedJSHeapSize")
        delta = (after - before) / 1e6
        print(f"\nCA6 memoria JS tras cargar la malla: +{delta:.1f} MB")
        assert delta <= 150, delta
    finally:
        context.close()


@pytest.mark.e2e
def test_perf_ca7_no_markers(browser, grid_live):
    """La malla completa no crea Markers de Google Maps (CA7: 0 Markers nuevos). Los Markers de las muestras
    del dataset se crean al cargar la página, así que se mide tras asentarla."""
    context, page, errors = _open(browser, grid_live)
    try:
        page.wait_for_timeout(1500)
        before = page.evaluate("() => window.__gmStub.markers.length")
        _grid_on(page)
        created = page.evaluate("() => window.__gmStub.markers.length") - before
        print(f"\nCA7 Markers creados para la malla: {created}")
        assert created == 0, created
        assert errors == [], errors
    finally:
        context.close()


@pytest.mark.e2e
def test_perf_ca8_zoom_single_redraw(browser, grid_live):
    """Un gesto de zoom produce un solo redibujo completo, contado tras dejar que el mapa se asiente (CA8)."""
    context, page, errors = _open(browser, grid_live)
    try:
        _grid_on(page)
        before = _stats(page)["draws"]
        z = page.evaluate("() => window.__gmStub.maps[0].getZoom()")
        page.evaluate(f"() => window.__gmStub.maps[0].__setZoom({z + 1})")
        page.wait_for_timeout(600)
        redraws = _stats(page)["draws"] - before
        print(f"\nCA8 redibujos por gesto de zoom: {redraws}")
        assert redraws == 1, redraws
        assert errors == [], errors
    finally:
        context.close()


@pytest.mark.e2e
def test_grid_points_follow_projection(browser, grid_live):
    """Los puntos del canvas siguen la proyección del mapa: ajustado a la malla se dibujan miles de puntos."""
    context, page, errors = _open(browser, grid_live)
    try:
        _grid_on(page)
        drawn = page.evaluate("""() => {
            const m = window.__gmStub.maps[0], L = Maps.registry(m).layers[0];
            let n = L.count(), w = 1e9, e = -1e9, s = 1e9, no = -1e9;
            for (let i = 0; i < n; i++) {
                const p = L.latLngAt(i);
                if (p.lng < w) w = p.lng; if (p.lng > e) e = p.lng;
                if (p.lat < s) s = p.lat; if (p.lat > no) no = p.lat;
            }
            m.fitBounds({ north: no, south: s, east: e, west: w });
            return L.stats().drawn;
        }""")
        print(f"\nProyeccion: puntos dibujados con el mapa ajustado a la malla = {drawn}")
        assert drawn > 2000, drawn
        assert errors == [], errors
    finally:
        context.close()
