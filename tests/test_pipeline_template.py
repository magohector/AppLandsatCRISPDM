"""Plantilla del pipeline desde el estado del proyecto (sprint 4, §5.7). Usa base de datos de prueba."""
import json

import pytest

from app.extensions import db
from app.models import Deployment, ModelRun, Preparation, Project
from app.services.pipeline_graph import build_context, compile_graph, graph_from_state, sanitize_graph
from helpers import FEATURES


@pytest.fixture
def project(app):
    """Proyecto de regresión vacío dentro del contexto de la aplicación."""
    with app.app_context():
        p = Project(name="Plantilla de prueba", task_type="regresion")
        db.session.add(p)
        db.session.commit()
        yield p.id
        db.session.remove()


def _node(graph, key):
    return next((n for n in graph["nodes"] if n["type"] == f"landsat/{key}"), None)


def _prep(pid, **kw):
    data = {"project_id": pid, "version": 1, "target_col": "value", "data_path": "prep/1/data.npz",
            "feature_cols_json": '["x","y"]', "null_strategy": "drop", "outlier_strategy": "none",
            "scaler_name": "none", "test_size": 0.2, "random_state": 2025, "is_active": True,
            "task_type": "regresion"}
    data.update(kw)
    row = Preparation(**data)
    db.session.add(row)
    db.session.flush()
    return row


def _model(pid, prep_id, **kw):
    data = {"project_id": pid, "preparation_id": prep_id, "origin": "manual", "kernel": "rbf",
            "params_json": '{"C": 10.0, "gamma": 0.6158, "epsilon": 0.1}', "status": "ok", "scaler_name": "minmax",
            "task_type": "regresion", "model_path": "models/1.joblib"}
    data.update(kw)
    row = ModelRun(**data)
    db.session.add(row)
    db.session.flush()
    return row


def test_defaults_template_without_state(app, project):
    with app.app_context():
        graph, source, notes = graph_from_state(db.session, db.session.get(Project, project))
    assert source == "defaults"
    assert notes
    keys = [n["type"][len("landsat/"):] for n in graph["nodes"]]
    assert keys == ["fuente", "variables", "nulos", "atipicos", "escalador", "particion", "estimador", "evaluacion"]
    assert _node(graph, "estimador")["properties"]["kernel"] == "triangle"


def test_template_matches_active_prep_and_selected_model(app, project):
    with app.app_context():
        prep = _prep(project, feature_cols_json='["x","y"]', null_strategy="mean", outlier_strategy="iqr",
                     test_size=0.15, random_state=7)
        model = _model(project, prep.id, kernel="triangle", scaler_name="minmax",
                       params_json='{"C": 100.0, "gamma": 2.5, "epsilon": 0.3}')
        db.session.flush()
        proj = db.session.get(Project, project)
        proj.selected_model_id = model.id
        db.session.commit()
        graph, source, _ = graph_from_state(db.session, proj)
    assert source == "state"
    assert _node(graph, "variables")["properties"]["feature_cols"] == ["x", "y"]
    assert _node(graph, "nulos")["properties"]["null_strategy"] == "mean"
    assert _node(graph, "atipicos")["properties"]["outlier_strategy"] == "iqr"
    assert _node(graph, "escalador")["properties"]["scaler_name"] == "minmax"
    assert _node(graph, "particion")["properties"]["test_size"] == 0.15
    est = _node(graph, "estimador")["properties"]
    assert est["kernel"] == "triangle" and est["C"] == 100.0 and est["gamma"] == 2.5 and est["epsilon"] == 0.3


def test_template_uses_last_ok_model_when_none_selected(app, project):
    with app.app_context():
        prep = _prep(project)
        _model(project, prep.id, kernel="rbf")
        _model(project, prep.id, kernel="hyperbolic", params_json='{"C": 5.0, "gamma": 1.0, "epsilon": 0.1}')
        _model(project, prep.id, kernel="radial_basic", status="error")
        db.session.commit()
        graph, _, _ = graph_from_state(db.session, db.session.get(Project, project))
    assert _node(graph, "estimador")["properties"]["kernel"] == "hyperbolic"


