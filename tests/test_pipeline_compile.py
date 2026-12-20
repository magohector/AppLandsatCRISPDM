"""Compilación del pipeline gráfico (sin base de datos): saneado, validación y PipelineSpec (sprint 4, §5)."""
import copy
import json
import pickle

from app.services import pipeline_graph as pg
from app.services.pipeline_graph import catalog, compile_graph, sanitize_graph
from helpers import CTX_OK, FEATURES, chain

REG, CLF = "regresion", "clasificacion"
CTX_CLF = dict(CTX_OK, task=CLF)


def messages(res) -> list[str]:
    return [e["message"] for e in res["errors"]]


def has_msg(res, text: str) -> bool:
    return text in messages(res)


def reg_chain(**overrides):
    """Cadena de regresión válida; overrides = {clave: propiedades} para sustituir las de un nodo."""
    base = [("fuente", {}), ("variables", {"feature_cols": FEATURES}), ("nulos", {}), ("atipicos", {}),
            ("escalador", {}), ("particion", {}), ("estimador", {}), ("evaluacion", {}), ("kriging", {})]
    return chain(REG, [(k, overrides.get(k, p)) for k, p in base])


def clf_chain(**overrides):
    base = [("fuente", {}), ("variables", {"feature_cols": FEATURES}), ("discretizador", {}), ("particion", {}),
            ("busqueda", {}), ("evaluacion", {})]
    return chain(CLF, [(k, overrides.get(k, p)) for k, p in base])


def node_of(graph, key):
    return next(n for n in graph["nodes"] if n["type"] == f"landsat/{key}")


EX_A = {"extra": {"schema": 1}, "nodes": [
    {"id": 1, "type": "landsat/fuente", "pos": [40, 60], "properties": {}},
    {"id": 2, "type": "landsat/variables", "pos": [320, 60], "properties": {"feature_cols": FEATURES}},
    {"id": 3, "type": "landsat/nulos", "pos": [600, 60], "properties": {"null_strategy": "drop"}},
    {"id": 4, "type": "landsat/atipicos", "pos": [880, 60], "properties": {"outlier_strategy": "none"}},
    {"id": 5, "type": "landsat/escalador", "pos": [40, 260], "properties": {"scaler_name": "minmax"}},
    {"id": 6, "type": "landsat/particion", "pos": [320, 260], "properties": {"test_size": 0.2, "random_state": 2025, "stratify": False}},
    {"id": 7, "type": "landsat/estimador", "pos": [600, 260], "properties": {"kernel": "rbf", "C": 10, "gamma": 0.6158, "coef0": 0, "degree": 2, "epsilon": 0.1}},
    {"id": 8, "type": "landsat/evaluacion", "pos": [880, 260], "properties": {"criterion": "r2", "select": True}},
    {"id": 9, "type": "landsat/kriging", "pos": [40, 460], "properties": {"sources": ["predicted"], "variogram_model": "spherical", "nlags": 450, "block_size": 5000, "opacity": 0.6}}],
    "links": [[1, 1, 0, 2, 0, "datos"], [2, 2, 0, 3, 0, "datos"], [3, 3, 0, 4, 0, "datos"], [4, 4, 0, 5, 0, "datos"],
              [5, 5, 0, 6, 0, "datos"], [6, 6, 0, 7, 0, "particion"], [7, 7, 0, 8, 0, "modelo,modelos"],
              [8, 8, 0, 9, 0, "seleccionado"]]}

