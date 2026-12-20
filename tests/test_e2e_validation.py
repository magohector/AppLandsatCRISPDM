"""Sprint 9: página de validación en el navegador (Playwright + Chrome). Sube landsat_model.csv y modis_model.csv
(datos reales del TFM), ejecuta el experimento desde la página y revisa tabla, veredicto, gráficos y descarga.
CAPTURAS=1 guarda las capturas en docs/capturas_sprint9/. Marker `e2e`."""
import os
import threading
from pathlib import Path

import pytest
from werkzeug.serving import make_server

from conftest import ROOT
from gmaps_stub import CHROME_ARGS
from helpers import make_project, upload_and_map

pytestmark = [pytest.mark.e2e]
CHROME = Path(os.environ.get("CHROME_PATH", "/usr/bin/google-chrome"))
CAPTURAS = Path(__file__).resolve().parents[1] / "docs" / "capturas_sprint9"
sync_api = pytest.importorskip("playwright.sync_api")


def _captura(page, nombre):
    if os.environ.get("CAPTURAS") == "1":
        CAPTURAS.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(CAPTURAS / nombre), full_page=True)


@pytest.fixture(scope="module")
def live(module_app, module_admin):
    if not CHROME.exists():
        pytest.skip("Chrome no disponible en " + str(CHROME))
    pid = make_project(module_admin, "regresion", "Validación Landsat vs MODIS")
    for n in ("landsat", "modis"):
        upload_and_map(module_admin, pid, ROOT / "Datasets" / f"{n}_model.csv")
    server = make_server("127.0.0.1", 0, module_app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield {"base": f"http://127.0.0.1:{server.server_port}", "pid": pid,
           "token": module_admin.get_cookie("access_token").value}
    server.shutdown()


@pytest.fixture(scope="module")
def page(live):
    with sync_api.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=str(CHROME), args=CHROME_ARGS)
        ctx = browser.new_context(viewport={"width": 1400, "height": 900}, locale="es-CO", accept_downloads=True)
        ctx.add_cookies([{"name": "access_token", "value": live["token"], "url": live["base"]}])
        ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith("http://127.0.0.1:") else r.abort())
        pg = ctx.new_page()
        pg.goto(f"{live['base']}/projects/{live['pid']}/validacion")
        pg.wait_for_selector("#vl-datasets input")
        yield pg
        browser.close()


def test_formulario_y_metodo(page):
    assert page.locator("a.nav-link.active", has_text="Validación").count() == 1
    assert page.locator("#vl-datasets input:checked").count() == 2          # landsat y modis preseleccionados
    assert "Wilcoxon" in page.inner_text("#vl-method")
    assert page.locator("#vl-in-model #vl-model").count() == 1 and page.locator("#vl-in-data #vl-datasets").count() == 1
    _captura(page, "01_metodo_y_formulario.png")


def test_experimento_landsat_vs_modis(page):
    page.click("#vl-run")
    page.wait_for_selector("#vl-body:not(.d-none) #vl-table tbody tr", timeout=300_000)
    page.wait_for_selector("#vl-chart-folds svg .highcharts-point", timeout=30_000)
    verdict = page.inner_text("#vl-verdict")
    assert "landsat" in verdict and "significativa" in verdict and "subestima" in verdict
    assert page.locator("#vl-table tbody tr").count() == 2 * 6             # 2 fuentes × (aleatoria + 4 + variograma)
    assert "landsat con menor error" in page.inner_text("#vl-pairs")
    for chart in ("#vl-chart-rmse", "#vl-chart-vg", "#vl-chart-scatter"):
        assert page.locator(chart + " svg .highcharts-point").count() >= 5
    _captura(page, "02_resultados_landsat_vs_modis.png")
    page.select_option("#vl-scheme", "aleatoria")
    page.wait_for_timeout(300)
    page.locator("#vl-chart-scatter").scroll_into_view_if_needed()
    _captura(page, "03_particion_aleatoria.png")


def test_descarga_predicciones(page):
    with page.expect_download() as dl:
        page.click("#vl-oof")
    head = Path(dl.value.path()).read_text(encoding="utf-8").splitlines()[0]
    assert head == "fuente,esquema,x,y,observado,predicho,pliegue"
