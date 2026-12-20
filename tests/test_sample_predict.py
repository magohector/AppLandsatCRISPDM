"""Consulta por clic, predicción en un punto y en lote (CSV) para despliegues admin y públicos (sprint 3, §6.3 y §7).

Los fixtures de módulo crean un proyecto de regresión y otro de clasificación en Nariño con malla gruesa,
kriging real y publicación. La prueba de rate limit va al final porque agota el cupo público del minuto.
"""
import io

import joblib
import numpy as np
import pytest
from sqlalchemy import select

from app.blueprints._common import storage_for
from app.extensions import db
from app.geo.sample import lonlat_to_xy
from app.models import Deployment, Preparation
from helpers import make_grid, make_project, publish_dep, run_prep, train_one, upload_and_map, upload_shape, wait_job

ADMIN_HDR = "X-CSRF-Token"
BANDS = [f"band{i}" for i in range(1, 8)]
LAT, LON = 1.2, -77.3            # dentro del polígono de Nariño (malla gruesa)
OUT_LAT, OUT_LON = 0.0, 0.0      # fuera del polígono


def _kriging_and_publish(app, client, pid, model_id, prep_id):
    client.post(f"/projects/{pid}/evaluacion/select", json={"model_id": model_id},
                headers={ADMIN_HDR: client.csrf})
    r = client.post(f"/projects/{pid}/despliegue/kriging",
                    json={"sources": ["predicted"], "variogram_model": "spherical", "nlags": 20,
                          "block_size": 5000}, headers={ADMIN_HDR: client.csrf})
    assert r.status_code == 202, r.get_json()
    status, log = wait_job(app, r.get_json()["job_id"])
    assert status == "done", log
    with app.app_context():
        did = db.session.execute(select(Deployment.id).where(Deployment.project_id == pid)
                                 .order_by(Deployment.id.desc())).scalars().first()
    pub = publish_dep(client, pid, did, allow_public_predict=True)
    return did, pub["slug"]


def _latest_prep(app, pid) -> int:
    with app.app_context():
        return db.session.execute(select(Preparation.id).where(Preparation.project_id == pid)
                                  .order_by(Preparation.id.desc())).scalars().first()


def _sample_features(i: int = 0) -> dict:
    """Valores de banda plausibles (reflectancia) para la prueba de lote y de punto."""
    return {b: round(0.1 + 0.05 * k + 0.01 * i, 4) for k, b in enumerate(BANDS)}


@pytest.fixture(scope="module")
def reg(module_app, module_admin):
    c = module_admin
    pid = make_project(c, "regresion", "Predicción pública regresión")
    upload_and_map(c, pid)
    upload_shape(c, pid)
    make_grid(c, pid, 8000)
    run_prep(c, pid)
    prep_id = _latest_prep(module_app, pid)
    model = train_one(c, pid, preparation_id=prep_id, kernel="rbf")
    did, slug = _kriging_and_publish(module_app, c, pid, model["id"], prep_id)
    return {"pid": pid, "did": did, "slug": slug, "model_id": model["id"], "app": module_app, "client": c}


@pytest.fixture(scope="module")
def clf(module_app, module_admin):
    c = module_admin
    pid = make_project(c, "clasificacion", "Predicción pública clasificación")
    upload_and_map(c, pid)
    upload_shape(c, pid)
    make_grid(c, pid, 8000)
    run_prep(c, pid, n_classes=4, discretize_strategy="equal", stratify=False)
    prep_id = _latest_prep(module_app, pid)
    model = train_one(c, pid, preparation_id=prep_id, kernel="rbf", C=10, gamma=0.6158)
    did, slug = _kriging_and_publish(module_app, c, pid, model["id"], prep_id)
    return {"pid": pid, "did": did, "slug": slug, "model_id": model["id"], "app": module_app, "client": c}


def _anon(app):
    return app.test_client()


