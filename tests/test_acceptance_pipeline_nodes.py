"""Aceptación del pipeline por nodos (sprint 5, B6): ejecución nodo a nodo hasta la publicación y capturas.

Usa el dataset real de Nariño (`landsat_model.csv`) y la malla completa `insumos/narino/gridNarinio.csv`
(109 747 puntos, EPSG:3857). Marker `acceptance`; se ejecuta aparte con
`python -m pytest -q -m acceptance tests/test_acceptance_pipeline_nodes.py`.

Las capturas se escriben en `docs/capturas_sprint5/` y dependen del estado que deja la primera prueba
(orden de fichero). Todo host externo se aborta en el navegador (Google Maps se simula con gmaps_stub).
"""
import json
import threading
from pathlib import Path

import pytest
from werkzeug.serving import make_server

from gmaps_stub import GMAPS_STUB
from helpers import GRID_CSV, _headers, make_project, upload_and_map, upload_grid_csv, upload_shape, wait_job
from test_e2e_pipeline import CHROME, _only_local, browser  # noqa: F401  (navegador compartido)
from test_e2e_pipeline_s5 import _LINK_MID_SCREEN, _first_link, _screen
from test_routes_pipeline import REG, reg_graph

pytestmark = pytest.mark.acceptance

CAPTURAS = Path(__file__).resolve().parents[2] / "docs" / "capturas_sprint5"
ORDER = ["fuente", "variables", "nulos", "atipicos", "escalador", "particion", "estimador", "evaluacion",
         "kriging", "publicacion"]
JOB_KEYS = {"particion", "estimador", "busqueda", "kriging"}
RESULT_KEYS = {"fuente", "variables", "estimador", "evaluacion", "kriging", "publicacion"}
N_GRID = 109747


def _with_publication(graph: dict) -> dict:
    """Añade el nodo Publicación conectado a la salida del Kriging (sección 9.4)."""
    g = dict(graph, nodes=list(graph["nodes"]), links=list(graph["links"]))
    kriging = next(n["id"] for n in g["nodes"] if n["type"] == "landsat/kriging")
    pub_id = max(n["id"] for n in g["nodes"]) + 1
    g["nodes"].append({"id": pub_id, "type": "landsat/publicacion", "pos": [0, 0],
                       "properties": {"titulo": "Mapa de Nariño", "descripcion": "", "fuente": "predicted",
                                      "permitir_prediccion_publica": False, "mantener_url": True, "forma": "pin",
                                      "tamano": 22, "opacidad": 1.0, "borde": True, "color": ""}})
    g["links"].append([9999, kriging, 0, pub_id, 0, "mapa"])
    return g


def _grid_bounds_4326() -> dict:
    """Límites en grados de la malla (sus columnas lat/lon son X/Y en metros EPSG:3857)."""
    import math
    import pandas as pd
    df = pd.read_csv(GRID_CSV, usecols=["lat", "lon"])
    r = 6378137.0

    def lon(x):
        return x / r * 180 / math.pi

    def lat(y):
        return (2 * math.atan(math.exp(y / r)) - math.pi / 2) * 180 / math.pi

    return {"west": float(lon(df["lat"].min())), "east": float(lon(df["lat"].max())),
            "south": float(lat(df["lon"].min())), "north": float(lat(df["lon"].max()))}


def _nid(graph: dict, key: str) -> int:
    return next(n["id"] for n in graph["nodes"] if n["type"] == "landsat/" + key)


@pytest.fixture(scope="module")
def acc(module_app, module_admin):
    """Proyecto de regresión con el dataset real, shape y la malla completa de Nariño."""
    c = module_admin
    pid = make_project(c, REG, "Aceptación pipeline por nodos")
    upload_and_map(c, pid)
    upload_shape(c, pid)
    upload_grid_csv(c, pid, GRID_CSV, x_col="lat", y_col="lon", epsg=3857)
    return {"app": module_app, "client": c, "pid": pid, "graph": _with_publication(reg_graph())}