def test_template_includes_kriging_from_deployment(app, project):
    with app.app_context():
        prep = _prep(project)
        model = _model(project, prep.id)
        db.session.flush()
        proj = db.session.get(Project, project)
        proj.selected_model_id = model.id
        for src in ("predicted", "original"):
            db.session.add(Deployment(project_id=project, model_run_id=model.id, source=src, job_id=5,
                                      variogram_model="gaussian", nlags=100, block_size=1000, opacity=0.8,
                                      status="done", task_type="regresion"))
        db.session.commit()
        graph, _, _ = graph_from_state(db.session, proj)
    kr = _node(graph, "kriging")["properties"]
    assert kr["sources"] == ["predicted", "original"]
    assert kr["variogram_model"] == "gaussian" and kr["nlags"] == 100 and kr["block_size"] == 1000
    assert kr["opacity"] == 0.8
    assert _node(graph, "evaluacion") is not None


def test_unknown_kernel_falls_back_with_note(app, project):
    with app.app_context():
        prep = _prep(project)
        model = _model(project, prep.id, kernel="composite")    # sin su definición guardada
        db.session.flush()
        proj = db.session.get(Project, project)
        proj.selected_model_id = model.id
        db.session.commit()
        graph, _, notes = graph_from_state(db.session, proj)
    assert _node(graph, "estimador")["properties"]["kernel"] == "triangle"
    assert any("composite" in n for n in notes)


def test_template_is_valid_after_sanitize(app, project):
    """La plantilla no genera avisos de saneado y compila sin errores con el contexto del proyecto."""
    with app.app_context():
        prep = _prep(project, feature_cols_json=json.dumps(FEATURES))
        model = _model(project, prep.id)
        db.session.flush()
        proj = db.session.get(Project, project)
        proj.selected_model_id = model.id
        db.session.commit()
        graph, _, _ = graph_from_state(db.session, proj)
        ctx = dict(build_context(db.session, proj), dataset_ok=True, features=FEATURES)
    _, issues = sanitize_graph(graph)
    assert issues == []
    res = compile_graph(graph, "regresion", ctx)
    assert res["ok"], res


def _overlapping_pairs(graph):
    """Pares de nodos cuyos rectángulos (barra de título incluida) se solapan."""
    from app.services.pipeline_graph import node_rect, rects_overlap
    rects = [(n["id"], node_rect(n["pos"])) for n in graph["nodes"]]
    return [(a[0], b[0]) for i, a in enumerate(rects) for b in rects[i + 1:] if rects_overlap(a[1], b[1])]


def test_grid_cells_never_overlap_up_to_max_nodes():
    """La rejilla de «Ordenar», la plantilla y el saneado usan las mismas celdas: ninguna se solapa."""
    from app.services.pipeline_graph import MAX_NODES, grid_pos, node_rect, rects_overlap
    rects = [node_rect(grid_pos(i)) for i in range(MAX_NODES)]
    assert not [(i, j) for i in range(len(rects)) for j in range(i + 1, len(rects))
                if rects_overlap(rects[i], rects[j])]


def test_chain_of_12_types_has_no_overlapping_nodes():
    """Con los 12 tipos del catálogo (clasificación) la cadena ocupa la rejilla sin solapes (sección 4 del sprint)."""
    from app.services.pipeline_graph import CHAIN_ORDER, build_chain_graph
    from app.constants import TASK_CLF
    graph = build_chain_graph(TASK_CLF, [(k, {}) for k in CHAIN_ORDER])
    assert len(graph["nodes"]) == len(CHAIN_ORDER) == 12
    assert _overlapping_pairs(graph) == []
    assert graph["nodes"][0]["pos"] == [40.0, 60.0]   # Fuente conserva la esquina superior izquierda


def test_template_from_state_has_no_overlapping_nodes(app, project):
    """Plantilla con preparación, modelo y despliegue: nodos saneados sin solapes (el nodo Publicación no entra aquí)."""
    with app.app_context():
        prep = _prep(project)
        model = _model(project, prep.id)
        db.session.flush()
        proj = db.session.get(Project, project)
        proj.selected_model_id = model.id
        for src in ("predicted", "original"):
            db.session.add(Deployment(project_id=project, model_run_id=model.id, source=src, job_id=5,
                                      variogram_model="gaussian", nlags=100, block_size=1000, opacity=0.8,
                                      status="done", task_type="regresion"))
        db.session.commit()
        graph, _, _ = graph_from_state(db.session, proj)
    assert len(graph["nodes"]) >= 9
    assert _overlapping_pairs(graph) == []
