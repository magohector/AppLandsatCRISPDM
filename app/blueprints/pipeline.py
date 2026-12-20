"""Fase Pipeline gráfico: editor LiteGraph, validación, guardado con control de versión y ejecución en segundo plano."""
from __future__ import annotations

import json

from flask import Blueprint, jsonify, render_template, request
from sqlalchemy import select

from ..auth_jwt import current_email
from ..extensions import db
from ..jobs.tasks import task_pipeline, task_pipeline_node
from ..models import Dataset, Deployment, Job, PipelineGraph, Preparation, Project
from ..security import admin_required
from ..services import log_action
from ..services.pipeline_graph import (HAS_RESULTS, JOB_KEYS, MAX_BYTES, build_context, catalog, compile_graph,
                                       compile_upto, defaults_graph, fingerprints, graph_from_state, sanitize_graph)
from ..services.pipeline_runner import (_validation_model_id, node_precondition, prune_node_results, run_sync_node,
                                        save_node_result)
from ._common import fail, get_project, json_body, ok, storage_for, submit_job

bp = Blueprint("pipeline", __name__, url_prefix="/projects/<int:pid>/pipeline")
ORIGINS = ("current", "defaults")
RUNNING_KINDS = ("pipeline", "kriging")
RUNNING_STATES = ("pending", "running")


def _row(pid: int, task: str) -> PipelineGraph | None:
    return db.session.execute(select(PipelineGraph).where(PipelineGraph.project_id == pid,
                                                          PipelineGraph.task_type == task)).scalars().first()


def _too_big() -> bool:
    return len(request.get_data()) > MAX_BYTES


def _conflict(expected: int):
    return jsonify(ok=False, error=f"El grafo cambió en otra sesión (versión {expected})",
                   code="version_conflict", version=expected), 409


def _store(project, graph: dict, row: PipelineGraph | None, expected: int) -> PipelineGraph:
    """Guarda el grafo saneado; la versión nueva es la esperada + 1."""
    if row is None:
        row = PipelineGraph(project_id=project.id, task_type=project.task_type)
        db.session.add(row)
    row.graph_json = json.dumps(graph, ensure_ascii=False)
    row.version = expected + 1
    row.updated_by = current_email()
    prune_node_results(row, graph)
    return row


def _busy_job(pid: int):
    """Trabajo de pipeline o kriging en curso del proyecto (regla 409 de S4 y 9.2)."""
    return db.session.execute(select(Job.id).where(Job.project_id == pid, Job.kind.in_(RUNNING_KINDS),
                                                   Job.status.in_(RUNNING_STATES))
                              .order_by(Job.id.desc())).first()


@bp.get("")
@admin_required
def page(pid: int):
    project = get_project(pid)
    return render_template("pipeline/editor.html", project=project, task=project.task_type)


@bp.get("/catalog")
@admin_required
def catalog_view(pid: int):
    project = get_project(pid)
    return ok(**catalog(project.task_type, build_context(db.session, project)))


@bp.get("/graph")
@admin_required
def graph_get(pid: int):
    project = get_project(pid)
    row = _row(pid, project.task_type)
    active = _busy_job(pid)
    active_id = active.id if active is not None else None
    if row is None:
        return ok(task=project.task_type, exists=False, graph=None, version=0, updated_at=None,
                  updated_by=None, last_job_id=None, node_results={}, active_job_id=active_id)
    return ok(task=project.task_type, exists=True, graph=row.graph, version=row.version,
              updated_at=row.updated_at.isoformat() if row.updated_at else None, updated_by=row.updated_by,
              last_job_id=row.last_job_id, node_results=row.node_results, active_job_id=active_id)


@bp.put("/graph")
@admin_required
def graph_put(pid: int):
    project = get_project(pid)
    if _too_big():
        return fail("El grafo supera 256 KB")
    body = json_body()
    try:
        graph, issues = sanitize_graph(body.get("graph"))
    except ValueError as exc:
        return fail(str(exc))
    row = _row(pid, project.task_type)
    expected = row.version if row is not None else 0
    if not body.get("force") and body.get("version") != expected:
        return _conflict(expected)
    row = _store(project, graph, row, expected)
    db.session.commit()
    return ok(version=row.version, graph=graph, warnings=[i["message"] for i in issues])


@bp.delete("/graph")
@admin_required
def graph_delete(pid: int):
    project = get_project(pid)
    row = _row(pid, project.task_type)
    if row is not None:
        db.session.delete(row)
        db.session.commit()
    return ok()


@bp.get("/template")
@admin_required
def template(pid: int):
    project = get_project(pid)
    origin = request.args.get("from", "current")
    if origin not in ORIGINS:
        return fail("Origen de plantilla no válido")
    if origin == "defaults":
        return ok(graph=defaults_graph(project.task_type, build_context(db.session, project)),
                  source="defaults", notes=[])
    graph, source, notes = graph_from_state(db.session, project)
    return ok(graph=graph, source=source, notes=notes)