EX_B = {"extra": {"schema": 1}, "nodes": [
    {"id": 1, "type": "landsat/fuente", "pos": [40, 60], "properties": {}},
    {"id": 2, "type": "landsat/variables", "pos": [320, 60], "properties": {"feature_cols": FEATURES}},
    {"id": 3, "type": "landsat/discretizador", "pos": [600, 60], "properties": {"n_classes": 4, "discretize_strategy": "equal"}},
    {"id": 4, "type": "landsat/particion", "pos": [880, 60], "properties": {"test_size": 0.2, "random_state": 2025, "stratify": False}},
    {"id": 5, "type": "landsat/busqueda", "pos": [40, 260], "properties": {"kernels": ["rbf"], "scalers": ["minmax"], "n_iter": 2, "cv": 2, "scoring": "balanced_accuracy", "class_weight": ""}},
    {"id": 6, "type": "landsat/evaluacion", "pos": [320, 260], "properties": {"criterion": "cv_mean", "select": True}}],
    "links": [[1, 1, 0, 2, 0, "datos"], [2, 2, 0, 3, 0, "datos"], [3, 3, 0, 4, 0, "datos"],
              [4, 4, 0, 5, 0, "particion"], [5, 5, 0, 6, 0, "modelo,modelos"]]}


# ----------------------------------------------------------------------------- plantillas y espec exacto
def test_regression_manual_template_valid():
    res = compile_graph(reg_chain(), REG, CTX_OK)
    assert res["ok"] and res["errors"] == [], res


def test_classification_search_template_valid():
    res = compile_graph(clf_chain(), CLF, CTX_CLF)
    assert res["ok"] and res["errors"] == [], res


def test_spec_regression_manual_exact():
    res = compile_graph(copy.deepcopy(EX_A), REG, CTX_OK)
    assert res["ok"], res
    assert res["spec"] == {
        "task": "regresion",
        "prep": {"feature_cols": FEATURES, "null_strategy": "drop",
                 "outlier_strategy": "none", "scaler_name": "minmax", "test_size": 0.2, "random_state": 2025},
        "model": {"mode": "manual", "kernel": "rbf", "scaler_name": "minmax",
                  "params": {"C": 10.0, "gamma": 0.6158, "epsilon": 0.1}},
        "evaluation": {"criterion": "r2", "select": True},
        "deploy": {"sources": ["predicted"], "variogram_model": "spherical", "nlags": 450, "block_size": 5000,
                   "opacity": 0.6},
        "order": [1, 2, 3, 4, 5, 6, 7, 8, 9]}


def test_spec_classification_search_exact():
    res = compile_graph(copy.deepcopy(EX_B), CLF, CTX_CLF)
    assert res["ok"], res
    assert res["spec"] == {
        "task": "clasificacion",
        "prep": {"feature_cols": FEATURES, "null_strategy": "drop", "outlier_strategy": "none",
                 "scaler_name": "none", "test_size": 0.2, "random_state": 2025, "n_classes": 4,
                 "discretize_strategy": "equal", "stratify": False},
        "model": {"mode": "search", "kernels": ["rbf"], "scalers": ["minmax"], "n_iter": 2, "cv": 2,
                  "scoring": "balanced_accuracy", "class_weight": None},
        "evaluation": {"criterion": "cv_mean", "select": True},
        "deploy": None,
        "order": [1, 2, 3, 4, 5, 6]}


def test_steps_one_per_chain_node():
    res = compile_graph(reg_chain(), REG, CTX_OK)
    assert [s["node_id"] for s in res["steps"]] == res["order"]
    assert len(res["steps"]) == 9
    assert all(s["status"] == "pending" and s["seconds"] is None for s in res["steps"])
    assert [s["phase"] for s in res["steps"]] == ["prep"] * 6 + ["model", "evaluation", "kriging"]


def test_optional_nodes_absent_use_defaults():
    g = chain(REG, [("fuente", {}), ("variables", {"feature_cols": FEATURES}), ("particion", {}),
                    ("estimador", {})])
    res = compile_graph(g, REG, CTX_OK)
    assert res["ok"], res
    assert res["spec"]["prep"]["null_strategy"] == "drop"
    assert res["spec"]["prep"]["outlier_strategy"] == "none"
    assert res["spec"]["prep"]["scaler_name"] == "none"
    assert res["spec"]["evaluation"] is None and res["spec"]["deploy"] is None


