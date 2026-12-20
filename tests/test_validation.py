"""Sprint 9: validación cruzada aleatoria vs. espacial por bloques y comparación pareada Landsat vs. MODIS.

Usa los datasets reales del TFM (landsat_model.csv y modis_model.csv: 434 y 445 estaciones, 424 comunes con la misma
irradiancia medida)."""
from __future__ import annotations

import io
import shutil

import numpy as np
import pandas as pd
import pytest

from app.validation import spatial as sp
from conftest import ROOT
from helpers import _headers, make_project, upload_and_map, wait_job

DATASETS = ROOT / "Datasets"
FEATS = ["x", "y"] + [f"band{i}" for i in range(1, 8)]
MODEL = {"scaler": "minmax", "kernel": "rbf", "C": 10.0, "gamma": 0.6158, "epsilon": 0.1}


def ref_frames():
    return {n: pd.read_csv(DATASETS / f"{n}_model.csv").rename(columns={"latitude": "x", "longitude": "y"})
            for n in ("landsat", "modis")}


# ------------------------------------------------------------------ pliegues
def test_random_folds_are_balanced_and_reproducible():
    f = sp.folds_random(103, 5, 1)
    counts = np.bincount(f)
    assert len(counts) == 5 and counts.max() - counts.min() <= 1
    assert np.array_equal(f, sp.folds_random(103, 5, 1)) and not np.array_equal(f, sp.folds_random(103, 5, 2))
    with pytest.raises(ValueError):
        sp.folds_random(5, 5, 0)
    with pytest.raises(ValueError):
        sp.folds_random(50, 1, 0)


def test_spatial_folds_keep_blocks_whole():
    rng = np.random.default_rng(0)
    x, y = rng.uniform(0, 100_000, 600), rng.uniform(0, 80_000, 600)
    f = sp.folds_spatial(x, y, 20_000, 5, 3)
    b = sp.block_ids(x, y, 20_000)
    for blk in np.unique(b):
        assert len(set(f[b == blk])) == 1                         # un bloque nunca se parte
    counts = np.bincount(f)
    assert len(counts) == 5 and counts.min() > 0.5 * counts.max()   # balanceado por estaciones
    # pocos bloques: k se reduce; un solo bloque: error
    assert len(np.unique(sp.folds_spatial(x, y, 60_000, 5, 3))) == 4
    with pytest.raises(ValueError, match="un solo bloque"):
        sp.folds_spatial(x, y, 1_000_000, 5, 3)


def test_spatial_folds_put_test_stations_farther_from_training():
    df = ref_frames()["landsat"]
    rnd = sp.nearest_train_distance(df.x, df.y, sp.folds_random(len(df), 5, 0))
    spa = sp.nearest_train_distance(df.x, df.y, sp.folds_spatial(df.x, df.y, 40_000, 5, 0))
    assert spa.mean() > 1.8 * rnd.mean()


# ------------------------------------------------------------------ alineación y prueba pareada
def test_align_sources_uses_common_stations_and_checks_target():
    fr = ref_frames()
    data, info = sp.align_sources(fr, "value")
    assert info["estaciones_por_fuente"] == {"landsat": 434, "modis": 445} and info["estaciones_comunes"] == 424
    assert len(data) == 424 and "landsat:band1" in data and "modis:band1" in data
    bad = {k: v.copy() for k, v in fr.items()}
    common = (bad["modis"].x.round(1).isin(data.x.round(1))) & (bad["modis"].y.round(1).isin(data.y.round(1)))
    bad["modis"].loc[common.idxmax(), "value"] += 50                     # una estación común con otra medición
    with pytest.raises(ValueError, match="no coincide en 1 "):
        sp.align_sources(bad, "value")


def test_paired_test_detects_better_source():
    rng = np.random.default_rng(1)
    y = rng.normal(200, 15, 300)
    a, b = y + rng.normal(0, 3, 300), y + rng.normal(0, 8, 300)
    t = sp.paired_test(y, a, b)
    assert t["p_valor"] < 1e-6 and t["gana_a"] > t["gana_b"] and t["mediana_diferencia"] < 0
    same = sp.paired_test(y, y, y)
    assert same["p_valor"] is None and same["empates"] == 300


