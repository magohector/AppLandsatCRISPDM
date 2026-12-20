"""Pipeline gráfico: endpoints, ejecución real y casos de fallo, cancelación y concurrencia (sprint 4, §6).

Usa JOB_EXECUTOR=thread (TestConfig) y las fixtures de módulo de conftest.py. Los datos de Nariño se
preparan una vez por módulo.
"""
import json
import pickle

import pytest
from sqlalchemy import func, select

from app.extensions import db
from app.models import AuditLog, Deployment, Job, ModelRun, PipelineGraph, Preparation, Project, User
from app.auth_jwt import hash_password
from app.jobs.store import JobStore
from app.services import pipeline_graph as pg
from app.services import pipeline_runner
from conftest import ADMIN_EMAIL, ADMIN_PASSWORD, login
from helpers import FEATURES, chain, make_grid, make_project, put_graph, run_graph, run_prep, train_one, \
    upload_and_map, upload_shape, wait_job

H = "X-CSRF-Token"
REG, CLF = "regresion", "clasificacion"


@pytest.fixture(scope="module")
def pl(module_app, module_admin):
    """Proyecto de regresión (datos, mapeo, shape y malla 8000 m) y de clasificación (datos y mapeo)."""
    c = module_admin
    pid = make_project(c, REG, "Pipeline regresión")
    upload_and_map(c, pid)
    upload_shape(c, pid)
    make_grid(c, pid, 8000)
    cid = make_project(c, CLF, "Pipeline clasificación")
    upload_and_map(c, cid)
    return {"app": module_app, "c": c, "pid": pid, "cid": cid}


def reg_graph(kriging: bool = True):
    nodes = [("fuente", {}), ("variables", {"feature_cols": FEATURES}), ("nulos", {"null_strategy": "drop"}),
             ("atipicos", {"outlier_strategy": "none"}), ("escalador", {"scaler_name": "minmax"}),
             ("particion", {"test_size": 0.2, "random_state": 2025, "stratify": False}),
             ("estimador", {"kernel": "rbf", "C": 10, "gamma": 0.6158, "coef0": 0, "degree": 2, "epsilon": 0.1}),
             ("evaluacion", {"criterion": "r2", "select": True})]
    if kriging:
        nodes.append(("kriging", {"sources": ["predicted"], "variogram_model": "spherical", "nlags": 20,
                                  "block_size": 5000, "opacity": 0.6}))
    return chain(REG, nodes)


def clf_search_graph():
    return chain(CLF, [("fuente", {}), ("variables", {"feature_cols": FEATURES}),
                       ("discretizador", {"n_classes": 4, "discretize_strategy": "equal"}),
                       ("particion", {"test_size": 0.2, "random_state": 2025, "stratify": False}),
                       ("busqueda", {"kernels": ["rbf"], "scalers": ["minmax"], "n_iter": 2, "cv": 2,
                                     "scoring": "balanced_accuracy", "class_weight": ""}),
                       ("evaluacion", {"criterion": "balanced_accuracy", "select": True})])


def _current_version(pl, pid: int | None = None) -> int:
    return pl["c"].get(f"/projects/{pid or pl['pid']}/pipeline/graph").get_json()["version"]


def _latest_prep_id(app, pid: int) -> int:
    with app.app_context():
        return db.session.execute(select(Preparation.id).where(Preparation.project_id == pid)
                                  .order_by(Preparation.id.desc())).scalars().first()


def job_info(app, job_id: int) -> dict:
    with app.app_context():
        job = db.session.get(Job, job_id)
        db.session.refresh(job)
        return {"status": job.status, "result": json.loads(job.result_json or "{}"), "message": job.message,
                "kind": job.kind}


def steps_by_kind(info) -> dict:
    return {s["kind"]: s for s in info["result"].get("steps", [])}


def run_and_wait(pl, pid, graph, version=0):
    c = pl["c"]
    r = run_graph(c, pid, graph, version)
    assert r.status_code == 202, r.get_json()
    job_id = r.get_json()["job_id"]
    status, log = wait_job(pl["app"], job_id)
    return job_id, status, log


