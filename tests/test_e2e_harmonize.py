"""Sprint 10: página de armonización en el navegador (Playwright + Chrome). Une las características de las imágenes de
Landsat 7 y MODIS, sin datasets previos, y después repite con una variable objetivo.

Por defecto usa dos escenas simuladas. Con HZ_E2E_LANDSAT y HZ_E2E_MODIS (carpetas con una subcarpeta por escena y las
bandas en .tif) usa imágenes reales. La irradiancia es siempre sintética. CAPTURAS=1 guarda las capturas en
docs/capturas_sprint10/. Marker `e2e`."""
import json
import os
import threading
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from werkzeug.serving import make_server

from gmaps_stub import CHROME_ARGS
from helpers import make_project, upload_and_map, upload_shape
from test_harmonize import add_scenes, make_scenes

pytestmark = [pytest.mark.e2e]
CHROME = Path(os.environ.get("CHROME_PATH", "/usr/bin/google-chrome"))
CAPTURAS = Path(__file__).resolve().parents[1] / "docs" / "capturas_sprint10"
REAL = {"landsat7": os.environ.get("HZ_E2E_LANDSAT"), "modis": os.environ.get("HZ_E2E_MODIS")}
sync_api = pytest.importorskip("playwright.sync_api")


def _captura(page, nombre):
    if os.environ.get("CAPTURAS") == "1":
        CAPTURAS.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(CAPTURAS / nombre), full_page=True)


def _add_real(app, pid):
    from app.extensions import db
    from app.harmonize.images import PRODUCTS
    from app.models import SatelliteScene
    with app.app_context():
        for sat, root in REAL.items():
            for d in sorted(p for p in Path(root).iterdir() if p.is_dir()):
                date = (datetime.strptime(d.name.split("_")[3], "%Y%m%d") if sat == "landsat7"
                        else datetime.strptime(d.name.split(".")[1][1:], "%Y%j"))
                db.session.add(SatelliteScene(
                    project_id=pid, satellite=sat, product=PRODUCTS[sat], provider="planetary", status="done",
                    collection=PRODUCTS[sat], item_id=d.name, acquired_at=date,
                    assets_json=json.dumps({p.stem: {"path": p.as_posix(), "bytes": 1} for p in d.glob("*.tif")})))
        db.session.commit()


@pytest.fixture(scope="module")
def live(module_app, module_admin, tmp_path_factory):
    if not CHROME.exists():
        pytest.skip("Chrome no disponible en " + str(CHROME))
    tmp = tmp_path_factory.mktemp("escenas")
    pid = make_project(module_admin, "regresion", "Características de Landsat y MODIS")
    upload_shape(module_admin, pid)
    scenes, (cx, cy) = make_scenes(tmp)
    if all(REAL.values()):
        _add_real(module_app, pid)
        cx, cy = -8_590_000, 130_000                                 # zona que cubre la órbita 009 de Landsat
    else:
        add_scenes(module_app, pid, scenes)
    rng = np.random.default_rng(1)
    stations = tmp / "estaciones_IRRADIANCIA_SINTETICA.csv"
    pd.DataFrame({"x": cx + rng.uniform(-22_000, 22_000, 400), "y": cy + rng.uniform(-22_000, 22_000, 400),
                  "value": rng.normal(200, 15, 400), "altura": 1.0}).to_csv(stations, index=False)
    server = make_server("127.0.0.1", 0, module_app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield {"base": f"http://127.0.0.1:{server.server_port}", "pid": pid, "admin": module_admin, "stations": stations,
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
        pg.js_errors = []
        pg.on("pageerror", lambda e: pg.js_errors.append(str(e)))
        pg.goto(f"{live['base']}/projects/{live['pid']}/armonizacion")
        pg.wait_for_selector("#hz-iref option", state="attached")
        yield pg
        browser.close()


def test_formulario_parte_de_las_imagenes(page):
    assert page.locator("#nav-modules a.dropdown-item.active", has_text="Armonización").count() == 1
    assert page.is_checked("#hz-src-img") and not page.is_visible("#hz-ref") and page.is_enabled("#hz-run")
    assert page.input_value("#hz-iref") == "landsat7" and page.input_value("#hz-iother") == "modis"
    assert page.input_value("#hz-combine") == "conjunto" and page.input_value("#hz-target") == ""
    _captura(page, "01_metodo_y_formulario.png")
    page.check("#hz-src-ds")                                          # sin datasets, esa vía se bloquea y lo explica
    assert page.is_visible("#hz-ref") and not page.is_enabled("#hz-run") and "dos datasets" in page.inner_text("#hz-need")
    page.check("#hz-src-img")
    assert page.is_enabled("#hz-run")


def test_unir_caracteristicas_de_las_imagenes(page):
    page.click("#hz-run")
    page.wait_for_selector("#hz-body:not(.d-none) #hz-table tbody tr", timeout=300_000)
    page.wait_for_selector("#hz-chart-map svg .highcharts-point", timeout=30_000)
    verdict = page.inner_text("#hz-verdict")
    assert "14 bandas" in verdict and "concuerdan en 6 de 6" in verdict and "Solo lleva características" in verdict
    assert page.locator("#hz-table tbody tr").count() == 6
    assert "band1 ↔ band3" in page.inner_text("#hz-table tr[data-banda='azul']")
    for chart, least in (("#hz-chart-rmse", 12), ("#hz-chart-bias", 12), ("#hz-chart-scatter", 100)):
        assert page.locator(chart + " svg .highcharts-point").count() >= least
    page.wait_for_timeout(5000)                                       # que se cierre el aviso flotante
    _captura(page, "02_caracteristicas_de_las_imagenes.png")


def test_descarga(page):
    with page.expect_download() as dl:
        page.click("#hz-dl-ds")
    head = Path(dl.value.path()).read_text(encoding="utf-8").splitlines()[0].split(",")
    assert head == ["latitude", "longitude"] + [f"{s}_band{i}" for s in ("landsat7", "modis") for i in range(1, 8)]


def test_con_variable_objetivo_hasta_preparacion(page, live):
    upload_and_map(live["admin"], live["pid"], live["stations"], x_col="x", y_col="y", feature_cols=["x", "y", "altura"])
    page.reload()
    page.wait_for_selector("#hz-target option:nth-child(2)", state="attached")
    page.select_option("#hz-target", index=1)
    page.click("#hz-run")
    page.wait_for_function("document.querySelector('#hz-verdict').textContent.includes('SINTÉTICA')", timeout=300_000)
    assert "celdas con estación tienen imagen" in page.inner_text("#hz-verdict")
    page.wait_for_timeout(5000)
    _captura(page, "03_con_variable_objetivo.png")
    assert page.js_errors == []
    page.click("text=Ir a Preparación")
    page.wait_for_load_state("domcontentloaded")
    html = page.content()
    assert "/preparacion" in page.url and "landsat7_band6" in html and "modis_band5" in html
    _captura(page, "04_preparacion_con_el_dataset.png")