# ------------------------------------------------------------------ experimento con los datos reales del TFM
def test_experiment_landsat_beats_modis_and_random_cv_is_optimistic():
    res = sp.run_experiment(ref_frames(), {"landsat": FEATS, "modis": FEATS}, "value",
                            {"k": 5, "seed": 2025, "block_sizes": [10_000, 40_000], "auto_block": True,
                             "model": MODEL, "paired": True})
    vg = res["variograma"]
    assert vg["range"] and 50_000 < vg["range"] < 400_000
    assert res["esquemas"][0] == "aleatoria" and len(res["esquemas"]) == 4          # + rango del variograma
    by = {(r["fuente"], r["esquema"]): r for r in res["resultados"]}
    honest = res["esquemas"][-1]
    for f in ("landsat", "modis"):
        assert by[(f, honest)]["rmse"] > by[(f, "aleatoria")]["rmse"]               # la aleatoria es optimista
        assert by[(f, honest)]["optimismo_pct"] > 10
        assert by[(f, honest)]["dist_media_km"] > 3 * by[(f, "aleatoria")]["dist_media_km"]
    assert by[("landsat", honest)]["rmse"] < by[("modis", honest)]["rmse"]
    pair = next(p for p in res["pareadas"] if p["esquema"] == honest)
    assert pair["a"] == "landsat" and pair["p_valor"] < 0.05 and pair["mediana_diferencia"] < 0
    oof = res["oof"]
    assert len(oof) == 424 * 2 * 4 and oof.predicho.notna().all()
    # mismos pliegues para ambas fuentes (comparación pareada)
    for s in res["esquemas"]:
        a = oof[(oof.esquema == s) & (oof.fuente == "landsat")].pliegue.to_numpy()
        b = oof[(oof.esquema == s) & (oof.fuente == "modis")].pliegue.to_numpy()
        assert np.array_equal(a, b)


def test_reviewer_fixes_skip_buffer_dedupe_block_test():
    fr = ref_frames()
    # bloque demasiado grande: se omite y el experimento sigue
    dup = fr["landsat"].copy()
    dup = pd.concat([dup, dup.iloc[:5]], ignore_index=True)        # 5 filas repetidas → se promedian
    res = sp.run_experiment({"landsat": dup}, {"landsat": FEATS}, "value",
                            {"k": 5, "seed": 3, "block_sizes": [20_000, 5_000_000], "auto_block": False,
                             "buffer_m": 10_000, "model": MODEL})
    assert res["esquemas"] == ["aleatoria", "bloques_20km"] and res["omitidos"][0]["bloque_m"] == 5_000_000
    assert res["estaciones"]["duplicados_promediados"]["landsat"] == 5 and res["resultados"][0]["n"] == 434
    blk = res["resultados"][1]
    assert blk["excluidas_por_pliegue"] > 0 and blk["rmse_aleatoria_mismo_k"] > 0
    # prueba pareada por bloques: menos unidades y p más prudente
    p = sp.run_experiment(fr, {"landsat": FEATS, "modis": FEATS}, "value",
                          {"k": 5, "seed": 2025, "block_sizes": [], "auto_block": False, "model": MODEL})["pareadas"][0]
    assert 6 <= p["n_bloques"] < 424 and p["p_bloques"] >= p["p_valor"] and p["mejor"] == "a"


def test_single_source_unpaired():
    fr = {"landsat": ref_frames()["landsat"]}
    res = sp.run_experiment(fr, {"landsat": FEATS}, "value", {"k": 4, "seed": 1, "block_sizes": [20_000],
                                                              "auto_block": False, "model": MODEL})
    assert res["esquemas"] == ["aleatoria", "bloques_20km"] and res["pareadas"] == []
    assert res["resultados"][0]["n"] == 434


