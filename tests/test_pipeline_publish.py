"""Nodo Publicación (sprint 5, sección 10): compilación, especificación, servicio publish_deployment y contrato
del endpoint de publicación de despliegues (que ahora delega en el servicio)."""
import pytest
from sqlalchemy import select

from app.extensions import db
from app.models import AuditLog, Deployment, ModelRun
from app.services.pipeline_graph import compile_graph
from app.services.publication import UNCHANGED, publish_deployment
from helpers import CTX_OK, FEATURES, _headers, chain, make_project
from test_routes_pipeline import _current_version, job_info, pl, reg_graph, run_and_wait  # noqa: F401

REG = "regresion"
BASE_PREP = [("fuente", {}), ("variables", {"feature_cols": FEATURES}), ("nulos", {}), ("atipicos", {}),
             ("escalador", {}),
             ("particion", {}), ("estimador", {}), ("evaluacion", {"select": True})]


def _pub(**props):
    base = {"titulo": "Mapa de prueba", "descripcion": "", "fuente": "predicted",
            "permitir_prediccion_publica": False, "mantener_url": True, "forma": "pin", "tamano": 22,
            "opacidad": 1.0, "borde": True, "color": ""}
    base.update(props)
    return ("publicacion", base)


def _compile(nodes):
    return compile_graph(chain(REG, nodes), REG, CTX_OK)


def _messages(res):
    return [e["message"] for e in res["errors"]]


def test_publicacion_compile_requires_kriging():
    # Sin Kriging el enlace «mapa» no existe (tipos incompatibles): la cadena no llega a Publicación
    res = _compile(BASE_PREP + [_pub()])
    assert res["ok"] is False
    assert any("no está conectado a la cadena" in m for m in _messages(res)), _messages(res)
    # Defensa del servicio de compilación: sin Kriging como predecesor, el mensaje de 10.2
    from app.services.pipeline_graph import _validate_publicacion
    errs = []
    _validate_publicacion(_pub()[1], ("evaluacion", {"select": True}),
                          lambda field, message: errs.append((field, message)))
    assert errs == [(None, "La publicación requiere un nodo «Kriging y despliegue» conectado a su entrada")]
    ok = _compile(BASE_PREP + [("kriging", {"sources": ["predicted"]}), _pub()])
    assert ok["ok"] is True, ok["errors"]


def test_publicacion_title_bounds():
    kriging = ("kriging", {"sources": ["predicted"]})
    for bad in ("", "x" * 151):
        res = _compile(BASE_PREP + [kriging, _pub(titulo=bad)])
        assert "El título de la publicación debe tener entre 1 y 150 caracteres" in _messages(res), len(bad)
    assert _compile(BASE_PREP + [kriging, _pub(titulo="x" * 150)])["ok"] is True
    long_desc = _compile(BASE_PREP + [kriging, _pub(descripcion="d" * 2001)])
    assert "La descripción no puede superar 2000 caracteres" in _messages(long_desc)


def test_publicacion_source_in_kriging():
    res = _compile(BASE_PREP + [("kriging", {"sources": ["original"]}), _pub(fuente="predicted")])
    assert "La fuente de la publicación no está entre las fuentes del kriging" in _messages(res)
    assert _compile(BASE_PREP + [("kriging", {"sources": ["original"]}), _pub(fuente="original")])["ok"] is True


def test_publicacion_style_errors_prefixed_by_field():
    kriging = ("kriging", {"sources": ["predicted"]})
    res = _compile(BASE_PREP + [kriging, _pub(forma="hexagono")])
    assert any(m.startswith("forma: ") for m in _messages(res)), _messages(res)
    res = _compile(BASE_PREP + [kriging, _pub(tamano=99)])
    assert any(m.startswith("tamano: ") for m in _messages(res)), _messages(res)


def test_spec_publish_key_only_with_node():
    kriging = ("kriging", {"sources": ["predicted"]})
    without = _compile(BASE_PREP + [kriging])
    assert without["ok"] and "publish" not in without["spec"]
    with_node = _compile(BASE_PREP + [kriging, _pub(titulo="Mapa final", color="#2a7ae2", forma="circle")])
    assert with_node["ok"], with_node["errors"]
    pub = with_node["spec"]["publish"]
    assert set(pub) == {"node_id", "title", "description", "source", "allow_public_predict", "keep_url",
                        "point_style"}
    assert pub["title"] == "Mapa final" and pub["keep_url"] is True and pub["allow_public_predict"] is False
    assert pub["point_style"] == {"shape": "circle", "size": 22, "opacity": 1.0, "stroke": True,
                                  "color": "#2A7AE2"}


# ---------------------------------------------------------------- servicio y endpoint
@pytest.fixture(scope="module")
def pub_project(module_app, module_admin):
    c = module_admin
    pid = make_project(c, REG, "Publicación de despliegues")
    with module_app.app_context():
        run = ModelRun(project_id=pid, origin="manual", kernel="rbf", status="ok", task_type=REG)
        db.session.add(run)
        db.session.flush()
        ids = []
        for _ in range(3):
            dep = Deployment(project_id=pid, model_run_id=run.id, source="predicted", status="done",
                             task_type=REG, title="Despliegue", description="")
            db.session.add(dep)
            db.session.flush()
            ids.append(dep.id)
        db.session.commit()
    return {"pid": pid, "dids": ids, "app": module_app, "client": c}


