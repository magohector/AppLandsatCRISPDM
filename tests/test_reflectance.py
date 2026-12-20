"""Módulo 2: composición del conjunto de imágenes, preprocesamiento (Figura 1 del artículo) y reflectancia en
PostgreSQL.

Las pruebas de conversión, filtros, malla, composición e imágenes no necesitan servidor (GeoTIFF sintéticos).
Las de PostgreSQL usan PG_TEST_HOST, PG_TEST_PORT, PG_TEST_USER y PG_TEST_PASSWORD, y se omiten si no existen.
Crean y borran bases con nombres propios de la prueba, así que nunca tocan PG_DB_LANDSAT ni PG_DB_MODIS reales.
"""
from __future__ import annotations

import io
import json
import os
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from shapely.geometry import box

from app.extensions import db
from app.models import SatelliteScene
from app.reflectance import pgstore, quicklook
from app.reflectance import preprocess as pp
from helpers import _headers, make_project, upload_shape, wait_job

PG_TEST = {k: os.environ.get(f"PG_TEST_{k}") for k in ("HOST", "PORT", "USER", "PASSWORD")}
needs_pg = pytest.mark.skipif(not (PG_TEST["HOST"] and PG_TEST["USER"]),
                              reason="Defina PG_TEST_HOST y PG_TEST_USER (y PG_TEST_PORT/PASSWORD) para probar PostgreSQL")

# DN Landsat C2 L2 para un píxel despejado (vegetación) y una nube fría brillante
def _dn_sr(r):
    return int(round((r + 0.2) / 2.75e-05))


def _dn_st(k):
    return int(round((k - 149.0) / 0.00341802))


CLEAR = {"band1": _dn_sr(0.03), "band2": _dn_sr(0.05), "band3": _dn_sr(0.04), "band4": _dn_sr(0.30),
         "band5": _dn_sr(0.15), "band6": _dn_st(295.0), "band7": _dn_sr(0.07)}
CLOUD = {"band1": _dn_sr(0.5), "band2": _dn_sr(0.5), "band3": _dn_sr(0.5), "band4": _dn_sr(0.5),
         "band5": _dn_sr(0.4), "band6": _dn_st(260.0), "band7": _dn_sr(0.3)}


# ------------------------------------------------------------------ utilidades
def _tif(path: Path, arr: np.ndarray, crs="EPSG:32618", x0=0.0, y0=320000.0, px=1000.0, nodata=None) -> str:
    import rasterio
    from rasterio.transform import from_origin

    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(path, "w", driver="GTiff", height=arr.shape[0], width=arr.shape[1], count=1,
                       dtype=arr.dtype, crs=crs, transform=from_origin(x0, y0, px, px), nodata=nodata) as ds:
        ds.write(arr, 1)
    return path.as_posix()


def landsat_scene(folder: Path, size=340, cols=None, cloud=None, **kw) -> dict:
    """Escena Landsat sintética en UTM 18N que cubre Nariño (340 × 340 km a 1 km).
    cols=(c0, c1): solo esas columnas tienen datos (simula una órbita). cloud=(r0, r1, c0, c1): nube fría."""
    assets = {}
    for col, asset in pp.LANDSAT7_BANDS.items():
        arr = np.full((size, size), CLEAR[col], dtype=np.uint16)
        if cloud:
            r0, r1, c0, c1 = cloud
            arr[r0:r1, c0:c1] = CLOUD[col]
        if cols:
            arr[:, :cols[0]] = 0
            arr[:, cols[1]:] = 0
        assets[asset] = _tif(folder / f"{asset}.tif", arr, nodata=0, **kw)
    qa = np.full((size, size), 21824, dtype=np.uint16)
    if cols:
        qa[:, :cols[0]] = 1
        qa[:, cols[1]:] = 1
    assets["qa_pixel"] = _tif(folder / "qa_pixel.tif", qa, nodata=1, **kw)
    return assets


def _square_grid(res=1000.0):
    """Cuadrado de 20 × 20 km en EPSG:3857 dentro de la escena sintética (cerca de lon −77,7°, lat 1,4°)."""
    from pyproj import Transformer
    x, y = Transformer.from_crs(32618, 3857, always_xy=True).transform(200000, 150000)
    return pp.make_grid(box(x, y, x + 20000, y + 20000), res)


# ------------------------------------------------------------------ conversión
def test_landsat_scale_reflectance_and_temperature():
    sr = pp.landsat_scale("band1", np.array([7273, 10000, 43636, 0, 50000]))
    assert sr[1] == pytest.approx(0.075)
    assert np.isnan(sr[3]) and np.isnan(sr[4])
    st = pp.landsat_scale("band6", np.array([30000, 0]))
    assert st[0] == pytest.approx(30000 * 0.00341802 + 149.0) and np.isnan(st[1])