def test_escalador_in_search_sets_scalers():
    g = chain(CLF, [("fuente", {}), ("variables", {"feature_cols": FEATURES}),
                    ("escalador", {"scaler_name": "standard"}), ("discretizador", {}), ("particion", {}),
                    ("busqueda", {"scalers": ["minmax"]}), ("evaluacion", {})])
    res = compile_graph(g, CLF, CTX_CLF)
    assert res["ok"], res
    assert res["spec"]["model"]["scalers"] == ["standard"]
    assert res["spec"]["prep"]["scaler_name"] == "standard"


def test_unknown_properties_dropped():
    g = copy.deepcopy(reg_chain())
    node_of(g, "nulos")["properties"]["foo"] = 1
    clean, issues = sanitize_graph(g)
    assert "foo" not in node_of(clean, "nulos")["properties"]
    assert compile_graph(g, REG, CTX_OK)["ok"]


# ----------------------------------------------------------------------------- errores de la tabla 5.5
def test_unknown_type_error_E03():
    g = copy.deepcopy(reg_chain())
    node_of(g, "nulos")["type"] = "landsat/inventado"
    res = compile_graph(g, REG, CTX_OK)
    assert not res["ok"]
    assert has_msg(res, "Tipo de nodo no permitido: «landsat/inventado»")


def test_not_object_E01():
    res = compile_graph([1, 2], REG, CTX_OK)
    assert not res["ok"] and res["errors"][0]["node_id"] is None
    assert has_msg(res, "El grafo debe ser un objeto JSON")


def test_too_many_nodes_E02():
    g = {"nodes": [{"id": i, "type": "landsat/fuente", "pos": [0, 0], "properties": {}} for i in range(1, 32)],
         "links": []}
    res = compile_graph(g, REG, CTX_OK)
    assert has_msg(res, "El grafo tiene más de 30 nodos")


def test_missing_required_E04():
    g = chain(REG, [("fuente", {}), ("variables", {"feature_cols": FEATURES}), ("estimador", {})])
    res = compile_graph(g, REG, CTX_OK)
    assert has_msg(res, "Falta el nodo «Partición»")


def test_missing_estimator_E05():
    g = chain(REG, [("fuente", {}), ("variables", {"feature_cols": FEATURES}), ("particion", {})])
    res = compile_graph(g, REG, CTX_OK)
    assert has_msg(res, "Falta un estimador (KSVR/KSVC) o una búsqueda aleatoria")


def test_estimator_and_search_E06():
    g = copy.deepcopy(reg_chain())
    # Búsqueda y estimador colgando de la partición: se fuerza la presencia de ambos
    g["nodes"].append({"id": 99, "type": "landsat/busqueda", "pos": [0, 0], "properties": {}})
    g = sanitize_graph(g)[0]
    res = compile_graph(g, REG, CTX_OK)
    assert has_msg(res, "Use solo un estimador o una búsqueda aleatoria, no ambos")


def test_duplicate_type_E07():
    g = chain(REG, [("fuente", {}), ("variables", {"feature_cols": FEATURES}), ("nulos", {}), ("nulos", {}),
                    ("particion", {}), ("estimador", {})])
    res = compile_graph(g, REG, CTX_OK)
    assert has_msg(res, "Solo se permite un nodo «Valores nulos»")


def test_discretizer_in_regression_E08():
    g = chain(REG, [("fuente", {}), ("variables", {"feature_cols": FEATURES}), ("discretizador", {}),
                    ("particion", {}), ("estimador", {}), ("evaluacion", {})])
    res = compile_graph(g, REG, CTX_OK)
    assert has_msg(res, "El discretizador solo se usa en clasificación")


def test_clf_without_discretizer_E09():
    g = chain(CLF, [("fuente", {}), ("variables", {"feature_cols": FEATURES}), ("particion", {}),
                    ("busqueda", {}), ("evaluacion", {})])
    res = compile_graph(g, CLF, CTX_CLF)
    assert has_msg(res, "La clasificación requiere un nodo «Discretizador»")


