"""Sprint 7 (módulo 2): página de composición, preprocesamiento y reflectancia en el navegador.

Usa Playwright y Chrome contra un servidor werkzeug en vivo y un PostgreSQL de pruebas (PG_TEST_*; sin él, se omite).
El shape es el de Nariño.

Escenas:
- Por defecto, tres escenas Landsat 7 sintéticas: dos órbitas de octubre de 2002 (una con nube) y una de noviembre.
  La malla es de 5 km, para que la prueba sea rápida.
- Con RF_E2E_DATA, las escenas reales de esa carpeta (landsat/<escena>/ y modis/<escena>/ con las bandas en .tif) y
  la malla de 450 m del artículo.

CAPTURAS=1 guarda las capturas en docs/capturas_sprint7/. Marker `e2e`.
"""
import json
import os
import time
import threading
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from werkzeug.serving import make_server

from gmaps_stub import CHROME_ARGS
from helpers import make_project, upload_shape
from test_reflectance import PG_TEST, drop_dbs, landsat_scene, needs_pg

pytestmark = [pytest.mark.e2e, needs_pg]
CHROME = Path(os.environ.get("CHROME_PATH", "/usr/bin/google-chrome"))
CAPTURAS = Path(__file__).resolve().parents[1] / "docs" / "capturas_sprint7"
REAL_DIR = Path(os.environ["RF_E2E_DATA"]) if os.environ.get("RF_E2E_DATA") else None

sync_api = pytest.importorskip("playwright.sync_api")


def _captura(page, nombre):
    if os.environ.get("CAPTURAS") == "1":
        CAPTURAS.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(CAPTURAS / nombre), full_page=True)


def _real_scenes() -> list[dict]:
    from app.reflectance.preprocess import recipe_for
    out = []
    for sub, sat, product in (("landsat", "landsat7", "landsat-c2-l2"), ("modis", "modis", "modis-09A1-061")):
        for d in sorted((REAL_DIR / sub).glob("*")):
            files = {p.stem: p.as_posix() for p in d.glob("*.tif")}
            if all(a in files for a in recipe_for(sat, product).required):
                date = (datetime.strptime(d.name.split("_")[3], "%Y%m%d") if sat == "landsat7"
                        else datetime.strptime(d.name.split(".")[1][1:], "%Y%j"))
                out.append(dict(satellite=sat, product=product, item_id=d.name, acquired_at=date, cloud=None, files=files))
    return out


def _synthetic_scenes(tmp: Path) -> list[dict]:
    specs = [("LE07_L2SP_010059_20021005_02_T1", datetime(2002, 10, 5), 1.0, dict(cols=(0, 170))),
             ("LE07_L2SP_009059_20021014_02_T1", datetime(2002, 10, 14), 20.0, dict(cloud=(80, 220, 100, 250))),
             ("LE07_L2SP_009059_20021115_02_T1", datetime(2002, 11, 15), 5.0, {})]
    return [dict(satellite="landsat7", product="landsat-c2-l2", item_id=i, acquired_at=d, cloud=c,
                 files=landsat_scene(tmp / i, **kw)) for i, d, c, kw in specs]


@pytest.fixture(scope="module")
def live(module_app, module_admin, tmp_path_factory):
    if not CHROME.exists():
        pytest.skip("Chrome no disponible en " + str(CHROME))
    from app.extensions import db
    from app.models import SatelliteScene

    suffix = uuid.uuid4().hex[:8]
    cfg = {"PG_HOST": PG_TEST["HOST"], "PG_PORT": int(PG_TEST["PORT"] or 5432), "PG_USER": PG_TEST["USER"],
           "PG_PASSWORD": PG_TEST["PASSWORD"] or "", "PG_ADMIN_DB": "postgres",
           "PG_DB_LANDSAT": f"e2e_landsat_{suffix}", "PG_DB_MODIS": f"e2e_modis_{suffix}",
           "RF_GRID_M": 450.0 if REAL_DIR else 5000.0}
    module_app.config.update(cfg)
    pid = make_project(module_admin, "regresion", "Reflectancia en navegador")
    upload_shape(module_admin, pid)
    scenes = (_real_scenes() if REAL_DIR else []) or _synthetic_scenes(tmp_path_factory.mktemp("escenas"))
    scenes.append(dict(satellite="sentinel2", product="sentinel-2-l2a", item_id="S2A_MSIL2A_20200110_EJEMPLO",
                       acquired_at=datetime(2020, 1, 10), cloud=3.0, files={"B04": "x"}))
    with module_app.app_context():
        for s in scenes:
            db.session.add(SatelliteScene(
                project_id=pid, satellite=s["satellite"], product=s["product"], provider="planetary",
                collection=s["product"], item_id=s["item_id"], platform=s["satellite"], acquired_at=s["acquired_at"],
                cloud_cover=s["cloud"], status="done",
                assets_json=json.dumps({k: {"path": v, "bytes": 1} for k, v in s["files"].items()})))
        db.session.commit()
    server = make_server("127.0.0.1", 0, module_app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield {"base": f"http://127.0.0.1:{server.server_port}", "pid": pid, "n": len(scenes) - 1,
           "token": module_admin.get_cookie("access_token").value}
    server.shutdown()
    drop_dbs(cfg)


@pytest.fixture(scope="module")
def page(live):
    with sync_api.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=str(CHROME), args=CHROME_ARGS)
        ctx = browser.new_context(viewport={"width": 1400, "height": 900}, locale="es-CO", accept_downloads=True)
        ctx.add_cookies([{"name": "access_token", "value": live["token"], "url": live["base"]}])
        ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith("http://127.0.0.1:") else r.abort())
        pg = ctx.new_page()
        pg.goto(f"{live['base']}/projects/{live['pid']}/reflectancia")
        pg.wait_for_selector("#rf-scenes tr td")
        yield pg
        browser.close()