def test_modis_scale_keeps_raw_and_masks_fill():
    out = pp.modis_scale("band1", np.array([3278, -28672, -101, 16001, -100]))
    assert out[0] == 3278 and out[4] == -100 and np.isnan(out[1:4]).all()


# ------------------------------------------------------------------ filtros (Apply filter)
def _acca(**px):
    return int(pp.acca_classes({k: np.array([v]) for k, v in px.items()})[0])


def test_acca_eight_filters():
    assert _acca(band2=0.05, band3=0.04, band4=0.30, band5=0.15, band6=295) == pp.VALID        # filtro 1: oscuro
    assert _acca(band2=0.80, band3=0.70, band4=0.70, band5=0.05, band6=270) == pp.VALID        # filtro 2: nieve
    assert _acca(band2=0.30, band3=0.30, band4=0.30, band5=0.20, band6=305) == pp.VALID        # filtro 3: caliente
    assert _acca(band2=0.30, band3=0.30, band4=0.30, band5=0.10, band6=295) == pp.AMBIG        # filtro 4: (1−b5)b6 ≥ 225
    assert _acca(band2=0.30, band3=0.20, band4=0.45, band5=0.40, band6=280) == pp.AMBIG        # filtro 5: b4/b3 ≥ 2
    assert _acca(band2=0.50, band3=0.50, band4=0.50, band5=0.40, band6=260) == pp.COLD         # filtro 8: ≤ 210
    assert _acca(band2=0.50, band3=0.50, band4=0.50, band5=0.20, band6=280) == pp.HOT          # filtro 8: > 210


def test_modis_cloud_mask_flags():
    s = np.array([0b00, 0b01, 0b01 | (3 << 8), 0b10, 0b100, 1 << 10, 0b11])
    assert pp.modis_classes(s).tolist() == [pp.VALID, pp.HOT, pp.COLD, pp.AMBIG, pp.AMBIG, pp.AMBIG, pp.VALID]


def test_recipe_for_unsupported_product():
    with pytest.raises(ValueError, match="no está definido"):
        pp.recipe_for("sentinel2", "sentinel-2-l2a")


# ------------------------------------------------------------------ malla, reproyección y recorte
def test_make_grid_aligned_and_clipped():
    poly = box(0, 0, 4500, 2250).union(box(0, 2250, 900, 4500))     # una «L»
    g = pp.make_grid(poly, 450)
    assert (g.width, g.height) == (10, 10) and g.transform.c == 0 and g.transform.f == 4500
    assert g.inside.sum() == 10 * 5 + 2 * 5
    ids, x, y = g.centers()
    assert len(ids) == 60 and x.min() == 225 and y.max() == 4275


def test_warp_to_grid_reprojects_and_clips(tmp_path):
    g = _square_grid()
    path = _tif(tmp_path / "b.tif", np.arange(340 * 340, dtype=np.float32).reshape(340, 340))
    out = pp.warp_to_grid(path, g)
    assert out.shape == g.shape
    assert not np.isnan(out[g.inside]).any() and np.isnan(out[~g.inside]).all()


def test_process_scene_counts_table1(tmp_path):
    g = _square_grid()
    # la nube sintética cubre las filas 160–175 y columnas 195–215 (en km UTM), es decir, parte del cuadrado
    assets = landsat_scene(tmp_path / "s", cloud=(160, 175, 195, 215))
    p = pp.process_scene(pp.recipe_for("landsat7", "landsat-c2-l2"), assets, g)
    c = p["counts"]
    assert c["datos_totales"] == int(g.inside.sum())
    assert c["nubes_frias"] > 0 and c["nubes_calientes"] == 0
    assert c["validos"] + c["nubes_frias"] + c["ambiguos"] + c["nubes_calientes"] + c["nulos"] == c["datos_totales"]
    ok = p["cls"] == pp.VALID
    assert p["bands"][0][ok] == pytest.approx(0.03, abs=1e-4)
    assert np.isnan(p["bands"][:, ~ok]).all()                      # nubes y nulos quedan sin reflectancia


def test_process_scene_missing_band(tmp_path):
    assets = landsat_scene(tmp_path / "s", size=10)
    assets.pop("swir22")
    with pytest.raises(ValueError, match="swir22"):
        pp.process_scene(pp.recipe_for("landsat7", "landsat-c2-l2"), assets, _square_grid())