def test_fanout_E10():
    g = copy.deepcopy(reg_chain())
    g["nodes"].append({"id": 50, "type": "landsat/atipicos", "pos": [0, 0], "properties": {}})
    # Segundo destino desde la salida de variables (id 2)
    g["links"].append([50, 2, 0, 50, 0, "datos"])
    g = sanitize_graph(g)[0]
    res = compile_graph(g, REG, CTX_OK)
    assert has_msg(res, "La salida de «Selección de variables» tiene más de un destino: el flujo debe ser una "
                        "cadena lineal")


def test_cycle_E11(monkeypatch):
    """Un ciclo alcanzable desde la fuente no sobrevive al saneado (la entrada admite un solo enlace),
    así que se fuerza un grafo ya saneado con ciclo para comprobar la rama de la compilación."""
    cyc = copy.deepcopy(chain(REG, [("fuente", {}), ("variables", {"feature_cols": FEATURES}), ("nulos", {}),
                                    ("particion", {}), ("estimador", {})]))
    # Se quita 3->4 para que nulos tenga un único destino (variables) y no haya fan-out
    cyc["links"] = [l for l in cyc["links"] if l[1] != 3] + [[90, 3, 0, 2, 0, "datos"]]
    monkeypatch.setattr(pg, "sanitize_graph", lambda raw: (cyc, []))
    res = compile_graph({"nodes": []}, REG, CTX_OK)
    assert has_msg(res, "El grafo tiene un ciclo")


def test_loose_node_E12():
    g = copy.deepcopy(reg_chain())
    g["nodes"].append({"id": 60, "type": "landsat/atipicos", "pos": [0, 0], "properties": {}})
    res = compile_graph(sanitize_graph(g)[0], REG, CTX_OK)
    assert has_msg(res, "El nodo «Atípicos» no está conectado a la cadena")


def test_wrong_order_E13():
    g = chain(REG, [("fuente", {}), ("escalador", {}), ("nulos", {}), ("variables", {"feature_cols": FEATURES}),
                    ("particion", {}), ("estimador", {})])
    res = compile_graph(g, REG, CTX_OK)
    assert has_msg(res, "El orden de los nodos no es válido: «Valores nulos» no puede ir después de «Escalador»")


def test_dataset_not_confirmed_E14():
    res = compile_graph(reg_chain(), REG, dict(CTX_OK, dataset_ok=False))
    assert has_msg(res, "Confirme primero el mapeo del dataset activo (fase Datos)")


def test_features_empty_E15():
    res = compile_graph(reg_chain(variables={"feature_cols": []}), REG, CTX_OK)
    assert has_msg(res, "Seleccione al menos una variable predictora")


def test_features_outside_mapping_E16():
    res = compile_graph(reg_chain(variables={"feature_cols": ["x", "inexistente"]}), REG, CTX_OK)
    assert has_msg(res, "Variables no disponibles en el mapeo: {inexistente}")


def test_test_size_range_E22():
    res = compile_graph(reg_chain(particion={"test_size": 0.9}), REG, CTX_OK)
    assert has_msg(res, "La proporción de prueba debe estar entre 0,05 y 0,5")


def test_kernel_not_in_task_E24():
    res = compile_graph(reg_chain(estimador={"kernel": "composite:99"}), REG, CTX_OK)
    assert has_msg(res, "Kernel no disponible para este tipo de tarea")


def test_search_empty_lists_E31():
    res = compile_graph(clf_chain(busqueda={"kernels": []}), CLF, CTX_CLF)
    assert has_msg(res, "Seleccione al menos un escalador y un kernel")


