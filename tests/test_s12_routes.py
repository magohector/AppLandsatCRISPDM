"""Sprint 12: rutas de Kernels, Modelado (SVM/MLP, búsqueda) y su uso en Validación y en el pipeline."""
import json
import time

import pytest

from app.extensions import db
from app.models import Job, ModelRun, PipelineGraph
from app.services.pipeline_graph import active_usages, build_chain_graph, compile_graph, fingerprints
from helpers import run_prep, make_project, upload_and_map, _headers as hdr

RBF = {"op": "kernel", "kernel": "rbf", "gamma": 2}
MIX = {"op": "sum", "weights": [1, 0.5], "children": [RBF, {"op": "kernel", "kernel": "linear"}]}


@pytest.fixture(scope="module")
def reg(module_admin, module_app):
    pid = make_project(module_admin, name="Sprint 12")
    upload_and_map(module_admin, pid)
    run_prep(module_admin, pid)
    with module_app.app_context():
        from app.models import Preparation

        return {"pid": pid, "prep_id": db.session.query(Preparation).filter_by(project_id=pid).one().id}


def wait_job(c, jid, timeout=300):
    end = time.time() + timeout
    while time.time() < end:
        j = c.get(f"/api/jobs/{jid}").json
        j = j.get("job", j)
        if j["status"] in ("done", "error", "cancelled"):
            return j
        time.sleep(0.3)
    raise AssertionError("El trabajo no terminó a tiempo")


def post(c, url, **body):
    return c.post(url, json=body, headers=hdr(c))


def test_pagina_y_analisis(module_admin, reg):
    base = f"/projects/{reg['pid']}/kernels"
    html = module_admin.get(base).get_data(as_text=True)
    assert "Condiciones KKT" in html and "Propuestos en el TFM" in html and "KERNEL_LAB" in html
    for data in ("seno", "escalon", "lunas", "circulos", "proyecto"):
        r = post(module_admin, base + "/analizar", data=data, tree=MIX, C=10, eps=0.1)
        assert r.status_code == 200, r.json
        assert r.json["mercer"]["veredicto"]["clave"] == "construccion" and r.json["kkt"]["cumple"], data
        assert len(r.json["camino"]) == 9 and len(r.json["gram"]) <= 60
        assert ("curva" in r.json) == (data in ("seno", "escalon")) and ("plano" in r.json) == (data in ("lunas", "circulos"))
    bad = post(module_admin, base + "/analizar", data="seno", tree={"op": "kernel", "kernel": "sigmoid", "gamma": 4, "coef0": -1})
    assert bad.json["mercer"]["veredicto"]["clave"] == "no_sdp" and bad.json["mercer"]["veredicto"]["convexo"] is False
    for body, msg in (({"tree": {"op": "x"}}, "no permitida"), ({"tree": RBF, "C": 0}, "C debe"), ({"tree": RBF, "data": "z"}, "lista"),
                      ({"tree": {**RBF, "features": ["z"]}}, "no están en los datos")):
        r = post(module_admin, base + "/analizar", **body)
        assert r.status_code == 400 and msg in r.json["error"], r.json


def test_sin_sesion_no_se_puede(module_app, reg):
    c = module_app.test_client()
    assert c.get(f"/projects/{reg['pid']}/kernels").status_code in (302, 401)


def test_guardar_entrenar_y_validar_un_kernel_compuesto(module_admin, module_app, reg):
    pid = reg["pid"]
    names = module_admin.get(f"/projects/{pid}/kernels").get_data(as_text=True)
    feats = json.loads(names.split("window.KERNEL_LAB = ")[1].split(";</script>")[0])["project"]["features"]
    tree = {"op": "sum", "weights": [1, 1], "children": [{**RBF, "features": feats[:2]}, {"op": "kernel", "kernel": "linear"}]}
    r = post(module_admin, f"/projects/{pid}/kernels/guardar", name="  mezcla   1 ", tree=tree)
    assert r.status_code == 200 and r.json["spec"]["name"] == "mezcla 1" and "cols" not in json.dumps(r.json["spec"]["tree"])
    sid = r.json["spec"]["id"]
    assert post(module_admin, f"/projects/{pid}/kernels/guardar", name="", tree=tree).status_code == 400
    assert "mezcla 1" in module_admin.get(f"/projects/{pid}/modelado").get_data(as_text=True)
    r = post(module_admin, f"/projects/{pid}/modelado/manual", preparation_id=reg["prep_id"], scaler_name="minmax",
             kernel=f"composite:{sid}", C=1000, epsilon=1)
    assert r.status_code == 200, r.json
    assert r.json["model"]["kernel"] == "compuesto: mezcla 1"
    mid = r.json["model"]["id"]
    with module_app.app_context():
        run = db.session.get(ModelRun, mid)
        assert run.params["kernel_spec"]["children"][0]["cols"] == [0, 1] and "rbf" in run.params_text
    post(module_admin, f"/projects/{pid}/kernels/{sid}/eliminar")
    assert post(module_admin, f"/projects/{pid}/modelado/{mid}/retrain").status_code == 200     # el modelo guarda su copia
    _validar(module_admin, module_app, reg, mid)


