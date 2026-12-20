"""Ejecución por nodo del pipeline gráfico (sprint 5, B5, secciones 9.1 a 9.9).

Endpoints `nodes/<nid>/run` y `fingerprints`, precondiciones, reutilización de la preparación, huellas,
registro de resultados y compilación parcial. Reutiliza el fixture `pl` de las pruebas de rutas del pipeline.
"""
import json

from sqlalchemy import select

from app.extensions import db
from app.models import Job, PipelineGraph, Project
from app.services.pipeline_graph import compile_upto, build_context
from helpers import FEATURES, _headers, make_project, upload_and_map, wait_job
from test_routes_pipeline import REG, reg_graph, pl, job_info, run_and_wait, _current_version  # noqa: F401

CLF = "clasificacion"


def _nid(graph, key):
    return next(n["id"] for n in graph["nodes"] if n["type"] == "landsat/" + key)


def _run_node(pl, pid, nid, graph, version=None, **extra):
    body = {"graph": graph, "version": _current_version(pl, pid) if version is None else version}
    body.update(extra)
    return pl["c"].post(f"/projects/{pid}/pipeline/nodes/{nid}/run", json=body, headers=_headers(pl["c"]))


def _put(pl, pid, graph):
    r = pl["c"].put(f"/projects/{pid}/pipeline/graph",
                    json={"graph": graph, "version": _current_version(pl, pid)}, headers=_headers(pl["c"]))
    assert r.status_code == 200, r.get_json()
    return r


def _node_job(pl, pid, nid, graph, **extra):
    r = _run_node(pl, pid, nid, graph, **extra)
    assert r.status_code == 202, r.get_json()
    job_id = r.get_json()["job_id"]
    status, log = wait_job(pl["app"], job_id)
    return job_id, status, log


def test_run_node_sync_fuente_ok(pl):
    graph = reg_graph()
    nid = _nid(graph, "fuente")
    r = _run_node(pl, pl["pid"], nid, graph)
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["mode"] == "sync" and body["node_id"] == nid
    assert "filas" in body["summary"] and body["result"]["cols"] > 0
    assert body["version"] == _current_version(pl, pl["pid"])


def test_run_node_precondition_messages(pl):
    cid = make_project(pl["c"], CLF, "Ejecución sin preparación")
    upload_and_map(pl["c"], cid)
    graph = reg_graph()
    nid = _nid(graph, "estimador")
    r = _run_node(pl, pl["pid"], nid, graph)
    assert r.status_code == 409 and r.get_json()["code"] == "precondition", r.get_json()
    assert r.get_json()["error"] == "Ejecute primero la Partición"


def test_run_node_busy_409(pl):
    with pl["app"].app_context():
        job = Job(project_id=pl["pid"], kind="pipeline", status="running", params_json="{}", message="x")
        db.session.add(job)
        db.session.commit()
        job_id = job.id
    try:
        r = _run_node(pl, pl["pid"], _nid(reg_graph(), "fuente"), reg_graph())
        assert r.status_code == 409 and r.get_json()["code"] == "job_running"
        assert r.get_json()["error"] == "Hay una tarea en curso para este proyecto"
    finally:
        with pl["app"].app_context():
            db.session.delete(db.session.get(Job, job_id))
            db.session.commit()


def test_run_node_version_conflict_409(pl):
    graph = reg_graph()
    r = _run_node(pl, pl["pid"], _nid(graph, "fuente"), graph, version=10_000)
    assert r.status_code == 409 and r.get_json()["code"] == "version_conflict"


def test_run_node_job_estimador_creates_job(pl):
    graph = reg_graph()
    job_id, status, _ = _node_job(pl, pl["pid"], _nid(graph, "particion"), graph)
    assert status == "done", job_id
    job_id2, status2, _ = _node_job(pl, pl["pid"], _nid(graph, "estimador"), graph)
    assert status2 == "done"
    info = job_info(pl["app"], job_id2)
    assert info["kind"] == "pipeline" and info["result"]["steps"][0]["kind"] == "estimador"
    assert info["result"]["steps"][0]["status"] == "done"
    assert info["result"]["refs"]["model_ids"]


def test_run_node_does_not_overwrite_last_job_id(pl):
    before = pl["c"].get(f"/projects/{pl['pid']}/pipeline/graph").get_json()["last_job_id"]
    graph = reg_graph()
    _node_job(pl, pl["pid"], _nid(graph, "particion"), graph)
    after = pl["c"].get(f"/projects/{pl['pid']}/pipeline/graph").get_json()["last_job_id"]
    assert after == before