def test_scaler_none_with_search_E35():
    g = chain(CLF, [("fuente", {}), ("variables", {"feature_cols": FEATURES}), ("discretizador", {}),
                    ("escalador", {"scaler_name": "none"}), ("particion", {}), ("busqueda", {}),
                    ("evaluacion", {})])
    res = compile_graph(g, CLF, CTX_CLF)
    assert has_msg(res, "La búsqueda aleatoria no admite escalador «none»")


def test_cv_mean_with_estimator_E37():
    res = compile_graph(reg_chain(evaluacion={"criterion": "cv_mean", "select": True}), REG, CTX_OK)
    assert has_msg(res, "El criterio «cv_mean» solo está disponible tras una búsqueda")


def test_kriging_needs_evaluation_select_E38():
    g = chain(REG, [("fuente", {}), ("variables", {"feature_cols": FEATURES}), ("particion", {}),
                    ("estimador", {}), ("evaluacion", {"select": False}), ("kriging", {})])
    res = compile_graph(g, REG, CTX_OK)
    assert has_msg(res, "El kriging requiere un nodo «Evaluación y selección» con «Seleccionar el mejor» activado")


def test_kriging_needs_shape_grid_E39():
    res = compile_graph(reg_chain(), REG, dict(CTX_OK, has_shape=False))
    assert has_msg(res, "El kriging requiere un shape y una malla activos (fase Datos)")


def test_kriging_ranges_E42_E43_E44():
    res = compile_graph(reg_chain(kriging={"nlags": 1, "block_size": 100, "opacity": 2}), REG, CTX_OK)
    assert has_msg(res, "nlags debe estar entre 5 y 1000")
    assert has_msg(res, "El tamaño de bloque debe estar entre 500 y 50000")
    assert has_msg(res, "La opacidad debe estar entre 0,1 y 1")


def test_params_filtered_by_param_usage():
    reg = compile_graph(reg_chain(estimador={"kernel": "triangle", "C": 5, "gamma": 2, "coef0": 1, "degree": 3}),
                        REG, CTX_OK)
    assert reg["ok"], reg
    assert reg["spec"]["model"]["params"] == {"C": 5.0, "gamma": 2.0, "epsilon": 0.1}
    rq = compile_graph(reg_chain(estimador={"kernel": "rquadratic", "C": 5, "coef0": 1.5}), REG, CTX_OK)
    assert rq["spec"]["model"]["params"] == {"C": 5.0, "coef0": 1.5, "epsilon": 0.1}
    clf = compile_graph(clf_chain(busqueda={"class_weight": "balanced"}), CLF, CTX_CLF)
    assert clf["spec"]["model"]["class_weight"] == "balanced"


def test_all_errors_have_exact_messages():
    """Los mensajes de la tabla 5.5 se emiten literalmente (sin alterar tildes ni signos)."""
    cases = [
        (reg_chain(particion={"random_state": -1}), REG, CTX_OK,
         "La semilla debe ser un entero entre 0 y 2147483647"),
        (reg_chain(estimador={"C": 0}), REG, CTX_OK,
         "C debe ser un número mayor que 0 y menor o igual que 1e9"),
        (reg_chain(estimador={"gamma": "abc"}), REG, CTX_OK,
         "gamma debe ser un número positivo, «auto» o «scale»"),
        (reg_chain(estimador={"kernel": "triangle", "epsilon": -1}), REG, CTX_OK,
         "epsilon debe ser un número entre 0 y 1e6"),
        (reg_chain(nulos={"null_strategy": "x"}), REG, CTX_OK, "Estrategia de nulos no válida"),
        (reg_chain(atipicos={"outlier_strategy": "x"}), REG, CTX_OK, "Estrategia de outliers no válida"),
        (reg_chain(escalador={"scaler_name": "x"}), REG, CTX_OK, "Escalador no válido"),
        (reg_chain(evaluacion={"criterion": "x"}), REG, CTX_OK, "Criterio de selección no válido"),
        (reg_chain(kriging={"sources": []}), REG, CTX_OK, "Seleccione al menos una capa: predicho u original"),
        (reg_chain(kriging={"variogram_model": "x"}), REG, CTX_OK, "Modelo de variograma no válido"),
    ]
    for graph, task, ctx, text in cases:
        res = compile_graph(graph, task, ctx)
        assert has_msg(res, text), (text, messages(res))