def _validar(c, app, reg, mid):
    with app.app_context():
        from app.models import Dataset

        did = db.session.query(Dataset).filter_by(project_id=reg["pid"], is_active=True).first().id
    r = post(c, f"/projects/{reg['pid']}/validacion/run", dataset_ids=[did], model_id=mid, k=3, block_sizes_km=[20],
             auto_block=False, paired=False)
    assert r.status_code == 202, r.json
    job = wait_job(c, r.json["job_id"])
    assert job["status"] == "done", job["log_tail"]


def test_rquadratic_exige_coef0(module_admin, reg):
    url = f"/projects/{reg['pid']}/modelado/manual"
    r = post(module_admin, url, preparation_id=reg["prep_id"], scaler_name="minmax", kernel="rquadratic", C=10, coef0=0)
    assert r.status_code == 400 and "identidad" in r.json["error"]
    assert post(module_admin, url, preparation_id=reg["prep_id"], scaler_name="minmax", kernel="laplacian", C=100,
                gamma=1).status_code == 200


def test_mlp_entrena_predice_y_se_valida(module_admin, module_app, reg):
    url = f"/projects/{reg['pid']}/modelado/manual"
    r = post(module_admin, url, preparation_id=reg["prep_id"], scaler_name="normalizer", algorithm="mlp", mlp={})
    assert r.status_code == 400 and "minmax" in r.json["error"]
    r = post(module_admin, url, preparation_id=reg["prep_id"], scaler_name="minmax", algorithm="mlp",
             mlp={"hidden": "16", "max_iter": 300, "alpha": 0.01})
    assert r.status_code == 200, r.json
    m = r.json["model"]
    assert m["algorithm"] == "mlp" and m["kernel"] == "mlp (16)" and m["extra"]["mlp"]["semillas"]["n"] == 5
    assert m["extra"]["mlp"]["semillas"]["valores"][0] == pytest.approx(m["rmse"])
    _validar(module_admin, module_app, reg, m["id"])
    from helpers import make_grid, upload_shape                                    # Evaluación y Despliegue
    assert post(module_admin, f"/projects/{reg['pid']}/evaluacion/select", model_id=m["id"]).status_code == 200
    upload_shape(module_admin, reg["pid"])
    make_grid(module_admin, reg["pid"], 10_000)
    r = post(module_admin, f"/projects/{reg['pid']}/despliegue/kriging", sources=["predicted"], nlags=20)
    job = wait_job(module_admin, r.json["job_id"])
    assert job["status"] == "done", job["log_tail"]
    assert "mlp (16)" in module_admin.get(f"/projects/{reg['pid']}/despliegue").get_data(as_text=True)


@pytest.mark.parametrize("extra", [{"algorithm": "svm", "kernels": ["rbf", "triangle"], "methods": ["aleatoria", "bayesiana"]},
                                   {"algorithm": "mlp", "methods": ["genetica"], "scheme": "aleatoria", "cv": 2}])
def test_busqueda_en_segundo_plano(module_admin, module_app, reg, extra):
    pid = reg["pid"]
    r = post(module_admin, f"/projects/{pid}/modelado/tune", preparation_id=reg["prep_id"],
             **{"scalers": ["minmax"], "n_trials": 20, "cv": 3, **extra})
    assert r.status_code == 202, r.json
    job = wait_job(module_admin, r.json["job_id"])
    assert job["status"] == "done", job["log_tail"]
    res = module_admin.get(f"/projects/{pid}/modelado/tuning/{job['id']}").json["result"]
    assert sum(len(s["trials"]) for s in res["estudios"]) == 20 * len(extra["methods"])
    with module_app.app_context():
        run = db.session.get(ModelRun, res["modelo_id"])
        assert run.origin == "tuning" and run.extra["busqueda"]["valor"] == pytest.approx(res["ganador"]["valor"])
        assert run.algorithm == extra["algorithm"] and run.rmse == pytest.approx(res["prueba"]["rmse"])