def test_prep_reuse_by_fingerprint(pl):
    graph = reg_graph()
    nid = _nid(graph, "particion")
    job1, s1, _ = _node_job(pl, pl["pid"], nid, graph)
    job2, s2, _ = _node_job(pl, pl["pid"], nid, graph)
    assert s1 == s2 == "done"
    assert job_info(pl["app"], job2)["result"]["steps"][0]["summary"].startswith("Reutilizada")


def test_run_node_force_ignores_reuse(pl):
    graph = reg_graph()
    nid = _nid(graph, "particion")
    _node_job(pl, pl["pid"], nid, graph)
    job2, status, _ = _node_job(pl, pl["pid"], nid, graph, force=True)
    assert status == "done"
    assert not job_info(pl["app"], job2)["result"]["steps"][0]["summary"].startswith("Reutilizada")


def test_n_effective_change_forces_rerun(pl):
    """Cambiar un parámetro comparable de la preparación (aquí, la semilla) fuerza una nueva preparación."""
    graph = reg_graph()
    nid = _nid(graph, "particion")
    _node_job(pl, pl["pid"], nid, graph)
    graph2 = json.loads(json.dumps(graph))
    part = next(n for n in graph2["nodes"] if n["id"] == nid)
    part["properties"]["random_state"] = 7
    job2, status, _ = _node_job(pl, pl["pid"], nid, graph2)
    assert status == "done"
    assert not job_info(pl["app"], job2)["result"]["steps"][0]["summary"].startswith("Reutilizada")


def test_node_results_persisted_and_pruned(pl):
    graph = reg_graph()
    nid = _nid(graph, "fuente")
    _run_node(pl, pl["pid"], nid, graph)
    got = pl["c"].get(f"/projects/{pl['pid']}/pipeline/graph").get_json()
    assert got["node_results"][str(nid)]["status"] == "done"
    assert got["node_results"][str(nid)]["fingerprint"]
    # Quitar el nodo del grafo elimina su registro de resultados (9.7).
    smaller = json.loads(json.dumps(graph))
    smaller["nodes"] = [n for n in smaller["nodes"] if n["id"] != nid]
    smaller["links"] = []
    _put(pl, pl["pid"], smaller)
    got2 = pl["c"].get(f"/projects/{pl['pid']}/pipeline/graph").get_json()
    assert str(nid) not in got2["node_results"]


def test_fingerprints_endpoint_stable(pl):
    graph = reg_graph()
    a = pl["c"].post(f"/projects/{pl['pid']}/pipeline/fingerprints", json={"graph": graph}, headers=_headers(pl["c"])).get_json()
    b = pl["c"].post(f"/projects/{pl['pid']}/pipeline/fingerprints", json={"graph": graph}, headers=_headers(pl["c"])).get_json()
    assert a["ok"] is True and a["fingerprints"] == b["fingerprints"]
    assert set(a["fingerprints"]) == {str(n["id"]) for n in graph["nodes"]}


def test_fingerprint_changes_upstream(pl):
    graph = reg_graph()
    base = pl["c"].post(f"/projects/{pl['pid']}/pipeline/fingerprints", json={"graph": graph}, headers=_headers(pl["c"])).get_json()["fingerprints"]
    changed = json.loads(json.dumps(graph))
    var = next(n for n in changed["nodes"] if n["type"] == "landsat/variables")
    var["properties"]["feature_cols"] = var["properties"]["feature_cols"][:-1]
    new = pl["c"].post(f"/projects/{pl['pid']}/pipeline/fingerprints", json={"graph": changed}, headers=_headers(pl["c"])).get_json()["fingerprints"]
    est = str(_nid(graph, "estimador"))
    fuente = str(_nid(graph, "fuente"))
    assert new[str(var["id"])] != base[str(var["id"])]
    assert new[est] != base[est]          # aguas abajo cambia
    assert new[fuente] == base[fuente]    # aguas arriba no


def test_compile_upto_downstream_warnings(pl):
    with pl["app"].app_context():
        project = db.session.get(Project, pl["pid"])
        ctx = build_context(db.session, project)
        graph = reg_graph()
        res = compile_upto(graph, REG, ctx, _nid(graph, "variables"))
        assert res["ok"] is True and res["errors"] == []
        assert [s["kind"] for s in res["steps"]] == ["fuente", "variables"]
        assert any("no se ejecuta" in w for w in res["warnings"])
        assert res["complete"] is False and res["spec"]["prep"]["feature_cols"]   # vista previa sin partición
        missing = compile_upto(graph, REG, ctx, 999)
        assert missing["ok"] is False and missing["errors"][0]["message"] == "El nodo no existe en el grafo"