def test_clf_messages_exact():
    res = compile_graph(chain(CLF, [("fuente", {}), ("variables", {"feature_cols": FEATURES}),
                                    ("discretizador", {"n_classes": 11}), ("particion", {}),
                                    ("busqueda", {"n_iter": 0, "cv": 1, "scoring": "r2", "class_weight": "x"}),
                                    ("evaluacion", {})]), CLF, CTX_CLF)
    assert has_msg(res, "El número de clases debe estar entre 2 y 10")
    assert has_msg(res, "Las iteraciones deben estar entre 1 y 100")
    assert has_msg(res, "Los pliegues de CV deben estar entre 2 y 10")
    assert has_msg(res, "Métrica de validación no válida")


# ----------------------------------------------------------------------------- saneado y formato
def test_spec_is_json_picklable():
    res = compile_graph(copy.deepcopy(EX_A), REG, CTX_OK)
    assert json.loads(json.dumps(res["spec"])) == res["spec"]
    assert pickle.loads(pickle.dumps(res["spec"])) == res["spec"]


def test_sanitize_rebuilds_inputs_outputs():
    raw = {"nodes": [{"id": 1, "type": "landsat/fuente", "pos": [1, 2], "properties": {}},
                     {"id": 2, "type": "landsat/variables", "properties": {"feature_cols": ["x"]}}],
           "links": [[1, 1, 0, 2, 0, "datos"]]}
    graph, issues = sanitize_graph(raw)
    assert issues == []
    v = node_of(graph, "variables")
    assert v["inputs"] == [{"name": "datos", "type": "datos", "link": 1}]
    assert v["outputs"] == [{"name": "datos", "type": "datos", "links": None}]
    f = node_of(graph, "fuente")
    assert f["outputs"][0]["links"] == [1]
    assert f["pos"] == [1.0, 2.0] and v["pos"] == [320.0, 60.0]
    assert graph["extra"] == {"schema": 2} and graph["version"] == 0.4


def test_sanitize_drops_incompatible_and_duplicate_links():
    raw = {"nodes": [{"id": 1, "type": "landsat/fuente", "properties": {}},
                     {"id": 2, "type": "landsat/variables", "properties": {}},
                     {"id": 3, "type": "landsat/particion", "properties": {}}],
           "links": [[1, 1, 0, 2, 0, "datos"],
                     [2, 1, 0, 3, 0, "datos"],        # datos -> partición: entrada datos, válido
                     [3, 2, 0, 3, 0, "datos"],        # segunda conexión a la misma entrada: descartada
                     [1, 2, 0, 3, 0, "datos"],        # id repetido: descartado
                     [4, 3, 0, 2, 0, "particion"]]}   # particion -> datos: incompatible, descartado
    graph, issues = sanitize_graph(raw)
    assert [l[0] for l in graph["links"]] == [1, 2]
    warnings = [i["message"] for i in issues if i["level"] == "warning"]
    assert sum("Enlace descartado" in w for w in warnings) == 3


def test_link_format_roundtrip_with_litegraph_arrays():
    graph = reg_chain()
    nodes = {n["id"]: n for n in graph["nodes"]}
    for link in graph["links"]:
        assert isinstance(link, list) and len(link) == 6
        lid, o, os_, t, ts, typ = link
        assert nodes[t]["inputs"][ts]["link"] == lid
        assert lid in nodes[o]["outputs"][os_]["links"]
        assert typ == nodes[t]["inputs"][ts]["type"]