# ----------------------------------------------------------------------------- acceso
def test_anonymous_redirected_and_json_401(pl):
    anon = pl["app"].test_client()
    url = f"/projects/{pl['pid']}/pipeline"
    assert anon.get(url).status_code == 302
    r = anon.get(url + "/catalog", headers={H: "x"})
    assert r.status_code == 401


def test_non_admin_403(pl):
    with pl["app"].app_context():
        db.session.add(User(email="viewer-pipe@test.com", name="Visor", role="viewer", is_active=True,
                            password_hash=hash_password(ADMIN_PASSWORD)))
        db.session.commit()
    client = pl["app"].test_client()
    assert login(client, "viewer-pipe@test.com").status_code == 302
    assert client.get(f"/projects/{pl['pid']}/pipeline").status_code == 403


def test_page_renders(pl):
    r = pl["c"].get(f"/projects/{pl['pid']}/pipeline")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert 'id="pl-canvas"' in html and 'id="pl-run"' in html and "Pipeline gráfico" in html


# ----------------------------------------------------------------------------- catálogo y grafo
def test_catalog_regression_and_classification(pl):
    c = pl["c"]
    reg = c.get(f"/projects/{pl['pid']}/pipeline/catalog").get_json()
    clf = c.get(f"/projects/{pl['cid']}/pipeline/catalog").get_json()
    assert reg["ok"] and reg["task"] == REG and clf["task"] == CLF
    assert len(reg["types"]) == 13
    disc_reg = next(t for t in reg["types"] if t["key"] == "discretizador")
    disc_clf = next(t for t in clf["types"] if t["key"] == "discretizador")
    assert disc_reg["available"] is False and disc_clf["available"] is True
    assert reg["dataset"]["ok"] is True and reg["dataset"]["features"] == FEATURES


def test_graph_get_empty(pl):
    cid = make_project(pl["c"], REG, "Pipeline vacío")
    body = pl["c"].get(f"/projects/{cid}/pipeline/graph").get_json()
    # sprint 5 (9.1): GET del grafo añade node_results y active_job_id
    assert body == {"ok": True, "task": REG, "exists": False, "graph": None, "version": 0, "updated_at": None,
                    "updated_by": None, "last_job_id": None, "node_results": {}, "active_job_id": None}


def test_graph_put_get_roundtrip(pl):
    c, pid = pl["c"], pl["pid"]
    v = _current_version(pl)
    r = put_graph(c, pid, reg_graph(kriging=False), version=v)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["version"] == v + 1
    got = c.get(f"/projects/{pid}/pipeline/graph").get_json()
    assert got["exists"] is True and got["version"] == v + 1 and got["graph"] == r.get_json()["graph"]
    assert got["updated_by"] == ADMIN_EMAIL


def test_graph_put_draft_incomplete_ok(pl):
    cid = make_project(pl["c"], REG, "Pipeline borrador")
    draft = chain(REG, [("fuente", {})])
    r = put_graph(pl["c"], cid, draft, version=0)
    assert r.status_code == 200 and r.get_json()["version"] == 1


def test_graph_put_version_conflict_409(pl):
    cid = make_project(pl["c"], REG, "Pipeline conflicto")
    c = pl["c"]
    assert put_graph(c, cid, chain(REG, [("fuente", {})]), version=0).status_code == 200
    r = put_graph(c, cid, chain(REG, [("fuente", {})]), version=0)
    assert r.status_code == 409
    body = r.get_json()
    assert body["code"] == "version_conflict" and body["version"] == 1
    assert body["error"] == "El grafo cambió en otra sesión (versión 1)"


def test_graph_put_force_overrides(pl):
    cid = make_project(pl["c"], REG, "Pipeline forzado")
    c = pl["c"]
    put_graph(c, cid, chain(REG, [("fuente", {})]), version=0)
    r = put_graph(c, cid, chain(REG, [("fuente", {})]), version=0, force=True)
    assert r.status_code == 200 and r.get_json()["version"] == 2