# ------------------------------------------------------------------ rutas y trabajo
def _upload_both(admin, pid, tmp_path, synthetic=False):
    up = {}
    for n in ("landsat", "modis"):
        src = DATASETS / f"{n}_model.csv"
        if synthetic and n == "landsat":
            dst = tmp_path / "r3_landsat7_corrida1_IRRADIANCIA_SINTETICA.csv"
            shutil.copyfile(src, dst)
            src = dst
        up[n] = upload_and_map(admin, pid, src)
    return up


def test_page_and_validation(app, admin, tmp_path):
    pid = make_project(admin)
    html = admin.get(f"/projects/{pid}/validacion").get_data(as_text=True)
    assert "Validación del modelado" in html and "Wilcoxon" in html and "vl-form" in html
    r = admin.post(f"/projects/{pid}/validacion/run", json={"dataset_ids": []}, headers=_headers(admin))
    assert r.status_code == 400 and "al menos un dataset" in r.get_json()["error"]
    _upload_both(admin, pid, tmp_path)
    ids = [d["id"] for d in admin.get(f"/projects/{pid}/validacion/status").get_json()["datasets"]]
    assert len(ids) == 2
    for body, msg in [({"dataset_ids": [999]}, "mapeo confirmado"), ({"dataset_ids": ids, "k": 1}, "k"),
                      ({"dataset_ids": ids, "model": {"kernel": "nada"}}, "Kernel"),
                      ({"dataset_ids": ids, "model": {"scaler": "x"}}, "Escalador"),
                      ({"dataset_ids": ids, "block_sizes_km": [0.1]}, "bloque"),
                      ({"dataset_ids": ids, "block_sizes_km": list(range(1, 10))}, "hasta 8")]:
        r = admin.post(f"/projects/{pid}/validacion/run", json=body, headers=_headers(admin))
        assert r.status_code == 400 and msg in r.get_json()["error"], (body, r.get_json())


def test_job_end_to_end_with_reference_datasets(app, admin, tmp_path):
    pid = make_project(admin)
    _upload_both(admin, pid, tmp_path, synthetic=True)
    ds = admin.get(f"/projects/{pid}/validacion/status").get_json()["datasets"]
    assert [d["sintetico"] for d in ds] == [True, False]
    r = admin.post(f"/projects/{pid}/validacion/run",
                   json={"dataset_ids": [d["id"] for d in ds], "k": 5, "block_sizes_km": [10, 40]},
                   headers=_headers(admin))
    assert r.status_code == 202, r.get_json()
    job = r.get_json()["job_id"]
    status, log = wait_job(app, job, timeout=300)
    assert status == "done", log
    assert "Estaciones comunes a todas las fuentes: 424" in log and "Wilcoxon" in log and "objetivo SINTÉTICO" in log
    res = admin.get(f"/projects/{pid}/validacion/experimentos/{job}").get_json()["resultado"]
    assert res["fuentes"] == ["landsat", "modis"] and res["fuentes_info"][0]["sintetico"] is True
    assert res["modelo"]["kernel"] == "rbf" and res["config"]["k"] == 5
    oof = admin.get(f"/projects/{pid}/validacion/experimentos/{job}/oof.csv")
    assert oof.status_code == 200
    df = pd.read_csv(io.BytesIO(oof.data))
    assert set(df.columns) == {"fuente", "esquema", "x", "y", "observado", "predicho", "pliegue"}
    st = admin.get(f"/projects/{pid}/validacion/status").get_json()
    assert st["jobs"][0]["result"]["mejor"] == "landsat"
    # el experimento de otro proyecto no se ve
    other = make_project(admin, name="Otro")
    assert admin.get(f"/projects/{other}/validacion/experimentos/{job}").status_code == 404
    assert admin.get(f"/projects/{other}/validacion/experimentos/{job}/oof.csv").status_code == 404


def test_requires_admin(app):
    c = app.test_client()
    assert c.get("/projects/1/validacion").status_code in (302, 401, 403)
    assert c.post("/projects/1/validacion/run", json={}).status_code in (302, 400, 401, 403)
