"""Sprint 11: catálogo gestionable, paginación en servidor, CSV de irradiancia, menú y validación con dos entradas."""
import io
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from app.distributed import csv_input
from app.extensions import db
from app.models import Job, SatelliteScene, SatProvider
from app.satellite.catalog import PROVIDERS, SEED, KEY_MAX, seed_entry
from app.satellite.providers import Provider, find_asset
from app.services import pipeline_graph as pg
from test_satellite import _headers, make_project


def _scenes(app, pid, n, satellite="landsat7", product="landsat-c2-l2"):
    with app.app_context():
        for i in range(n):
            db.session.add(SatelliteScene(project_id=pid, satellite=satellite, product=product, provider="planetary",
                                          collection=product, item_id=f"{satellite}-{i:03d}", status="done",
                                          acquired_at=datetime(2020, 1, 1 + i % 28), folder="x"))
        db.session.commit()


# ------------------------------------------------------------------ base por defecto y CRUD
def test_base_por_defecto_coherente():
    assert set(SEED) == set(PROVIDERS) and sum(len(v) for v in SEED.values()) >= 50
    for prov, products in SEED.items():
        assert len({p["key"] for p in products}) == len(products)
        for p in products:
            keys = [b[0] for b in p["bands"]]
            assert len(p["key"]) <= KEY_MAX["product"] and len(p["collection"]) <= 60
            assert len(set(keys)) == len(keys) and p["default_bands"] and set(p["default_bands"]) <= set(keys), p["key"]
            assert p["satellites"] and all(len(s["key"]) <= KEY_MAX["satellite"] for s in p["satellites"])
    assert seed_entry("landsat7", "landsat-c2-l2", "planetary")["satellite"]["platforms"] == ["landsat-7"]


def _tree(admin, pid):
    return {p["key"]: p for p in admin.get(f"/projects/{pid}/satelital/catalogo").get_json()["providers"]}


def test_catalogo_agregar_editar_eliminar_y_restaurar(admin, app):
    pid = make_project(admin)
    url, h = f"/projects/{pid}/satelital/catalogo", _headers(admin)
    assert set(_tree(admin, pid)) == set(PROVIDERS)
    r = admin.post(url + "/provider", headers=h, json={"key": "mio", "label": "Mi servicio", "auth": "none",
                                                       "stac_url": "https://stac.example.org/search"})
    assert r.status_code == 200, r.get_json()
    prov = r.get_json()["id"]
    r = admin.post(url + "/product", headers=h, json={"parent_id": prov, "key": "refl", "label": "Reflectancia",
                                                      "collection": "c1", "bands": "*red = Rojo\nnir"})
    prod = r.get_json()["id"]
    r = admin.post(url + "/satellite", headers=h, json={"parent_id": prod, "key": "sat1", "label": "Sat 1", "platforms": "a, b"})
    assert r.status_code == 200
    p = _tree(admin, pid)["mio"]["products"][0]
    assert p["bands"] == [["red", "Rojo"], ["nir", "nir"]] and p["default_bands"] == ["red"]
    assert p["satellites"][0]["platforms"] == ["a", "b"]
    r = admin.put(f"{url}/product/{prod}", headers=h, json={"label": "Otro", "collection": "c2", "bands": "red", "key": "x"})
    p = _tree(admin, pid)["mio"]["products"][0]
    assert (p["label"], p["collection"], p["key"]) == ("Otro", "c2", "refl")          # la clave no cambia
    assert admin.delete(f"{url}/provider/{prov}", headers=h).status_code == 200
    assert "mio" not in _tree(admin, pid)
    # borrar de la base y restaurar, sin pisar lo editado
    tree = _tree(admin, pid)
    edited = tree["planetary"]["products"][0]
    admin.put(f"{url}/product/{edited['id']}", headers=h, json={**edited, "label": "Editado"})
    admin.delete(f"{url}/provider/{tree['copernicus']['id']}", headers=h)
    assert admin.post(url + "/restaurar", headers=h, json={}).get_json()["added"] > 4
    tree = _tree(admin, pid)
    assert "copernicus" in tree and tree["planetary"]["products"][0]["label"] == "Editado"


