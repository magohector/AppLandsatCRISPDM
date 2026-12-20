"""Sprint 8 (módulo 3): página de procesamiento distribuido en el navegador (Playwright + Chrome, PostgreSQL de pruebas).

La reflectancia de partida:
- con RF_E2E_DATA, la produce el módulo 2 con las escenas reales de esa carpeta (malla de 450 m);
- si no, se siembra la reflectancia sintética de test_distributed.seed_reflectance.

CAPTURAS=1 guarda las capturas en docs/capturas_sprint8/. Marker `e2e`.
"""
import os
import threading
import uuid
from pathlib import Path

import pytest
from werkzeug.serving import make_server

from gmaps_stub import CHROME_ARGS
from helpers import _headers, make_project, upload_shape, wait_job
from test_distributed import seed_reflectance
from test_e2e_reflectance import REAL_DIR, _real_scenes
from test_reflectance import PG_TEST, drop_dbs, needs_pg

pytestmark = [pytest.mark.e2e, needs_pg]
CHROME = Path(os.environ.get("CHROME_PATH", "/usr/bin/google-chrome"))
CAPTURAS = Path(__file__).resolve().parents[1] / "docs" / "capturas_sprint8"

sync_api = pytest.importorskip("playwright.sync_api")


def _captura(page, nombre):
    if os.environ.get("CAPTURAS") == "1":
        CAPTURAS.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(CAPTURAS / nombre), full_page=True)


def _captura11(page, nombre, full=True):
    if os.environ.get("CAPTURAS") == "1":
        d = Path(__file__).resolve().parents[1] / "docs" / "capturas_sprint11"
        d.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(d / nombre), full_page=full)


def _reflectance_from_module2(app, admin, pid):
    import json

    from app.extensions import db
    from app.models import SatelliteScene

    with app.app_context():
        for s in _real_scenes():
            db.session.add(SatelliteScene(
                project_id=pid, satellite=s["satellite"], product=s["product"], provider="planetary",
                collection=s["product"], item_id=s["item_id"], platform=s["satellite"], acquired_at=s["acquired_at"],
                cloud_cover=s["cloud"], status="done",
                assets_json=json.dumps({k: {"path": v, "bytes": 1} for k, v in s["files"].items()})))
        db.session.commit()
        ids = [s.id for s in db.session.query(SatelliteScene).filter_by(project_id=pid)]
    admin.post(f"/projects/{pid}/reflectancia/init-db", json={}, headers=_headers(admin))
    job = admin.post(f"/projects/{pid}/reflectancia/run", json={"scene_ids": ids, "period": "auto"},
                     headers=_headers(admin)).get_json()["job_id"]
    status, log = wait_job(app, job, timeout=900)
    assert status == "done", log