def test_busqueda_rechaza_lo_no_valido(module_admin, reg):
    url, ok = f"/projects/{reg['pid']}/modelado/tune", {"preparation_id": reg["prep_id"], "methods": ["aleatoria"],
                                                          "scalers": ["minmax"], "kernels": ["rbf"]}
    for change, msg in (({"methods": []}, "método"), ({"kernels": []}, "kernel"), ({"kernels": ["composite:999"]}, "ya no existe"),
                        ({"n_trials": 5}, "entre 20 y 200"), ({"scalers": ["normalizer"]}, "escalador"), ({"scheme": "x"}, "Esquema"),
                        ({"algorithm": "x"}, "Algoritmo"), ({"scoring": "accuracy"}, "Métrica")):
        r = post(module_admin, url, **{**ok, **change})
        assert r.status_code == 400 and msg in r.json["error"], (change, r.json)
    assert module_admin.get(f"/projects/{reg['pid']}/modelado/tuning/999999").status_code == 404


CTX = {"dataset_ok": True, "features": ["x", "y"], "target": "z", "composites": [{"value": "composite:4", "label": "mezcla"}]}


def chain(kind, props, scaler="minmax"):
    return build_chain_graph("regresion", [("fuente", {}), ("variables", {"feature_cols": ["x"]})]
                             + ([("escalador", {"scaler_name": scaler})] if scaler else []) + [("particion", {}), (kind, props)])


def test_pipeline_compila_mlp_compuesto_y_busquedas():
    m = compile_graph(chain("estimador", {"algorithm": "mlp", "hidden": "8, 4"}), "regresion", CTX)
    assert m["ok"] and m["spec"]["model"]["kernel"] == "mlp" and m["spec"]["model"]["params"]["hidden"] == "8,4", m["errors"]
    assert "C" not in m["spec"]["model"]["params"]
    k = compile_graph(chain("estimador", {"kernel": "composite:4"}), "regresion", CTX)
    assert k["ok"] and "mezcla" in k["steps"][-1]["summary"]
    t = compile_graph(chain("busqueda", {"method": "genetica", "kernels": ["laplacian"], "n_trials": 24}), "regresion", CTX)
    assert t["ok"] and t["spec"]["model"]["mode"] == "tuning" and "Genética" in t["steps"][-1]["summary"]
    for g, msg in ((chain("estimador", {"algorithm": "mlp"}, None), "Escalador"),
                   (chain("estimador", {"algorithm": "mlp", "hidden": "x"}), "capas"),
                   (chain("estimador", {"kernel": "composite:9"}), "no disponible"),
                   (chain("estimador", {"kernel": "rquadratic", "coef0": 0}), "identidad"),
                   (chain("busqueda", {"kernels": ["laplacian"]}), "rejillas del TFM"),
                   (chain("busqueda", {"method": "genetica", "n_trials": 2}), "entre 20 y 200")):
        r = compile_graph(g, "regresion", CTX)
        assert not r["ok"] and any(msg in e["message"] for e in r["errors"]), (msg, r["errors"])


def test_las_huellas_anteriores_no_cambian():
    """Un grafo del sprint 11 conserva su huella aunque el editor le añada las propiedades nuevas con su valor por omisión."""
    old = {"kernel": "rbf", "C": 10.0, "gamma": 0.5, "coef0": 0.0, "degree": 2, "epsilon": 0.1}
    new = {**old, "algorithm": "svm", "hidden": "32", "solver": "lbfgs", "alpha": 0.001}
    assert fingerprints(chain("estimador", old)) == fingerprints(chain("estimador", new))
    assert fingerprints(chain("estimador", old)) != fingerprints(chain("estimador", {**new, "algorithm": "mlp"}))
    b = {"kernels": ["rbf"], "n_iter": 5}
    assert fingerprints(chain("busqueda", b)) == fingerprints(chain("busqueda", {**b, "method": "rejilla", "n_trials": 60}))
    assert active_usages("busqueda", {"method": "genetica", "algorithm": "mlp"}) == {"optuna", "mlp"}


def test_pipeline_ejecuta_una_busqueda_con_mlp(module_admin, module_app, reg):
    pid = reg["pid"]
    with module_app.app_context():
        from app.services.pipeline_graph import build_context
        from app.models import Project

        feats = build_context(db.session, db.session.get(Project, pid))["features"]
    g = build_chain_graph("regresion", [("fuente", {}), ("variables", {"feature_cols": feats}), ("escalador", {"scaler_name": "minmax"}),
                                        ("particion", {}), ("busqueda", {"method": "aleatoria", "n_trials": 20, "cv": 3}),
                                        ("evaluacion", {"criterion": "rmse", "select": True})])
    r = post(module_admin, f"/projects/{pid}/pipeline/run", graph=g, version=0)
    assert r.status_code == 202, r.json
    job = wait_job(module_admin, r.json["job_id"])
    assert job["status"] == "done", job["log_tail"]
    assert "Modelo #" in next(s["summary"] for s in job["result"]["steps"] if s["kind"] == "busqueda")
    with module_app.app_context():
        assert db.session.query(Job).filter_by(project_id=pid, kind="pipeline").count() == 1
        assert PipelineGraph is not None