# ------------------------------------------------------------------ conjunto de imágenes
def _sc(sat, day, cloud, product=None, item=None):
    return SimpleNamespace(satellite=sat, product=product or ("landsat-c2-l2" if sat == "landsat7" else "modis-09A1-061"),
                           acquired_at=datetime(2002, 10, day), cloud_cover=cloud, item_id=item or f"{sat}-{day}")


def test_group_scenes_by_period_and_priority():
    scenes = [_sc("landsat7", 5, 30.0), _sc("landsat7", 14, 2.0), _sc("modis", 8, None), _sc("modis", 16, None),
              _sc("modis", 8, None, product="modis-09Q1-061")]
    g = pp.group_scenes(scenes, "auto")
    assert list(g) == ["landsat7_2002-10", "modis_2002-10-08", "modis_2002-10-08_09q1", "modis_2002-10-16"]
    assert [s.acquired_at.day for s in g["landsat7_2002-10"]] == [14, 5]           # menos nubes primero
    assert list(pp.group_scenes(scenes[:2], "dia")) == ["landsat7_2002-10-05", "landsat7_2002-10-14"]
    assert list(pp.group_scenes(scenes[:2], "anio")) == ["landsat7_2002"]


def test_compose_set_fills_from_second_scene(tmp_path):
    """Dos órbitas: la primera (sin nubes) cubre solo el oeste y la segunda todo, con una nube.
    El mosaico toma el oeste de la primera y completa el resto con la segunda."""
    from pyproj import Transformer
    x0, y0 = Transformer.from_crs(32618, 3857, always_xy=True).transform(100000, 100000)
    x1, y1 = Transformer.from_crs(32618, 3857, always_xy=True).transform(240000, 240000)
    g = pp.make_grid(box(x0, y0, x1, y1), 2000)
    rec = pp.recipe_for("landsat7", "landsat-c2-l2")
    a = pp.process_scene(rec, landsat_scene(tmp_path / "a", cols=(0, 170)), g)
    b = pp.process_scene(rec, landsat_scene(tmp_path / "b", cloud=(80, 220, 100, 170)), g)
    comp = pp.compose_set([a, b], g)
    assert comp["totals"]["imagenes"] == 2
    assert comp["totals"]["datos_totales"] == a["counts"]["datos_totales"] + b["counts"]["datos_totales"]
    assert set(np.unique(comp["source"][comp["cls"] == pp.VALID])) == {0, 1}
    # donde b tiene nube pero a tiene dato, el mosaico es válido (lo aporta a)
    assert ((b["cls"] == pp.COLD) & (comp["cls"] == pp.VALID)).sum() > 0
    assert comp["composite"]["cobertura_pct"] == 100.0
    assert comp["composite"]["puntos_validos"] == int((comp["cls"] == pp.VALID).sum())

    quicklook.scenes_png(g, comp["first_cover"], tmp_path / "escenas.png")
    quicklook.composite_png(g, comp, "landsat7", tmp_path / "compuesto.png")
    quicklook.composite_tif(g, comp, tmp_path / "compuesto.tif")
    from PIL import Image
    assert Image.open(tmp_path / "escenas.png").size[0] >= g.width
    import rasterio
    with rasterio.open(tmp_path / "compuesto.tif") as ds:
        assert ds.count == 8 and ds.descriptions[-1] == "clase" and ds.crs.to_epsg() == 3857


# ------------------------------------------------------------------ configuración y rutas
def test_pg_config_requires_host_and_user():
    cfg = {"PG_HOST": "localhost", "PG_USER": "", "PG_PORT": 5432}
    assert pgstore.missing(cfg) == ["PG_USER"]
    with pytest.raises(pgstore.PgError, match="PG_USER"):
        pgstore.url(cfg, "landsat")


def test_db_name_rejects_injection():
    with pytest.raises(pgstore.PgError):
        pgstore.db_name({"PG_DB_LANDSAT": 'x"; DROP DATABASE y; --'}, "landsat7")
    assert pgstore.db_name({"PG_DB_MODIS": "modis_2026"}, "modis") == "modis_2026"


def test_page_and_run_without_pg_config(app, admin):
    pid = make_project(admin)
    page = admin.get(f"/projects/{pid}/reflectancia")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "Reproject to EPSG:3857" in html and "Apply filter" in html and "shape activo" in html
    r = admin.post(f"/projects/{pid}/reflectancia/run", json={"scene_ids": [1]}, headers=_headers(admin))
    assert r.status_code == 400 and "PG_USER" in r.get_json()["error"]


