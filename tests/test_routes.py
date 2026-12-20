"""Rutas: acceso (PA-01), CRUD de proyecto (PA-02), público 404 (PA-13) y flujo extremo a extremo.

Las fixtures `app`, `admin` y `make_user` viven en conftest.py (sesión JWT).
"""
import io
import time
import zipfile
from pathlib import Path

from conftest import login

from app.extensions import db
from app.models import Deployment, Job

NARINO = (lambda r: next((p for p in (Path(__import__("os").environ.get("LANDSAT_TEST_DATA", "")), r / "Conferencia UDENAR", r / "insumos") if str(p) and (p / "Datasets").exists()), r / "insumos"))(Path(__file__).resolve().parents[2])


def _csrf(client, data=None):
    data = dict(data or {})
    data["csrf_token"] = client.csrf
    return data


def test_anonymous_redirected_to_login(app):
    resp = app.test_client().get("/")
    assert resp.status_code == 302
    assert "/auth/login" in resp.headers["Location"]


def test_api_anonymous_gets_401(app):
    resp = app.test_client().get("/api/jobs/1")
    assert resp.status_code == 401
    assert resp.get_json()["ok"] is False


def test_non_admin_gets_403(app, make_user):
    make_user(email="viewer@test.com", role="viewer")
    client = app.test_client()
    assert login(client, "viewer@test.com").status_code == 302
    assert client.get("/").status_code == 403


def test_dev_login_removed(app):
    client = app.test_client()
    assert client.get("/auth/dev-login").status_code == 404
    assert client.get("/auth/google").status_code == 404
    assert client.get("/auth/callback").status_code == 404


def test_login_page_renders(app):
    resp = app.test_client().get("/auth/login")
    assert resp.status_code == 200
    assert b'type="password"' in resp.data
    assert "Entrar con Google".encode() not in resp.data


def test_create_project_and_detail(admin):
    resp = admin.post("/projects/new", data=_csrf(admin, {"name": "Irradiancia Nariño", "target_name": "value",
                                                          "units": "kW/m²", "territory": "Nariño"}))
    assert resp.status_code == 302
    resp = admin.get("/projects/1")
    assert resp.status_code == 200
    assert "Irradiancia Nariño".encode() in resp.data


def test_csrf_required_on_post(admin):
    resp = admin.post("/projects/new", data={"name": "Sin token"})
    assert resp.status_code == 400


def test_public_404_for_unknown_slug(app):
    assert app.test_client().get("/p/no-existe").status_code == 404


def _wait_job(app, job_id, timeout=600):
    deadline = time.time() + timeout
    while time.time() < deadline:
        with app.app_context():
            job = db.session.get(Job, job_id)
            db.session.refresh(job)
            if job.status in ("done", "error", "cancelled"):
                return job.status, job.log
        time.sleep(1.0)
    raise AssertionError("El trabajo no terminó a tiempo")


def _shape_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for ext in ("shp", "shx", "dbf", "prj"):
            zf.write(NARINO / "narino" / f"narino_3857.{ext}", arcname=f"narino_3857.{ext}")
    return buf.getvalue()


