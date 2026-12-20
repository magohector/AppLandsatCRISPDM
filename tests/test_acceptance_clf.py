"""Aceptación de clasificación con los datos del notebook (sprint 3, §9.3). Marker `acceptance`:
se ejecuta con `pytest -m acceptance` (pytest.ini la excluye por defecto).

Sobre landsat_model.csv: test_size=0.2, random_state=2025, escalador MinMax, sin estratificar.
Los parámetros son los mejores de cada CSV del notebook (columna best_param) y la referencia es su accuracy de prueba.
No se prueban chi2/laplacian/sigmoid (H4).
"""
import ast
import io
import re

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import select

from app.extensions import db
from app.models import Deployment, Preparation
from helpers import (DATASETS, make_grid, make_project, run_prep, train_one, upload_and_map, upload_shape,
                     wait_job)

pytestmark = pytest.mark.acceptance
H = "X-CSRF-Token"
TOL = 0.005

# Mejores parámetros por kernel según los CSV del notebook (C, gamma) y su accuracy de prueba.
EQUAL_RBF = {"C": 12.91549665014884, "gamma": 0.615848211066026}              # 0.8276
EQUAL_RADIAL = {"C": 7742.636826811277, "gamma": 0.0018329807108324356}      # 0.8276
EQUAL_TRIANGLE = {"C": 3.5938136638046276, "gamma": 1.623776739188721}       # 0.8276
EQUAL_COSINE = {"C": 166.81005372000593}                                       # 0.8276
KMEAN_COSINE = {"C": 46.4158883361278}                                         # 0.8161
QUATIL_RADIAL = {"C": 3.5938136638046276, "gamma": 78.47599703514607}         # 0.7011


def _latest_prep(app, pid) -> int:
    with app.app_context():
        return db.session.execute(select(Preparation.id).where(Preparation.project_id == pid)
                                  .order_by(Preparation.id.desc())).scalars().first()


def _best_params(csv_name: str, kernel: str) -> dict:
    """Lee best_param del CSV del notebook para un kernel (acepta np.float64(...))."""
    df = pd.read_csv(DATASETS / csv_name)
    row = df[df["kernel"] == kernel].sort_values("score", ascending=False).iloc[0]
    raw = re.sub(r"np\.float64\(([^)]*)\)", r"\1", row["best_param"])
    params = ast.literal_eval(raw)
    return {k.replace("svc__", ""): v for k, v in params.items()}


@pytest.fixture(scope="module")
def acc(module_app, module_admin):
    c = module_admin
    pid = make_project(c, "clasificacion", "Aceptación clasificación")
    upload_and_map(c, pid, DATASETS / "landsat_model.csv")
    upload_shape(c, pid)
    make_grid(c, pid, 8000)
    run_prep(c, pid, n_classes=4, discretize_strategy="equal", stratify=False)
    prep_equal = _latest_prep(module_app, pid)
    return {"pid": pid, "app": module_app, "client": c, "prep_equal": prep_equal}


def test_equal_rbf_accuracy(acc):
    m = train_one(acc["client"], acc["pid"], preparation_id=acc["prep_equal"], kernel="rbf",
                  C=EQUAL_RBF["C"], gamma=EQUAL_RBF["gamma"], coef0=0, degree=2)
    assert m["accuracy"] == pytest.approx(0.8276, abs=TOL), m["accuracy"]
    acc["rbf"] = m


@pytest.mark.parametrize("kernel,params", [("radial_basic", EQUAL_RADIAL), ("triangle", EQUAL_TRIANGLE),
                                           ("cosine", EQUAL_COSINE)])
def test_equal_other_kernels_accuracy(acc, kernel, params):
    m = train_one(acc["client"], acc["pid"], preparation_id=acc["prep_equal"], kernel=kernel, **params)
    assert m["accuracy"] == pytest.approx(0.8276, abs=TOL), (kernel, m["accuracy"])


def test_kmeans_cosine_accuracy(acc):
    run_prep(acc["client"], acc["pid"], n_classes=4, discretize_strategy="kmeans", stratify=False)
    prep = _latest_prep(acc["app"], acc["pid"])
    m = train_one(acc["client"], acc["pid"], preparation_id=prep, kernel="cosine", **KMEAN_COSINE)
    assert m["accuracy"] == pytest.approx(0.8161, abs=TOL), m["accuracy"]