def test_graph_put_too_big_400(pl):
    c, pid = pl["c"], pl["pid"]
    body = {"graph": chain(REG, [("fuente", {})]), "version": 0, "pad": "x" * (300 * 1024)}
    r = c.put(f"/projects/{pid}/pipeline/graph", json=body, headers={H: c.csrf})
    assert r.status_code == 400 and r.get_json()["error"] == "El grafo supera 256 KB"


def test_graph_put_requires_csrf(pl):
    r = pl["c"].put(f"/projects/{pl['pid']}/pipeline/graph", json={"graph": {}, "version": 0})
    assert r.status_code == 400


def test_graph_delete_idempotent(pl):
    cid = make_project(pl["c"], REG, "Pipeline borrar")
    c = pl["c"]
    put_graph(c, cid, chain(REG, [("fuente", {})]), version=0)
    for _ in range(2):
        r = c.delete(f"/projects/{cid}/pipeline/graph", headers={H: c.csrf})
        assert r.status_code == 200 and r.get_json() == {"ok": True}
    assert c.get(f"/projects/{cid}/pipeline/graph").get_json()["exists"] is False


def test_one_graph_per_project_and_task(pl):
    c = pl["c"]
    v = _current_version(pl)
    put_graph(c, pl["pid"], reg_graph(False), version=v)
    put_graph(c, pl["pid"], reg_graph(False), version=v + 1)
    with pl["app"].app_context():
        n = db.session.execute(select(func.count()).select_from(PipelineGraph)
                               .where(PipelineGraph.project_id == pl["pid"])).scalar()
    assert n == 1


def test_template_endpoint_and_invalid_origin_400(pl):
    c, pid = pl["c"], pl["pid"]
    r = c.get(f"/projects/{pid}/pipeline/template?from=current")
    body = r.get_json()
    assert r.status_code == 200 and body["ok"] and body["source"] in ("state", "defaults")
    assert body["graph"]["nodes"]
    bad = c.get(f"/projects/{pid}/pipeline/template?from=otro")
    assert bad.status_code == 400 and bad.get_json()["error"] == "Origen de plantilla no válido"


def test_validate_valid_and_invalid_with_node_ids(pl):
    c, pid = pl["c"], pl["pid"]
    ok_res = c.post(f"/projects/{pid}/pipeline/validate", json={"graph": reg_graph()}, headers={H: c.csrf})
    body = ok_res.get_json()
    assert body["ok"] and body["valid"] is True and body["spec"] and len(body["steps"]) == 9
    broken = reg_graph()
    broken["nodes"] = [n for n in broken["nodes"] if n["type"] != "landsat/particion"]
    bad = c.post(f"/projects/{pid}/pipeline/validate", json={"graph": broken}, headers={H: c.csrf}).get_json()
    assert bad["ok"] and bad["valid"] is False and bad["spec"] is None
    assert any(e["message"] == "Falta el nodo «Partición»" for e in bad["errors"])


def test_run_invalid_graph_400_with_errors(pl):
    c, pid = pl["c"], pl["pid"]
    broken = reg_graph()
    broken["nodes"] = [n for n in broken["nodes"] if n["type"] != "landsat/particion"]
    r = run_graph(c, pid, broken, 0)
    body = r.get_json()
    assert r.status_code == 400 and body["error"] == "El grafo no es válido"
    assert any("Falta el nodo" in e["message"] for e in body["errors"])


# ----------------------------------------------------------------------------- ejecución real
def test_run_regression_manual_r2_equals_form(pl):
    """El R² del pipeline coincide con un entrenamiento equivalente por formulario (mismo grafo de datos)."""
    c, pid, app = pl["c"], pl["pid"], pl["app"]
    run_prep(c, pid)
    form_model = train_one(c, pid, preparation_id=_latest_prep_id(app, pid), kernel="rbf",
                           C=10, gamma=0.6158, coef0=0, degree=2)
    job_id, status, log = run_and_wait(pl, pid, reg_graph(kriging=False), version=_current_version(pl))
    assert status == "done", log
    info = job_info(app, job_id)
    model_id = info["result"]["model_ids"][0]
    with app.app_context():
        pipe_run = db.session.get(ModelRun, model_id)
        assert abs(pipe_run.r2 - form_model["r2"]) < 1e-9
        active = db.session.execute(select(func.count()).select_from(Preparation)
                                    .where(Preparation.project_id == pid, Preparation.is_active.is_(True))).scalar()
        proj = db.session.get(Project, pid)
        assert active == 1
        assert proj.selected_model_id == info["result"]["selected_model_id"] == info["result"]["best_model_id"]