@pytest.fixture(scope="module")
def acc_live(acc):
    """Servidor en vivo para las capturas (127.0.0.1)."""
    if not CHROME.exists():
        pytest.skip("Chrome no disponible en " + str(CHROME))
    server = make_server("127.0.0.1", 0, acc["app"], threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield {"base": f"http://127.0.0.1:{server.server_port}", "pid": acc["pid"],
           "token": acc["client"].get_cookie("access_token").value}
    server.shutdown()


def _version(c, pid: int) -> int:
    return c.get(f"/projects/{pid}/pipeline/graph").get_json()["version"]


def test_acceptance_pipeline_nodes(acc):
    """Ejecuta cada nodo por separado en orden hasta la publicación; cada resultado debe estar disponible."""
    c, pid, app, graph = acc["client"], acc["pid"], acc["app"], acc["graph"]
    put = c.put(f"/projects/{pid}/pipeline/graph", json={"graph": graph, "version": _version(c, pid)},
                headers=_headers(c))
    assert put.status_code == 200, put.get_json()
    for key in ORDER:
        nid = _nid(graph, key)
        r = c.post(f"/projects/{pid}/pipeline/nodes/{nid}/run",
                   json={"graph": graph, "version": _version(c, pid)}, headers=_headers(c))
        if key in JOB_KEYS:
            assert r.status_code == 202, (key, r.get_json())
            status, log = wait_job(app, r.get_json()["job_id"], timeout=900)
            assert status == "done", (key, log)
        else:
            assert r.status_code == 200, (key, r.get_json())
            assert r.get_json()["summary"], key
        if key in RESULT_KEYS:
            res = c.get(f"/projects/{pid}/pipeline/nodes/{nid}/results").get_json()
            assert res["ok"] and res["available"] and res["kind"] == key, (key, res)
            assert res["status"] == "done" and res["stale"] is False, (key, res)
    pub = c.get(f"/projects/{pid}/pipeline/nodes/{_nid(graph, 'publicacion')}/results").get_json()
    slug = pub["refs"]["slug"]
    assert slug
    assert c.get(f"/p/{slug}/meta.json").status_code == 200


def _page_open(browser, live, path, height=864):
    """Contexto con el stub de Google Maps y solo host local (la página de datos usa el mapa)."""
    context = browser.new_context(viewport={"width": 1536, "height": height})
    context.route("**/*", _only_local)
    context.add_init_script(GMAPS_STUB)
    context.add_cookies([{"name": "access_token", "value": live["token"], "url": live["base"]}])
    page = context.new_page()
    errors = []
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("dialog", lambda d: d.accept())
    page.goto(live["base"] + path, wait_until="domcontentloaded")
    return context, page, errors


def test_acceptance_capturas_sprint5(acc, acc_live, browser):
    """Capturas de la sección 15 (B6); cada una se lee después para comprobar que se ve bien."""
    CAPTURAS.mkdir(parents=True, exist_ok=True)
    pid = acc_live["pid"]
    shots = []

    # 1. Editor con iconos y paleta.
    context, page, errors = _page_open(browser, acc_live, f"/projects/{pid}/pipeline")
    try:
        page.wait_for_function("() => document.getElementById('pl-version').textContent.length > 0", timeout=30000)
        page.wait_for_timeout(600)
        path = CAPTURAS / "01_editor_iconos_paleta.png"
        page.screenshot(path=str(path))
        shots.append(path)
        assert errors == [], errors

        # 3. Menú de desconexión sobre un arco.
        link = _first_link(page)
        point = _screen(page, _LINK_MID_SCREEN, link)
        page.mouse.click(point["x"], point["y"], button="right")
        page.locator(".litecontextmenu .litemenu-entry", has_text="Desconectar").first.wait_for(timeout=5000)
        page.wait_for_timeout(300)
        path = CAPTURAS / "03_menu_desconexion_arco.png"
        page.screenshot(path=str(path), clip={"x": max(point["x"] - 260, 0), "y": max(point["y"] - 170, 0),
                                               "width": 520, "height": 340})
        shots.append(path)
        page.keyboard.press("Escape")
    finally:
        context.close()

    # 2. Modal de resultados de un estimador.
    context, page, errors = _page_open(browser, acc_live, f"/projects/{pid}/pipeline", height=1280)
    try:
        page.wait_for_function("() => document.getElementById('pl-version').textContent.length > 0", timeout=30000)
        est = page.evaluate("() => { const n = PagePipeline.state.graph._nodes.find(x => x.type === 'landsat/estimador'); return n ? n.id : null; }")
        page.click(f"#pl-props [data-node='{est}'] .pl-prop-head")
        page.locator(f"#pl-props [data-node='{est}'] .pl-node-results").click()
        page.wait_for_selector("#pl-results-modal.show", timeout=15000)
        page.wait_for_selector("#pl-results-body .highcharts-container", timeout=30000)
        page.wait_for_timeout(800)
        path = CAPTURAS / "02_modal_resultados_estimador.png"
        page.locator("#pl-results-modal .modal-dialog").screenshot(path=str(path))
        shots.append(path)
        assert errors == [], errors
    finally:
        context.close()

    # 4. Malla completa de Nariño en el mapa de Datos.
    context, page, errors = _page_open(browser, acc_live, f"/projects/{pid}/datos")
    try:
        page.click("#tab-mapa")
        page.wait_for_function("() => window.__gmStub && window.__gmStub.maps.length > 0", timeout=30000)
        page.check("#map-grid")
        page.wait_for_function(
            f"() => {{ const l = Maps.registry(window.__gmStub.maps[0]).layers; return l.length > 0 && l[0].count() === {N_GRID}; }}",
            timeout=180000)
        page.evaluate(f"() => window.__gmStub.maps[0].fitBounds({json.dumps(_grid_bounds_4326())})")
        page.wait_for_timeout(800)
        path = CAPTURAS / "04_malla_completa_narino.png"
        page.locator("#map-data").screenshot(path=str(path))
        shots.append(path)

        # 5. Mapa en pantalla completa.
        page.click("#map-data-fs .fs-btn")
        page.wait_for_timeout(600)
        path = CAPTURAS / "05_mapa_pantalla_completa.png"
        page.screenshot(path=str(path))
        shots.append(path)
        page.click("#map-data-fs .fs-btn")
        assert errors == [], errors
    finally:
        context.close()

    assert all(p.exists() and p.stat().st_size > 0 for p in shots), shots
    assert len(shots) == 5, shots
