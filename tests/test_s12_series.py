"""Sprint 12: serie de escenas. Un servidor HTTP local sirve GeoTIFF con bloques, como los del proveedor real."""
from __future__ import annotations

import json
import re
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import pytest
import requests

from app.distributed.fragment import connect
from app.extensions import db
from app.models import Job
from app.reflectance import pgstore
from app.reflectance import preprocess as pp
from app.series import catalog, cog, job as sjob, scene as sc
from app.series import store as sstore
from helpers import _headers, make_project, upload_shape
from test_reflectance import CLEAR, _square_grid, needs_pg, pg_app  # noqa: F401

CLEAR_QA, CLOUD_QA, SHADOW_QA = 21824, 21824 | 8, 21824 | 16


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    root = tmp_path_factory.mktemp("cog")
    stats = {"fail": 0, "log": []}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            stats["log"].append(self.path)
            if stats["fail"]:
                stats["fail"] -= 1
                self.send_error(503)
                return
            f = root / self.path.split("?")[0].lstrip("/")
            if not f.exists():
                self.send_error(404)
                return
            data = f.read_bytes()
            a, b = map(int, re.match(r"bytes=(\d+)-(\d+)", self.headers["Range"]).groups())
            part = data[a:b + 1]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {a}-{a + len(part) - 1}/{len(data)}")
            self.send_header("Content-Length", str(len(part)))
            self.end_headers()
            self.wfile.write(part)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield root, f"http://127.0.0.1:{srv.server_port}", stats
    srv.shutdown()


def tif(path, arr, nodata=None):
    """340 × 340 km a 500 m, en bloques de 64 y con versiones reducidas."""
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.transform import from_origin

    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(path, "w", driver="GTiff", height=arr.shape[0], width=arr.shape[1], count=1, dtype=arr.dtype,
                       crs="EPSG:32618", transform=from_origin(0, 320000, 500, 500), nodata=nodata, tiled=True, blockxsize=64,
                       blockysize=64, compress="deflate") as ds:
        ds.write(arr, 1)
        ds.build_overviews([2, 4], Resampling.nearest)


def landsat(root, url, item, sensor="landsat8", cloudy=0.0, thermal=True, seed=0):
    rng, size = np.random.default_rng(seed), 680
    qa = np.full((size, size), CLEAR_QA, np.uint16)
    qa[: int(size * cloudy)] = CLOUD_QA
    qa[-40:] = 1
    tif(root / item / "qa_pixel.tif", qa)
    assets = {"qa_pixel": f"{url}/{item}/qa_pixel.tif"}
    for col, name in catalog.band_assets(sensor).items():
        if col == "band6" and not thermal:
            continue
        tif(root / item / f"{name}.tif", (CLEAR[col] + rng.integers(-200, 200, (size, size))).astype(np.uint16), nodata=0)
        assets[name] = f"{url}/{item}/{name}.tif"
    return assets


# ------------------------------------------------------------------ lectura
def test_merge_une_rangos_cercanos():
    assert cog.merge([(0, 10), (12, 5), (1000, 5)], gap=5) == [(0, 17), (1000, 5)]
    assert cog.merge([(0, 10), (0, 10), (10, 10)], gap=0, top=15) == [(0, 10), (10, 10)]


@pytest.fixture
def chico(monkeypatch):
    """Los archivos de prueba son pequeños: sin esto la cabecera y la unión de rangos los bajarían enteros."""
    monkeypatch.setattr(cog, "HEAD_BYTES", 16 * 1024)
    monkeypatch.setattr(cog.merge, "__defaults__", (1024, cog.MAX_RANGE))