@bp.post("/validate")
@admin_required
def validate(pid: int):
    project = get_project(pid)
    if _too_big():
        return fail("El grafo supera 256 KB")
    body = json_body()
    if "graph" not in body:
        return fail("Falta el grafo")
    res = compile_graph(body["graph"], project.task_type, build_context(db.session, project))
    return ok(valid=res["ok"], errors=res["errors"], warnings=res["warnings"], spec=res["spec"],
              steps=res["steps"])


@bp.post("/run")
@admin_required
def run(pid: int):
    project = get_project(pid)
    if _too_big():
        return fail("El grafo supera 256 KB")
    body = json_body()
    if "graph" not in body:
        return fail("Falta el grafo")
    task = project.task_type
    res = compile_graph(body["graph"], task, build_context(db.session, project))
    if not res["ok"]:
        return jsonify(ok=False, error="El grafo no es válido", errors=res["errors"]), 400
    busy = _busy_job(pid)
    if busy is not None:
        return jsonify(ok=False, error="Ya hay un pipeline o un kriging en ejecución", code="job_running"), 409
    graph, _ = sanitize_graph(body["graph"])
    row = _row(pid, task)
    expected = row.version if row is not None else 0
    if body.get("version") != expected:
        return _conflict(expected)
    row = _store(project, graph, row, expected)
    _attach_previous_publish(res["spec"], row.node_results, res["steps"])
    fps = fingerprints(body["graph"])
    job = submit_job(project, "pipeline", {"spec": res["spec"]}, task_pipeline,
                     {"spec": res["spec"], "steps": res["steps"], "user_email": current_email(),
                      "fingerprints": fps})
    row.last_job_id = job.id
    log_action(db.session, project, current_email(), "ejecutar_pipeline", f"job {job.id}")
    db.session.commit()
    return ok(job_id=job.id, version=row.version, steps=res["steps"]), 202


def _attach_previous_publish(spec: dict | None, results: dict, steps: list[dict]) -> None:
    """Pasa a la fase publish el despliegue publicado por la ejecución anterior de este nodo (keep_url)."""
    if spec and "publish" in spec:
        nid = next((st["node_id"] for st in steps if st["kind"] == "publicacion"), None)
        prev = (results.get(str(nid)) or {}).get("refs", {}).get("deployment_id") if nid is not None else None
        spec["publish"]["previous_deployment_id"] = prev


@bp.post("/fingerprints")
@admin_required
def fingerprints_view(pid: int):
    """Huellas por nodo calculadas en servidor (H8): el cliente compara con `node_results` para marcar lo obsoleto."""
    get_project(pid)
    if _too_big():
        return fail("El grafo supera 256 KB")
    body = json_body()
    if "graph" not in body:
        return fail("Falta el grafo")
    try:
        fps = fingerprints(body["graph"])
    except ValueError as exc:
        return fail(str(exc))
    return ok(fingerprints=fps)