# ---------------------------------------------------------------- consulta por clic (§6.3)
def test_sample_admin_contract(reg):
    c = reg["client"]
    r = c.get(f"/api/deployments/{reg['did']}/sample?lat={LAT}&lon={LON}")
    body = r.get_json()
    assert r.status_code == 200 and body["ok"]
    for key in ("lat", "lon", "x", "y", "inside", "value", "std", "class_index", "class_label", "class_color",
                "units", "target_name", "task_type"):
        assert key in body, key
    assert body["inside"] is True and isinstance(body["value"], float) and body["std"] >= 0
    assert body["class_index"] is None and body["class_label"] is None and body["task_type"] == "regresion"
    x, y = lonlat_to_xy(LON, LAT)
    assert body["x"] == pytest.approx(x, rel=1e-9) and body["y"] == pytest.approx(y, rel=1e-9)


def test_sample_public_contract_has_no_internal_ids(reg):
    anon = _anon(reg["app"])
    r = anon.get(f"/p/{reg['slug']}/sample?lat={LAT}&lon={LON}")
    body = r.get_json()
    assert r.status_code == 200 and body["inside"] is True
    assert not {"id", "path", "project_id", "model_id", "did"} & set(body)


def test_sample_outside_polygon(reg):
    c = reg["client"]
    body = c.get(f"/api/deployments/{reg['did']}/sample?lat={OUT_LAT}&lon={OUT_LON}").get_json()
    assert body["inside"] is False and body["value"] is None and body["std"] is None
    assert body["class_index"] is None


def test_sample_invalid_coordinates_400(reg):
    c = reg["client"]
    r = c.get(f"/api/deployments/{reg['did']}/sample?lat=abc&lon={LON}")
    assert r.status_code == 400
    assert r.get_json()["error"] == "lat y lon deben ser números válidos"
    assert c.get(f"/api/deployments/{reg['did']}/sample?lat=95&lon={LON}").status_code == 400


def test_unknown_slug_404(module_app):
    assert _anon(module_app).get(f"/p/no-existe-{id(module_app)}/sample?lat=1&lon=-77").status_code == 404


# ---------------------------------------------------------------- formulario y predicción en un punto (§7)
def test_predict_form_groups_exclude_coordinates(reg):
    c = reg["client"]
    body = c.get(f"/api/deployments/{reg['did']}/predict-form").get_json()
    assert body["ok"] and body["task_type"] == "regresion"
    keys = [g["key"] for g in body["groups"]]
    assert "coordenadas" not in keys and "reflectancia" in keys and "termica" in keys
    feats = {f["name"]: f for g in body["groups"] for f in g["features"]}
    assert "x" not in feats and "y" not in feats
    band = feats["band1"]
    assert band["min"] < band["max"] and band["step"] >= 1e-6 and band["min"] <= band["mean"] <= band["max"]


def test_predict_point_matches_pipeline(reg):
    """La predicción del servicio coincide con pipe.predict sobre la misma fila (rel 1e-6)."""
    c = reg["client"]
    feats = _sample_features(0)
    r = c.post(f"/api/deployments/{reg['did']}/predict", json={"lat": LAT, "lon": LON, "features": feats},
               headers={ADMIN_HDR: c.csrf})
    body = r.get_json()
    assert r.status_code == 200 and body["ok"], body
    assert body["task_type"] == "regresion" and body["class_index"] is None
    assert body["probabilities"] is None and body["agree"] is None
    assert body["diff"] is not None and body["layer"] is not None

    with reg["app"].app_context():
        from app.models import ModelRun

        run = db.session.get(ModelRun, reg["model_id"])
        pipe = joblib.load(storage_for(run.project).abs(run.model_path))
        names = run.feature_ranges["names"]
    x, y = lonlat_to_xy(LON, LAT)
    row = {"x": x, "y": y, **feats}
    expected = float(pipe.predict(np.array([[row[n] for n in names]], dtype=float))[0])
    assert body["value"] == pytest.approx(expected, rel=1e-6)


def test_predict_missing_variable_400(reg):
    c = reg["client"]
    feats = _sample_features(0)
    feats.pop("band3")
    r = c.post(f"/api/deployments/{reg['did']}/predict", json={"lat": LAT, "lon": LON, "features": feats},
               headers={ADMIN_HDR: c.csrf})
    assert r.status_code == 400
    assert "band3" in r.get_json()["error"]


