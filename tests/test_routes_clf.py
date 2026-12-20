"""Rutas de clasificación (sprint 3, §5 y §9.2): preparación con clases, modelo manual, métricas, cambio de tipo,
importación, búsqueda con métrica inválida, comparación filtrada por tipo y despliegue discreto."""
import io
from pathlib import Path

import pytest
from sqlalchemy import select

from app.extensions import db
from app.models import Deployment, Preparation
from helpers import (DATASETS, make_grid, make_project, run_prep, train_one, upload_and_map, upload_shape,
                     wait_job)

H = "X-CSRF-Token"
EQUAL_CSV = DATASETS / "equal.csv"


def _latest_prep(app, pid) -> int:
    with app.app_context():
        return db.session.execute(select(Preparation.id).where(Preparation.project_id == pid)
                                  .order_by(Preparation.id.desc())).scalars().first()


@pytest.fixture(scope="module")
def clf(module_app, module_admin):
    c = module_admin
    pid = make_project(c, "clasificacion", "Rutas de clasificación")
    upload_and_map(c, pid)
    upload_shape(c, pid)
    make_grid(c, pid, 8000)
    prep = run_prep(c, pid, n_classes=4, discretize_strategy="equal", stratify=False)
    prep_id = _latest_prep(module_app, pid)
    model = train_one(c, pid, preparation_id=prep_id, kernel="rbf", C=10, gamma=0.6158)
    c.post(f"/projects/{pid}/evaluacion/select", json={"model_id": model["id"]}, headers={H: c.csrf})
    r = c.post(f"/projects/{pid}/despliegue/kriging",
               json={"sources": ["predicted"], "variogram_model": "spherical", "nlags": 20, "block_size": 5000},
               headers={H: c.csrf})
    status, log = wait_job(module_app, r.get_json()["job_id"])
    assert status == "done", log
    with module_app.app_context():
        did = db.session.execute(select(Deployment.id).where(Deployment.project_id == pid)
                                 .order_by(Deployment.id.desc())).scalars().first()
    return {"pid": pid, "prep": prep, "prep_id": prep_id, "model": model, "did": did,
            "app": module_app, "client": c}


def test_prep_returns_classes(clf):
    """La preparación de clasificación devuelve bordes, etiquetas y conteos de las 4 clases."""
    c = clf["client"]
    assert clf["prep"]["task_type"] == "clasificacion"
    assert len(clf["prep"]["edges"]) == 5 and len(clf["prep"]["labels"]) == 4
    assert sum(clf["prep"]["counts"]) == clf["prep"]["n_after"]
    assert c.get(f"/projects/{clf['pid']}/preparacion").status_code == 200


def test_manual_model_returns_classification_metrics(clf):
    m = clf["model"]
    assert m["task_type"] == "clasificacion"
    assert 0 <= m["accuracy"] <= 1 and 0 <= m["balanced_accuracy"] <= 1 and 0 <= m["f1_macro"] <= 1
    assert m["roc_auc_macro"] is not None and m["has_metrics"] is True


def test_clf_metrics_endpoint_and_real_vs_pred_rejected(clf):
    c = clf["client"]
    r = c.get(f"/api/models/{clf['model']['id']}/clf-metrics")
    body = r.get_json()
    assert r.status_code == 200
    assert len(body["roc"]["classes"]) == 4 and "macro" in body["roc"]
    assert body["pr"] and body["confusion"]["labels"] and len(body["confusion"]["matrix"]) == 4
    assert len(body["colors"]) == 4
    assert c.get(f"/api/models/{clf['model']['id']}/real-vs-pred").status_code == 400


def test_compare_lists_only_project_type(clf):
    c = clf["client"]
    body = c.get(f"/api/projects/{clf['pid']}/models/compare").get_json()
    assert body["ok"] and body["rows"]
    assert all(r.get("accuracy") is not None or "accuracy" in r for r in body["rows"])
    assert body["chart"]["categories"] and "balanced_accuracy" in body["chart"]


def test_search_with_invalid_scoring_400(clf):
    c = clf["client"]
    r = c.post(f"/projects/{clf['pid']}/modelado/search",
               json={"preparation_id": clf["prep_id"], "scalers": ["minmax"], "kernels": ["rbf"],
                     "n_iter": 2, "cv": 3, "scoring": "r2"}, headers={H: c.csrf})
    assert r.status_code == 400


def test_import_search_csv_svc_columns(clf):
    """equal.csv (notebook de clasificación) se importa sin KeyError en un proyecto de clasificación."""
    c = clf["client"]
    r = c.post(f"/projects/{clf['pid']}/modelado/import",
               data={"file": (io.BytesIO(EQUAL_CSV.read_bytes()), "equal.csv"), "csrf_token": c.csrf},
               content_type="multipart/form-data")
    body = r.get_json()
    assert r.status_code == 200 and body["ok"], body
    assert len(body["rows"]) == 36


def test_regression_select_rejected_for_clf_model_and_task_change(clf):
    """Un modelo de clasificación no puede seleccionarse en un proyecto de regresión; al cambiar el tipo
    del proyecto, el modelo seleccionado se deselecciona."""
    c = clf["client"]
    reg_pid = make_project(c, "regresion", "Cambio de tipo")
    r = c.post(f"/projects/{reg_pid}/evaluacion/select", json={"model_id": clf["model"]["id"]}, headers={H: c.csrf})
    assert r.get_json()["ok"] is False

    # En el proyecto clasificado: pasar a regresión deselecciona su modelo seleccionado.
    r = c.post(f"/projects/{clf['pid']}/task-type", json={"task_type": "regresion"}, headers={H: c.csrf})
    body = r.get_json()
    assert body["ok"] and body["task_type"] == "regresion" and body["changed"] is True
    assert body["deselected"]
    # y se devuelve a clasificación para el resto de pruebas del módulo
    c.post(f"/projects/{clf['pid']}/task-type", json={"task_type": "clasificacion"}, headers={H: c.csrf})


def test_deployment_is_discrete_with_four_classes(clf):
    c = clf["client"]
    meta = c.get(f"/api/deployments/{clf['did']}/meta").get_json()
    assert meta["task_type"] == "clasificacion" and meta["discrete"] is True
    assert len(meta["classes"]["colors"]) == 4 and len(meta["legend"]) == 4
    assert meta["legend"][0]["label"]
    with clf["app"].app_context():
        dep = db.session.get(Deployment, clf["did"])
        assert dep.cls_path and dep.layer_path
        cls_file = Path(dep.cls_path)
        assert cls_file.name in ("cls.npy", "layer.npz") or cls_file.suffix in (".npy", ".npz")


def test_clf_pages_render(clf):
    c = clf["client"]
    pid = clf["pid"]
    for path in (f"/projects/{pid}", f"/projects/{pid}/datos", f"/projects/{pid}/preparacion",
                 f"/projects/{pid}/modelado", f"/projects/{pid}/evaluacion", f"/projects/{pid}/despliegue"):
        r = c.get(path)
        assert r.status_code == 200, path
        html = r.get_data(as_text=True)
        assert "clasificación" in html.lower() or "clasificacion" in html.lower(), path
