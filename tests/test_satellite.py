"""Módulo 1: descarga de imágenes satelitales. Sin red: un servidor STAC/blob falso reemplaza a requests."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from app.extensions import db
from app.jobs.runner import JobRunner
from app.models import Job, SatelliteScene
from app.satellite import providers as prov
from app.satellite import resources
from app.satellite.providers import Provider, ProviderError
from helpers import _headers, make_project, wait_job

BBOX = [-79.1, 0.35, -76.8, 2.7]
SEARCH = prov.STAC_URLS["planetary"]


class FakeResponse:
    def __init__(self, status=200, payload=None, content=b"", delay=0.0):
        self.status_code = status
        self._payload = payload
        self.content = content
        self.delay = delay
        self.headers = {"Content-Length": str(len(content))} if content else {}
        self.text = json.dumps(payload) if payload is not None else content.decode("latin-1")

    def json(self):
        return self._payload

    def iter_content(self, size):
        step = max(1, len(self.content) // 8)
        for i in range(0, len(self.content), step):
            if self.delay:
                time.sleep(self.delay)
            yield self.content[i:i + step]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _feature(item_id, cloud=10.0, bands=("red", "nir08", "qa_pixel"), dt="2020-01-05T15:00:00Z", collection="landsat-c2-l2"):
    props = {"datetime": dt, "platform": "landsat-7"}
    if cloud is not None:
        props["eo:cloud_cover"] = cloud
    return {"id": item_id, "collection": collection, "bbox": BBOX, "properties": props,
            "assets": {b: {"href": f"https://acct.blob.core.windows.net/c/{item_id}/{b}.TIF"} for b in bands}}


class FakeHTTP:
    """Catálogo STAC con 2 páginas + firma SAS + archivos. Registra las peticiones."""

    def __init__(self, features=None, page2=None, fail_bands=(), delay=0.0, content=b"x" * 4096):
        self.features = features if features is not None else [_feature("E1"), _feature("E2", cloud=95.0)]
        self.page2 = page2 if page2 is not None else [_feature("E3")]
        self.fail_bands = set(fail_bands)
        self.delay = delay
        self.content = content
        self.calls = []
        self.lock = threading.Lock()

    def post(self, url, json=None, data=None, headers=None, timeout=None):
        with self.lock:
            self.calls.append(("POST", url, json, headers))
        if url == SEARCH:
            if json.get("token") == "p2":
                return FakeResponse(payload={"features": self.page2, "links": []})
            return FakeResponse(payload={"features": self.features, "links": [
                {"rel": "next", "href": SEARCH, "method": "POST", "body": {**json, "token": "p2"}}]})
        return FakeResponse(404, payload={"error": "no"})

    def get(self, url, headers=None, stream=False, timeout=None):
        with self.lock:
            self.calls.append(("GET", url, None, headers))
        if "/sas/v1/token/" in url:
            return FakeResponse(payload={"token": "st=1&sig=abc", "msft:expiry": "2099-01-01T00:00:00Z"})
        band = url.split("?")[0].rsplit("/", 1)[-1].split(".")[0]
        if band in self.fail_bands:
            return FakeResponse(404, content=b"no existe")
        return FakeResponse(content=self.content, delay=self.delay)


@pytest.fixture
def fake_http(monkeypatch):
    holder = {"http": FakeHTTP()}
    monkeypatch.setattr(prov, "http_session", lambda *a, **k: holder["http"])
    return holder


def _form(**kw):
    body = {"satellite": "landsat7", "product": "landsat-c2-l2", "provider": "planetary",
            "date_from": "2020-01-01", "date_to": "2020-01-31", "max_cloud": 50, "max_scenes": 10,
            "bands": ["red", "nir08"], "bbox": BBOX}
    body.update(kw)
    return body


# ---------------------------------------------------------------- proveedor y catálogo
def test_busqueda_pagina_filtra_nubes_y_bandas():
    http = FakeHTTP()
    p = Provider("planetary", {}, session=http)
    scenes = p.search("landsat7", "landsat-c2-l2", BBOX, "2020-01-01", "2020-01-31", 50, ["red", "nir08"], 10)
    assert [s.item_id for s in scenes] == ["E1", "E3"]          # E2 (95 % nubes) fuera; E3 de la página 2
    assert all(set(s.assets) == {"red", "nir08"} for s in scenes)
    body = http.calls[0][2]
    assert body["collections"] == ["landsat-c2-l2"]
    assert set(body["query"]["platform"]["in"]) == {"landsat-7", "LANDSAT-7", "Landsat-7"}   # el catálogo mezcla formas
    assert body["query"]["eo:cloud_cover"] == {"lte": 50.0}
    assert body["datetime"] == "2020-01-01T00:00:00Z/2020-01-31T23:59:59Z"


def test_busqueda_respeta_limite():
    p = Provider("planetary", {}, session=FakeHTTP())
    assert len(p.search("landsat7", "landsat-c2-l2", BBOX, "2020-01-01", "2020-01-31", None, ["red"], 1)) == 1


def test_modis_sin_nubosidad_se_conserva_y_no_se_filtra_en_servidor():
    feats = [_feature("M1", cloud=None, bands=("sur_refl_b01",), collection="modis-09A1-061")]
    http = FakeHTTP(features=feats, page2=[])
    p = Provider("planetary", {}, session=http)
    scenes = p.search("modis", "modis-09A1-061", BBOX, "2020-01-01", "2020-01-31", 20, ["sur_refl_b01"], 5)
    assert [s.item_id for s in scenes] == ["M1"]
    assert "query" not in http.calls[0][2]


def test_fechas_invalidas():
    p = Provider("planetary", {}, session=FakeHTTP())
    with pytest.raises(ProviderError):
        p.search("landsat7", "landsat-c2-l2", BBOX, "2020-02-01", "2020-01-01", None, ["red"], 5)
    with pytest.raises(ProviderError):
        p.search("landsat7", "landsat-c2-l2", BBOX, "01/01/2020", "2020-01-31", None, ["red"], 5)


def test_firma_planetary_por_cuenta_y_contenedor_y_cacheada():
    http = FakeHTTP()
    p = Provider("planetary", {}, session=http)
    u1, _ = p.signed_request("https://acct.blob.core.windows.net/c/a.TIF", "landsat-c2-l2")
    u2, _ = p.signed_request("https://acct.blob.core.windows.net/c/b.TIF", "landsat-c2-l2")
    assert u1.endswith("?st=1&sig=abc") and u2.endswith("?st=1&sig=abc")
    tokens = [c[1] for c in http.calls if "/sas/v1/token/" in c[1]]
    assert tokens == ["https://planetarycomputer.microsoft.com/api/sas/v1/token/acct/c"]
    # MODIS: el HDF y los COG viven en contenedores distintos -> un token por contenedor (evita HTTP 403)
    p.signed_request("https://modiseuwest.blob.core.windows.net/modis-061-cogs/x.tif", "modis-09A1-061")
    p.signed_request("https://modiseuwest.blob.core.windows.net/modis-061/x.hdf", "modis-09A1-061")
    tokens = [c[1].rsplit("/token/", 1)[1] for c in http.calls if "/sas/v1/token/" in c[1]]
    assert tokens == ["acct/c", "modiseuwest/modis-061-cogs", "modiseuwest/modis-061"]
    assert p.signed_request("https://planetarycomputer.microsoft.com/api/data/v1/x.png", "c")[0].endswith(".png")


def test_nombre_de_archivo_sin_extension_duplicada():
    from app.satellite.download import file_name

    assert file_name("red", "https://a.blob.core.windows.net/c/LE07_SR_B3.TIF") == "red.tif"
    assert file_name("mtl.json", "https://a.blob.core.windows.net/c/LE07_MTL.json") == "mtl.json"
    assert file_name("hdf", "https://a.blob.core.windows.net/c/MOD09A1.hdf") == "hdf.hdf"


def test_credenciales_faltantes_y_bearer():
    with pytest.raises(ProviderError, match="EARTHDATA_TOKEN"):
        Provider("earthdata", {}, session=FakeHTTP())
    with pytest.raises(ProviderError, match="CDSE_USER"):
        Provider("copernicus", {"CDSE_PASSWORD": "x"}, session=FakeHTTP())
    p = Provider("earthdata", {"EARTHDATA_TOKEN": "tok"}, session=FakeHTTP())
    assert p.signed_request("https://data.lpdaac/x.hdf", "MOD09A1_061")[1] == {"Authorization": "Bearer tok"}


# ---------------------------------------------------------------- recursos y concurrencia
def test_descargas_simultaneas_segun_recursos(monkeypatch, tmp_path):
    assert resources.recommended_workers("3", 8, tmp_path)[0] == 3
    monkeypatch.setattr(resources, "_ram_gb", lambda: (8.0, 0.4))      # poca RAM libre -> 1
    assert resources.recommended_workers("auto", 8, tmp_path)[0] == 1
    monkeypatch.setattr(resources, "_ram_gb", lambda: (64.0, 40.0))
    monkeypatch.setattr(resources.os, "cpu_count", lambda: 16)
    n, info = resources.recommended_workers("auto", 4, tmp_path)
    assert n == 4 and info["mode"] == "auto"                              # el tope manda
    monkeypatch.setattr(resources.os, "cpu_count", lambda: 2)
    assert resources.recommended_workers("auto", 4, tmp_path)[0] == 2     # la CPU manda


def _sleeper(job_id, ctx):
    with ctx["lock"]:
        ctx["now"][0] += 1
        ctx["peak"][0] = max(ctx["peak"][0], ctx["now"][0])
    time.sleep(0.3)
    with ctx["lock"]:
        ctx["now"][0] -= 1


def test_runner_limita_trabajos_simultaneos():
    runner = JobRunner()
    runner.configure("thread", 2, "", "")
    ctx = {"lock": threading.Lock(), "now": [0], "peak": [0]}
    futs = [runner.submit(_sleeper, i, ctx) for i in range(5)]
    for f in futs:
        f.result(timeout=10)
    assert ctx["peak"][0] == 2


# ---------------------------------------------------------------- rutas y trabajo completo
def test_pagina_y_menu(admin):
    pid = make_project(admin)
    html = admin.get(f"/projects/{pid}/satelital").get_data(as_text=True)
    assert "Descarga de imágenes satelitales" in html and "Landsat 7" in html
    assert f"/projects/{pid}/satelital" in admin.get(f"/projects/{pid}").get_data(as_text=True)
    st = admin.get(f"/projects/{pid}/satelital/status").get_json()
    assert st["ok"] and st["jobs"] == [] and st["workers"]["workers"] >= 1


def test_vista_previa_no_descarga(admin, fake_http):
    pid = make_project(admin)
    out = admin.post(f"/projects/{pid}/satelital/search", json=_form(), headers=_headers(admin)).get_json()
    assert out["ok"] and out["total"] == 2 and out["files"] == 4
    assert not any(c[0] == "GET" and ".TIF" in c[1] for c in fake_http["http"].calls)


@pytest.mark.parametrize("cambio, mensaje", [
    ({"bbox": None}, "Defina el área"),
    ({"bbox": [1, 2, 0, 3]}, "bbox inválido"),
    ({"date_to": "2019-01-01"}, "anterior"),
    ({"bands": ["no-existe"]}, "al menos una banda"),
    ({"max_cloud": 150}, "entre 0 y 100"),
    ({"provider": "copernicus"}, "no está disponible"),
    ({"satellite": "spot"}, "Elija un satélite"),
])
def test_validacion(admin, cambio, mensaje):
    pid = make_project(admin)
    resp = admin.post(f"/projects/{pid}/satelital/download", json=_form(**cambio), headers=_headers(admin))
    assert resp.status_code == 400 and mensaje in resp.get_json()["error"]


def test_proveedor_sin_credenciales_rechazado(admin):
    pid = make_project(admin)
    body = _form(satellite="modis", product="modis-09A1-061", provider="earthdata", bands=["hdf"])
    resp = admin.post(f"/projects/{pid}/satelital/download", json=body, headers=_headers(admin))
    assert resp.status_code == 400 and "EARTHDATA_TOKEN" in resp.get_json()["error"]


def test_sin_espacio_en_disco(admin, app):
    app.config["SAT_MIN_FREE_GB"] = 1e9
    pid = make_project(admin)
    resp = admin.post(f"/projects/{pid}/satelital/download", json=_form(), headers=_headers(admin))
    assert resp.status_code == 400 and "Espacio libre insuficiente" in resp.get_json()["error"]


def test_descarga_completa_y_reanudacion(admin, app, fake_http):
    app.config["PC_SUBSCRIPTION_KEY"] = "clave-secreta-pc"
    pid = make_project(admin)
    resp = admin.post(f"/projects/{pid}/satelital/download", json=_form(), headers=_headers(admin))
    assert resp.status_code == 202, resp.get_json()
    jid = resp.get_json()["job_id"]
    status, log = wait_job(app, jid, timeout=60)
    assert status == "done", log
    with app.app_context():
        job = db.session.get(Job, jid)
        result = json.loads(job.result_json)
        assert "clave-secreta-pc" not in job.params_json            # credenciales fuera de la base de datos
        scenes = db.session.query(SatelliteScene).filter_by(project_id=pid).all()
        assert sorted(s.item_id for s in scenes) == ["E1", "E3"]
        for s in scenes:
            assert s.status == "done" and set(s.assets) == {"red", "nir08"}
            for a in s.assets.values():
                assert Path(a["path"]).stat().st_size == 4096
    assert result["files_ok"] == 4 and result["files_skipped"] == 0
    root = Path(app.config["PROJECTS_DIR"]) / str(pid) / "satellite"
    assert not list(root.rglob("*.part"))

    again = admin.post(f"/projects/{pid}/satelital/jobs/{jid}/retry", json={}, headers=_headers(admin))
    assert again.status_code == 202
    jid2 = again.get_json()["job_id"]
    assert wait_job(app, jid2, timeout=60)[0] == "done"
    with app.app_context():
        r2 = json.loads(db.session.get(Job, jid2).result_json)
        assert r2["files_ok"] == 0 and r2["files_skipped"] == 4     # reanudar no repite descargas
        assert db.session.query(SatelliteScene).filter_by(project_id=pid).count() == 2


def test_banda_con_error_deja_escena_parcial(admin, app, fake_http):
    fake_http["http"] = FakeHTTP(fail_bands={"nir08"})
    pid = make_project(admin)
    jid = admin.post(f"/projects/{pid}/satelital/download", json=_form(), headers=_headers(admin)).get_json()["job_id"]
    status, log = wait_job(app, jid, timeout=60)
    assert status == "done", log
    with app.app_context():
        result = json.loads(db.session.get(Job, jid).result_json)
        assert result["files_error"] == 2 and result["files_ok"] == 2
        assert {s.status for s in db.session.query(SatelliteScene).filter_by(project_id=pid)} == {"partial"}


def test_cancelar_descarga_en_curso(admin, app, fake_http, monkeypatch):
    from app.satellite import download as dl

    monkeypatch.setattr(dl, "CANCEL_CHECK_S", 0.05)
    fake_http["http"] = FakeHTTP(delay=0.2)
    pid = make_project(admin)
    jid = admin.post(f"/projects/{pid}/satelital/download", json=_form(), headers=_headers(admin)).get_json()["job_id"]
    deadline = time.time() + 20
    while time.time() < deadline:
        with app.app_context():
            if db.session.get(Job, jid).status == "running":
                break
        time.sleep(0.05)
    time.sleep(0.3)
    assert admin.post(f"/api/jobs/{jid}/cancel", headers=_headers(admin)).status_code == 200
    status, _ = wait_job(app, jid, timeout=30)
    assert status == "cancelled"
    root = Path(app.config["PROJECTS_DIR"]) / str(pid) / "satellite"
    assert not list(root.rglob("*.part"))