def test_lee_lo_mismo_que_el_modulo_de_reflectancia(server, chico):
    """Mismos píxeles que warp_to_grid (módulo 2) y solo una parte del archivo."""
    root, url, stats = server
    assets = landsat(root, url, "igual", cloudy=0.0)
    grid = _square_grid(500.0)
    pts, meter = sc.Points(grid), cog.Meter()
    out = sc.read_scene({"sensor": "landsat8", "archivos": assets}, pts, requests.Session(), lambda u: u, meter)
    assert len(out["ids"]) == len(pts) == out["validos"]
    ref = pp.landsat_scale("band4", pp.warp_to_grid(str(root / "igual" / "nir08.tif"), grid)).ravel()[out["ids"]]
    assert np.mean(np.isclose(out["bands"][:, 3], ref)) > 0.98          # el resto: bordes de píxel del redondeo de GDAL
    total = sum(f.stat().st_size for f in (root / "igual").iterdir())
    assert meter.bytes < 0.3 * total and 16 <= meter.requests <= 8 * 10       # una petición por franja, no por bloque


def test_nubes_y_escena_sin_temperatura(server):
    root, url, _ = server
    grid = _square_grid(500.0)
    pts = sc.Points(grid)
    half = landsat(root, url, "media", cloudy=0.5, thermal=False)       # el corte cae dentro del cuadrado
    r = sc.read_scene({"sensor": "landsat8", "archivos": half}, pts, requests.Session(), lambda u: u, cog.Meter())
    assert r["nubosos"] + r["validos"] + r["dudosos"] + r["nulos"] == r["datos"] == len(pts)
    assert np.isnan(r["bands"][:, 5]).all() and not np.isnan(r["bands"][:, [0, 1, 2, 3, 4, 6]]).any()
    meter = cog.Meter()
    full = landsat(root, url, "nube", cloudy=0.94)
    r = sc.read_scene({"sensor": "landsat9", "archivos": full}, pts, requests.Session(), lambda u: u, meter)
    assert r["validos"] == 0 and len(r["ids"]) == 0 and meter.requests <= 4          # no baja las bandas
    with pytest.raises(ValueError, match="nir08"):
        sc.read_scene({"sensor": "landsat8", "archivos": {k: v for k, v in full.items() if k != "nir08"}}, pts, None, None, None)


def test_clases_qa_pixel():
    got = sc.landsat_classes(np.array([CLEAR_QA, CLOUD_QA, SHADOW_QA, CLEAR_QA | 4, CLEAR_QA | 2, CLOUD_QA | 16]))
    assert got.tolist() == [pp.VALID, pp.HOT, pp.AMBIG, pp.AMBIG, pp.AMBIG, pp.HOT]


def test_lectura_reducida(server, chico):
    root, url, _ = server
    assets = landsat(root, url, "reducida")
    pts = sc.Points(_square_grid(500.0))
    a, b = cog.Meter(), cog.Meter()
    for m, mode in ((a, "completa"), (b, "reducida")):
        r = sc.read_scene({"sensor": "landsat8", "archivos": assets}, pts, requests.Session(), lambda u: u, m, mode)
        assert r["validos"] == len(pts)
    assert b.requests <= a.requests          # el ahorro real se mide en el piloto: aquí los archivos son diminutos


def test_reintenta_y_no_muestra_la_url(server):
    root, url, stats = server
    tif(root / "x" / "a.tif", np.ones((128, 128), np.uint16))
    stats["fail"] = 2
    f = cog.RangeFile(requests.Session(), lambda: f"{url}/x/a.tif?sig=SECRETO", cog.Meter(), wait_s=0.01)
    assert f.size == (root / "x" / "a.tif").stat().st_size and f.meter.requests == 3
    with pytest.raises(cog.ReadError) as e:
        cog.RangeFile(requests.Session(), lambda: f"{url}/no.tif?sig=SECRETO", cog.Meter(), wait_s=0.01)
    assert "404" in str(e.value) and "SECRETO" not in str(e.value)
    with pytest.raises(InterruptedError):
        cog.RangeFile(requests.Session(), lambda: url, cog.Meter(), lambda: True)


# ------------------------------------------------------------------ catálogo
BOX = {"type": "Polygon", "coordinates": [[[-80, -1], [-75, -1], [-75, 4], [-80, 4], [-80, -1]]]}


