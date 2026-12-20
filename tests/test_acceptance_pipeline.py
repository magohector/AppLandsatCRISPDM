"""Aceptación del pipeline gráfico con los datos del notebook (sprint 4, §8.1). Marker `acceptance`:
se ejecuta con `pytest -m acceptance` (pytest.ini la excluye por defecto).

Sobre landsat_model.csv con test_size=0.2, random_state=2025 y escalador MinMax:
* regresión: radial_basic con los mejores C y gamma de regresor_search.csv (score de prueba 0,9214);
* clasificación: discretización equal de 4 clases, rbf con C y gamma de equal.csv (accuracy 0,8276).
"""
import ast
import re

import pandas as pd
import pytest
from sqlalchemy import select

from app.extensions import db
from app.models import ModelRun, Preparation
from helpers import DATASETS, FEATURES, chain, make_grid, make_project, run_graph, train_one, upload_and_map, \
    upload_shape, wait_job

pytestmark = pytest.mark.acceptance
REG, CLF = "regresion", "clasificacion"
REG_REF = 0.9214          # score de prueba de regresor_search.csv (MMScaler, radial_basic)
CLF_REF = 0.8276          # accuracy de prueba de equal.csv (equal, 4 clases, MinMax, rbf)


def _best_row(csv_name: str, **filters) -> dict:
    """Mejor fila (por score) de un CSV del notebook que cumple los filtros; devuelve kernel, scaler y parámetros."""
    df = pd.read_csv(DATASETS / csv_name)
    for col, val in filters.items():
        df = df[df[col] == val]
    row = df.sort_values("score", ascending=False).iloc[0]
    raw = re.sub(r"np\.float64\(([^)]*)\)", r"\1", row["best_param"])
    params = {k.split("__")[-1]: v for k, v in ast.literal_eval(raw).items()}
    return {"kernel": row["kernel"], "scaler": row["Scaler"], "params": params, "score": row["score"]}


def _run(client, app, pid: int, graph: dict) -> dict:
    """Ejecuta el grafo, espera el trabajo y devuelve el resultado del trabajo."""
    version = client.get(f"/projects/{pid}/pipeline/graph").get_json()["version"]
    resp = run_graph(client, pid, graph, version)
    assert resp.status_code == 202, resp.get_json()
    status, log = wait_job(app, resp.get_json()["job_id"])
    assert status == "done", log
    return client.get(f"/api/jobs/{resp.get_json()['job_id']}").get_json()["result"]


def _latest_prep(app, pid: int) -> int:
    with app.app_context():
        return db.session.execute(select(Preparation.id).where(Preparation.project_id == pid)
                                  .order_by(Preparation.id.desc())).scalars().first()


def _model(app, model_id: int) -> ModelRun:
    with app.app_context():
        return db.session.get(ModelRun, model_id)


@pytest.fixture(scope="module")
def acc_reg(module_app, module_admin):
    c = module_admin
    pid = make_project(c, REG, "Aceptación pipeline regresión")
    upload_and_map(c, pid, DATASETS / "landsat_model.csv")
    upload_shape(c, pid)
    make_grid(c, pid, 8000)
    return {"pid": pid, "app": module_app, "client": c}


@pytest.fixture(scope="module")
def acc_clf(module_app, module_admin):
    c = module_admin
    pid = make_project(c, CLF, "Aceptación pipeline clasificación")
    upload_and_map(c, pid, DATASETS / "landsat_model.csv")
    upload_shape(c, pid)
    make_grid(c, pid, 8000)
    return {"pid": pid, "app": module_app, "client": c}


def test_regression_graph_reproduces_form_r2(acc_reg):
    """El grafo de regresión reproduce el R² del notebook y el que da el formulario con los mismos parámetros."""
    c, pid, app = acc_reg["client"], acc_reg["pid"], acc_reg["app"]
    best = _best_row("regresor_search.csv", Scaler="MMScaler", kernel="radial_basic")
    assert best["score"] == pytest.approx(REG_REF, abs=5e-5)
    graph = chain(REG, [
        ("fuente", {}), ("variables", {"feature_cols": FEATURES}),
        ("escalador", {"scaler_name": "minmax"}),
        ("particion", {"test_size": 0.2, "random_state": 2025}),
        ("estimador", {"kernel": "radial_basic", "C": best["params"]["C"], "gamma": best["params"]["gamma"],
                       "coef0": 0, "degree": 2, "epsilon": 0.1}),
        ("evaluacion", {"criterion": "r2", "select": True}),
    ])
    result = _run(c, app, pid, graph)
    graph_r2 = _model(app, result["model_ids"][0]).r2
    assert graph_r2 == pytest.approx(REG_REF, abs=0.005), graph_r2
    form = train_one(c, pid, preparation_id=_latest_prep(app, pid), kernel="radial_basic",
                     C=best["params"]["C"], gamma=best["params"]["gamma"], coef0=0, degree=2)
    assert abs(graph_r2 - form["r2"]) < 1e-9


def test_classification_graph_equal_4_minmax_rbf_accuracy(acc_clf):
    """Discretización equal de 4 clases, MinMax y rbf con los parámetros de equal.csv: accuracy 0,8276 ± 0,012."""
    c, pid, app = acc_clf["client"], acc_clf["pid"], acc_clf["app"]
    best = _best_row("equal.csv", Scaler="MMScaler", kernel="rbf")
    graph = chain(CLF, [
        ("fuente", {}), ("variables", {"feature_cols": FEATURES}),
        ("escalador", {"scaler_name": "minmax"}),
        ("discretizador", {"n_classes": 4, "discretize_strategy": "equal"}),
        ("particion", {"test_size": 0.2, "random_state": 2025, "stratify": False}),
        ("estimador", {"kernel": "rbf", "C": best["params"]["C"], "gamma": best["params"]["gamma"],
                       "coef0": 0, "degree": 2, "class_weight": ""}),
        ("evaluacion", {"criterion": "accuracy", "select": True}),
    ])
    result = _run(c, app, pid, graph)
    accuracy = _model(app, result["model_ids"][0]).accuracy
    assert accuracy == pytest.approx(CLF_REF, abs=0.012), accuracy