def test_predict_non_numeric_400(reg):
    c = reg["client"]
    feats = _sample_features(0)
    feats["band2"] = "hola"
    r = c.post(f"/api/deployments/{reg['did']}/predict", json={"lat": LAT, "lon": LON, "features": feats},
               headers={ADMIN_HDR: c.csrf})
    assert r.status_code == 400 and "band2" in r.get_json()["error"]


def test_predict_out_of_range_is_warning_not_error(reg):
    c = reg["client"]
    feats = _sample_features(0)
    feats["band3"] = 50.0
    r = c.post(f"/api/deployments/{reg['did']}/predict", json={"lat": LAT, "lon": LON, "features": feats},
               headers={ADMIN_HDR: c.csrf})
    body = r.get_json()
    assert r.status_code == 200
    assert any("band3" in w and "fuera del rango" in w for w in body["warnings"]), body["warnings"]


def test_public_predict_without_csrf_header(reg):
    """Los POST públicos están exentos de CSRF (H9): sin cabecera ni sesión responde 200."""
    anon = _anon(reg["app"])
    r = anon.post(f"/p/{reg['slug']}/predict", json={"lat": LAT, "lon": LON, "features": _sample_features(0)})
    assert r.status_code == 200, r.get_json()


def test_public_predict_disabled_403(reg):
    c = reg["client"]
    c.post(f"/projects/{reg['pid']}/despliegue/{reg['did']}/allow-public-predict", json={"allow": False},
           headers={ADMIN_HDR: c.csrf})
    anon = _anon(reg["app"])
    r = anon.get(f"/p/{reg['slug']}/predict-form")
    assert r.status_code == 403
    assert r.get_json()["error"] == "La predicción pública no está habilitada"
    assert anon.post(f"/p/{reg['slug']}/predict", json={"lat": LAT, "lon": LON, "features": {}}).status_code == 403
    c.post(f"/projects/{reg['pid']}/despliegue/{reg['did']}/allow-public-predict", json={"allow": True},
           headers={ADMIN_HDR: c.csrf})


def test_public_predict_form_has_no_internal_ids(reg):
    body = _anon(reg["app"]).get(f"/p/{reg['slug']}/predict-form").get_json()
    assert body["ok"] and "groups" in body
    assert not {"id", "path", "did"} & set(body)


# ---------------------------------------------------------------- lote CSV (§7.2)
def _csv_bytes(rows, header=None, sep=","):
    head = header or ["lat", "lon"] + BANDS
    lines = [sep.join(head)] + [sep.join(str(v) for v in r) for r in rows]
    return ("\n".join(lines) + "\n").encode("utf-8")


def _post_csv(client, url, data: bytes, name="puntos.csv"):
    return client.post(url, data={"file": (io.BytesIO(data), name)}, content_type="multipart/form-data",
                       headers={ADMIN_HDR: client.csrf} if getattr(client, "csrf", None) else {})


def test_predict_csv_rows_and_row_error(reg):
    c = reg["client"]
    good = [LAT, LON] + [_sample_features(0)[b] for b in BANDS]
    bad = [LAT, LON, "abc"] + [0.2] * 6
    data = _csv_bytes([good, bad])
    r = _post_csv(c, f"/api/deployments/{reg['did']}/predict-csv", data)
    body = r.get_json()
    assert r.status_code == 200 and body["ok"]
    assert body["n"] == 2 and body["n_errors"] == 1
    assert body["rows"][0]["error"] is None and body["rows"][0]["value"] is not None
    assert body["rows"][1]["error"] and body["rows"][1]["value"] is None
    point = c.post(f"/api/deployments/{reg['did']}/predict", json={"lat": LAT, "lon": LON,
                                                                   "features": _sample_features(0)},
                   headers={ADMIN_HDR: c.csrf}).get_json()
    assert body["rows"][0]["value"] == pytest.approx(point["value"], rel=1e-6)


