"""Sprint 6 (módulo 1): página de descarga satelital en el navegador.

Playwright + Chrome contra un servidor werkzeug en vivo. El navegador solo habla con 127.0.0.1.
Del lado del servidor, el catálogo STAC es falso (sin red) salvo con SAT_E2E_REAL=1, que usa Planetary
Computer y descarga 1 banda MODIS pequeña. CAPTURAS=1 guarda las capturas en docs/capturas_sprint6/.
Marker `e2e`; se omite si falta Playwright o Chrome (CHROME_PATH).
"""
import os
import threading
import time
from pathlib import Path

import pytest
from werkzeug.serving import make_server

from gmaps_stub import CHROME_ARGS
from helpers import make_project, upload_shape

pytestmark = pytest.mark.e2e
CHROME = Path(os.environ.get("CHROME_PATH", "/usr/bin/google-chrome"))
REAL = os.environ.get("SAT_E2E_REAL") == "1"
CAPTURAS = Path(__file__).resolve().parents[1] / "docs" / "capturas_sprint6"
BAND = "sur_refl_state_500m"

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


@pytest.fixture(scope="module")
def live(module_app, module_admin):
    if not CHROME.exists():
        pytest.skip("Chrome no disponible en " + str(CHROME))
    mp = pytest.MonkeyPatch()
    if not REAL:
        from test_satellite import FakeHTTP, _feature
        from app.satellite import providers as prov

        feats = [_feature(f"MOD09A1.A20200{d}.h10v08", cloud=None, bands=(BAND, "sur_refl_b01"),
                          dt=f"2020-01-{d}T00:00:00Z", collection="modis-09A1-061") for d in ("01", "09")]
        http = FakeHTTP(features=feats, page2=[], delay=0.05)
        mp.setattr(prov, "http_session", lambda *a, **k: http)
    pid = make_project(module_admin, "regresion", "Descarga satelital en navegador")
    upload_shape(module_admin, pid)
    server = make_server("127.0.0.1", 0, module_app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield {"base": f"http://127.0.0.1:{server.server_port}", "pid": pid,
           "token": module_admin.get_cookie("access_token").value}
    server.shutdown()
    mp.undo()


@pytest.fixture(scope="module")
def page(live):
    with sync_api.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=str(CHROME), args=CHROME_ARGS)
        ctx = browser.new_context(viewport={"width": 1400, "height": 900}, locale="es-CO")
        ctx.add_cookies([{"name": "access_token", "value": live["token"], "url": live["base"]}])
        ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith("http://127.0.0.1:") else r.abort())
        pg = ctx.new_page()
        pg.goto(f"{live['base']}/projects/{live['pid']}/satelital")
        pg.wait_for_selector("#sat-bands .chip")
        yield pg
        browser.close()


def _form_modis(page):
    page.select_option("#sat-provider", "planetary")
    page.select_option("#sat-product", "modis-09A1-061")
    page.select_option("#sat-satellite", "modis")
    page.click("#sat-bands-none")
    page.check(f'#sat-bands input[value="{BAND}"]')
    page.fill("#sat-from", "2020-01-01")
    page.fill("#sat-to", "2020-01-10")
    page.fill("#sat-max", "1" if REAL else "2")


def test_formulario_y_catalogo(page):
    assert page.locator("#nav-modules a.dropdown-item.active", has_text="Satélite").count() == 1
    for k in ("w", "s", "e", "n"):                       # bbox tomado del shape de Nariño
        assert page.input_value(f"#sat-bbox-{k}") != ""
    values = lambda sel: page.eval_on_selector_all(sel + " option", "o => o.map(x => x.value)")
    page.select_option("#sat-provider", "planetary")
    page.select_option("#sat-product", "landsat-c2-l2")
    assert values("#sat-satellite") == ["landsat7", "landsat5", "landsat4"]      # depende del producto
    assert page.locator("#sat-bands input:checked").count() == 8
    assert "temperatura superficial" in page.inner_text("#sat-bands").lower()
    planetary = values("#sat-product")
    page.select_option("#sat-provider", "earthsearch")                            # y el producto, del proveedor
    assert values("#sat-product") and values("#sat-product") != planetary
    assert page.locator('#sat-provider option[value="earthdata"]').is_disabled()  # sin credenciales en .env
    assert "EARTHDATA_TOKEN" in page.inner_text("#sat-provider")
    page.select_option("#sat-provider", "planetary")
    page.select_option("#sat-product", "modis-11A2-061")
    assert "temperatura superficial" in page.inner_text("#sat-bands").lower()
    page.select_option("#sat-product", "sentinel-2-l2a")
    page.select_option("#sat-satellite", "sentinel2")
    assert page.locator("#sat-bands input:checked").count() == 7
    _captura(page, "01_formulario.png")


def test_vista_previa_no_lanza_trabajos(page):
    _form_modis(page)
    page.click("#sat-preview")
    page.wait_for_selector("#sat-preview-out table tbody tr", timeout=60_000)
    assert "escena(s)" in page.inner_text("#sat-preview-out")
    assert BAND in page.inner_text("#sat-preview-out table")
    assert "Aún no hay descargas" in page.inner_text("#sat-jobs")
    _captura(page, "02_vista_previa.png")


def _espera_estado(page, fila, texto, timeout=120):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if texto.lower() in page.inner_text(f'#sat-jobs tr[data-job="{fila}"]').lower():  # badge en mayúsculas (CSS)
            return
        time.sleep(0.5)
    page.click(f'#sat-jobs tr[data-job="{fila}"] summary')
    raise AssertionError(f"La descarga #{fila} no llegó a '{texto}': "
                         f"{page.inner_text(f'#sat-jobs tr[data-job=\"{fila}\"]')}")