def test_publicacion_node_sync_publishes(pl):
    """Ejecución completa con publicación y luego el nodo Publicación en solitario (9.4, fase publish)."""
    graph = reg_graph()
    pub_graph = json.loads(json.dumps(graph))
    kriging_id = _nid(graph, "kriging")
    pub_id = max(n["id"] for n in graph["nodes"]) + 1
    pub_graph["nodes"].append({"id": pub_id, "type": "landsat/publicacion", "pos": [0, 0],
                               "properties": {"titulo": "Mapa de prueba", "descripcion": "", "fuente": "predicted",
                                              "permitir_prediccion_publica": False, "mantener_url": True,
                                              "forma": "pin", "tamano": 22, "opacidad": 1.0, "borde": True,
                                              "color": ""}})
    pub_graph["links"].append([9999, kriging_id, 0, pub_id, 0, "mapa"])
    _, status, _ = run_and_wait(pl, pl["pid"], pub_graph, _current_version(pl, pl["pid"]))
    assert status == "done"
    r = _run_node(pl, pl["pid"], pub_id, pub_graph)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["summary"].startswith("Publicado: /p/")
    with pl["app"].app_context():
        row = db.session.execute(select(PipelineGraph).where(PipelineGraph.project_id == pl["pid"])).scalars().first()
        assert row.node_results[str(pub_id)]["refs"]["slug"]


def _results(pl, pid, nid):
    return pl["c"].get(f"/projects/{pid}/pipeline/nodes/{nid}/results", headers=_headers(pl["c"]))


def test_results_endpoint_has_results_only(pl):
    """Solo los tipos con has_results tienen resultados; el resto responde 400 (sección 11.1)."""
    graph = reg_graph()
    r = _results(pl, pl["pid"], _nid(graph, "particion"))
    assert r.status_code == 400
    assert r.get_json() == {"ok": False, "error": "Este nodo no tiene resultados"}
    _put(pl, pl["pid"], graph)
    fuente = _results(pl, pl["pid"], _nid(graph, "fuente"))
    assert fuente.status_code == 200
    body = fuente.get_json()
    assert body["ok"] is True and body["kind"] == "fuente" and body["node_id"] == str(_nid(graph, "fuente"))
    assert set(body) >= {"available", "stale", "summary", "status", "finished_at", "fingerprint", "refs"}


def test_results_endpoint_state_fallback(pl):
    """Sin registro se usa la referencia de estado; sin nada en el estado, available es false (sección 11.1)."""
    graph = reg_graph()
    pid = pl["pid"]
    _put(pl, pid, graph)
    with pl["app"].app_context():   # el fixture es de módulo: sin modelo seleccionado ni registro de pruebas previas
        db.session.get(Project, pid).selected_model_id = None
        row = db.session.execute(select(PipelineGraph).where(PipelineGraph.project_id == pid)).scalars().first()
        row.node_results_json = None
        db.session.commit()
    est = _results(pl, pid, _nid(graph, "estimador")).get_json()
    assert est["ok"] is True and est["kind"] == "estimador"
    assert est["available"] is False and est["status"] is None and est["refs"] == {}
    run = _run_node(pl, pid, _nid(graph, "fuente"), graph)
    assert run.status_code == 200, run.get_json()
    rec = _results(pl, pid, _nid(graph, "fuente")).get_json()
    assert rec["available"] is True and rec["status"] == "done" and rec["stale"] is False
    assert rec["fingerprint"] and rec["finished_at"]


def test_results_endpoint_stale_after_edit(pl):
    """Un cambio en las propiedades de un nodo ya ejecutado lo marca como obsoleto (sección 11.1)."""
    graph = reg_graph()
    pid = pl["pid"]
    _put(pl, pid, graph)
    vid = _nid(graph, "variables")
    run = _run_node(pl, pid, vid, graph)
    assert run.status_code == 200, run.get_json()
    assert _results(pl, pid, vid).get_json()["stale"] is False
    edited = json.loads(json.dumps(graph))
    node = next(n for n in edited["nodes"] if n["id"] == vid)
    node["properties"]["feature_cols"] = list(FEATURES[:1])
    _put(pl, pid, edited)
    body = _results(pl, pid, vid).get_json()
    assert body["ok"] is True and body["stale"] is True and body["available"] is True