@pytest.fixture(scope="module")
def live(module_app, module_admin):
    if not CHROME.exists():
        pytest.skip("Chrome no disponible en " + str(CHROME))
    suffix = uuid.uuid4().hex[:8]
    cfg = {"PG_HOST": PG_TEST["HOST"], "PG_PORT": int(PG_TEST["PORT"] or 5432), "PG_USER": PG_TEST["USER"],
           "PG_PASSWORD": PG_TEST["PASSWORD"] or "", "PG_ADMIN_DB": "postgres",
           "PG_DB_LANDSAT": f"e2e_landsat_{suffix}", "PG_DB_MODIS": f"e2e_modis_{suffix}",
           "RF_GRID_M": 450.0 if REAL_DIR else 5000.0}
    module_app.config.update(cfg)
    pid = make_project(module_admin, "regresion", "Distribuido en navegador")
    upload_shape(module_admin, pid)
    if REAL_DIR:
        _reflectance_from_module2(module_app, module_admin, pid)
    else:
        seed_reflectance(cfg, pid)
    server = make_server("127.0.0.1", 0, module_app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield {"base": f"http://127.0.0.1:{server.server_port}", "pid": pid,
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
        pg.goto(f"{live['base']}/projects/{live['pid']}/distribuido")
        pg.wait_for_selector("#dp-profile table")
        yield pg
        browser.close()


def test_metodologia_y_perfil(page):
    assert page.locator("#nav-modules a.dropdown-item.active", has_text="Distribuido").count() == 1
    flow = page.inner_text("#dp-flow")
    for paso in ("A = reflectance", "Ec. 28", "Ec. 29", "Ec. 30", "Ec. 26", "R3 = R1 ⋈ R2"):
        assert paso in flow
    assert "SINTÉTICA" in page.inner_text("#dp-synthetic")
    perfil = page.inner_text("#dp-profile")
    assert "max_connections" in perfil and "núcleos lógicos" in perfil and "se medirán: 1, 2" in perfil
    _captura(page, "01_metodologia_y_perfil.png")


def test_corrida_auto_mide_y_registra_r3(page, live):
    page.select_option("#dp-procs", "auto")
    page.fill("#dp-reps", "2")
    page.click("#dp-run")
    page.wait_for_selector("#dp-runs tr[data-run] .badge.bg-success", timeout=600_000)
    page.wait_for_selector("#dp-chart svg .highcharts-series", timeout=20_000)
    row = page.inner_text("#dp-runs tr[data-run]")
    assert "ec. 30 = ec. 25" in row.lower() and "terminada · sintética" in row     # la insignia va en mayúsculas
    page.click("#dp-jobs tr[data-job] details summary")
    log = page.inner_text("#dp-jobs tr[data-job] pre")
    assert "Procesos elegidos" in log and "Dataset «r3_landsat7_corrida" in log
    _captura(page, "02_corrida_y_medicion.png")

    page.goto(f"{live['base']}/projects/{live['pid']}/datos")
    assert "IRRADIANCIA_SINTETICA" in page.content()
    _captura(page, "03_dataset_r3_en_datos.png")
    page.goto(f"{live['base']}/projects/{live['pid']}/distribuido")
    page.wait_for_selector("#dp-runs tr[data-run]")


def test_descarga_r3(page):
    with page.expect_download() as dl:
        page.click("#dp-runs tr[data-run] a")
    first = Path(dl.value.path()).read_text(encoding="utf-8").splitlines()[0]
    assert first == "latitude,longitude,band1,band2,band3,band4,band5,band6,band7,value,irradiancia_sintetica"


def test_csv_de_irradiancia_y_grafica_de_la_corrida_elegida(page, live, module_app, tmp_path):
    """Irradiancia desde un CSV sobre la misma reflectancia, y cambio de corrida en la gráfica."""
    from sqlalchemy import text

    from app.reflectance import pgstore
    with module_app.app_context(), pgstore.engine(module_app.config, "landsat7").connect() as con:
        pts = con.execute(text("SELECT DISTINCT x_3857, y_3857 FROM reflectancia ORDER BY 1, 2")).fetchall()
    step = max(1, len(pts) // 40)
    csv = tmp_path / "estaciones.csv"
    csv.write_text("este,norte,irradiancia\n" + "\n".join(f"{x},{y},{200 + i % 40}" for i, (x, y) in enumerate(pts[::step])), encoding="utf-8")
    page.check("#dp-src-csv")
    page.set_input_files("#dp-csv-file", str(csv))
    page.wait_for_function('document.querySelector("#dp-csv-x").options.length === 4')
    page.select_option("#dp-csv-x", "este")
    page.select_option("#dp-csv-y", "norte")
    page.select_option("#dp-csv-epsg", "3857")
    page.click("#dp-csv-send")
    page.wait_for_function('document.querySelector("#dp-csv-info").innerText.includes("estaciones.csv")')
    page.select_option("#dp-procs", "2")
    page.click("#dp-run")
    page.wait_for_function('document.querySelectorAll("#dp-runs tr[data-run]").length === 2 && '
                           '[...document.querySelectorAll("#dp-runs tr[data-run]")].every(r => r.innerText.toLowerCase().includes("terminada"))',
                           timeout=300_000)
    rows = page.locator("#dp-runs tr[data-run]")
    assert "medida" in rows.nth(0).inner_text().lower() and "sintética" in rows.nth(1).inner_text().lower()
    for i in (1, 0):
        rows.nth(i).locator("td").nth(3).click()
        rid = rows.nth(i).get_attribute("data-run")
        page.wait_for_function(f'document.querySelector("#dp-chart-stages").textContent.includes("Corrida {rid} ")')
        assert rows.nth(i).locator("input[type=radio]").is_checked()
    assert page.locator("#dp-columns").is_visible()
    _captura11(page, "05_distribuido_csv_y_corridas.png")