def test_set_file_rejects_traversal(app, admin):
    pid = make_project(admin)
    assert admin.get(f"/projects/{pid}/reflectancia/conjuntos/..%2F..%2Fapp.db/escenas.png").status_code == 404
    assert admin.get(f"/projects/{pid}/reflectancia/conjuntos/landsat7_2002-10/otro.txt").status_code == 404


def test_status_requires_admin(app):
    assert app.test_client().get("/projects/1/reflectancia/status").status_code in (302, 401)


# ------------------------------------------------------------------ PostgreSQL real (servidor de pruebas)
@pytest.fixture
def pg_app(app):
    suffix = uuid.uuid4().hex[:8]
    cfg = {"PG_HOST": PG_TEST["HOST"], "PG_PORT": int(PG_TEST["PORT"] or 5432), "PG_USER": PG_TEST["USER"],
           "PG_PASSWORD": PG_TEST["PASSWORD"] or "", "PG_ADMIN_DB": "postgres",
           "PG_DB_LANDSAT": f"t_landsat_{suffix}", "PG_DB_MODIS": f"t_modis_{suffix}", "RF_GRID_M": 5000.0}
    app.config.update(cfg)
    yield app
    drop_dbs(cfg)


def drop_dbs(cfg):
    from sqlalchemy import create_engine, text
    pgstore._engine_cached.cache_clear()
    eng = create_engine(pgstore.url(cfg, "postgres"), isolation_level="AUTOCOMMIT")
    with eng.connect() as conn:
        for name in (cfg["PG_DB_LANDSAT"], cfg["PG_DB_MODIS"]):
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    eng.dispose()


def seed_scenes(app, pid, tmp_path) -> list[int]:
    """Dos órbitas Landsat de octubre de 2002 (oeste sin nubes; completa con nube) y una de noviembre."""
    specs = [("LE07_L2SP_010059_20021005_02_T1", 10, 5, 1.0, dict(cols=(0, 170))),
             ("LE07_L2SP_009059_20021014_02_T1", 10, 14, 20.0, dict(cloud=(80, 220, 100, 250))),
             ("LE07_L2SP_009059_20021115_02_T1", 11, 15, 5.0, {})]
    ids = []
    with app.app_context():
        for item, month, day, cloud, kw in specs:
            assets = landsat_scene(tmp_path / item, **kw)
            sc = SatelliteScene(project_id=pid, satellite="landsat7", product="landsat-c2-l2", provider="planetary",
                                collection="landsat-c2-l2", item_id=item, platform="landsat-7", cloud_cover=cloud,
                                acquired_at=datetime(2002, month, day), status="done",
                                assets_json=json.dumps({a: {"path": p, "bytes": 1} for a, p in assets.items()}))
            db.session.add(sc)
            db.session.flush()
            ids.append(sc.id)
        db.session.commit()
    return ids


@needs_pg
def test_ensure_databases_creates_tables_and_views(pg_app):
    cfg = pgstore.pg_config(pg_app.config)
    first = pgstore.ensure_databases(cfg)
    assert first["landsat7"]["created"] and first["modis"]["created"]
    assert not pgstore.ensure_databases(cfg)["landsat7"]["created"]          # idempotente
    st = pgstore.status(cfg, 1)
    assert st["satellites"]["landsat7"]["ready"] and st["satellites"]["modis"]["sets"] == 0