def feature(item, when, cloud, assets, platform="landsat-8"):
    return {"id": item, "collection": "landsat-c2-l2", "geometry": BOX, "assets": {k: {"href": v} for k, v in assets.items()},
            "properties": {"datetime": f"{when}T15:00:00Z", "platform": platform, "eo:cloud_cover": cloud, "landsat:wrs_path": "010",
                           "landsat:wrs_row": "059", "landsat:collection_category": "T1"}}


def modis(item, when):
    return {"id": item, "collection": "modis-09A1-061", "geometry": BOX, "assets": {},
            "properties": {"datetime": None, "start_datetime": f"{when}T00:00:00Z"}}


class FakeProvider:
    stac_url = "stac"

    def __init__(self, feats):
        self.feats, self.bodies = feats, []

    def _request_json(self, method, url, body):
        self.bodies.append(body)
        fs = [f for f in self.feats if f["collection"] == body["collections"][0]]
        k = int(url.split("#")[1]) if "#" in url else 0
        return {"features": fs[k:k + 2], "links": [{"rel": "next", "href": f"stac#{k + 2}", "method": "POST", "body": body}] if k + 2 < len(fs) else []}

    def _next_link(self, data, body):
        ln = next(iter(data["links"]), None)
        return (ln["href"], "POST", ln["body"]) if ln else (None, None, None)

    def signed_request(self, href, coll):
        return href, {}


def test_catalogo_pagina_filtra_y_descarta_reprocesados(narino_poly):
    p = FakeProvider([feature("a", "2021-01-05", 10, {}), feature("b", "2021-02-05", 90, {}, "landsat-5"), feature("c", "2020-03-05", 5, {}, "landsat-7"),
                      modis("MOD09A1.A2019361.h10v08.061.1", "2019-12-27"), modis("MYD09A1.A2021009.h10v08.061.1", "2021-01-09"),
                      modis("MYD09A1.A2021009.h10v08.061.2", "2021-01-09")])
    got = catalog.find(p, narino_poly, list(catalog.SENSORS), "2020-01-01", "2025-12-31")
    assert [(s["item_id"], s["sensor"]) for s in got] == [("c", "landsat7"), ("a", "landsat8"), ("MYD09A1.A2021009.h10v08.061.2", "aqua")]
    assert got[1]["cobertura"] == 100 and got[2]["nubes"] is None and got[2]["tesela"] == "h10v08"
    assert len(p.bodies) == 4


def test_piloto_repartido():
    assert catalog.spread(list(range(10)), 3) == [1, 4, 8] and catalog.spread([1, 2], 5) == [1, 2] and catalog.spread([1, 2], 0) == []


# ------------------------------------------------------------------ PostgreSQL
class FakeStore:
    def __init__(self, cancel_after=None):
        self.log, self.cancel_after, self.calls = [], cancel_after, 0

    def append_log(self, j, m):
        self.log.append(m)

    def progress(self, *a):
        self.calls += 1

    def update(self, *a, **k):
        pass

    def is_cancel_requested(self, j):
        return self.cancel_after is not None and self.calls > self.cancel_after


@pytest.fixture
def series(pg_app, make_user, server):  # noqa: F811
    from conftest import claims_of, login

    make_user()
    c = pg_app.test_client()
    login(c)
    c.claims = claims_of(c)
    c.csrf = c.claims["csrf"]
    pid = make_project(c, name="Serie")
    upload_shape(c, pid)
    root, url, stats = server
    feats = [feature(f"L{i}", f"202{i}-02-10", 10 * i, landsat(root, url, f"L{i}", cloudy=0.3 * i, seed=i)) for i in range(3)]
    feats.append(feature("nublada", "2022-05-01", 95, {}))
    feats.append(feature("rota", "2023-05-01", 50, {"qa_pixel": f"{url}/no.tif", **{a: f"{url}/no.tif" for a in catalog.band_assets("landsat8").values()}}))
    provider = FakeProvider(feats)
    flt = {"pid": pid, "d0": "2020-01-01", "d1": "2025-12-31", "sensors": ["landsat8"], "cloud": 60.0, "cover": 2.0, "lectura": "completa"}
    cfg = pgstore.pg_config(pg_app.config)

    def go(action="completa", store=None, **over):
        ctx = {"config": cfg, "project_id": pid, "filtro": {**flt, **over}, "accion": action, "res_m": 5000,
               "projects_dir": str(pg_app.config["PROJECTS_DIR"])}
        with pg_app.app_context():
            return sjob.run_series_job(db.session, store or FakeStore(), 1, ctx, provider, requests.Session())

    return {"go": go, "cfg": cfg, "pid": pid, "c": c, "app": pg_app, "flt": flt, "provider": provider}