@pytest.mark.parametrize("body, text", [
    ({"key": "a b", "label": "x", "stac_url": "https://a.org/s"}, "Clave"),
    ({"key": "../x", "label": "x", "stac_url": "https://a.org/s"}, "Clave"),
    ({"key": "planetary", "label": "x", "stac_url": "https://a.org/s"}, "ya existe"),
    ({"key": "n", "label": "x", "stac_url": "http://a.org/s"}, "https"),
    ({"key": "n", "label": "x", "stac_url": "https://127.0.0.1/s"}, "dominio público"),
    ({"key": "n", "label": "x", "stac_url": "https://ladron.org/s", "auth": "earthdata"}, "solo se admite con el servidor"),
])
def test_catalogo_rechaza_datos_invalidos(admin, body, text):
    pid = make_project(admin)
    r = admin.post(f"/projects/{pid}/satelital/catalogo/provider", headers=_headers(admin), json=body)
    assert r.status_code == 400 and text in r.get_json()["error"], r.get_json()


def test_restaurar_no_se_repite_al_arrancar(app):
    from app.satellite.catalog import seed_catalog
    with app.app_context():
        db.session.delete(db.session.query(SatProvider).filter_by(key="copernicus").one())
        db.session.commit()
        assert seed_catalog(db.session) == 0          # lo que el usuario borró no vuelve solo
        assert db.session.query(SatProvider).filter_by(key="copernicus").count() == 0


def test_bandas_con_clave_variable_y_hdf():
    assets = {"s3_1": {"href": "s3://x/a.hdf"}, "2020041195147": {"href": "https://x/MOD09A1.hdf"},
              "ECOv002_LST": {"href": "https://x/e_LST.tif"}}
    assert find_asset(assets, "hdf")["href"].startswith("https://") and find_asset(assets, "LST")["href"].endswith("_LST.tif")
    assert find_asset(assets, "QC") is None


# ------------------------------------------------------------------ paginación
def test_escenas_paginadas_por_satelite(admin, app):
    pid = make_project(admin)
    _scenes(app, pid, 33)
    _scenes(app, pid, 4, "modis", "modis-09A1-061")
    for base in (f"/projects/{pid}/satelital/escenas", f"/projects/{pid}/reflectancia/escenas"):
        a = admin.get(base).get_json()
        assert a["meta"] == {"page": 1, "pages": 3, "per_page": 15, "total": 37, "first": 1, "last": 15}
        assert {g["key"]: g["n"] for g in a["groups"]} == {"landsat7": 33, "modis": 4} and len(a["scenes"]) == 15
        seen = [s["id"] for p in (1, 2, 3) for s in admin.get(f"{base}?satellite=landsat7&page={p}").get_json()["scenes"]]
        assert len(seen) == len(set(seen)) == 33
        last = admin.get(f"{base}?satellite=modis&page=99").get_json()
        assert last["meta"]["page"] == 1 and len(last["scenes"]) == 4


def test_trabajos_paginados_en_todos_los_modulos(admin, app):
    pid = make_project(admin)
    kinds = {"satellite_download": "satelital", "reflectance": "reflectancia", "distributed": "distribuido",
             "harmonize": "armonizacion", "validation": "validacion"}
    from app.blueprints import distributed, harmonize, reflectance, satellite, validation
    real = {m.JOB_KIND: m.bp.url_prefix.rsplit("/", 1)[1] for m in (satellite, reflectance, distributed, harmonize, validation)}
    assert len(real) == len(kinds)
    with app.app_context():
        for k in real:
            for i in range(10):
                db.session.add(Job(project_id=pid, kind=k, status="error" if i else "done", params_json="{}"))
        db.session.commit()
    for k, path in real.items():
        a = admin.get(f"/projects/{pid}/{path}/status").get_json()
        b = admin.get(f"/projects/{pid}/{path}/status?jobs_page=2").get_json()
        assert (len(a["jobs"]), len(b["jobs"]), a["jobs_meta"]["total"]) == (8, 2, 10), path
        assert a["last_done"] == b["last_done"] == b["jobs"][-1]["id"]      # aunque no esté en la página visible


def test_ids_procesables_incluyen_otras_paginas(admin, app):
    pid = make_project(admin)
    _scenes(app, pid, 20)                                  # sin archivos: ninguna se puede procesar
    assert admin.get(f"/projects/{pid}/reflectancia/escenas/ids").get_json()["ids"] == []
    with app.app_context():
        import json
        from app.reflectance.preprocess import recipe_for
        need = recipe_for("landsat7", "landsat-c2-l2").required
        for s in db.session.query(SatelliteScene).filter_by(project_id=pid):
            s.assets_json = json.dumps({a: {"path": "x"} for a in need})
        db.session.commit()
    assert len(admin.get(f"/projects/{pid}/reflectancia/escenas/ids?satellite=landsat7&pending=1").get_json()["ids"]) == 20