def test_descarga_en_segundo_plano_y_reanudar(page):
    _form_modis(page)
    page.click("#form-sat button[type=submit]")
    page.wait_for_selector("#sat-jobs tr[data-job]", timeout=15_000)
    first = page.get_attribute("#sat-jobs tr[data-job]", "data-job")
    _espera_estado(page, first, "terminado")
    page.wait_for_function(f'document.querySelector("#sat-scenes").innerText.includes("{BAND}")', timeout=20_000)
    assert BAND in page.inner_text("#sat-scenes")
    assert "completa" in page.inner_text("#sat-scenes").lower()
    _captura(page, "03_descargas_y_escenas.png")

    page.click(f'#sat-jobs tr[data-job="{first}"] button[title^="Relanzar"]')
    page.wait_for_function(f'document.querySelector("#sat-jobs tr[data-job]").dataset.job !== "{first}"',
                           timeout=15_000)
    second = page.get_attribute("#sat-jobs tr[data-job]", "data-job")
    _espera_estado(page, second, "terminado")
    assert "ya estaban" in page.inner_text(f'#sat-jobs tr[data-job="{second}"]')


def test_submenu_y_tooltips(page):
    page.click("#nav-modules > a")
    items = page.locator("#nav-modules .dropdown-item").all_inner_texts()
    assert [t.strip() for t in items] == ["Satélite", "Reflectancia", "Serie de escenas", "Distribuido", "Armonización", "Kernels"]
    assert "Módulos" in page.locator(".navbar-nav > li").first.inner_text()
    _captura11(page, "01_submenu_modulos.png", full=False)
    page.keyboard.press("Escape")
    assert len(page.get_attribute("#sat-cloud", "title")) > 15
    page.hover('label[for="sat-cloud"] + .help-tip')
    page.wait_for_selector(".tooltip.show", timeout=5_000)
    assert len(page.inner_text(".tooltip.show")) > 15
    page.mouse.move(5, 5)


def test_escenas_por_satelite_paginadas(page, live, module_app):
    from datetime import datetime

    from app.extensions import db
    from app.models import SatelliteScene
    with module_app.app_context():
        for i in range(32):
            db.session.add(SatelliteScene(project_id=live["pid"], satellite="landsat7", product="landsat-c2-l2", provider="planetary",
                                          collection="landsat-c2-l2", item_id=f"LE07_PRUEBA_{i:02d}", status="done", cloud_cover=10.0,
                                          acquired_at=datetime(2002, 10, 1 + i % 28), folder="x"))
        db.session.commit()
    page.reload()
    page.locator("#sat-scene-tabs button, #sat-scene-tabs a").filter(has_text="Landsat 7").click()
    page.wait_for_function('document.querySelectorAll("#sat-scenes tr").length === 15 && !document.querySelector("#sat-scenes").innerText.includes("MOD09A1")')
    page.click('#sat-scenes-pager [data-pager="last"]')
    page.wait_for_function('document.querySelectorAll("#sat-scenes tr").length === 2')
    page.locator("#sat-scenes").scroll_into_view_if_needed()
    _captura11(page, "02_escenas_por_satelite.png")


def test_gestionar_listas(page):
    page.click("#cat-open")
    page.wait_for_selector("#cat-modal.show")
    page.click('[data-cat-level="provider"] [data-cat-act="add"]')
    page.fill("#cat-key", "prueba")
    page.fill("#cat-label", "Proveedor de prueba")
    page.fill("#cat-url", "https://stac.example.org/search")
    page.click("#cat-save")
    item = page.locator("#cat-list-provider").get_by_text("Proveedor de prueba")
    item.wait_for()
    assert page.locator('#sat-provider option[value="prueba"]').count() == 1      # el formulario se actualiza
    item.click()
    page.click('[data-cat-level="product"] [data-cat-act="add"]')
    page.fill("#cat-key", "p1")
    page.fill("#cat-label", "Producto uno")
    page.fill("#cat-collection", "col-1")
    page.fill("#cat-bands", "*red = Rojo\nnir = Infrarrojo")
    _captura11(page, "03_gestionar_listas.png", full=False)
    page.click("#cat-save")
    page.locator("#cat-list-product").get_by_text("Producto uno").wait_for()
    page.locator("#cat-list-provider").get_by_text("Proveedor de prueba").click()
    page.click('[data-cat-level="provider"] [data-cat-act="edit"]')
    page.fill("#cat-label", "Proveedor editado")
    page.click("#cat-save")
    page.locator("#cat-list-provider").get_by_text("Proveedor editado").click()
    page.click('[data-cat-level="provider"] [data-cat-act="delete"]')
    page.click("#cat-delete")
    page.wait_for_function('!document.querySelector("#cat-list-provider").innerText.includes("Proveedor editado")')
    assert page.locator('#sat-provider option[value="prueba"]').count() == 0
    page.click("#cat-modal .modal-footer [data-bs-dismiss]")
    page.wait_for_selector("#cat-modal", state="hidden")


def test_sin_area_se_solicita_el_shape(page, live, module_admin):
    from helpers import NARINO_DIR
    pid = make_project(module_admin, "regresion", "Proyecto sin área")
    page.goto(f"{live['base']}/projects/{pid}/satelital")
    page.wait_for_selector("#sat-shape-form")
    assert page.input_value("#sat-bbox-w") == ""
    _captura11(page, "04_solicita_shape.png", full=False)
    page.set_input_files("#sat-shape-files", [str(NARINO_DIR / f"narino_3857.{e}") for e in ("shp", "shx", "dbf", "prj")])
    page.click("#sat-shape-send")
    page.wait_for_function('document.querySelector("#sat-bbox-w") && document.querySelector("#sat-bbox-w").value !== ""', timeout=30_000)