@needs_pg
def test_job_composes_sets_and_writes_reflectance(pg_app, admin, tmp_path):
    pid = make_project(admin)
    upload_shape(admin, pid)
    ids = seed_scenes(pg_app, pid, tmp_path)

    plan = admin.post(f"/projects/{pid}/reflectancia/plan", json={"scene_ids": ids, "period": "auto"},
                      headers=_headers(admin)).get_json()
    assert [s["nombre"] for s in plan["sets"]] == ["landsat7_2002-10", "landsat7_2002-11"]
    assert [e["item_id"][10:16] for e in plan["sets"][0]["escenas"]] == ["010059", "009059"]   # menos nubes primero

    r = admin.post(f"/projects/{pid}/reflectancia/run", json={"scene_ids": ids, "period": "auto"},
                   headers=_headers(admin))
    assert r.status_code == 202, r.get_json()
    job_id = r.get_json()["job_id"]
    status, log = wait_job(pg_app, job_id, timeout=180)
    assert status == "done", log
    assert "Conjunto landsat7_2002-10: 2 escena(s)" in log and "Conjuntos: 2" in log

    with pg_app.app_context():
        from app.models import Job
        params = db.session.get(Job, job_id).params_json
    assert "PG_" not in params and json.loads(params)["res_m"] == 5000.0

    st = admin.get(f"/projects/{pid}/reflectancia/status").get_json()
    lan = st["pg"]["satellites"]["landsat7"]
    assert lan["sets"] == 2 and lan["first"] == "2002-10-05" and lan["last"] == "2002-11-15"
    t1 = lan["tabla1"]
    assert t1["imagenes"] == 3 and t1["nubes_frias"] > 0
    assert t1["validos"] + t1["nubes_calientes"] + t1["nubes_frias"] + t1["ambiguos"] + t1["nulos"] == t1["datos_totales"]
    octubre = next(s for s in st["sets"] if s["nombre"] == "landsat7_2002-10")
    assert octubre["imagenes"] == 2 and octubre["cobertura_pct"] > 90
    assert octubre["puntos_validos"] > octubre["validos"] / 2                   # el mosaico rellena las nubes
    assert {s["set"] for s in st["scenes"]["scenes"]} == {"landsat7_2002-10", "landsat7_2002-11"}

    for f in ("escenas.png", "compuesto.png", "compuesto.tif"):
        resp = admin.get(f"/projects/{pid}/reflectancia/conjuntos/landsat7_2002-10/{f}")
        assert resp.status_code == 200 and len(resp.data) > 100

    from sqlalchemy import text
    with pgstore.engine(pgstore.pg_config(pg_app.config), "landsat7").connect() as conn:
        rows = conn.execute(text("SELECT count(*) FROM reflectancia WHERE proyecto_id=:p"), {"p": pid}).scalar()
        by_scene = dict(conn.execute(text("SELECT escena, count(*) FROM reflectancia r JOIN conjunto c "
                                          "ON c.id = r.conjunto_id WHERE c.nombre='landsat7_2002-10' GROUP BY escena")).all())
        mens = conn.execute(text("SELECT anio, mes FROM reflectancia_mensual WHERE proyecto_id=:p GROUP BY anio, mes "
                                 "ORDER BY mes"), {"p": pid}).all()
    assert rows == lan["rows"] and set(by_scene) == {"LE07_L2SP_010059_20021005_02_T1", "LE07_L2SP_009059_20021014_02_T1"}
    assert mens == [(2002, 10), (2002, 11)]

    csv = admin.get(f"/projects/{pid}/reflectancia/export.csv?satellite=landsat7&date_from=2002-10-01&date_to=2002-10-31")
    df = pd.read_csv(io.BytesIO(csv.data))
    assert list(df.columns) == ["x", "y", *[f"band{i}" for i in range(1, 8)], "n_datos"]
    assert len(df) == octubre["puntos_validos"] and df["band1"].iloc[0] == pytest.approx(0.03, abs=1e-4)

    # Reprocesar reemplaza el conjunto, no lo duplica
    r2 = admin.post(f"/projects/{pid}/reflectancia/run", json={"scene_ids": ids[:2], "period": "auto"},
                    headers=_headers(admin))
    assert wait_job(pg_app, r2.get_json()["job_id"], timeout=180)[0] == "done"
    lan2 = admin.get(f"/projects/{pid}/reflectancia/status").get_json()["pg"]["satellites"]["landsat7"]
    assert lan2["sets"] == 2 and lan2["rows"] == rows


@needs_pg
def test_run_requires_shape_and_own_scenes(pg_app, admin, tmp_path):
    p1 = make_project(admin, name="P1")
    p2 = make_project(admin, name="P2")
    ids = seed_scenes(pg_app, p1, tmp_path)
    r = admin.post(f"/projects/{p1}/reflectancia/run", json={"scene_ids": ids}, headers=_headers(admin))
    assert r.status_code == 400 and "shape activo" in r.get_json()["error"]
    upload_shape(admin, p2)
    r = admin.post(f"/projects/{p2}/reflectancia/run", json={"scene_ids": ids}, headers=_headers(admin))
    assert r.status_code == 400 and "otro proyecto" in r.get_json()["error"]


@needs_pg
def test_init_db_endpoint_and_bad_credentials(pg_app, admin):
    pid = make_project(admin)
    r = admin.post(f"/projects/{pid}/reflectancia/init-db", json={}, headers=_headers(admin))
    assert r.status_code == 200 and r.get_json()["pg"]["satellites"]["landsat7"]["ready"]
    pg_app.config["PG_PORT"] = 1
    pgstore._engine_cached.cache_clear()
    r = admin.post(f"/projects/{pid}/reflectancia/init-db", json={}, headers=_headers(admin))
    assert r.status_code == 400 and "No se pudo conectar" in r.get_json()["error"]
    pg_app.config["PG_PORT"] = int(PG_TEST["PORT"] or 5432)