@pytest.fixture(autouse=True)
def rapido(monkeypatch):
    init = cog.RangeFile.__init__
    monkeypatch.setattr(cog.RangeFile, "__init__", lambda self, *a, **k: init(self, *a, **{**k, "wait_s": 0.01}))
    monkeypatch.setattr(sjob, "MIN_FREE_GB", 0.01)


@needs_pg
def test_carga_completa_reanudable_y_sin_duplicados(series):
    store = FakeStore()
    r = series["go"](store=store)
    assert (r["escenas"], r["errores"], r["nuevas"]) == (3, 1, 5), store.log
    with connect(series["cfg"], "landsat7") as conn:
        rows = conn.execute("SELECT count(*), count(DISTINCT (escena_id, punto_id)) FROM reflectancia_escena").fetchone()
        assert rows[0] == rows[1] == r["filas"] > 0
        assert conn.execute("SELECT estado FROM escena WHERE item_id = 'nublada'").fetchone()[0] == "catalogada"
        err = conn.execute("SELECT estado, error FROM escena WHERE item_id = 'rota'").fetchone()
        assert err[0] == "error" and "404" in err[1]
        anual = conn.execute("SELECT sum(n_datos), count(DISTINCT anio) FROM serie_anual").fetchone()
        assert anual == (r["filas"], 3) and conn.execute("SELECT count(*) FROM reflectancia").fetchone()[0] == 0
        x = conn.execute("SELECT r.band4, r.band6 FROM reflectancia_escena r LIMIT 1").fetchone()
        assert 0.2 < x[0] < 0.4 and 290 < x[1] < 300
    again = series["go"]()
    assert again["escenas"] == 0 and again["nuevas"] == 0 and again["errores"] == 1           # solo reintenta la que falló
    st = sstore.state(series["cfg"], series["flt"])
    s = st["sensores"][0]
    assert (s["catalogo"], s["elegidas"], s["cargadas"], s["pendientes"]) == (5, 4, 3, 1) and s["filas"] == r["filas"]
    assert s["falta_bytes"] == pytest.approx(r["bytes"] / 3) and s["falta_disco"] > 0 and len(st["meses"]) == 3


@needs_pg
def test_cancelar_conserva_lo_terminado_y_el_piloto_cuenta_lo_cargado(series, monkeypatch):
    with pytest.raises(sjob.SeriesCancelled):
        series["go"](store=FakeStore(cancel_after=5))
    with connect(series["cfg"], "landsat7") as conn:
        done = conn.execute("SELECT count(*) FROM escena WHERE estado = 'cargada'").fetchone()[0]
        assert 0 < done < 3
    monkeypatch.setitem(sjob.PILOT, "landsat8", 2)
    r = series["go"]("piloto")
    assert r["escenas"] + r["vacias"] + r["errores"] == 2 - done
    otra = {**series["flt"], "lectura": "reducida"}                        # cambiar de lectura deja todo pendiente
    row = sstore.state(series["cfg"], otra)["sensores"][0]
    assert row["cargadas"] == 0 and row["pendientes"] == 4 and "bytes_escena" not in row
    monkeypatch.setitem(sjob.PILOT, "landsat8", 1)
    assert series["go"]("piloto", lectura="reducida")["escenas"] <= 1
    with connect(series["cfg"], "landsat7") as conn:
        assert conn.execute("SELECT count(*) - count(DISTINCT (escena_id, punto_id)) FROM reflectancia_escena").fetchone()[0] == 0
    monkeypatch.setattr(sjob, "MIN_FREE_GB", 10 ** 9)
    with pytest.raises(ValueError, match="GB libres"):
        series["go"]()


