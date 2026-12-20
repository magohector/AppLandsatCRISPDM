"""Sprint 8 · módulo 3: procesamiento distribuido (TFM §4.1.3, Ec. 25-30) y dataset R3.

Las pruebas sin servidor validan particiones, SQL, irradiancia sintética, medición y rutas. Las de PostgreSQL
(PG_TEST_HOST, PG_TEST_PORT, PG_TEST_USER y PG_TEST_PASSWORD; se omiten si no existen) siembran reflectancia en
bases desechables t_landsat_<id>/t_modis_<id> y ejecutan el trabajo completo hasta el entrenamiento de un modelo.
"""
from __future__ import annotations

import io
import json
from datetime import date

import numpy as np
import pandas as pd
import pytest

from app.distributed import fragment as fr
from app.distributed import irradiance
from app.reflectance import pgstore
from conftest import ROOT
from helpers import _headers, make_project, run_prep, train_one, wait_job
from test_reflectance import drop_dbs, needs_pg, pg_app  # noqa: F401  (fixture reutilizada)

BANDS = [f"band{i}" for i in range(1, 8)]


# ------------------------------------------------------------------ Ec. 28-29: particiones
@pytest.mark.parametrize("n,p", [(10, 3), (10, 1), (7, 7), (3, 8), (1_000_003, 6)])
def test_partitions_cover_every_row_once(n, p):
    parts = fr.partitions(n, p)
    m = -(-n // p)
    assert parts[0][1] == 0 and parts[-1][2] == n
    assert all(j - i == m for _, i, j in parts[:-1]) and 0 < parts[-1][2] - parts[-1][1] <= m   # t = m o el resto
    assert all(parts[k][2] == parts[k + 1][1] for k in range(len(parts) - 1))                # sin huecos ni solapes
    assert [k for k, _, _ in parts] == list(range(len(parts))) and len(parts) <= p


def test_sql_follows_equations():
    s = "dp_7"
    part = fr.sql_partition(s, 2, 100, 150)
    assert "rn > 100 AND rn <= 150" in part and "count(*) AS c" in part and "sum(band7) AS s_band7" in part
    assert "GROUP BY x_3857, y_3857" in part
    assert fr.sql_union(s, [0, 1, 2]).count("UNION ALL") == 2
    final = fr.sql_final(s)
    assert "sum(s_band1) / NULLIF(sum(c_band1), 0) AS band1" in final and "sum(c) AS n_datos" in final
    assert "avg(band3) AS band3" in fr.sql_sequential(s)
    join = fr.sql_join(s)
    assert "r1.x_3857 AS latitude" in join and "r1.y_3857 AS longitude" in join and "irradiancia_grid_450" in join
    with pytest.raises(ValueError):
        fr.sql_partition("dp_1; DROP TABLE x", 0, 0, 1)


def test_summarize_and_best():
    ms = [{"procesos": p, "segundos": s} for p, s in
          [(1, 4.0), (1, 4.2), (2, 2.1), (2, 2.3), (4, 1.20), (4, 1.3), (8, 1.18), (8, 1.25)]]
    rows = fr.summarize(ms)
    assert [r["procesos"] for r in rows] == [1, 2, 4, 8]
    assert rows[0]["aceleracion"] == pytest.approx(1.0) and rows[2]["aceleracion"] == pytest.approx(4.1 / 1.25)
    assert fr.best(rows) == 4                    # 8 apenas mejora (< 5 %): se prefieren menos procesos
    assert fr.best([]) == 1


def test_max_processes_and_candidates():
    s = {"max_connections": "100", "superuser_reserved_connections": "3", "reserved_connections": "0"}
    assert fr.max_processes(s, active=5) == 90
    assert fr.max_processes({"max_connections": "5", "superuser_reserved_connections": "3"}, 4) == 1
    prof = {"nucleos_logicos": 6, "max_procesos": 90}
    assert fr.candidates(prof) == [1, 2, 3, 4, 6, 8, 12]
    assert fr.candidates({"nucleos_logicos": 6, "max_procesos": 3}) == [1, 2, 3]
    assert fr.candidates(prof, limit=4) == [1, 2, 3, 4]


# ------------------------------------------------------------------ irradiancia sintética (R2)
def test_synthetic_irradiance_matches_target_distribution():
    ref = pd.read_csv(ROOT / "Datasets" / "landsat_model.csv")
    rng = np.random.default_rng(0)
    xs, ys = rng.uniform(-8.79e6, -8.55e6, 5000), rng.uniform(4e4, 3e5, 5000)
    g = irradiance.generate(xs, ys, n=434, seed=11)
    v = g["value"]
    assert len(v) == 434 and set(zip(g["x"], g["y"])) <= set(zip(xs, ys))           # estaciones sobre la malla
    assert v.min() == pytest.approx(ref.value.min()) and v.max() == pytest.approx(ref.value.max())
    assert abs(v.mean() - ref.value.mean()) < 1.0 and abs(v.std() - ref.value.std()) < 1.5
    for q in (0.25, 0.5, 0.75):
        assert abs(np.quantile(v, q) - ref.value.quantile(q)) < 1.5
    assert np.corrcoef(v, g["x"])[0, 1] > 0.2                                         # crece hacia el oriente
    again = irradiance.generate(xs, ys, n=434, seed=11)
    assert np.array_equal(again["value"], v)                                           # reproducible
    assert not np.array_equal(irradiance.generate(xs, ys, n=434, seed=12)["value"], v)
    assert irradiance.quantiles_from(ref.value)[0] == ref.value.min()
    with pytest.raises(ValueError):
        irradiance.generate([], [], 10)


# ------------------------------------------------------------------ rutas sin PostgreSQL
def test_page_without_pg_and_validation(admin):
    pid = make_project(admin)
    page = admin.get(f"/projects/{pid}/distribuido")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "Ec. 28" in html and "SINTÉTICA" in html and "dp-flow" in html
    r = admin.post(f"/projects/{pid}/distribuido/run", json={}, headers=_headers(admin))
    assert r.status_code == 400 and "PG_USER" in r.get_json()["error"]
    assert admin.get(f"/projects/{pid}/distribuido/perfil").status_code == 400
    st = admin.get(f"/projects/{pid}/distribuido/status").get_json()
    assert st["ok"] and st["runs"] == [] and st["pg"]["configured"] is False


def test_params_validation(app, admin):
    app.config.update(PG_HOST="localhost", PG_USER="nadie")
    pid = make_project(admin)
    for body, msg in [({"satellite": "sentinel2"}, "Satélite"), ({"date_from": "2020/01/01"}, "AAAA-MM-DD"), ({"date_to": "2020-13-45"}, "AAAA-MM-DD"),
                      ({"date_from": "2021-01-01", "date_to": "2020-01-01"}, "posterior"),
                      ({"processes": 0}, "Procesos"), ({"processes": "x"}, "Procesos"), ({"repeats": 50}, "repeats")]:
        r = admin.post(f"/projects/{pid}/distribuido/run", json=body, headers=_headers(admin))
        assert r.status_code == 400 and msg in r.get_json()["error"], (body, r.get_json())


def test_requires_admin(app):
    client = app.test_client()                   # sin sesión
    assert client.get("/projects/1/distribuido").status_code in (302, 401, 403)
    assert client.post("/projects/1/distribuido/run", json={}).status_code in (302, 400, 401, 403)


# ------------------------------------------------------------------ PostgreSQL
def seed_reflectance(cfg: dict, pid: int, dates=(date(2002, 10, 14), date(2002, 11, 15), date(2003, 1, 9))) -> pd.DataFrame:
    """Reflectancia sobre los puntos de landsat_model.csv (434) + 266 puntos sin estación, en varias fechas."""
    from sqlalchemy import text

    pgstore.ensure_databases(cfg)
    ref = pd.read_csv(ROOT / "Datasets" / "landsat_model.csv")
    rng = np.random.default_rng(5)
    extra = pd.DataFrame({"latitude": rng.choice(np.arange(-8.79e6, -8.55e6, 450.0), 266, replace=False) + 225,
                          "longitude": rng.choice(np.arange(4.5e4, 2.9e5, 450.0), 266, replace=False) + 225})
    pts = pd.concat([ref[["latitude", "longitude"]], extra], ignore_index=True)
    rows = []
    for d in dates:
        keep = rng.random(len(pts)) > 0.15                                  # nubes: no todos los puntos cada fecha
        for i in np.flatnonzero(keep):
            vals = {b: float(abs(rng.normal(0.1 * (k + 1), 0.02))) for k, b in enumerate(BANDS)}
            vals["band6"] = float(rng.normal(296, 2))
            rows.append({"punto_id": int(i), "x_3857": float(pts.latitude[i]), "y_3857": float(pts.longitude[i]),
                         "fecha": d, **vals})
    df = pd.DataFrame(rows)
    with pgstore.engine(cfg, "landsat7").begin() as conn:
        for d in dates:
            cid = conn.execute(text(
                "INSERT INTO conjunto (proyecto_id, nombre, producto, fecha_inicio, fecha_fin, escenas, resolucion_m) "
                "VALUES (:p, :n, 'landsat-c2-l2', :d, :d, '[]', 450) RETURNING id"),
                {"p": pid, "n": f"landsat7_{d:%Y-%m-%d}", "d": d}).scalar()
            sub = df[df.fecha == d]
            conn.execute(text(
                "INSERT INTO reflectancia (conjunto_id, proyecto_id, punto_id, x_3857, y_3857, fecha, escena, "
                + ", ".join(BANDS) + ") VALUES (:c, :p, :punto_id, :x_3857, :y_3857, :fecha, 'sintetica', "
                + ", ".join(":" + b for b in BANDS) + ")"),
                [{"c": cid, "p": pid, **r} for r in sub.to_dict("records")])
    return df


@needs_pg
def test_distributed_job_builds_r3_dataset_for_pipeline(pg_app, admin):  # noqa: F811
    cfg = pgstore.pg_config(pg_app.config)
    pid = make_project(admin)
    df = seed_reflectance(cfg, pid)
    other = make_project(admin, name="Otro proyecto")
    seed_reflectance(cfg, other, dates=(date(2002, 10, 14),))                # no debe mezclarse

    r = admin.post(f"/projects/{pid}/distribuido/run", json={"satellite": "landsat7", "processes": "auto",
                                                              "repeats": 1, "max_processes": 4},
                   headers=_headers(admin))
    assert r.status_code == 202, r.get_json()
    job_id = r.get_json()["job_id"]
    status, log = wait_job(pg_app, job_id, timeout=300)
    assert status == "done", log
    assert "coinciden" in log and "SINTÉTICA" in log and "Procesos elegidos" in log
    assert "4 procesos de PostgreSQL distintos" in log                          # una conexión = un proceso

    with pg_app.app_context():
        from app.extensions import db
        from app.models import Dataset, Job
        job = db.session.get(Job, job_id)
        assert "PG_" not in job.params_json
        res = json.loads(job.result_json)
        ds = db.session.get(Dataset, res["dataset_id"])
        assert ds.is_active and ds.mapping.confirmed and "SINTETICA" in ds.filename
        assert ds.mapping.target_col == "value" and ds.mapping.x_col == "latitude"
    assert res["n"] == len(df) and res["control"]["dif_max"] < 1e-9
    assert [m["procesos"] for m in res["medicion"]] == [1, 2, 3, 4]

    # R1 = promedio por punto (Ec. 25) de la reflectancia sembrada, solo para los puntos con estación
    exp = df.groupby(["x_3857", "y_3857"])[BANDS].mean().reset_index()
    out = admin.get(f"/projects/{pid}/distribuido/corridas/landsat7/{res['corrida']}.csv")
    assert out.status_code == 200
    r3 = pd.read_csv(io.BytesIO(out.data))
    assert list(r3.columns) == ["latitude", "longitude", *BANDS, "value", "irradiancia_sintetica"]
    assert r3.irradiancia_sintetica.all() and len(r3) == res["r3"] == res["irradiancia"]["estaciones"] == 434
    merged = r3.merge(exp, left_on=["latitude", "longitude"], right_on=["x_3857", "y_3857"], suffixes=("", "_e"))
    assert len(merged) == len(r3)
    for b in BANDS:
        assert np.allclose(merged[b], merged[b + "_e"])
    assert 188.4 < r3.value.min() and r3.value.max() < 247.4

    # el esquema temporal se borró y la corrida quedó registrada
    with fr.connect(cfg, "landsat7") as conn:
        assert conn.execute("SELECT count(*) FROM pg_namespace WHERE nspname LIKE 'dp\\_%'").fetchone()[0] == 0
        row = conn.execute("SELECT estado, procesos, n FROM corrida_distribuida WHERE id = %s",
                           (res["corrida"],)).fetchone()
        assert row[0] == "terminada" and row[2] == len(df)
    st = admin.get(f"/projects/{pid}/distribuido/status").get_json()
    assert st["runs"][0]["id"] == res["corrida"] and st["runs"][0]["medicion"]

    # el dataset R3 entra al pipeline: preparación y un modelo SVR
    prep = run_prep(admin, pid)
    model = train_one(admin, pid, preparation_id=prep["preparation_id"] if "preparation_id" in prep else 1)
    assert model


@needs_pg
def test_fixed_processes_reuse_irradiance_and_period(pg_app, admin):  # noqa: F811
    cfg = pgstore.pg_config(pg_app.config)
    pid = make_project(admin)
    df = seed_reflectance(cfg, pid)
    body = {"satellite": "landsat7", "processes": 3, "date_from": "2002-11-01", "date_to": "2003-12-31",
            "stations": 50, "seed": 7}
    job = admin.post(f"/projects/{pid}/distribuido/run", json=body, headers=_headers(admin)).get_json()["job_id"]
    status, log = wait_job(pg_app, job, timeout=300)
    assert status == "done", log
    assert "50 estaciones con irradiancia SINTÉTICA (semilla 7)" in log and "Ec. 28-30 con 3 procesos" in log
    with pg_app.app_context():
        from app.extensions import db
        from app.models import Job
        res = json.loads(db.session.get(Job, job).result_json)
    assert res["n"] == int((df.fecha >= date(2002, 11, 1)).sum()) and res["medicion"] == []
    job2 = admin.post(f"/projects/{pid}/distribuido/run", json={**body, "processes": 2},
                      headers=_headers(admin)).get_json()["job_id"]
    status, log2 = wait_job(pg_app, job2, timeout=300)
    assert status == "done" and "se usan las 50 estaciones ya guardadas" in log2


@needs_pg
def test_partial_nulls_and_orphan_cleanup(pg_app, admin):  # noqa: F811
    """Una banda nula en parte de las fechas: Ec. 30 divide por el conteo de la banda (= avg). Y un esquema dp_*
    huérfano de una corrida interrumpida se borra al empezar."""
    cfg = pgstore.pg_config(pg_app.config)
    pid = make_project(admin)
    seed_reflectance(cfg, pid)
    with fr.connect(cfg, "landsat7") as conn:
        conn.execute("UPDATE reflectancia SET band6 = NULL WHERE punto_id % 3 = 0 AND fecha = '2002-10-14'")
        fr.ensure_tables(cfg, "landsat7")
        conn.execute("CREATE SCHEMA dp_987654")
    job = admin.post(f"/projects/{pid}/distribuido/run", json={"processes": 3, "seed": 0},
                     headers=_headers(admin)).get_json()["job_id"]
    status, log = wait_job(pg_app, job, timeout=300)
    assert status == "done", log
    assert "coinciden" in log and "corrida interrumpida" in log and "(semilla 0)" in log
    with fr.connect(cfg, "landsat7") as conn:
        assert conn.execute("SELECT count(*) FROM pg_namespace WHERE nspname LIKE 'dp\\_%'").fetchone()[0] == 0


@needs_pg
def test_without_reflectance_reports_error(pg_app, admin):  # noqa: F811
    cfg = pgstore.pg_config(pg_app.config)
    pgstore.ensure_databases(cfg)
    pid = make_project(admin)
    job = admin.post(f"/projects/{pid}/distribuido/run", json={"processes": 2},
                     headers=_headers(admin)).get_json()["job_id"]
    status, log = wait_job(pg_app, job, timeout=120)
    assert status == "error" and "procese escenas en el módulo Reflectancia" in log