def test_end_to_end_flow(app, admin):
    """PA-02 a PA-13 en Nariño: CSV, shape, malla, mapeo, preparación, modelo manual, evaluación,
    kriging, descargas, publicación y acceso público."""
    admin.post("/projects/new", data=_csrf(admin, {"name": "E2E Nariño", "target_name": "value", "units": "kW/m²"}))

    csv_bytes = (NARINO / "Datasets" / "landsat_model.csv").read_bytes()
    r = admin.post("/projects/1/datos/csv", data=_csrf(admin, {"file": (io.BytesIO(csv_bytes), "landsat_model.csv")}),
                   content_type="multipart/form-data")
    body = r.get_json()
    assert body["ok"] and body["n_rows"] == 434
    assert body["proposal"]["x_col"] == "latitude" and body["proposal"]["names_inverted"] is True

    r = admin.post("/projects/1/datos/shape", data=_csrf(admin, {"files": (io.BytesIO(_shape_zip()), "narino.zip")}),
                   content_type="multipart/form-data")
    assert r.get_json()["ok"], r.get_json()
    assert 31000 < r.get_json()["area_km2"] < 33000

    grid_bytes = (NARINO / "narino" / "gridNarinio.csv").read_bytes()
    r = admin.post("/projects/1/datos/grid/upload",
                   data=_csrf(admin, {"file": (io.BytesIO(grid_bytes), "gridNarinio.csv")}),
                   content_type="multipart/form-data")
    assert r.get_json()["n_points"] == 109747 and r.get_json()["nx"] == 450

    mapping = {"dataset_id": body["dataset_id"], "x_col": "latitude", "y_col": "longitude", "epsg": 3857,
               "target_col": "value", "feature_cols": ["x", "y"] + [f"band{i}" for i in range(1, 8)]}
    r = admin.post("/projects/1/datos/mapping", json=mapping, headers={"X-CSRF-Token": admin.csrf})
    assert r.get_json()["ok"]

    r = admin.get("/api/projects/1/eda/stats")
    assert r.get_json()["n_rows"] == 434

    r = admin.post("/projects/1/preparacion", json={"feature_cols": ["x", "y"] + [f"band{i}" for i in range(1, 8)],
                                                   "scaler_name": "minmax"},
                   headers={"X-CSRF-Token": admin.csrf})
    prep = r.get_json()
    assert prep["ok"] and prep["n_train"] == 347 and prep["n_test"] == 87

    r = admin.post("/projects/1/modelado/manual",
                   json={"preparation_id": 1, "scaler_name": "minmax", "kernel": "triangle",
                         "C": 7742.63682681, "gamma": 78.476, "coef0": 0.0, "degree": 2, "epsilon": 0.1},
                   headers={"X-CSRF-Token": admin.csrf})
    model = r.get_json()["model"]
    assert model["r2"] >= 0.90, model

    r = admin.post("/projects/1/evaluacion/select", json={"model_id": model["id"]},
                   headers={"X-CSRF-Token": admin.csrf})
    assert r.get_json()["ok"]

    r = admin.post("/projects/1/despliegue/kriging",
                   json={"sources": ["predicted", "original"], "variogram_model": "spherical", "nlags": 450,
                         "block_size": 5000}, headers={"X-CSRF-Token": admin.csrf})
    assert r.status_code == 202, r.get_json()
    job_id = r.get_json()["job_id"]
    status, log = _wait_job(app, job_id)
    assert status == "done", log

    with app.app_context():
        deps = db.session.execute(db.select(Deployment).order_by(Deployment.id)).scalars().all()
        assert all(d.status == "done" for d in deps)
        dep_id = deps[0].id

    for fmt in ("png", "tif3857", "tif4326", "kmz"):
        r = admin.get(f"/projects/1/despliegue/{dep_id}/download/{fmt}")
        assert r.status_code == 200 and len(r.data) > 100, fmt

    r = admin.post(f"/projects/1/despliegue/{dep_id}/publish", json={"title": "Mapa", "description": "Prueba"},
                   headers={"X-CSRF-Token": admin.csrf})
    url = r.get_json()["url"]
    assert url.startswith("/p/")

    anon = app.test_client()
    assert anon.get(url).status_code == 200
    assert anon.get(url + "/overlay.png").status_code == 200
    assert anon.get(url + "/meta.json").get_json()["vmin"] is not None

    admin.post(f"/projects/1/despliegue/{dep_id}/unpublish", json={}, headers={"X-CSRF-Token": admin.csrf})
    assert anon.get(url).status_code == 404


def test_evaluation_page_renders(admin):
    """Regresión: la vista 'select' no debe ocultar sqlalchemy.select."""
    admin.post("/projects/new", data=_csrf(admin, {"name": "P", "target_name": "value", "units": "u"}))
    assert admin.get("/projects/1/evaluacion").status_code == 200