def test_predict_csv_accepts_aliases_and_semicolons(reg):
    c = reg["client"]
    head = ["Latitude", "LNG"] + BANDS
    row = [LAT, LON] + [_sample_features(1)[b] for b in BANDS]
    data = _csv_bytes([row], header=head, sep=";")
    r = _post_csv(c, f"/api/deployments/{reg['did']}/predict-csv", data)
    assert r.status_code == 200 and r.get_json()["n"] == 1


def test_predict_csv_missing_columns_400(reg):
    c = reg["client"]
    head = ["lat", "lon"] + [b for b in BANDS if b != "band3"]
    data = _csv_bytes([[LAT, LON] + [0.2] * 6], header=head)
    r = _post_csv(c, f"/api/deployments/{reg['did']}/predict-csv", data)
    assert r.status_code == 400 and "band3" in r.get_json()["error"]


def test_public_csv_row_limit_400(reg):
    anon = _anon(reg["app"])
    rows = [[LAT, LON] + [0.2] * 7 for _ in range(201)]
    r = _post_csv(anon, f"/p/{reg['slug']}/predict-csv", _csv_bytes(rows))
    assert r.status_code == 400
    assert "200 filas" in r.get_json()["error"]


def test_csv_too_big_413(reg):
    """Más de 1 MB → 413 (antes que el límite de filas, que aquí no se alcanza: 1500 < 2000)."""
    c = reg["client"]
    head = ["lat", "lon"] + BANDS + ["nota"]
    rows = [[LAT, LON] + [0.2] * 7 + ["n" * 800] for _ in range(1500)]
    r = _post_csv(c, f"/api/deployments/{reg['did']}/predict-csv", _csv_bytes(rows, header=head))
    assert r.status_code == 413


# ---------------------------------------------------------------- clasificación (§7 y §5)
def test_clf_sample_and_predict_contract(clf):
    c = clf["client"]
    s = c.get(f"/api/deployments/{clf['did']}/sample?lat={LAT}&lon={LON}").get_json()
    assert s["task_type"] == "clasificacion" and s["inside"] is True
    assert s["class_index"] in (0, 1, 2, 3) and isinstance(s["class_label"], str) and s["class_color"].startswith("#")

    body = c.post(f"/api/deployments/{clf['did']}/predict", json={"lat": LAT, "lon": LON,
                                                                   "features": _sample_features(0)},
                  headers={ADMIN_HDR: c.csrf}).get_json()
    assert body["task_type"] == "clasificacion" and body["value"] is None
    assert body["class_index"] in (0, 1, 2, 3)
    assert isinstance(body["agree"], bool) and body["diff"] is None
    total = sum(p["p"] for p in body["probabilities"])
    assert total == pytest.approx(1.0, abs=1e-6)
    assert body["layer"] is not None


def test_clf_predict_csv_has_class_columns(clf):
    c = clf["client"]
    rows = [[LAT, LON] + [_sample_features(0)[b] for b in BANDS]]
    body = _post_csv(c, f"/api/deployments/{clf['did']}/predict-csv", _csv_bytes(rows)).get_json()
    assert body["task_type"] == "clasificacion" and body["n"] == 1
    assert body["rows"][0]["class_index"] in (0, 1, 2, 3) and body["rows"][0]["agree"] in (True, False)


# ---------------------------------------------------------------- límite de tasa (último: agota el cupo)
def test_public_predict_rate_limit_429_last(reg):
    anon = _anon(reg["app"])
    statuses = []
    for _ in range(31):
        statuses.append(anon.post(f"/p/{reg['slug']}/predict", json={"lat": LAT, "lon": LON,
                                                                      "features": _sample_features(0)}).status_code)
    assert statuses[-1] == 429
    last = anon.post(f"/p/{reg['slug']}/predict", json={"lat": LAT, "lon": LON, "features": _sample_features(0)})
    assert last.status_code == 429 and int(last.headers["Retry-After"]) >= 1
    assert "Demasiadas solicitudes" in last.get_json()["error"]