@bp.post("/nodes/<int:nid>/run")
@admin_required
def run_node(pid: int, nid: int):
    """Ejecuta un nodo y sus antecesores (sección 9.1 y 9.2): sincrono para vistas previas y resultados, job para el resto."""
    project = get_project(pid)
    if _too_big():
        return fail("El grafo supera 256 KB")
    body = json_body()
    if "graph" not in body:
        return fail("Falta el grafo")
    task = project.task_type
    ctx = build_context(db.session, project)
    res = compile_upto(body["graph"], task, ctx, nid)
    if not res["ok"]:
        return jsonify(ok=False, error="El grafo no es válido", errors=res["errors"]), 400
    if _busy_job(pid) is not None:
        return jsonify(ok=False, error="Hay una tarea en curso para este proyecto", code="job_running"), 409
    graph, _ = sanitize_graph(body["graph"])
    row = _row(pid, task)
    expected = row.version if row is not None else 0
    if body.get("version") != expected:
        return _conflict(expected)
    pre = node_precondition(db.session, project, ctx, res["spec"], nid,
                            row.node_results if row is not None else {}, res["steps"], res["complete"])
    if pre is not None:
        return jsonify(ok=False, error=pre, code="precondition"), 409
    row = _store(project, graph, row, expected)
    db.session.commit()
    fps = fingerprints(body["graph"])
    key = res["key"]
    if key in JOB_KEYS:
        model_id = _validation_model_id(db.session, project, row.node_results, res["steps"]) \
            if key == "validacion" else None
        job = submit_job(project, "pipeline", {"mode": "node", "node_id": nid, "kind": key}, task_pipeline_node,
                         {"job": {"node_id": nid, "kind": key, "spec": res["spec"], "fingerprint": fps[str(nid)],
                                  "user_email": current_email(), "force": bool(body.get("force")), "model_id": model_id}})
        log_action(db.session, project, current_email(), "ejecutar_nodo", f"nodo {nid} ({key}) job {job.id}")
        db.session.commit()
        return jsonify(ok=True, mode="job", job_id=job.id, node_id=nid, version=row.version,
                       steps=res["steps"]), 202
    _attach_previous_publish(res["spec"], row.node_results, res["steps"])
    try:
        summary, result, refs = run_sync_node(db.session, storage_for(project), project, res["spec"], key, nid,
                                              row.node_results, res["steps"], current_email())
    except Exception as exc:  # vista previa o nodo síncrono fallido: se registra y se informa
        db.session.rollback()
        save_node_result(db.session, project, nid, key, status="error", summary=str(exc)[:200],
                         fingerprint=fps[str(nid)], error=str(exc)[:500])
        db.session.commit()
        return fail(str(exc))
    save_node_result(db.session, project, nid, key, status="done", summary=summary, fingerprint=fps[str(nid)],
                     refs=refs)
    log_action(db.session, project, current_email(), "ejecutar_nodo", f"nodo {nid} ({key})")
    db.session.commit()
    results = row.node_results
    idx = res["order"].index(nid)
    stale = [str(n) for n in res["order"][idx + 1:]
             if (results.get(str(n)) or {}).get("fingerprint") not in (None, fps[str(n)])]
    return ok(mode="sync", node_id=nid, summary=summary, result=result, refs=refs, fingerprint=fps[str(nid)],
              version=row.version, stale=stale)


def _state_reference(project: Project, key: str) -> dict | None:
    """Referencia de reserva desde el estado del proyecto cuando el nodo no tiene registro (sección 11.1)."""
    if key == "fuente":
        ds = db.session.execute(select(Dataset).where(Dataset.project_id == project.id,
                                                      Dataset.is_active.is_(True))).scalars().first()
        return {"refs": {"dataset_id": ds.id}, "summary": "Dataset activo"} if ds else None
    if key in ("variables", "discretizador"):
        prep = db.session.execute(select(Preparation).where(Preparation.project_id == project.id,
                                                            Preparation.is_active.is_(True))).scalars().first()
        return {"refs": {"prep_id": prep.id}, "summary": "Preparación activa"} if prep else None
    if key in ("busqueda", "estimador", "evaluacion"):
        if project.selected_model_id is None:
            return None
        return {"refs": {"model_id": project.selected_model_id}, "summary": "Modelo seleccionado"}
    if key == "validacion":
        jid = db.session.execute(select(Job.id).where(Job.project_id == project.id, Job.kind == "validation",
                                                      Job.status == "done").order_by(Job.id.desc())).scalars().first()
        return {"refs": {"validation_job_id": jid}, "summary": "Último experimento de validación"} if jid else None
    if key in ("kriging", "publicacion"):
        dep = db.session.execute(select(Deployment).where(Deployment.project_id == project.id)
                                 .order_by(Deployment.id.desc())).scalars().first()
        if dep is None:
            return None
        return {"refs": {"deployment_id": dep.id}, "summary": "Despliegue activo"}
    return None


@bp.get("/nodes/<int:nid>/results")
@admin_required
def node_results(pid: int, nid: int):
    """Resultados de un nodo para el modal "Ver resultados" (sección 11.1)."""
    project = get_project(pid)
    row = _row(pid, project.task_type)
    graph = row.graph if row is not None else {}
    node = next((n for n in graph.get("nodes", []) if n.get("id") == nid), None)
    if node is None:
        return fail("El nodo no existe en el grafo")
    key = str(node.get("type", "")).split("/")[-1]
    if key not in HAS_RESULTS:
        return fail("Este nodo no tiene resultados")
    record = row.node_results.get(str(nid))
    stale = False
    if record is not None:
        current = fingerprints(graph).get(str(nid))
        stale = record.get("fingerprint") not in (None, current)
        data = {"available": True, "stale": stale, "summary": record.get("summary"),
                "status": record.get("status"), "finished_at": record.get("finished_at"),
                "fingerprint": record.get("fingerprint"), "refs": record.get("refs") or {}}
    else:
        ref = _state_reference(project, key)
        data = ({"available": True, "stale": False, "summary": ref["summary"], "status": "done",
                 "finished_at": None, "fingerprint": None, "refs": ref["refs"]}
                if ref else {"available": False, "stale": False, "summary": None, "status": None,
                             "finished_at": None, "fingerprint": None, "refs": {}})
    return ok(node_id=str(nid), kind=key, **data)
