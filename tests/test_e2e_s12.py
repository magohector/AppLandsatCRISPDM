"""Sprint 12 en el navegador: Kernels, Modelado (SVM/MLP y búsqueda), nodo del pipeline y Serie de escenas.

CAPTURAS=1 guarda las capturas en docs/capturas_sprint12/. Marker `e2e`."""
import os
import threading
import uuid
from pathlib import Path

import pytest
import requests
from werkzeug.serving import make_server

from app.extensions import db
from app.jobs import tasks
from gmaps_stub import CHROME_ARGS
from helpers import make_project, run_prep, upload_and_map, upload_shape
from test_reflectance import PG_TEST, drop_dbs, needs_pg
from test_s12_series import FakeProvider, feature, landsat, modis, server  # noqa: F401

pytestmark = pytest.mark.e2e
CHROME = Path(os.environ.get("CHROME_PATH", "/usr/bin/google-chrome"))
CAPTURAS = Path(__file__).resolve().parents[1] / "docs" / "capturas_sprint12"
sync_api = pytest.importorskip("playwright.sync_api")


def foto(page, nombre):
    if os.environ.get("CAPTURAS") == "1":
        CAPTURAS.mkdir(parents=True, exist_ok=True)
        page.wait_for_timeout(700)                          # fin de las animaciones
        page.screenshot(path=str(CAPTURAS / nombre), full_page=True)


@pytest.fixture(scope="module")
def live(module_app, module_admin):
    if not CHROME.exists():
        pytest.skip("Chrome no disponible en " + str(CHROME))
    pid = make_project(module_admin, name="Irradiancia de Nariño")
    upload_and_map(module_admin, pid)
    run_prep(module_admin, pid)
    upload_shape(module_admin, pid)
    srv = make_server("127.0.0.1", 0, module_app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield {"base": f"http://127.0.0.1:{srv.server_port}/projects/{pid}", "pid": pid, "token": module_admin.get_cookie("access_token").value}
    srv.shutdown()


@pytest.fixture(scope="module")
def page(live):
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch(executable_path=str(CHROME), args=CHROME_ARGS)
        ctx = b.new_context(viewport={"width": 1400, "height": 900}, locale="es-CO")
        ctx.add_cookies([{"name": "access_token", "value": live["token"], "url": live["base"].split("/projects")[0]}])
        ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith("http://127.0.0.1:") else r.abort())
        pg = ctx.new_page()
        pg.errores = []
        pg.on("pageerror", lambda e: pg.errores.append(str(e)))
        yield pg
        assert pg.errores == []
        b.close()


def listo(page):
    page.wait_for_timeout(600)                              # la página espera antes de pedir el análisis
    page.wait_for_function("!!document.body.dataset.knReady", timeout=30_000)


def test_kernels_componer_y_kkt(page, live):
    page.goto(live["base"] + "/kernels")
    listo(page)
    assert "válido" in page.inner_text("#kn-verdict").lower()
    assert page.locator("#kn-fit svg").count() >= 1 and page.locator("#kn-error.d-none").count() == 1
    foto(page, "01_kernels.png")
    ids = page.eval_on_selector_all("#kn-preset option", "os => os.map(o => [o.value, o.textContent])")
    assert len(ids) > 5
    page.select_option("#kn-data", "lunas")
    page.wait_for_timeout(1500)
    listo(page)
    page.fill("#kn-name", "Mi mezcla")
    page.click("#kn-save button")
    page.wait_for_selector("#kn-specs :text('Mi mezcla')")
    foto(page, "02_kernels_clasificacion.png")


def test_kernel_no_valido_avisa(page, live):
    page.goto(live["base"] + "/kernels")
    listo(page)
    types = page.locator("[id^=kn-type], select[data-help=kn-type]")
    types.first.select_option("sigmoid")
    page.wait_for_function("!document.getElementById('kn-verdict').classList.contains('ok')", timeout=30_000)
    page.wait_for_timeout(800)
    foto(page, "03_kernel_no_valido.png")