def test_metodologia_bases_y_conjuntos(page, live):
    assert page.locator("#nav-modules a.dropdown-item.active", has_text="Reflectancia").count() == 1
    flow = page.inner_text("#rf-flow")
    for paso in ("Conjunto de imágenes", "Reproject to EPSG:3857", "Clipper", "Convert to DN", "Apply filter",
                 "Remove data null"):
        assert paso in flow
    assert page.inner_text("#rf-pg").count("La base no existe") == 2
    assert page.locator("#rf-scenes input:disabled").count() == 1          # Sentinel-2 no procesable
    page.click("#rf-init")
    page.wait_for_function('document.querySelector("#rf-pg").innerText.includes("Lista")', timeout=30_000)
    page.click("#rf-all")
    page.wait_for_function(f'document.querySelector("#rf-count").textContent === "{live["n"]}"', timeout=10_000)
    page.click("#rf-plan")
    page.wait_for_selector("#rf-plan-out table tbody tr", timeout=15_000)
    if not REAL_DIR:
        assert page.locator("#rf-plan-out tbody tr").count() == 2
        assert "1. LE07_L2SP_010059" in page.inner_text("#rf-plan-out")    # menos nubes primero
    _captura(page, "01_metodologia_y_conjuntos.png")


def _espera(page, fila, texto, timeout=600):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if texto.lower() in page.inner_text(f'#rf-jobs tr[data-job="{fila}"]').lower():
            return
        time.sleep(0.5)
    page.click(f'#rf-jobs tr[data-job="{fila}"] summary')
    raise AssertionError(page.inner_text(f'#rf-jobs tr[data-job="{fila}"]'))


def test_procesar_y_ver_tabla1_y_figura(page):
    page.click("#rf-run")
    page.wait_for_selector("#rf-jobs tr[data-job]", timeout=15_000)
    job = page.get_attribute("#rf-jobs tr[data-job]", "data-job")
    _espera(page, job, "terminado")
    page.wait_for_selector("#rf-sets .rf-set img", timeout=30_000)
    page.wait_for_function('Array.from(document.querySelectorAll("#rf-sets img")).every(i => i.complete && i.naturalWidth > 0)',
                           timeout=30_000)
    assert page.locator(".rf-t1 tr[data-t1]").count() == 7
    assert "Nubes frías" in page.inner_text("#rf-pg")
    first = page.locator("#rf-sets .rf-set").first
    assert "(a) Conjunto de imágenes" in first.inner_text() and "(b) Recortada y filtrada" in first.inner_text()
    page.click(f'#rf-jobs tr[data-job="{job}"] summary')
    assert "Compuesto" in page.inner_text(f'#rf-jobs tr[data-job="{job}"]')
    page.click("#rf-pending")
    page.wait_for_function('document.querySelector("#rf-count").textContent === "0"', timeout=10_000)   # todas en un conjunto
    _captura(page, "02_tabla1_y_conjuntos.png")


def test_exportar_csv(page, tmp_path):
    page.select_option("#rf-ex-sat", "landsat7")
    if not REAL_DIR:                                                       # periodo por defecto: todo lo guardado
        assert (page.input_value("#rf-ex-from"), page.input_value("#rf-ex-to")) == ("2002-10-05", "2002-11-15")
    with page.expect_download() as d:
        page.click("#form-rf-export button[type=submit]")
    path = tmp_path / d.value.suggested_filename
    d.value.save_as(path)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "x,y,band1,band2,band3,band4,band5,band6,band7,n_datos" and len(lines) > 1
    if not REAL_DIR:                                                       # sin MODIS: aviso, no descarga
        page.select_option("#rf-ex-sat", "modis")
        page.click("#form-rf-export button[type=submit]")
        page.wait_for_selector(".toast-msg.error", timeout=10_000)
        assert "No hay datos" in page.inner_text(".toast-host")
