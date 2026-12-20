"""Sprint 10: armonización de dos satélites (malla común, ajuste lineal por banda, validación y unión).

Los casos con verdad conocida son simulados. Los demás usan los datasets reales del TFM (434 y 445 estaciones,
424 comunes)."""
from __future__ import annotations

import io

import numpy as np
import pandas as pd
import pytest

from app.harmonize import core
from app.validation.job import source_name
from conftest import ROOT
from helpers import _headers, make_project, run_prep, train_one, upload_and_map, upload_shape, wait_job

DATASETS = ROOT / "Datasets"
GAIN, OFFSET = 1.25, -0.03                     # MODIS simulado = (Landsat − OFFSET) / GAIN
L7 = {"azul": "band1", "verde": "band2", "rojo": "band3", "nir": "band4", "swir1": "band5", "swir2": "band7"}
MOD = {"azul": "band3", "verde": "band4", "rojo": "band1", "nir": "band2", "swir1": "band6", "swir2": "band7"}


def real():
    return [pd.read_csv(DATASETS / f"{n}_model.csv").rename(columns={"latitude": "x", "longitude": "y"})
            for n in ("landsat", "modis")]


def simulated(n_coarse=30, ratio=5, noise=0.002, seed=0):
    """Landsat a 100 m y MODIS a 500 m sobre el mismo campo; MODIS con otra escala, en DN y con su numeración."""
    rng = np.random.default_rng(seed)
    n = n_coarse * ratio
    gx, gy = [g.ravel() for g in np.meshgrid(np.arange(n) * 100.0, np.arange(n) * 100.0)]
    ls = pd.DataFrame({"x": gx - 8.6e6, "y": gy + 1e5})
    cx, cy = (gx // 500).astype(int), (gy // 500).astype(int)
    ms = pd.DataFrame({"x": cx * 500 + 200 - 8.6e6, "y": cy * 500 + 200 + 1e5}).drop_duplicates()
    for i, r in enumerate(core.SPECTRAL):
        field = 0.2 + 0.03 * i + 0.1 * np.sin(gx / 3000 + i) * np.cos(gy / 2500)
        ls[L7[r]] = field + rng.normal(0, noise, n * n)
        mean = pd.Series(field).groupby([cy, cx]).mean().to_numpy()
        ms[MOD[r]] = (mean - OFFSET) / GAIN * 10_000
    ls["value"] = 200 + 50 * ls["band4"]
    return ls, ms.reset_index(drop=True)


def run(a, b, **cfg):
    return core.harmonize(a, b, "landsat7", "modis", "value", {"block_m": 3000, "combine": "promedio", **cfg})


# ------------------------------------------------------------------ sensores y unidades
def test_sensor_detection_and_spectral_pairs():
    assert [core.detect_sensor(f) for f in ("landsat_model.csv", "r3_landsat7_corrida1.csv", "LANDSAT_8.csv",
                                            "modis_model.csv", "MOD09A1.csv", "sentinel2_x.csv", "S2_narino.csv",
                                            "datos.csv", "armonizado_landsat7_modis_3.csv")] == \
        ["landsat7", "landsat7", "landsat8", "modis", "modis", "sentinel2", "sentinel2", None, None]
    cols = [f"band{i}" for i in range(1, 8)]
    assert core.spectral_columns(cols, "landsat7") == L7 and core.spectral_columns(cols, "modis") == MOD
    s2 = core.spectral_columns(["B02", "B03", "B04", "B08", "B8A", "B11", "B12"], "sentinel2")
    assert s2["nir"] == "B8A" and s2["azul"] == "B02" and s2["swir2"] == "B12"
    assert source_name("armonizado_landsat7_modis_3.csv", {"landsat", "modis"}) == "armonizado"


def test_units_are_converted_before_comparing():
    df = pd.DataFrame({"band1": [3000.0, 3500.0]})
    assert core.reflectance_factor(df, ["band1"], "modis") == 1e-4
    assert core.reflectance_factor(df / 1e4, ["band1"], "modis") == 1
    with pytest.raises(ValueError, match="DN sin convertir"):
        core.reflectance_factor(df, ["band1"], "landsat7")


# ------------------------------------------------------------------ paso 1
def test_common_grid_aggregates_fine_pixels_into_coarse_ones():
    ls, ms = simulated()
    r = run(ls, ms)
    m = r["resumen"]["malla"]
    # el píxel nominal de Landsat es 30 m; los puntos de MODIS están a 500 m: manda el más grueso
    assert m["celda_m"] == 500 and m["automatica"] and m["celdas_referencia"] == m["celdas_otro"] == 900
    c = r["celdas"].iloc[0]
    inside = ls[(ls.x - c.x).abs().le(200) & (ls.y - c.y).abs().le(200)]
    assert len(inside) == 25 and c.nir_referencia == pytest.approx(inside.band4.mean())
    assert len(r["dataset"]) == 900 and set(zip(r["dataset"].latitude, r["dataset"].longitude)) == set(zip(ms.x, ms.y))
    with pytest.raises(ValueError, match="menor que el píxel más grueso"):
        run(ls, ms, cell_m=200)


def test_low_coverage_cells_are_dropped():
    ls, ms = simulated()
    first = ms.iloc[0]
    hole = (ls.x - first.x).abs().le(200) & (ls.y - first.y).abs().le(200)
    ls = ls.drop(ls[hole].index[:20])                            # la celda queda con 5 de 25 puntos (20 %)
    assert run(ls, ms)["resumen"]["malla"]["descartadas_cobertura"] == [1, 0]
    assert run(ls, ms, min_coverage=0.1)["resumen"]["malla"]["descartadas_cobertura"] == [0, 0]


# ------------------------------------------------------------------ paso 2
def test_recovers_known_gain_and_offset_and_removes_bias():
    r = run(*simulated())
    assert len(r["resumen"]["bandas"]) == 6
    for b in r["resumen"]["bandas"]:
        assert b["ganancia"] == pytest.approx(GAIN, abs=0.02) and b["desplazamiento"] == pytest.approx(OFFSET, abs=0.006)
        assert b["fiable"] and b["r_validacion"] > 0.99
        assert abs(b["despues"]["sesgo"]) < 0.1 * abs(b["antes"]["sesgo"])
        assert b["despues"]["rmse"] < 0.2 * b["antes"]["rmse"] and b["despues"]["r2"] > 0.98


def test_validation_cells_do_not_affect_the_fit():
    ls, ms = simulated()
    base = run(ls, ms)
    val = base["celdas"][base["celdas"].conjunto == "validacion"]
    assert 0.25 < len(val) / 900 < 0.45 and (base["celdas"].conjunto == "ajuste").sum() + len(val) == 900
    bad = ms.copy()
    bad.loc[bad.set_index(["x", "y"]).index.isin(list(zip(val.x, val.y))), "band2"] += 2000
    other = run(ls, bad)
    nir = [next(b for b in x["resumen"]["bandas"] if b["banda"] == "nir") for x in (base, other)]
    assert nir[0]["ganancia"] == pytest.approx(nir[1]["ganancia"]) and nir[1]["despues"]["rmse"] > 10 * nir[0]["despues"]["rmse"]


def test_holdout_reserves_whole_blocks():
    g = np.arange(40) * 1000.0
    x, y = [v.ravel() for v in np.meshgrid(g, g)]
    test, how = core.holdout(x, y, 0.3, 5000, 1)
    blocks = core.block_ids(x, y, 5000)
    assert all(len(set(test[blocks == b])) == 1 for b in np.unique(blocks)) and "5 km" in how
    assert 0.3 <= test.mean() < 0.35 and np.array_equal(test, core.holdout(x, y, 0.3, 5000, 1)[0])
    test, how = core.holdout(x, y, 0.3, 500_000, 1)              # un solo bloque: celdas al azar
    assert how == "celdas al azar" and test.mean() == pytest.approx(0.3)


# ------------------------------------------------------------------ unión
def test_merge_modes_and_gap_filling():
    ls, ms = simulated()
    ls = ls[ls.x > ls.x.min() + 999]                             # Landsat no ve las 2 primeras columnas de MODIS
    ms["value"] = 210.0
    ref = run(ls, ms, combine="referencia", only_common=False)
    f = ref["resumen"]["filas"]
    assert f["otro"] == 60 and f["ambos"] == 840 and f["total"] == 900
    c = ref["celdas"].set_index(["x", "y"])
    d = ref["dataset"].set_index(["latitude", "longitude"])
    both, only = c[c.origen == "ambos"], c[c.origen == "otro"]
    assert np.allclose(d.loc[both.index, "band4"], both.nir_referencia)
    assert np.allclose(d.loc[only.index, "band4"], only.nir_otro_ajustado)
    avg = run(ls, ms)["dataset"]
    assert len(avg) == 840
    avg = avg.set_index(["latitude", "longitude"])
    assert np.allclose(avg.loc[both.index, "band4"], (both.nir_referencia + both.nir_otro_ajustado) / 2)
    with pytest.raises(ValueError, match="referencia sin cambios"):
        run(ls, ms, combine="referencia", only_common=True)


def test_target_may_come_from_either_dataset_and_conflicts_are_reported():
    ls, ms = simulated()
    stations = ls.value.where(ls.index % 997 == 0)               # reflectancia densa, pocas estaciones
    a = run(ls.assign(value=stations), ms)
    assert 0 < len(a["dataset"]) < 30 and a["resumen"]["coincidentes"]["total"] == 900
    b = run(ls.drop(columns="value"), ms.assign(value=205.0))
    assert (b["dataset"].value == 205).all()
    assert run(ls, ms.assign(value=1.0))["resumen"]["objetivo_distinto"] == 900
    with pytest.raises(ValueError, match="objetivo"):
        run(ls.drop(columns="value"), ms)
    free = core.harmonize(ls, ms, "landsat7", "modis", None, {"block_m": 3000})["dataset"]      # solo características
    assert len(free) == 900 and "value" not in free


def test_joint_mode_keeps_every_band_of_both_satellites():
    ls, ms = simulated()
    r = run(ls.assign(band6=295.0), ms.assign(band5=3000.0), combine="conjunto")
    d, c = r["dataset"], r["celdas"].set_index(["x", "y"])
    assert r["resumen"]["columnas"] == [f"landsat7_band{i}" for i in range(1, 8)] + [f"modis_band{i}" for i in range(1, 8)]
    assert (d.landsat7_band6 == 295).all() and np.allclose(d.modis_band5, 0.3)       # sin homóloga: no se ajustan
    i = d.set_index(["latitude", "longitude"])
    assert np.allclose(i.landsat7_band4, c.nir_referencia.loc[i.index])
    assert np.allclose(i.modis_band2, c.nir_otro_ajustado.loc[i.index])              # NIR de MODIS, en escala Landsat
    gaps = run(ls[ls.x > ls.x.min() + 999], ms.assign(value=210.0), combine="conjunto", only_common=False)["dataset"]
    assert len(gaps) == 900 and gaps.landsat7_band4.isna().sum() == 60 and gaps.modis_band2.notna().all()


def test_bands_that_already_agree_are_left_alone():
    ls, ms = simulated(noise=0)
    ms[list(MOD.values())] = ms[list(MOD.values())] * GAIN + OFFSET * 1e4            # misma escala que Landsat
    for b in run(ls, ms, combine="conjunto")["resumen"]["bandas"]:
        assert b["fiable"] and (not b["aplicado"] or b["despues"]["rmse"] < b["antes"]["rmse"])
    a, b = real()                                                                    # poco fiable: conserva el dato
    r = core.harmonize(a, b, "landsat7", "modis", "value", {})
    assert not any(x["aplicado"] for x in r["resumen"]["bandas"])
    m = r["dataset"].merge(b.rename(columns={"x": "latitude", "y": "longitude"}), on=["latitude", "longitude"])
    assert np.allclose(m.modis_band1, m.band1 / 1e4)


def test_errors_are_explained():
    ls, ms = simulated()
    with pytest.raises(ValueError, match="satélites diferentes"):
        core.harmonize(ls, ls, "landsat7", "landsat7", "value", {})
    with pytest.raises(ValueError, match="celdas coinciden"):
        run(ls, ms.assign(x=ms.x + 1e6))
    with pytest.raises(ValueError, match="bandas homólogas"):
        run(ls, ms.rename(columns=lambda c: c.replace("band", "canal")))
    with pytest.raises(ValueError, match="constante"):
        run(ls, ms.assign(band3=3000.0))


# ------------------------------------------------------------------ datos reales del TFM
def test_reference_datasets_bias_is_removed_but_bands_are_flagged():
    a, b = real()
    r = core.harmonize(a, b, "landsat7", "modis", "value", {"combine": "promedio"})
    s = r["resumen"]
    assert s["coincidentes"]["total"] == 424 and s["malla"]["celda_m"] == 500 and s["factores"]["otro"] == 1e-4
    assert list(r["dataset"].columns) == ["latitude", "longitude", "band1", "band2", "band3", "band4", "band5",
                                          "band7", "value"] and len(r["dataset"]) == 424
    for x in s["bandas"]:
        assert x["despues"]["rmse"] < x["antes"]["rmse"] and abs(x["despues"]["sesgo"]) < 0.1 * abs(x["antes"]["sesgo"])
        assert not x["fiable"] and "correlación baja" in " ".join(x["avisos"])      # no se da por bueno
    key = ["latitude", "longitude"]                               # coordenadas y objetivo exactos: Validación los empareja
    m = r["dataset"].merge(a.rename(columns={"x": key[0], "y": key[1]}), on=key)
    assert len(m) == 424 and np.allclose(m.value_x, m.value_y)
    full = core.harmonize(a, b, "landsat7", "modis", "value", {"only_common": False, "keep_extra": True,
                                                                    "combine": "promedio"})
    assert full["resumen"]["filas"] == {"total": 455, "ambos": 424, "referencia": 10, "otro": 21, "celdas_sin_uso": 0}
    assert full["dataset"].band6.isna().sum() == 21               # la térmica no existe donde solo hay MODIS


# ------------------------------------------------------------------ imágenes satelitales
def field(col, x, y):
    """Reflectancia verdadera (depende del lugar) de cada banda de Landsat."""
    i = int(col[-1])
    return 0.03 * i + (0.10 + 0.01 * i) * (1 + np.sin(x / 9000 + i) * np.cos(y / 8000))


def make_scenes(folder, px_fine=250.0, side=60_000, cloud=False, gain=1.25, offset=-0.03):
    """Escena Landsat 7 (UTM) y MOD09A1 (sinusoidal) del mismo terreno, en GeoTIFF con los DN de cada producto.
    A 305 K, ACCA no confunde con nubes los lugares brillantes del terreno simulado."""
    import rasterio
    from pyproj import CRS, Transformer
    from rasterio.transform import from_origin

    from app.reflectance import preprocess as pp

    cx, cy = Transformer.from_crs(4326, 3857, always_xy=True).transform(-77.5, 1.5)
    sinu = CRS.from_proj4("+proj=sinu +lon_0=0 +R=6371007.181 +units=m +no_defs")
    out = {}
    for sat, crs, px in (("landsat7", CRS.from_epsg(32618), px_fine), ("modis", sinu, 463.3127)):
        ox, oy = Transformer.from_crs(3857, crs, always_xy=True).transform(cx, cy)
        n = int(side / px)
        tr = from_origin(ox - side / 2, oy + side / 2, px, px)
        gx, gy = np.meshgrid(ox - side / 2 + (np.arange(n) + .5) * px, oy + side / 2 - (np.arange(n) + .5) * px)
        x, y = Transformer.from_crs(crs, 3857, always_xy=True).transform(gx, gy)
        west = np.arange(n) < n // 4
        files = {}

        def save(name, arr, dtype, nodata):
            files[name] = (folder / sat / f"{name}.tif").as_posix()
            (folder / sat).mkdir(parents=True, exist_ok=True)
            with rasterio.open(files[name], "w", driver="GTiff", height=n, width=n, count=1, dtype=dtype, crs=crs,
                               transform=tr, nodata=nodata) as ds:
                ds.write(arr.astype(dtype), 1)

        if sat == "landsat7":
            for col, asset in pp.LANDSAT7_BANDS.items():
                v = np.full_like(x, 305.0) if col == "band6" else field(col, x, y)
                save(asset, np.round((v - 149) / 0.00341802 if col == "band6" else (v + 0.2) / 2.75e-05), "uint16", 0)
            save("qa_pixel", np.full(x.shape, 21824), "uint16", 1)
        else:
            homologous = {m: L7[r] for r, m in MOD.items()}
            for col, asset in pp.MODIS_BANDS.items():
                v = (field(homologous.get(col, "band4"), x, y) - offset) / gain
                if cloud:
                    v = np.where(west, 0.9, v)
                save(asset, np.round(v * 1e4), "int16", -28672)
            save("sur_refl_state_500m", np.where(west & cloud, 1, 0) * np.ones(x.shape), "uint16", 65535)
        out[sat] = files
    return out, (cx, cy)


def add_scenes(app, pid, scenes, dates=None):
    import json
    from datetime import datetime

    from app.extensions import db
    from app.harmonize.images import PRODUCTS
    from app.models import SatelliteScene
    with app.app_context():
        for sat, files in scenes.items():
            db.session.add(SatelliteScene(
                project_id=pid, satellite=sat, product=PRODUCTS[sat], provider="planetary", collection=PRODUCTS[sat],
                item_id=f"{sat}_prueba", acquired_at=(dates or {}).get(sat, datetime(2020, 7, 20)), status="done",
                assets_json=json.dumps({k: {"path": v, "bytes": 1} for k, v in files.items()})))
        db.session.commit()


def _scene(sat, files):
    from datetime import datetime
    from types import SimpleNamespace

    from app.harmonize.images import PRODUCTS
    return SimpleNamespace(satellite=sat, product=PRODUCTS[sat], item_id=sat, acquired_at=datetime(2020, 7, 20),
                           assets={k: {"path": v} for k, v in files.items()})


def test_images_are_masked_aggregated_and_harmonized(tmp_path):
    from shapely.geometry import box

    from app.harmonize import images
    from app.reflectance.preprocess import make_grid
    scenes, (cx, cy) = make_scenes(tmp_path, cloud=True)
    grid = make_grid(box(cx - 24_000, cy - 24_000, cx + 24_000, cy + 24_000), 500.0)
    tables = [images.satellite_table([_scene(s, scenes[s])], grid, 0.5, lambda m: None)[0] for s in ("landsat7", "modis")]
    ls, ms = tables
    assert len(ls) == grid.inside.sum() and 0.75 < len(ms) / len(ls) < 0.90       # sin la franja nublada
    assert ms.band3.max() < 5000                                                   # ninguna nube (DN 9000) se cuela
    assert np.allclose(ls.band4, field("band4", ls.x, ls.y), atol=0.01) and np.allclose(ls.band6, 305, atol=0.01)
    r = core.harmonize(ls, ms, "landsat7", "modis", None, {"cell_m": 500.0, "block_m": 5000})
    for b in r["resumen"]["bandas"]:
        assert b["ganancia"] == pytest.approx(GAIN, abs=0.03) and b["fiable"] and b["aplicado"]
    assert r["dataset"].shape == (len(ms), 2 + 14)


def test_fine_pixels_average_inside_the_cell(tmp_path):
    from app.harmonize import images
    from app.reflectance.preprocess import make_grid
    from shapely.geometry import box
    scenes, (cx, cy) = make_scenes(tmp_path, px_fine=30.0, side=9000)
    grid = make_grid(box(cx - 3000, cy - 3000, cx + 3000, cy + 3000), 500.0)
    import rasterio
    with rasterio.open(scenes["landsat7"]["nir08"], "r+") as ds:                    # tablero de ajedrez a 30 m
        a = ds.read(1)
        ij = np.add.outer(np.arange(a.shape[0]), np.arange(a.shape[1])) % 2
        ds.write(np.where(ij, (0.2 + 0.2) / 2.75e-05, (0.4 + 0.2) / 2.75e-05).astype("uint16"), 1)
    ls = images.satellite_table([_scene("landsat7", scenes["landsat7"])], grid, 0.5, lambda m: None)[0]
    assert np.allclose(ls.band4, 0.3, atol=0.02)                                    # media, no vecino más cercano


# ------------------------------------------------------------------ rutas y trabajo
def _image_project(app, admin, tmp_path, **kw):
    """Proyecto con shape de Nariño y una escena de cada satélite. No usa ningún CSV de satélites."""
    pid = make_project(admin)
    upload_shape(admin, pid)
    scenes, center = make_scenes(tmp_path, **kw)
    add_scenes(app, pid, scenes)
    return pid, center


def test_job_from_images_without_any_dataset(app, admin, tmp_path):
    pid, _ = _image_project(app, admin, tmp_path)
    st = admin.get(_url(pid, "/status")).get_json()
    assert st["datasets"] == [] and [i["satellite"] for i in st["images"]] == ["landsat7", "modis"] and st["has_shape"]
    r = admin.post(_url(pid, "/run"), json={"sensor_ref": "landsat7", "sensor_other": "modis"}, headers=_headers(admin))
    assert r.status_code == 202, r.get_json()
    job = r.get_json()["job_id"]
    status, log = wait_job(app, job, timeout=300)
    assert status == "done", log
    assert "píxeles despejados" in log and "Solo lleva características" in log
    ds = pd.read_csv(io.BytesIO(admin.get(_url(pid, f"/resultados/{job}/dataset.csv")).data))
    assert len(ds) > 5000 and list(ds.columns)[2:] == [f"{s}_band{i}" for s in ("landsat7", "modis") for i in range(1, 8)]
    res = admin.get(_url(pid, f"/resultados/{job}")).get_json()["resultado"]
    assert res["origen"] == "imagenes" and res["objetivo"] is None and res["fechas_solapadas"] is True
    assert admin.get(f"/projects/{pid}/preparacion").status_code == 200
    assert admin.get(f"/projects/{pid}/datos").status_code == 200


def test_images_plus_stations_train_a_model(app, admin, tmp_path):
    pid, (cx, cy) = _image_project(app, admin, tmp_path)
    rng = np.random.default_rng(0)
    x, y = cx + rng.uniform(-20_000, 20_000, 300), cy + rng.uniform(-20_000, 20_000, 300)
    csv = tmp_path / "estaciones.csv"                                               # solo coordenadas e irradiancia
    pd.DataFrame({"x": x, "y": y, "value": 150 + 200 * field("band4", x, y), "altura": 1.0}).to_csv(csv, index=False)
    upload_and_map(admin, pid, csv, x_col="x", y_col="y", feature_cols=["x", "y", "altura"])
    tid = admin.get(_url(pid, "/status")).get_json()["datasets"][0]["id"]
    r = admin.post(_url(pid, "/run"), headers=_headers(admin),
                   json={"sensor_ref": "landsat7", "sensor_other": "modis", "target_id": tid})
    job = r.get_json()["job_id"]
    status, log = wait_job(app, job, timeout=300)
    assert status == "done", log
    res = admin.get(_url(pid, f"/resultados/{job}")).get_json()["resultado"]
    assert res["estaciones"]["estaciones"] == 300 and 250 < res["filas"]["total"] <= 300
    run_prep(admin, pid, feature_cols=["x", "y", *res["columnas"]])
    assert train_one(admin, pid)["r2"] > 0.9


def test_image_parameters_and_failures(app, admin, tmp_path):
    from datetime import datetime
    pid = make_project(admin)
    body = {"sensor_ref": "landsat7", "sensor_other": "modis"}

    def post(**kw):
        return admin.post(_url(pid, "/run"), json={**body, **kw}, headers=_headers(admin))
    assert "escenas descargadas" in post().get_json()["error"]
    scenes, _ = make_scenes(tmp_path)
    add_scenes(app, pid, scenes, {"landsat7": datetime(2002, 10, 14)})
    assert "shape" in post().get_json()["error"]
    upload_shape(admin, pid)
    for change, msg in [({"sensor_other": "landsat7"}, "diferentes"), ({"sensor_other": "sentinel2"}, "escenas"),
                        ({"date_from": "2020/01/01"}, "AAAA-MM-DD"), ({"cell_m": 100}, "más grueso"),
                        ({"date_from": "2021-01-01", "date_to": "2020-01-01"}, "anterior"),
                        ({"target_id": 99}, "objetivo"), ({"source": "x"}, "Origen")]:
        r = post(**change)
        assert r.status_code == 400 and msg in r.get_json()["error"], (change, r.get_json())
    status, log = wait_job(app, post(date_from="2020-01-01").get_json()["job_id"], timeout=120)
    assert status == "error" and "No hay escenas completas de Landsat" in log      # Landsat es de 2002
    status, log = wait_job(app, post().get_json()["job_id"], timeout=300)
    assert status == "done" and "no se solapan" in log


def _url(pid, tail=""):
    return f"/projects/{pid}/armonizacion{tail}"


def _upload_both(admin, pid):
    for n in ("landsat", "modis"):
        upload_and_map(admin, pid, DATASETS / f"{n}_model.csv")
    ds = admin.get(_url(pid, "/status")).get_json()["datasets"]
    assert [d["sensor"] for d in ds] == ["landsat7", "modis"]
    return {"ref_id": ds[0]["id"], "other_id": ds[1]["id"], "sensor_ref": "landsat7", "sensor_other": "modis",
            "source": "datasets", "combine": "promedio"}


def test_page_and_validation(app, admin):
    pid = make_project(admin)
    html = admin.get(_url(pid)).get_data(as_text=True)
    assert "Armonización de satélites" in html and "Claverie" in html and "hz-form" in html
    body = _upload_both(admin, pid)
    for change, msg in [({"ref_id": None}, "Elija el dataset"), ({"other_id": body["ref_id"]}, "dos datasets diferentes"),
                        ({"other_id": 999}, "mapeo confirmado"), ({"sensor_other": "landsat7"}, "satélites diferentes"),
                        ({"sensor_ref": "x"}, "satélite"), ({"cell_m": 5}, "Celda"), ({"cell_m": "nan"}, "Celda"),
                        ({"holdout_pct": 90}, "Reserva"), ({"combine": "x"}, "Modo"),
                        ({"combine": "referencia"}, "use el promedio"), ({"seed": "a"}, "Semilla")]:
        r = admin.post(_url(pid, "/run"), json={**body, **change}, headers=_headers(admin))
        assert r.status_code == 400 and msg in r.get_json()["error"], (change, r.get_json())


def test_job_creates_active_dataset_that_trains(app, admin):
    pid = make_project(admin)
    body = _upload_both(admin, pid)
    r = admin.post(_url(pid, "/run"), json=body, headers=_headers(admin))
    assert r.status_code == 202, r.get_json()
    job = r.get_json()["job_id"]
    status, log = wait_job(app, job, timeout=120)
    assert status == "done", log
    assert "azul band1↔band3" in log and "AVISO" in log and "Listo para Preparación" in log
    st = admin.get(_url(pid, "/status")).get_json()
    new = next(d for d in st["datasets"] if d["active"])
    assert new["filename"] == f"armonizado_landsat7_modis_{job}.csv" and new["n_rows"] == 424 and new["sensor"] is None
    res = admin.get(_url(pid, f"/resultados/{job}")).get_json()["resultado"]
    assert len(res["bandas"]) == 6 and len(res["puntos"]["nir"]) == res["coincidentes"]["validacion"]
    ds = pd.read_csv(io.BytesIO(admin.get(_url(pid, f"/resultados/{job}/dataset.csv")).data))
    assert len(ds) == 424 and ds.band1.between(0, 1).all()
    cells = pd.read_csv(io.BytesIO(admin.get(_url(pid, f"/resultados/{job}/celdas.csv")).data))
    assert {"origen", "conjunto", "nir_otro_ajustado", "value"} <= set(cells.columns)
    # sirve de entrada a Preparación y Modelado, y Validación lo reconoce
    feats = ["x", "y", "band1", "band2", "band3", "band4", "band5", "band7"]
    run_prep(admin, pid, feature_cols=feats)
    assert train_one(admin, pid)["r2"] > 0.6
    assert len(admin.get(f"/projects/{pid}/validacion/status").get_json()["datasets"]) == 3
    # los resultados de otro proyecto no se ven
    other = make_project(admin, name="Otro")
    for tail in ("", "/celdas.csv", "/dataset.csv"):
        assert admin.get(_url(other, f"/resultados/{job}{tail}")).status_code == 404


def test_failed_job_leaves_project_untouched(app, admin):
    pid = make_project(admin)
    body = _upload_both(admin, pid)
    before = admin.get(_url(pid, "/status")).get_json()["datasets"]
    r = admin.post(_url(pid, "/run"), json={**body, "cell_m": 100}, headers=_headers(admin))
    status, log = wait_job(app, r.get_json()["job_id"], timeout=120)
    assert status == "error" and "píxel más grueso" in log
    assert admin.get(_url(pid, "/status")).get_json()["datasets"] == before
    assert admin.get(_url(pid, f"/resultados/{r.get_json()['job_id']}")).status_code == 404


def test_synthetic_target_is_marked(app, admin, tmp_path):
    pid = make_project(admin)
    src = tmp_path / "r3_landsat7_corrida1_IRRADIANCIA_SINTETICA.csv"
    src.write_bytes((DATASETS / "landsat_model.csv").read_bytes())
    upload_and_map(admin, pid, src)
    upload_and_map(admin, pid, DATASETS / "modis_model.csv")
    ds = admin.get(_url(pid, "/status")).get_json()["datasets"]
    r = admin.post(_url(pid, "/run"), headers=_headers(admin),
                   json={"ref_id": ds[0]["id"], "other_id": ds[1]["id"], "sensor_ref": "landsat7", "sensor_other": "modis",
                         "source": "datasets"})
    status, log = wait_job(app, r.get_json()["job_id"], timeout=120)
    assert status == "done", log
    new = admin.get(_url(pid, "/status")).get_json()["datasets"][-1]
    assert new["sintetico"] and new["filename"].endswith("_IRRADIANCIA_SINTETICA.csv")


def test_requires_admin(app):
    c = app.test_client()
    assert c.get(_url(1)).status_code in (302, 401, 403)
    assert c.post(_url(1, "/run"), json={}).status_code in (302, 400, 401, 403)