def _dep(app, did):
    with app.app_context():
        return db.session.get(Deployment, did)


def test_publish_service_matches_endpoint(pub_project):
    c, pid, app = pub_project["client"], pub_project["pid"], pub_project["app"]
    did = pub_project["dids"][0]
    body = {"title": "Mapa por endpoint", "description": "Texto", "allow_public_predict": True,
            "point_style": {"shape": "star", "size": 12}}
    http = c.post(f"/projects/{pid}/despliegue/{did}/publish", json=body, headers=_headers(c))
    out = http.get_json()
    assert http.status_code == 200 and out["ok"] is True and out["url"] == f"/p/{out['slug']}"
    with app.app_context():
        from app.models import Project
        project = db.session.get(Project, pid)
        dep = db.session.get(Deployment, pub_project["dids"][1])
        res = publish_deployment(db.session, project, dep, title="Mapa por endpoint", description="Texto",
                                 allow_public_predict=True, point_style={"shape": "star", "size": 12},
                                 user_email="admin@test.com")
        db.session.commit()
        assert res["url"] == f"/p/{res['slug']}" and dep.title == "Mapa por endpoint"
        assert dep.allow_public_predict is True and dep.published is True
        assert dep.point_style == {"shape": "star", "size": 12, "opacity": 1.0, "stroke": True, "color": None}
        assert db.session.get(Deployment, did).published is True


def test_publish_service_keep_url_transfers_slug(pub_project):
    app, pid = pub_project["app"], pub_project["pid"]
    old_id, new_id = pub_project["dids"][1], pub_project["dids"][2]
    with app.app_context():
        from app.models import Project
        project = db.session.get(Project, pid)
        old = db.session.get(Deployment, old_id)
        if old.slug is None:
            publish_deployment(db.session, project, old, user_email="admin@test.com")
            db.session.commit()
        old_slug = db.session.get(Deployment, old_id).slug
        new = db.session.get(Deployment, new_id)
        res = publish_deployment(db.session, project, new, user_email="admin@test.com",
                                 take_slug_from=old)
        db.session.commit()
        assert res["slug"] == old_slug
        assert db.session.get(Deployment, new_id).slug == old_slug
        assert db.session.get(Deployment, old_id).slug is None and db.session.get(Deployment, old_id).published is False
        actions = [a.action for a in db.session.execute(select(AuditLog).where(AuditLog.project_id == pid)).scalars()]
        assert "despublicar_mapa" in actions and "publicar_mapa" in actions


def test_publish_style_validated_before_mutation(pub_project):
    app, pid = pub_project["app"], pub_project["pid"]
    did = pub_project["dids"][0]
    with app.app_context():
        from app.models import Project
        project = db.session.get(Project, pid)
        dep = db.session.get(Deployment, did)
        before = (dep.title, dep.published, dep.point_style_json, dep.slug)
        with pytest.raises(ValueError, match="Forma no válida"):
            publish_deployment(db.session, project, dep, title="No debe guardarse", description="x",
                               point_style={"shape": "hexagono"}, user_email="admin@test.com")
        db.session.rollback()
        dep = db.session.get(Deployment, did)
        assert (dep.title, dep.published, dep.point_style_json, dep.slug) == before


def test_deploy_publish_endpoint_contract_unchanged(pub_project):
    c, pid = pub_project["client"], pub_project["pid"]
    did = pub_project["dids"][0]
    bad = c.post(f"/projects/{pid}/despliegue/{did}/publish", json={"point_style": {"shape": "hexagono"}},
                 headers=_headers(c))
    assert bad.status_code == 400 and bad.get_json()["ok"] is False
    assert "Forma no válida" in bad.get_json()["error"]
    good = c.post(f"/projects/{pid}/despliegue/{did}/publish", json={"title": "Final"}, headers=_headers(c))
    out = good.get_json()
    assert set(out) == {"ok", "url", "slug"} and out["ok"] is True


def test_runner_publish_phase_summary(pl):
    """Fase publish del runner (10.4): el pipeline completo publica el mapa y resume "Publicado: /p/<slug>"."""
    graph = reg_graph()
    kid = next(n["id"] for n in graph["nodes"] if n["type"] == "landsat/kriging")
    pub_id = max(n["id"] for n in graph["nodes"]) + 1
    graph["nodes"].append({"id": pub_id, "type": "landsat/publicacion", "pos": [0, 0],
                           "properties": {"titulo": "Publicación de prueba", "descripcion": "", "fuente": "predicted",
                                          "permitir_prediccion_publica": False, "mantener_url": True,
                                          "forma": "pin", "tamano": 22, "opacidad": 1.0, "borde": True,
                                          "color": ""}})
    graph["links"].append([9998, kid, 0, pub_id, 0, "mapa"])
    job_id, status, _ = run_and_wait(pl, pl["pid"], graph, _current_version(pl, pl["pid"]))
    assert status == "done"
    steps = {s["kind"]: s for s in job_info(pl["app"], job_id)["result"]["steps"]}
    assert steps["publicacion"]["status"] == "done"
    assert steps["publicacion"]["summary"].startswith("Publicado: /p/")
    assert steps["kriging"]["status"] == "done"