@needs_pg
def test_malla_distinta_se_rechaza(series):
    series["go"]("catalogo")
    with connect(series["cfg"], "landsat7") as conn:
        conn.execute("UPDATE serie_malla SET huella = 'otra'")
    with pytest.raises(ValueError, match="malla del proyecto cambió"):
        series["go"]("catalogo")


@needs_pg
def test_rutas_de_la_serie(series, monkeypatch):
    c, base = series["c"], f"/projects/{series['pid']}/escenas"
    post = lambda **b: c.post(base + "/run", json=b, headers=_headers(c))          # noqa: E731
    assert "Serie de escenas" in c.get(base).get_data(as_text=True)
    r = post(accion="completa", confirmar=True)
    assert r.status_code == 400 and "piloto" in r.json["error"]
    for body, msg in (({"accion": "x"}, "Acción"), ({"accion": "piloto", "sensors": []}, "sensor"), ({"accion": "piloto", "d0": "ayer"}, "AAAA"),
                      ({"accion": "piloto", "d0": "2025-01-01", "d1": "2020-01-01"}, "posterior"), ({"accion": "piloto", "cloud": 200}, "Nubes"),
                      ({"accion": "piloto", "lectura": "x"}, "lectura")):
        r = post(**body)
        assert r.status_code == 400 and msg in r.json["error"], body
    series["go"]()
    r = post(accion="completa", sensors=["landsat8"])
    assert r.status_code == 400 and "Confirme" in r.json["error"]
    sent = {}
    from app.blueprints import series as bp

    monkeypatch.setattr(bp.series_runner, "submit", lambda fn, jid, ctx: sent.update(ctx))
    assert post(accion="completa", sensors=["landsat8"], confirmar=True).status_code == 202 and sent["filtro"]["sensors"] == ["landsat8"]
    with series["app"].app_context():
        assert "PG_" not in db.session.query(Job).filter_by(kind="series").one().params_json       # sin credenciales en la base
    assert post(accion="piloto").status_code == 409
    st = c.get(base + "/resumen?cloud=100&sensors=landsat8").json["state"]
    assert st["sensores"][0]["elegidas"] == 5
    rows = c.get(base + "/lista?sensor=landsat8&estado=cargada").json
    assert len(rows["escenas"]) == 3 and rows["meta"]["total"] == 3
    csv = c.get(base + "/promedio.csv?sensor=landsat8&d0=2020-01-01&d1=2021-12-31").get_data(as_text=True).splitlines()
    assert csv[0].startswith("x,y,band1") and len(csv) > 100
    assert c.get(base + "/promedio.csv?sensor=aqua").status_code in (400, 404)
    assert c.get(base + "/promedio.csv?sensor=landsat8&d0=2024-01-01").status_code == 404
    assert json.dumps(st) and date.fromisoformat(st["sensores"][0]["desde"])


@needs_pg
def test_distribuido_desde_la_serie(series):
    """Módulo 3 con la serie de escenas: R1 coincide con el promedio directo y R3 queda como dataset."""
    from helpers import wait_job

    series["go"]()
    c, url = series["c"], f"/projects/{series['pid']}/distribuido"
    assert 'value="serie:landsat8"' in c.get(url).get_data(as_text=True)
    bad = c.post(url + "/run", json={"satellite": "serie:x"}, headers=_headers(c))
    assert bad.status_code == 400
    r = c.post(url + "/run", json={"satellite": "serie:landsat8", "processes": 2, "stations": 60, "date_to": "2021-12-31"}, headers=_headers(c))
    assert r.status_code == 202, r.json
    status, log = wait_job(series["app"], r.json["job_id"])
    assert status == "done" and "sensor landsat8" in log and "coinciden" in log and "r3_serie_landsat8" in log, log


def test_pagina_sin_postgresql(admin, app):
    app.config.update(PG_HOST="", PG_USER="")
    pid = make_project(admin, name="Sin PG")
    html = admin.get(f"/projects/{pid}/escenas").get_data(as_text=True)
    assert "PG_HOST" in html and "shape activo" in html