def test_catalog_shape_regression():
    cat = catalog(REG, CTX_OK)
    kinds = {t["key"]: t for t in cat["types"]}
    assert len(cat["types"]) == 13   # 12 disponibles en regresión + discretizador no disponible
    assert kinds["discretizador"]["available"] is False
    assert kinds["estimador"]["title"] == "KSVR"
    assert kinds["estimador"]["properties"][0]["name"] == "algorithm"      # sprint 12: SVM o MLP
    assert kinds["estimador"]["properties"][1]["name"] == "kernel"
    assert cat["dataset"]["features"] == FEATURES


# ----------------------------------------------------------------------------- sprint 5 (B1): iconos, publicación, esquema
def test_catalog_has_icon_glyph_phase():
    import re
    expected_results = {"fuente", "variables", "discretizador", "busqueda", "estimador", "evaluacion", "validacion",
                        "kriging", "publicacion"}
    for task, ctx in ((REG, CTX_OK), (CLF, CTX_CLF)):
        types = catalog(task, ctx)["types"]
        assert len(types) == 13
        for t in types:
            assert t["icon"].startswith("fa-") and re.fullmatch(r"[0-9a-f]{4}", t["glyph"]), t["key"]
            assert t["phase"] in {"prep", "model", "evaluation", "validation", "kriging", "publish"}, t["key"]
            assert t["runnable"] is True and t["has_results"] is (t["key"] in expected_results), t["key"]
    byk = {t["key"]: t for t in catalog(REG, CTX_OK)["types"]}
    assert (byk["estimador"]["phase"], byk["publicacion"]["phase"]) == ("model", "publish")
    assert byk["fuente"]["glyph"] == "f1c0" and byk["publicacion"]["glyph"] == "f0ac"


def test_kriging_has_map_output():
    assert pg.NODE_TYPES["kriging"]["outputs"] == [("mapa", "mapa")]
    assert pg.NODE_TYPES["publicacion"]["inputs"] == [("mapa", "mapa")]
    assert pg.NODE_TYPES["publicacion"]["outputs"] == []
    raw = {"nodes": [{"id": 1, "type": "landsat/kriging", "properties": {}},
                     {"id": 2, "type": "landsat/publicacion", "properties": {"titulo": "T"}}],
           "links": [[1, 1, 0, 2, 0, "mapa"]]}
    graph, issues = sanitize_graph(raw)
    assert issues == []
    assert node_of(graph, "kriging")["outputs"][0]["links"] == [1]


def test_text_textarea_color_coerce():
    text = pg.NODE_TYPES["publicacion"]["props"]["titulo"]
    area = pg.NODE_TYPES["publicacion"]["props"]["descripcion"]
    color = pg.NODE_TYPES["publicacion"]["props"]["color"]
    assert pg._coerce(text, "  Hola\x07 mundo\n ") == "Hola mundo"    # sin controles ni saltos
    assert pg._coerce(text, "x" * 501) is None and pg._coerce(text, 5) is None
    assert pg._coerce(area, "línea 1\nlínea 2\x00") == "línea 1\nlínea 2"   # conserva \n
    assert pg._coerce(area, "a" * 5001) is None
    assert pg._coerce(color, "#2a7ae2") == "#2A7AE2" and pg._coerce(color, "") == "" and pg._coerce(color, None) == ""
    assert pg._coerce(color, "red") is None and pg._coerce(color, "#12345") is None


def test_schema_2_accepted_and_1_accepted():
    nodes = [("fuente", {}), ("variables", {"feature_cols": FEATURES}), ("nulos", {}), ("atipicos", {}),
             ("escalador", {}), ("particion", {}), ("estimador", {}), ("evaluacion", {"select": True})]
    for schema in (1, 2):
        graph = chain(REG, nodes)
        graph["extra"] = {"schema": schema}
        res = compile_graph(graph, REG, CTX_OK)
        assert res["ok"] is True, res["errors"]
        assert sanitize_graph(graph)[0]["extra"] == {"schema": 2}