def test_modelado_muestra_los_campos_de_cada_algoritmo(page, live):
    page.goto(live["base"] + "/modelado")
    assert page.is_visible("#mm-kernel") and not page.is_visible("#mp-hidden")
    page.select_option("#mm-kernel", "rquadratic")
    assert page.input_value("#mm-coef0") == "1"
    page.select_option("#mm-algorithm", "mlp")
    assert page.is_visible("#mp-hidden") and not page.is_visible("#mm-kernel") and not page.is_visible("#mp-batch_size")
    page.select_option("#mp-solver", "adam")
    assert page.is_visible("#mp-batch_size")
    page.select_option("#mp-solver", "lbfgs")
    foto(page, "04_modelado_mlp.png")
    with page.expect_navigation(timeout=60_000):
        page.click("#form-manual button[type=submit]")
    assert "mlp (32)" in page.content()


def test_busqueda_compara_metodos(page, live):
    page.goto(live["base"] + "/modelado")
    page.click('[data-bs-target="#m-tune"]')
    for m in ("aleatoria", "genetica", "bayesiana"):
        page.check(f"input[name=mt-method][value={m}]")
    page.fill("#mt-trials", "20")
    page.fill("#mt-cv", "3")
    assert "60 evaluaciones" in page.inner_text("#mt-count")
    foto(page, "05_busqueda_formulario.png")
    page.click("#form-tune button[type=submit]")
    page.wait_for_selector("#mt-best .alert-success", timeout=300_000)
    assert page.locator("#mt-summary tbody tr").count() == 3 and page.locator("#mt-curve svg").count() == 1
    foto(page, "06_busqueda_resultados.png")


def test_pipeline_ofrece_mlp_y_optuna(page, live):
    page.goto(live["base"] + "/pipeline")
    page.wait_for_function("window.PipelineNodes !== undefined")
    props = page.evaluate("""() => [PipelineNodes.usages({type: 'landsat/estimador', properties: {algorithm: 'mlp', solver: 'adam'}}, {}),
                              PipelineNodes.usages({type: 'landsat/busqueda', properties: {method: 'genetica', algorithm: 'svm'}}, {})]""")
    assert props == [["mlp", "adam"], ["optuna", "svm"]]
    foto(page, "07_pipeline.png")


@needs_pg
def test_serie_piloto_estima_y_pide_confirmar(page, live, module_app, server, monkeypatch):  # noqa: F811
    suffix = uuid.uuid4().hex[:8]
    cfg = {"PG_HOST": PG_TEST["HOST"], "PG_PORT": int(PG_TEST["PORT"] or 5432), "PG_USER": PG_TEST["USER"], "PG_PASSWORD": PG_TEST["PASSWORD"] or "",
           "PG_ADMIN_DB": "postgres", "PG_DB_LANDSAT": f"e2e_landsat_{suffix}", "PG_DB_MODIS": f"e2e_modis_{suffix}", "RF_GRID_M": 5000.0}
    module_app.config.update(cfg)
    root, url, _ = server
    feats = [feature(f"LC08_{i}", f"202{i}-0{i + 1}-10", 10 * i, landsat(root, url, f"LC08_{i}", cloudy=0.15 * i, seed=i)) for i in range(6)]
    from app.series import job as sjob

    real = sjob.run_series_job
    monkeypatch.setattr(sjob, "run_series_job", lambda s, st, j, ctx: real(s, st, j, ctx, FakeProvider(feats), requests.Session()))
    monkeypatch.setattr(sjob, "MIN_FREE_GB", 0.01)
    assert tasks.task_series and db
    try:
        page.goto(live["base"] + "/escenas")
        assert page.is_disabled("#sr-all")
        for s in ("landsat7", "landsat9", "terra", "aqua"):
            page.uncheck(f"#sr-s-{s}")
        page.click("[data-accion=piloto]")
        page.wait_for_selector("#sr-table tbody tr[data-sensor=landsat8]", timeout=120_000)
        page.wait_for_function("!document.getElementById('sr-all').disabled", timeout=120_000)
        assert "2" == page.inner_text("#sr-table tbody tr[data-sensor=landsat8] td:nth-child(7)")
        foto(page, "08_serie_piloto.png")
        page.click("#sr-all")
        assert "2 escenas" in page.inner_text("#sr-confirm-text")
        page.click("#sr-no")
        assert not page.is_visible("#sr-confirm")
        page.click("#sr-all")
        page.click("#sr-yes")
        page.wait_for_function("document.querySelector('#sr-table tbody tr[data-sensor=landsat8] td:nth-child(7)').textContent === '0'", timeout=120_000)
        page.wait_for_function("document.querySelectorAll('#sr-list tbody tr').length === 6", timeout=30_000)
    finally:
        drop_dbs(cfg)