def test_run_classification_search_reduced(pl):
    job_id, status, log = run_and_wait(pl, pl["cid"], clf_search_graph(), version=0)
    assert status == "done", log
    info = job_info(pl["app"], job_id)
    assert len(info["result"]["model_ids"]) == 1
    with pl["app"].app_context():
        run = db.session.get(ModelRun, info["result"]["model_ids"][0])
        assert run.job_id == job_id and run.origin == "search"
        assert info["result"]["selected_model_id"] == run.id


def test_run_steps_in_job_result(pl):
    job_id, status, _ = run_and_wait(pl, pl["pid"], reg_graph(kriging=True), version=_current_version(pl))
    assert status == "done"
    info = job_info(pl["app"], job_id)
    assert all(s["status"] == "done" and s["seconds"] is not None for s in info["result"]["steps"])
    assert steps_by_kind(info)["kriging"]["summary"].endswith("mapas")


def test_run_kriging_creates_done_deployments(pl):
    job_id, status, log = run_and_wait(pl, pl["pid"], reg_graph(kriging=True), version=_current_version(pl))
    assert status == "done", log
    with pl["app"].app_context():
        deps = db.session.execute(select(Deployment).where(Deployment.job_id == job_id)).scalars().all()
        assert deps and all(d.status == "done" for d in deps)
        assert {d.source for d in deps} == {"predicted"}


def test_run_writes_audit_log(pl):
    job_id, status, _ = run_and_wait(pl, pl["pid"], reg_graph(False), version=_current_version(pl))
    with pl["app"].app_context():
        row = db.session.execute(select(AuditLog).where(AuditLog.project_id == pl["pid"],
                                                        AuditLog.action == "ejecutar_pipeline",
                                                        AuditLog.detail == f"job {job_id}")).scalars().first()
        assert row is not None


def test_run_spec_picklable_process_mode(pl):
    """ctx del trabajo solo con tipos simples: spec y steps se pueden serializar (modo proceso, R10)."""
    res = pg.compile_graph(reg_graph(True), REG, {"dataset_ok": True, "features": FEATURES, "has_shape": True,
                                                  "has_grid": True})
    payload = {"spec": res["spec"], "steps": res["steps"], "user_email": "admin@test.com"}
    assert pickle.loads(pickle.dumps(payload)) == payload


# ----------------------------------------------------------------------------- concurrencia y fallos
def test_run_concurrent_409(pl):
    pid, c, app = pl["pid"], pl["c"], pl["app"]
    with app.app_context():
        busy = Job(project_id=pid, kind="pipeline", status="running", message="Simulado")
        db.session.add(busy)
        db.session.commit()
        busy_id = busy.id
    r = run_graph(c, pid, reg_graph(False), _current_version(pl))
    assert r.status_code == 409 and r.get_json()["code"] == "job_running"
    assert r.get_json()["error"] == "Ya hay un pipeline o un kriging en ejecución"
    with app.app_context():
        db.session.delete(db.session.get(Job, busy_id))
        db.session.commit()


def test_run_cancel_marks_cancelled_and_skipped(pl, monkeypatch):
    """Se pide cancelar al empezar el modelado: la búsqueda se detiene en su primer candidato."""
    real_search = pipeline_runner.run_search_job
    db_url = pl["app"].config["SQLALCHEMY_DATABASE_URI"]

    def request_cancel_then_search(session, storage, job_id, *args, **kwargs):
        JobStore.for_url(db_url).update(job_id, cancel_requested=True)
        return real_search(session, storage, job_id, *args, **kwargs)

    monkeypatch.setattr(pipeline_runner, "run_search_job", request_cancel_then_search)
    job_id, status, _ = run_and_wait(pl, pl["cid"], clf_search_graph(), version=_current_version(pl, pl["cid"]))
    assert status == "cancelled"
    info = job_info(pl["app"], job_id)
    kinds = {s["kind"]: s["status"] for s in info["result"]["steps"]}
    assert kinds["fuente"] == "done" and kinds["particion"] == "done"
    assert kinds["busqueda"] == "cancelled"
    assert kinds["evaluacion"] == "skipped"
    assert info["message"] == "Cancelado por el usuario"


