"""Nodo Validación: recibe el modelo y el dataset (sprint 11). Compilación, ejecución completa, por nodo y por página."""
import copy

from app.extensions import db
from app.models import Job, ModelRun
from app.services.pipeline_graph import compile_graph, compile_upto, fingerprints
from helpers import CTX_OK, _headers, wait_job
from test_pipeline_compile import REG, messages, reg_chain
from test_pipeline_node_run import _nid, _node_job, _run_node
from test_routes_pipeline import job_info, pl, reg_graph, run_and_wait, steps_by_kind, _current_version  # noqa: F401


def with_validation(graph, model="evaluacion", data="fuente", **props):
    """Agrega el nodo con sus dos entradas; model o data en None deja esa entrada sin conectar."""
    g = copy.deepcopy(graph)
    nid = max(n["id"] for n in g["nodes"]) + 1
    lid = max(link[0] for link in g["links"]) + 1
    node = {"id": nid, "type": "landsat/validacion", "pos": [40, 600], "size": [240, 84],
            "properties": {"k": 4, "blocks_km": "20", "auto_block": False, **props}, "inputs": [], "outputs": []}
    for slot, (name, origin) in enumerate((("modelo", model), ("dataset", data))):
        node["inputs"].append({"name": name, "type": "datos" if slot else "modelo,seleccionado", "link": None})
        if origin:
            src = _nid(g, origin)
            g["links"].append([lid, src, 0, nid, slot, "datos" if slot else "seleccionado"])
            node["inputs"][slot]["link"] = lid
            out = next(n for n in g["nodes"] if n["id"] == src)["outputs"][0]
            out["links"] = (out.get("links") or []) + [lid]
            lid += 1
    g["nodes"].append(node)
    return g, nid


def test_compila_como_rama_lateral():
    g, nid = with_validation(reg_chain())
    res = compile_graph(g, REG, CTX_OK)
    assert res["ok"], res["errors"]
    assert res["spec"]["validation"] == {"k": 4, "seed": 2025, "block_sizes_km": [20.0], "auto_block": False, "buffer_km": 0.0}
    kinds = [s["kind"] for s in res["steps"]]
    assert "validacion" in kinds and "kriging" in kinds           # la rama no interrumpe la cadena
    assert "validation" not in compile_graph(reg_chain(), REG, CTX_OK)["spec"]


def test_exige_las_dos_entradas():
    for kw, text in (({"model": None}, "necesita el modelo"), ({"data": None}, "necesita el dataset"),
                     ({"data": "variables"}, "se conecta a «Fuente de datos»")):
        g, _ = with_validation(reg_chain(), **kw)
        res = compile_graph(g, REG, CTX_OK)
        assert not res["ok"] and any(text in m for m in messages(res)), (kw, messages(res))
    g, _ = with_validation(reg_chain(), blocks_km="abc")
    assert any("Lados de bloque" in m for m in messages(compile_graph(g, REG, CTX_OK)))


def test_compilacion_parcial_y_huella_de_ambas_entradas():
    g, nid = with_validation(reg_chain(), model="estimador")
    res = compile_upto(g, REG, CTX_OK, nid)
    assert res["ok"], res["errors"]
    assert [s["kind"] for s in res["steps"]][-1] == "validacion" and "kriging" not in [s["kind"] for s in res["steps"]]
    a = fingerprints(g)
    g2 = copy.deepcopy(g)
    next(n for n in g2["nodes"] if n["type"] == "landsat/estimador")["properties"]["C"] = 77
    b = fingerprints(g2)
    assert a[str(nid)] != b[str(nid)]


def test_pipeline_completo_valida_el_mejor_modelo(pl):
    g, nid = with_validation(reg_graph(kriging=False))
    job_id, status, log = run_and_wait(pl, pl["pid"], g, _current_version(pl, pl["pid"]))
    assert status == "done", log
    info = job_info(pl["app"], job_id)
    result = info["result"]
    with pl["app"].app_context():
        child = db.session.get(Job, result["validation_job_id"])
        run = db.session.get(ModelRun, result["best_model_id"])
        assert child.kind == "validation" and child.status == "done"
        kernel = run.kernel
    r = pl["c"].get(f"/projects/{pl['pid']}/validacion/experimentos/{result['validation_job_id']}").get_json()["resultado"]
    assert r["modelo_id"] == result["best_model_id"] and r["modelo"]["kernel"] == kernel
    assert {x["esquema"] for x in r["resultados"]} >= {"aleatoria"} and len(r["resultados"]) == 2
    res = pl["c"].get(f"/projects/{pl['pid']}/pipeline/nodes/{nid}/results").get_json()
    assert res["refs"]["validation_job_id"] == result["validation_job_id"], res


def test_ejecutar_solo_el_nodo(pl):
    g, nid = with_validation(reg_graph(kriging=False), model="estimador", k=3)
    _, status, log = _node_job(pl, pl["pid"], _nid(g, "estimador"), g, force=True)
    assert status == "done", log
    job_id, status, log = _node_job(pl, pl["pid"], nid, g)
    assert status == "done", log
    assert job_info(pl["app"], job_id)["result"]["refs"]["validation_job_id"]


def test_pagina_valida_un_modelo_entrenado(pl):
    pid, c = pl["pid"], pl["c"]
    st = c.get(f"/projects/{pid}/validacion/status").get_json()
    assert st["models"] and st["datasets"]
    body = {"dataset_ids": [st["datasets"][0]["id"]], "model_id": st["models"][0]["id"], "k": 3, "block_sizes_km": [20],
            "auto_block": False}
    r = c.post(f"/projects/{pid}/validacion/run", json=body, headers=_headers(c))
    assert r.status_code == 202, r.get_json()
    status, log = wait_job(pl["app"], r.get_json()["job_id"])
    assert status == "done" and f"modelo #{body['model_id']}" in log, log
    r = c.post(f"/projects/{pid}/validacion/run", json={**body, "model_id": 999999}, headers=_headers(c))
    assert r.status_code == 400 and "no existe" in r.get_json()["error"]