# ------------------------------------------------------------------ páginas
def test_menu_modulos_primero_y_piezas_nuevas(admin):
    pid = make_project(admin)
    html = admin.get(f"/projects/{pid}/satelital").get_data(as_text=True)
    nav = html[html.index('class="navbar-nav'):]
    order = [nav.index(x) for x in ("Módulos", "Satélite</a>", "Reflectancia</a>", "Distribuido</a>", "Armonización</a>", "Proyectos</a>")]
    assert order == sorted(order)
    assert html.index('id="sat-provider"') < html.index('id="sat-product"') < html.index('id="sat-satellite"')
    assert 'id="sat-shape-form"' in html and 'id="cat-modal"' in html          # sin shape: se solicita
    dist = admin.get(f"/projects/{pid}/distribuido").get_data(as_text=True)
    assert 'id="dp-columns"' in dist and 'id="dp-csv-file"' in dist
    val = admin.get(f"/projects/{pid}/validacion").get_data(as_text=True)
    assert 'id="vl-model"' in val and "Entrada 2" in val


# ------------------------------------------------------------------ irradiancia desde CSV
def _stations(n=30, seed=1):
    rng = np.random.default_rng(seed)
    return pd.DataFrame({"longitud": rng.uniform(-78, -77, n), "latitud": rng.uniform(1, 2, n), "irradiancia": rng.uniform(190, 240, n)})


def test_csv_irradiancia_carga_valida_y_quita(admin):
    pid = make_project(admin)
    url, h = f"/projects/{pid}/distribuido/irradiancia", _headers(admin)

    def send(df, **form):
        data = {"file": (io.BytesIO(df.to_csv(index=False).encode()), "est.csv"), **form}
        return admin.post(url, data=data, headers=h, content_type="multipart/form-data")

    r = send(_stations()).get_json()
    m = r["irradiance"]
    assert (m["n"], m["x_col"], m["y_col"], m["value_col"], m["epsg"]) == (30, "longitud", "latitud", "irradiancia", 4326)
    assert admin.get(f"/projects/{pid}/distribuido/status").get_json()["irradiance"]["archivo"] == "est.csv"
    assert "al menos 10" in send(_stations(5)).get_json()["error"]
    assert "no existe" in send(_stations(), value_col="zzz").get_json()["error"]
    bad = _stations()
    bad.loc[0, "irradiancia"] = -5
    assert "negativa" in send(bad).get_json()["error"]
    admin.delete(url, headers=h)
    assert admin.get(f"/projects/{pid}/distribuido/status").get_json()["irradiance"] is None


def test_estaciones_van_a_su_celda_y_se_promedian():
    px, py = [a.ravel() for a in np.meshgrid(np.arange(5) * 450.0, np.arange(4) * 450.0)]
    st = pd.DataFrame({"x": [10, -20, 450 + 224, 9000], "y": [5, 200, 224, 0], "value": [100.0, 200.0, 300.0, 1.0]})
    out, outside, merged = csv_input.snap(st, px, py, 450)
    got = {(r.x, r.y): r.value for r in out.itertuples()}
    assert got == {(0.0, 0.0): 150.0, (450.0, 0.0): 300.0} and (outside, merged) == (1, 1)


# ------------------------------------------------------------------ nodo Validación
def test_nodo_validacion_en_catalogo():
    from test_pipeline_compile import CTX_CLF, CTX_OK
    t = {x["key"]: x for x in pg.catalog("regresion", CTX_OK)["types"]}["validacion"]
    assert [i["name"] if isinstance(i, dict) else i[0] for i in t["inputs"]] == ["modelo", "dataset"]
    assert t["side"] and t["available"] and not t["outputs"]
    assert {x["key"]: x for x in pg.catalog("clasificacion", CTX_CLF)["types"]}["validacion"]["available"] is False


@pytest.mark.parametrize("text, out", [("5, 10;20", [5, 10, 20]), ("", []), ("10 10", [10])])
def test_bloques_texto(text, out):
    assert pg.parse_blocks(text) == out


@pytest.mark.parametrize("text", ["a", "0.1", "1,2,3,4,5,6,7,8,9"])
def test_bloques_invalidos(text):
    with pytest.raises(ValueError):
        pg.parse_blocks(text)