def test_run_failure_keeps_preparation_and_skips_rest(pl, monkeypatch):
    """Un fallo en el entrenamiento conserva la preparación y omite evaluación y kriging."""
    def broken_train(*args, **kwargs):
        raise RuntimeError("Fallo forzado en el modelo")

    with pl["app"].app_context():
        before = db.session.execute(select(func.count()).select_from(Preparation)
                                    .where(Preparation.project_id == pl["pid"])).scalar()
    monkeypatch.setattr(pipeline_runner, "train_manual", broken_train)
    job_id, status, _ = run_and_wait(pl, pl["pid"], reg_graph(True), version=_current_version(pl))
    assert status == "error"
    info = job_info(pl["app"], job_id)
    assert info["result"]["error"] == "Fallo forzado en el modelo"
    kinds = {s["kind"]: s for s in info["result"]["steps"]}
    assert kinds["fuente"]["status"] == "done" and kinds["particion"]["status"] == "done"
    assert kinds["estimador"]["status"] == "error"
    assert kinds["evaluacion"]["status"] == "skipped" and kinds["kriging"]["status"] == "skipped"
    with pl["app"].app_context():
        after = db.session.execute(select(func.count()).select_from(Preparation)
                                   .where(Preparation.project_id == pl["pid"])).scalar()
        active = db.session.execute(select(Preparation).where(Preparation.project_id == pl["pid"],
                                                              Preparation.is_active.is_(True))).scalars().first()
    assert after == before + 1 and active is not None


PHASE_PATHS = ("preparacion", "modelado", "despliegue")


def test_phase_pages_show_pipeline_notice(pl):
    """Fases 3, 4 y 6: aviso con enlace al pipeline solo cuando hay un grafo guardado (§7.6)."""
    c = pl["c"]
    pid = make_project(c, REG, "Aviso pipeline")
    for path in PHASE_PATHS:
        resp = c.get(f"/projects/{pid}/{path}")
        assert resp.status_code == 200
        assert "grafo guardado" not in resp.get_data(as_text=True)
    assert put_graph(c, pid, reg_graph(kriging=False), version=0).status_code == 200
    for path in PHASE_PATHS:
        html = c.get(f"/projects/{pid}/{path}").get_data(as_text=True)
        assert "Este proyecto tiene un grafo guardado" in html
        assert f"/projects/{pid}/pipeline" in html


def test_prep_page_preloads_active_preparation(pl):
    """Fase 3 parte de la preparación activa: variables, nulos, escalador, prueba y semilla (§7.6)."""
    c, pid = pl["c"], pl["pid"]
    kept, removed = FEATURES[:-1], FEATURES[-1]
    run_prep(c, pid, feature_cols=kept, null_strategy="mean", scaler_name="standard", test_size=0.3,
             random_state=7)
    html = c.get(f"/projects/{pid}/preparacion").get_data(as_text=True)
    assert 'name="test_size" value="0.3"' in html
    assert 'name="random_state" value="7"' in html
    assert 'value="mean" selected' in html
    assert 'value="standard" selected' in html
    assert f'value="{kept[0]}" checked' in html
    assert f'value="{removed}" checked' not in html


def test_forms_unchanged_after_pipeline(pl):
    """Las fases 3, 4 y 6 siguen respondiendo y listan los registros que creó el pipeline."""
    c, pid = pl["c"], pl["pid"]
    assert put_graph(c, pid, reg_graph(kriging=False), version=_current_version(pl)).status_code == 200
    for path in PHASE_PATHS:
        assert c.get(f"/projects/{pid}/{path}").status_code == 200
    run_prep(c, pid)
    html = c.get(f"/projects/{pid}/modelado").get_data(as_text=True)
    assert "Preparación activa" in html