def test_quantile_radial_basic_accuracy(acc):
    run_prep(acc["client"], acc["pid"], n_classes=4, discretize_strategy="quantile", stratify=False)
    prep = _latest_prep(acc["app"], acc["pid"])
    m = train_one(acc["client"], acc["pid"], preparation_id=prep, kernel="radial_basic", **QUATIL_RADIAL)
    assert m["accuracy"] == pytest.approx(0.7011, abs=TOL), m["accuracy"]


def test_import_equal_csv_36_models_best_0_8276(acc):
    c = acc["client"]
    run_prep(c, acc["pid"], n_classes=4, discretize_strategy="equal", stratify=False)
    r = c.post(f"/projects/{acc['pid']}/modelado/import",
               data={"file": (io.BytesIO((DATASETS / "equal.csv").read_bytes()), "equal.csv"), "csrf_token": c.csrf},
               content_type="multipart/form-data")
    body = r.get_json()
    assert r.status_code == 200 and body["ok"], body
    assert len(body["rows"]) == 36
    accs = [row["accuracy"] for row in body["rows"] if row.get("accuracy") is not None]
    assert accs and max(accs) == pytest.approx(0.8276, abs=TOL)


def test_roc_auc_and_confusion_matrix(acc):
    c = acc["client"]
    mid = acc["rbf"]["id"]
    body = c.get(f"/api/models/{mid}/clf-metrics").get_json()
    assert body["roc_auc_macro"] >= 0.85, body["roc_auc_macro"]
    cm = np.array(body["confusion"]["matrix"])
    assert cm.shape == (4, 4) and int(cm.sum()) == 87


def test_reduced_search_minmax_rbf_cosine(acc):
    c = acc["client"]
    r = c.post(f"/projects/{acc['pid']}/modelado/search",
               json={"preparation_id": acc["prep_equal"], "scalers": ["minmax"], "kernels": ["rbf", "cosine"],
                     "n_iter": 10, "cv": 5, "scoring": "balanced_accuracy"}, headers={H: c.csrf})
    assert r.status_code == 202, r.get_json()
    status, log = wait_job(acc["app"], r.get_json()["job_id"])
    assert status == "done", log
    rows = c.get(f"/api/projects/{acc['pid']}/models/compare").get_json()["rows"]
    search = [row for row in rows if row.get("kernel") in ("rbf", "cosine") and row.get("cv_mean") is not None]
    assert search and max(row["cv_mean"] for row in search) >= 0.78


def test_deployment_classes_and_legend(acc):
    """Despliegue de clases: cls ⊂ {−1,0,1,2,3}, alfa 153 en el PNG y leyenda de 4 intervalos (§5.3)."""
    from PIL import Image

    from app.blueprints._common import storage_for

    c = acc["client"]
    pid = acc["pid"]
    c.post(f"/projects/{pid}/evaluacion/select", json={"model_id": acc["rbf"]["id"]}, headers={H: c.csrf})
    r = c.post(f"/projects/{pid}/despliegue/kriging",
               json={"sources": ["predicted"], "variogram_model": "spherical", "nlags": 20, "block_size": 5000,
                     "opacity": 0.6}, headers={H: c.csrf})
    status, log = wait_job(acc["app"], r.get_json()["job_id"])
    assert status == "done", log
    with acc["app"].app_context():
        dep = db.session.execute(select(Deployment).where(Deployment.project_id == pid)
                                 .order_by(Deployment.id.desc())).scalars().first()
        did = dep.id
        png = storage_for(dep.project).abs(dep.png_path)
    meta = c.get(f"/api/deployments/{did}/meta").get_json()
    assert meta["discrete"] is True and len(meta["legend"]) == 4
    assert meta["legend"][0]["label"] == "188.5–203.2 kW/m²"
    cls = meta["classes"]
    assert len(cls["colors"]) == 4 and len(cls["labels"]) == 4
    img = np.array(Image.open(png).convert("RGBA"))
    alpha = img[..., 3]
    assert int((alpha == 153).sum()) > 0
