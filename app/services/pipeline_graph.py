"""Pipeline gráfico (LiteGraph): catálogo de nodos, saneado, compilación a PipelineSpec y plantilla desde el estado.

El servidor nunca ejecuta nada que venga del grafo: solo lee tipos y propiedades de una lista blanca (D7).
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from typing import Any

from sqlalchemy import select

from ..constants import TASK_CLF, TASK_REG
from ..ml.estimators import PARAM_USAGE
from ..ml.discretize import STRATEGIES as DISCRETIZE_KEYS
from ..ml.prepare import NULL_STRATEGIES, OUTLIER_STRATEGIES, SCALER_NAMES
from ..ml.mlp import ACTIVATIONS, DEFAULTS as MLP_DEFAULTS, SOLVERS, clean_params as mlp_clean
from ..ml.search import SCORINGS_CLF
from ..ml.tuning import METHODS, TRIALS
from ..models import Deployment, Grid, ModelRun, PipelineGraph, Shape
from ..options import (ALGORITHMS, DISCRETIZE_STRATEGIES, KRIGING_SOURCES, RANGES, SCALERS, SCORING_LABELS, VARIOGRAMS,
                       grids_for, kernels_for)
from .kernel_specs import composite_options
from .map_style import (HEX_RE, OPACITY_MAX, OPACITY_MIN, POINT_SHAPES, SHAPE_LABELS, SIZE_MAX, SIZE_MIN,
                        merge_style, validate_point_style)
from .prep_service import active_dataset, active_preparation

TYPE_PREFIX = "landsat/"
MAX_NODES = 30
MAX_BYTES = 256 * 1024
SCHEMA = 2
CHAIN_ORDER = ("fuente", "variables", "nulos", "atipicos", "escalador", "discretizador", "particion",
               "estimador", "busqueda", "evaluacion", "kriging", "publicacion")
# Nodo lateral: no forma parte de la cadena. Recibe dos entradas (el modelo y el dataset) y no tiene salida.
SIDE_KEYS = ("validacion",)
# particion queda en "prep": el runner agrupa por fase y así lo fija test_pipeline_compile (sección 0.2 de la arquitectura)
PHASE_OF = {"fuente": "prep", "variables": "prep", "nulos": "prep", "atipicos": "prep", "escalador": "prep",
            "discretizador": "prep", "particion": "prep", "estimador": "model", "busqueda": "model",
            "evaluacion": "evaluation", "validacion": "validation", "kriging": "kriging", "publicacion": "publish"}
# Icono Font Awesome 6 (clase, glifo hex) por tipo (sección 4 de la arquitectura)
NODE_ICONS = {"fuente": ("fa-database", "f1c0"), "variables": ("fa-list-check", "f0ae"),
              "nulos": ("fa-eraser", "f12d"), "atipicos": ("fa-filter", "f0b0"),
              "escalador": ("fa-scale-balanced", "f24e"), "discretizador": ("fa-layer-group", "f5fd"),
              "particion": ("fa-scissors", "f0c4"), "estimador": ("fa-brain", "f5dc"),
              "busqueda": ("fa-magnifying-glass-chart", "e522"), "evaluacion": ("fa-ranking-star", "e561"),
              "validacion": ("fa-square-check", "f14a"), "kriging": ("fa-map-location-dot", "f5a0"), "publicacion": ("fa-globe", "f0ac")}
# Tipos con salida de resultados ("Ver resultados", sección 11.1); todos son ejecutables por nodo (9.3)
HAS_RESULTS = {"fuente", "variables", "discretizador", "busqueda", "estimador", "evaluacion", "validacion",
               "kriging", "publicacion"}
# Rejilla de posiciones (plantilla, saneado y «Ordenar» del cliente, que usa las mismas constantes).
# El rectángulo dibujado de un nodo va desde (x, y - 30) hasta (x + 240, y + 84): 30 px de barra de título
# (LiteGraph.NODE_TITLE_HEIGHT) más el cuerpo por defecto. Con 280 x 200 de paso no hay solapes.
GRID_X0, GRID_Y0 = 40, 60
GRID_DX, GRID_DY = 280, 200
GRID_COLS = 4
NODE_W, NODE_H, NODE_TITLE_H = 240, 84, 30
CRITERIA = {TASK_REG: ("r2", "rmse", "cv_mean"), TASK_CLF: ("accuracy", "balanced_accuracy", "f1_macro", "cv_mean")}
RANDOM_STATE_MAX = 2147483647
_EMPTY_CTX: dict = {"dataset_ok": False, "dataset_id": None, "dataset_name": None, "features": [],
                    "target": None, "has_shape": False, "has_grid": False}


# ----------------------------------------------------------------------------- catálogo de tipos
def _p(name, label, kind, default, values=None, lo=None, hi=None, tasks=None, usage=None) -> dict:
    return {"name": name, "label": label, "kind": kind, "default": default, "values": values,
            "min": lo, "max": hi, "tasks": tasks, "usage": usage}


def _kernel_values(task: str) -> list:
    return [(k, k) for k in kernels_for(task)]


def _mlp_prop(name, label, kind, values=None, lo=None, hi=None, usage="mlp") -> dict:
    return _p(name, label, kind, MLP_DEFAULTS[name], values, lo, hi, usage=usage)


def _scoring_values(task: str) -> list:
    return [("r2", "R²")] if task == TASK_REG else [(s, SCORING_LABELS[s]) for s in SCORINGS_CLF]


def _criterion_values(task: str) -> list:
    labels = {"r2": "R² de prueba", "rmse": "RMSE de prueba", "cv_mean": "Media de validación cruzada",
              "accuracy": "Accuracy", "balanced_accuracy": "Accuracy balanceada", "f1_macro": "F1 macro"}
    return [(c, labels[c]) for c in CRITERIA[task]]


def _features_default(task: str, ctx: dict | None) -> list:
    return list((ctx or {}).get("features", []))


def _titulo_default(task: str, ctx: dict | None) -> str:
    """Título por defecto de la publicación: el nombre del proyecto (sección 10.2)."""
    return str((ctx or {}).get("project_name") or "")[:150]


NULL_VALUES = [("drop", "Eliminar fila"), ("mean", "Imputar media"), ("median", "Imputar mediana")]
OUTLIER_VALUES = [("none", "Ninguno"), ("iqr", "IQR (k = 1,5)"), ("zscore", "z-score (> 3)")]
SCALER_VALUES = [("none", "Ninguno"), ("standard", "StandardScaler"), ("minmax", "MinMaxScaler"),
                 ("normalizer", "Normalizer")]
SEARCH_SCALER_VALUES = [("standard", "StandardScaler"), ("minmax", "MinMaxScaler"), ("normalizer", "Normalizer")]
VARIOGRAM_LABELS = {"spherical": "Esférico", "exponential": "Exponencial", "gaussian": "Gaussiano",
                    "linear": "Lineal"}
CLASS_WEIGHT_VALUES = [("", "Sin pesos"), ("balanced", "Balanceados")]
REG_ONLY, CLF_ONLY = [TASK_REG], [TASK_CLF]

NODE_TYPES: dict[str, dict] = {
    "fuente": {"title": "Fuente de datos", "rank": 0, "inputs": [], "outputs": [("datos", "datos")], "props": {}},
    "variables": {"title": "Selección de variables", "rank": 1, "inputs": [("datos", "datos")],
                  "outputs": [("datos", "datos")],
                  "props": {"feature_cols": _p("feature_cols", "Variables predictoras", "columns",
                                               _features_default)}},
    "nulos": {"title": "Valores nulos", "rank": 2, "inputs": [("datos", "datos")], "outputs": [("datos", "datos")],
              "props": {"null_strategy": _p("null_strategy", "Nulos", "enum", "drop", NULL_VALUES)}},
    "atipicos": {"title": "Atípicos", "rank": 3, "inputs": [("datos", "datos")], "outputs": [("datos", "datos")],
                 "props": {"outlier_strategy": _p("outlier_strategy", "Atípicos", "enum", "none", OUTLIER_VALUES)}},
    "escalador": {"title": "Escalador", "rank": 4, "inputs": [("datos", "datos")], "outputs": [("datos", "datos")],
                  "props": {"scaler_name": _p("scaler_name", "Escalador", "enum", "minmax", SCALER_VALUES)}},
    "discretizador": {"title": "Discretizador", "rank": 5, "inputs": [("datos", "datos")],
                      "outputs": [("datos", "datos")],
                      "props": {"n_classes": _p("n_classes", "Clases", "int", 4, lo=RANGES["n_classes"][0],
                                                hi=RANGES["n_classes"][1]),
                                "discretize_strategy": _p("discretize_strategy", "Estrategia", "enum", "equal",
                                                          DISCRETIZE_STRATEGIES)}},
    "particion": {"title": "Partición", "rank": 6, "inputs": [("datos", "datos")],
                  "outputs": [("particion", "particion")],
                  "props": {"test_size": _p("test_size", "Proporción de prueba", "float", 0.2,
                                            lo=RANGES["test_size"][0], hi=RANGES["test_size"][1]),
                            "random_state": _p("random_state", "Semilla", "int", 2025, lo=0, hi=RANDOM_STATE_MAX),
                            "stratify": _p("stratify", "Estratificar", "bool", False, tasks=CLF_ONLY)}},
    "estimador": {"title": {TASK_REG: "KSVR", TASK_CLF: "KSVC"}, "rank": 7,
                  "inputs": [("particion", "particion")], "outputs": [("modelo", "modelo")],
                  "props": {
                      "algorithm": _p("algorithm", "Algoritmo", "enum", "svm", ALGORITHMS),
                      "kernel": _p("kernel", "Kernel", "enum", {TASK_REG: "triangle", TASK_CLF: "rbf"},
                                   _kernel_values, usage="svm"),
                      "C": _p("C", "C", "float", {TASK_REG: 7742.64, TASK_CLF: 10.0}, lo=0, hi=1e9, usage="svm"),
                      "gamma": _p("gamma", "gamma", "gamma", {TASK_REG: 78.476, TASK_CLF: 0.6158}, usage="gamma"),
                      "coef0": _p("coef0", "coef0", "float", 0.0, lo=-1e6, hi=1e6, usage="coef0"),
                      "degree": _p("degree", "degree", "int", 2, lo=1, hi=10, usage="degree"),
                      "epsilon": _p("epsilon", "epsilon", "float", 0.1, lo=0, hi=1e6, tasks=REG_ONLY, usage="svm"),
                      "class_weight": _p("class_weight", "Pesos de clase", "enum", "", CLASS_WEIGHT_VALUES,
                                         tasks=CLF_ONLY, usage="svm"),
                      "hidden": _mlp_prop("hidden", "Neuronas por capa", "text"),
                      "activation": _mlp_prop("activation", "Activación", "enum", [(a, a) for a in ACTIVATIONS]),
                      "solver": _mlp_prop("solver", "Optimizador", "enum", [(a, a) for a in SOLVERS]),
                      "alpha": _mlp_prop("alpha", "Regularización (alpha)", "float", lo=0, hi=1e4),
                      "learning_rate_init": _mlp_prop("learning_rate_init", "Tasa de aprendizaje", "float", lo=1e-6, hi=1,
                                                      usage="adam"),
                      "batch_size": _mlp_prop("batch_size", "Tamaño de lote", "int", lo=1, hi=4096, usage="adam"),
                      "early_stopping": _mlp_prop("early_stopping", "Parada temprana", "bool", usage="adam"),
                      "max_iter": _mlp_prop("max_iter", "Iteraciones máximas", "int", lo=10, hi=20000),
                      "seed": _mlp_prop("seed", "Semilla", "int", lo=0, hi=RANDOM_STATE_MAX)}},
    "busqueda": {"title": "Búsqueda", "rank": 7, "inputs": [("particion", "particion")],
                 "outputs": [("modelos", "modelos")],
                 "props": {
                     "method": _p("method", "Método", "enum", "rejilla",
                                  [("rejilla", "Rejillas del TFM")] + list(METHODS.items())),
                     "algorithm": _p("algorithm", "Algoritmo", "enum", "svm", ALGORITHMS, usage="optuna"),
                     "kernels": _p("kernels", "Kernels", "multi",
                                   {TASK_REG: ["rbf"], TASK_CLF: ["rbf", "radial_basic"]}, _kernel_values, usage="svm"),
                     "n_trials": _p("n_trials", "Evaluaciones", "int", TRIALS[2], lo=TRIALS[0], hi=TRIALS[1],
                                    usage="optuna"),
                     "scheme": _p("scheme", "Validación", "enum", "espacial",
                                  [("espacial", "Por bloques de 20 km"), ("aleatoria", "Aleatoria")], usage="optuna"),
                     "scalers": _p("scalers", "Escaladores", "multi", ["minmax"], SEARCH_SCALER_VALUES),
                     "n_iter": _p("n_iter", "Iteraciones", "int", 10, lo=RANGES["n_iter"][0], hi=RANGES["n_iter"][1],
                                  usage="rejilla"),
                     "cv": _p("cv", "Pliegues de CV", "int", 5, lo=RANGES["cv"][0], hi=RANGES["cv"][1]),
                     "scoring": _p("scoring", "Métrica de validación", "enum",
                                   {TASK_REG: "r2", TASK_CLF: "balanced_accuracy"}, _scoring_values),
                     "class_weight": _p("class_weight", "Pesos de clase", "enum", "", CLASS_WEIGHT_VALUES,
                                        tasks=CLF_ONLY)}},
    "evaluacion": {"title": "Evaluación y selección", "rank": 8,
                   "inputs": [("modelo", "modelo,modelos")], "outputs": [("seleccionado", "seleccionado")],
                   "props": {
                       "criterion": _p("criterion", "Criterio", "enum",
                                       {TASK_REG: "r2", TASK_CLF: "balanced_accuracy"}, _criterion_values),
                       "select": _p("select", "Seleccionar el mejor", "bool", True)}},
    "validacion": {"title": "Validación", "rank": 9,
                   "inputs": [("modelo", "modelo,seleccionado"), ("dataset", "datos")], "outputs": [],
                   "props": {
                       "k": _p("k", "Pliegues (k)", "int", 5, lo=2, hi=20),
                       "seed": _p("seed", "Semilla", "int", 2025, lo=0, hi=RANDOM_STATE_MAX),
                       "blocks_km": _p("blocks_km", "Lados de bloque (km)", "text", "5, 10, 20, 40"),
                       "auto_block": _p("auto_block", "Añadir el rango del variograma", "bool", True),
                       "buffer_km": _p("buffer_km", "Zona de exclusión (km)", "float", 0.0, lo=0, hi=200)}},
    "kriging": {"title": "Kriging y despliegue", "rank": 9, "inputs": [("seleccionado", "seleccionado")],
                "outputs": [("mapa", "mapa")],
                "props": {
                    "sources": _p("sources", "Capas", "multi", ["predicted"],
                                  [("predicted", "predicho"), ("original", "original")]),
                    "variogram_model": _p("variogram_model", "Variograma", "enum", "spherical",
                                          [(v, VARIOGRAM_LABELS[v]) for v in VARIOGRAMS]),
                    "nlags": _p("nlags", "nlags", "int", 450, lo=RANGES["nlags"][0], hi=RANGES["nlags"][1]),
                    "block_size": _p("block_size", "Tamaño de bloque", "int", 5000,
                                     lo=RANGES["block_size"][0], hi=RANGES["block_size"][1]),
                    "opacity": _p("opacity", "Opacidad", "float", 0.6, lo=RANGES["opacity"][0],
                                  hi=RANGES["opacity"][1])}},
    "publicacion": {"title": "Publicación", "rank": 10, "inputs": [("mapa", "mapa")], "outputs": [],
                    "props": {
                        "titulo": _p("titulo", "Título", "text", _titulo_default, lo=1, hi=150),
                        "descripcion": _p("descripcion", "Descripción", "textarea", ""),
                        "fuente": _p("fuente", "Capa publicada", "enum", "predicted",
                                     [("predicted", "predicho"), ("original", "original")]),
                        "permitir_prediccion_publica": _p("permitir_prediccion_publica",
                                                          "Permitir predicción pública", "bool", False),
                        "mantener_url": _p("mantener_url", "Mantener la URL", "bool", True),
                        "forma": _p("forma", "Forma de los puntos", "enum", "pin",
                                    [(v, SHAPE_LABELS[v]) for v in POINT_SHAPES]),
                        "tamano": _p("tamano", "Tamaño de los puntos", "int", 22, lo=SIZE_MIN, hi=SIZE_MAX),
                        "opacidad": _p("opacidad", "Opacidad de los puntos", "float", 1.0,
                                       lo=OPACITY_MIN, hi=OPACITY_MAX),
                        "borde": _p("borde", "Borde de los puntos", "bool", True),
                        "color": _p("color", "Color fijo de los puntos", "color", "")}},
}


def title_of(key: str, task: str | None = None) -> str:
    """Título en español del nodo; KSVR/KSVC depende de la tarea (H3)."""
    title = NODE_TYPES[key]["title"]
    if isinstance(title, dict):
        return title.get(task, title[TASK_REG])
    return title


def active_usages(key: str, p: dict) -> set:
    """Marcas de uso vigentes en un nodo: una propiedad con otra marca no se muestra ni cuenta en la huella."""
    if key == "busqueda":
        optuna = p.get("method", "rejilla") != "rejilla"
        svm = not optuna or p.get("algorithm", "svm") == "svm"
        return {"optuna" if optuna else "rejilla"} | ({"svm"} if svm else {"mlp"})
    if p.get("algorithm", "svm") == "mlp":
        return {"mlp"} | ({"adam"} if p.get("solver") == "adam" else set())
    return {"svm"} | set(PARAM_USAGE.get(p.get("kernel"), ()))


NEW_DEFAULTS = {"estimador": {"algorithm": "svm"}, "busqueda": {"method": "rejilla"}}   # añadidas en el sprint 12


def _print_props(key: str, props: dict) -> dict:
    """Propiedades que entran en la huella. Las del sprint 12 se omiten cuando no cambian el resultado: así los nodos
    ejecutados antes no aparecen como desactualizados."""
    if key not in NEW_DEFAULTS:
        return props
    use, spec = active_usages(key, props), NODE_TYPES[key]["props"]
    sprint12 = {"svm", "mlp", "adam", "optuna", "rejilla"}
    return {k: v for k, v in props.items() if NEW_DEFAULTS[key].get(k) != v
            and (spec[k].get("usage") not in sprint12 or spec[k]["usage"] in use)}


def _applies(pspec: dict, task: str) -> bool:
    return pspec.get("tasks") is None or task in pspec["tasks"]


def _default_of(pspec: dict, task: str, ctx: dict | None = None):
    default = pspec["default"]
    if callable(default):
        return default(task, ctx)
    if isinstance(default, dict):
        return copy.deepcopy(default[task])
    return copy.deepcopy(default)


def _values(pspec: dict, task: str) -> list:
    values = pspec.get("values")
    if callable(values):
        return values(task)
    return list(values or [])


def slots_compatible(a: str, b: str) -> bool:
    """Dos tipos son compatibles si sus partes separadas por coma tienen intersección (H11)."""
    pa = {p.strip().lower() for p in str(a).split(",") if p.strip()}
    pb = {p.strip().lower() for p in str(b).split(",") if p.strip()}
    return bool(pa & pb)


# ----------------------------------------------------------------------------- saneado
def _issue(node_id, field, message: str, level: str) -> dict:
    return {"node_id": node_id, "field": field, "message": message, "level": level}


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _coerce(pspec: dict, value):
    """Devuelve el valor con el tipo esperado o None si no lo tiene (los rangos se validan en compile)."""
    kind = pspec["kind"]
    if kind == "int":
        if isinstance(value, float) and math.isfinite(value) and value.is_integer():
            value = int(value)
        return value if _is_int(value) else None
    if kind == "float":
        return float(value) if _is_num(value) else None
    if kind == "bool":
        return value if isinstance(value, bool) else None
    if kind == "enum":
        return value if isinstance(value, str) and len(value) <= 80 else None
    if kind == "gamma":
        if _is_num(value):
            return float(value)
        return value if isinstance(value, str) and len(value) <= 10 else None
    if kind in ("multi", "columns"):
        if isinstance(value, list) and len(value) <= 200 and all(isinstance(v, str) and len(v) <= 80 for v in value):
            return list(value)
        return None
    if kind == "text":
        return _clean_text(value, 500, keep_newlines=False)
    if kind == "textarea":
        return _clean_text(value, 5000, keep_newlines=True)
    if kind == "color":
        if value is None or value == "":
            return ""
        return value.upper() if isinstance(value, str) and HEX_RE.match(value) else None
    return None


def _clean_text(value, max_len: int, keep_newlines: bool) -> str | None:
    """Quita caracteres de control (conserva \\n en los textos largos), recorta y limita la longitud."""
    if not isinstance(value, str):
        return None
    keep = {"\n", "\t"} if keep_newlines else set()
    text = "".join(ch for ch in value if ch in keep or (ord(ch) >= 32 and ord(ch) != 127)).strip()
    return text if len(text) <= max_len else None


def _sanitize_props(key: str, raw: Any, node_id: int, issues: list) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for name, pspec in NODE_TYPES[key]["props"].items():
        if name not in raw:
            continue
        value = _coerce(pspec, raw[name])
        if value is None:
            issues.append(_issue(node_id, name, f"Valor no válido en «{pspec['label']}»: se usa el valor "
                                                "por defecto", "warning"))
            continue
        out[name] = value
    return out


def grid_pos(index: int) -> list[float]:
    """Posición de la celda `index` de la rejilla (4 columnas, de izquierda a derecha y de arriba abajo)."""
    return [float(GRID_X0 + GRID_DX * (index % GRID_COLS)), float(GRID_Y0 + GRID_DY * (index // GRID_COLS))]


def node_rect(pos: list | tuple) -> tuple[float, float, float, float]:
    """Rectángulo (x0, y0, x1, y1) ocupado por un nodo en `pos`, incluida la barra de título."""
    x, y = float(pos[0]), float(pos[1])
    return (x, y - NODE_TITLE_H, x + NODE_W, y + NODE_H)


def rects_overlap(a: tuple, b: tuple) -> bool:
    """Solapamiento estricto: los bordes que se tocan no cuentan como solape."""
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _sanitize_pos(raw: Any, index: int) -> list:
    default = grid_pos(index)
    if not (isinstance(raw, (list, tuple)) and len(raw) == 2):
        return default
    if not all(_is_num(v) for v in raw):
        return default
    return [float(max(-100000.0, min(100000.0, float(v)))) for v in raw]


def sanitize_graph(raw: Any) -> tuple[dict, list[dict]]:
    """Regenera un grafo seguro y devuelve también los avisos y errores de saneado."""
    if not isinstance(raw, dict):
        raise ValueError("El grafo debe ser un objeto JSON")
    raw_nodes = raw.get("nodes") if isinstance(raw.get("nodes"), list) else []
    if len(raw_nodes) > MAX_NODES:
        raise ValueError(f"El grafo tiene más de {MAX_NODES} nodos")
    raw_links = raw.get("links") if isinstance(raw.get("links"), list) else []

    issues: list[dict] = []
    accepted: dict[int, dict] = {}
    order: list[int] = []
    for entry in raw_nodes:
        if not isinstance(entry, dict):
            issues.append(_issue(None, None, "Nodo descartado: formato no válido", "warning"))
            continue
        nid = entry.get("id")
        if not _is_int(nid) or nid < 1:
            issues.append(_issue(None, None, "Nodo con id no válido: descartado", "warning"))
            continue
        if nid in accepted:
            issues.append(_issue(None, None, f"Nodo con id repetido ({nid}): descartado", "warning"))
            continue
        ntype = entry.get("type")
        key = ntype[len(TYPE_PREFIX):] if isinstance(ntype, str) and ntype.startswith(TYPE_PREFIX) else None
        if key not in NODE_TYPES:
            issues.append(_issue(nid, None, f"Tipo de nodo no permitido: «{str(ntype)[:80]}»", "error"))
            continue
        accepted[nid] = {"key": key, "pos": _sanitize_pos(entry.get("pos"), len(order)),
                         "properties": _sanitize_props(key, entry.get("properties"), nid, issues)}
        order.append(nid)

    in_link: dict[tuple[int, int], int] = {}
    out_links: dict[tuple[int, int], list[int]] = {}
    links: list[list] = []
    seen_ids: set[int] = set()
    for link in raw_links:
        if not isinstance(link, (list, tuple)) or len(link) < 5 or not all(_is_int(x) for x in link[:5]):
            issues.append(_issue(None, None, "Enlace descartado: formato no válido", "warning"))
            continue
        lid, o, os_, t, ts = (int(x) for x in link[:5])
        reason = None
        if lid in seen_ids:
            reason = f"id repetido ({lid})"
        elif o == t:
            reason = "un nodo no se enlaza consigo mismo"
        elif o not in accepted or t not in accepted:
            reason = "nodo inexistente"
        else:
            outs = NODE_TYPES[accepted[o]["key"]]["outputs"]
            ins = NODE_TYPES[accepted[t]["key"]]["inputs"]
            if not (0 <= os_ < len(outs)) or not (0 <= ts < len(ins)):
                reason = "slot inexistente"
            elif not slots_compatible(outs[os_][1], ins[ts][1]):
                reason = "tipos incompatibles"
            elif (t, ts) in in_link:
                reason = "la entrada ya tiene un enlace"
        if reason:
            issues.append(_issue(None, None, f"Enlace descartado: {reason}", "warning"))
            continue
        seen_ids.add(lid)
        in_link[(t, ts)] = lid
        out_links.setdefault((o, os_), []).append(lid)
        links.append([lid, o, os_, t, ts, NODE_TYPES[accepted[t]["key"]]["inputs"][ts][1]])

    nodes_out = []
    for nid in order:
        info = accepted[nid]
        spec = NODE_TYPES[info["key"]]
        nodes_out.append({
            "id": nid, "type": TYPE_PREFIX + info["key"], "pos": info["pos"], "properties": info["properties"],
            "inputs": [{"name": n, "type": t, "link": in_link.get((nid, i))}
                       for i, (n, t) in enumerate(spec["inputs"])],
            "outputs": [{"name": n, "type": t, "links": out_links.get((nid, i)) or None}
                        for i, (n, t) in enumerate(spec["outputs"])],
        })
    graph = {"last_node_id": max(accepted) if accepted else 0,
             "last_link_id": max(seen_ids) if seen_ids else 0,
             "version": 0.4, "config": {}, "groups": [], "extra": {"schema": SCHEMA},
             "nodes": nodes_out, "links": links}
    return graph, issues


def parse_blocks(text) -> list[float]:
    """«5, 10, 20» → [5.0, 10.0, 20.0] km. Lanza ValueError si hay más de 8 valores o alguno fuera de 0,5-500."""
    try:
        blocks = sorted({float(b) for b in str(text or "").replace(";", " ").replace(",", " ").split()})
    except ValueError:
        raise ValueError("Lados de bloque: números en km separados por comas") from None
    if len(blocks) > 8 or any(not 0.5 <= b <= 500 for b in blocks):
        raise ValueError("Lados de bloque: hasta 8 valores entre 0,5 y 500 km")
    return blocks


# ----------------------------------------------------------------------------- compilación
def _err(node_id, field, message: str) -> dict:
    return {"node_id": node_id, "field": field, "message": message}


def _in_range(value, lo, hi, integer: bool = False) -> bool:
    if integer:
        return _is_int(value) and lo <= value <= hi
    return _is_num(value) and lo <= value <= hi


def _validate_node(key, nid, p, task, ctx, chain_keys, prev, errs) -> None:
    """Validación de propiedades de un nodo de la cadena (tabla 5.5). `prev` = (clave, props) previo."""
    def add(field, message):
        errs.append(_err(nid, field, message))

    if key == "fuente" and not ctx.get("dataset_ok"):
        add(None, "Confirme primero el mapeo del dataset activo (fase Datos)")
    elif key == "variables":
        feats = p["feature_cols"]
        available = set(ctx.get("features", []))
        if not feats:
            add("feature_cols", "Seleccione al menos una variable predictora")
        else:
            missing = [f for f in feats if f not in available]
            if missing:
                add("feature_cols", "Variables no disponibles en el mapeo: {" + ", ".join(missing) + "}")
    elif key == "nulos" and p["null_strategy"] not in NULL_STRATEGIES:
        add("null_strategy", "Estrategia de nulos no válida")
    elif key == "atipicos" and p["outlier_strategy"] not in OUTLIER_STRATEGIES:
        add("outlier_strategy", "Estrategia de outliers no válida")
    elif key == "escalador" and p["scaler_name"] not in SCALER_NAMES:
        add("scaler_name", "Escalador no válido")
    elif key == "discretizador":
        if not _in_range(p["n_classes"], *RANGES["n_classes"], integer=True):
            add("n_classes", "El número de clases debe estar entre 2 y 10")
        if p["discretize_strategy"] not in DISCRETIZE_KEYS:
            add("discretize_strategy", "Estrategia de discretización no válida")
    elif key == "particion":
        if not _in_range(p["test_size"], *RANGES["test_size"]):
            add("test_size", "La proporción de prueba debe estar entre 0,05 y 0,5")
        if not _in_range(p["random_state"], 0, RANDOM_STATE_MAX, integer=True):
            add("random_state", "La semilla debe ser un entero entre 0 y 2147483647")
    elif key == "estimador":
        _validate_estimator(p, task, chain_keys, ctx, add)
    elif key == "busqueda":
        _validate_search(p, task, chain_keys, ctx, add)
    elif key == "evaluacion":
        if p["criterion"] not in CRITERIA[task]:
            add("criterion", "Criterio de selección no válido")
        elif p["criterion"] == "cv_mean" and "estimador" in chain_keys:
            add("criterion", "El criterio «cv_mean» solo está disponible tras una búsqueda")
    elif key == "validacion":
        if task != TASK_REG:
            add(None, "La validación espacial solo se usa en regresión")
        if not _in_range(p["k"], 2, 20, integer=True):
            add("k", "Los pliegues deben estar entre 2 y 20")
        if not _in_range(p["seed"], 0, RANDOM_STATE_MAX, integer=True):
            add("seed", "La semilla debe ser un entero entre 0 y 2147483647")
        if not _in_range(p["buffer_km"], 0, 200):
            add("buffer_km", "La zona de exclusión debe estar entre 0 y 200 km")
        try:
            if not parse_blocks(p["blocks_km"]) and not p["auto_block"]:
                add("blocks_km", "Escriba al menos un lado de bloque o active el rango del variograma")
        except ValueError as exc:
            add("blocks_km", str(exc))
    elif key == "kriging":
        _validate_kriging(p, ctx, prev, add)
    elif key == "publicacion":
        _validate_publicacion(p, prev, add)


def _kernel_ok(kernel: str, task: str, ctx: dict) -> bool:
    return kernel in kernels_for(task) or kernel in {c["value"] for c in (ctx or {}).get("composites", [])}


def _validate_estimator(p: dict, task: str, chain_keys: set, ctx: dict, add) -> None:
    if p["algorithm"] not in dict(ALGORITHMS):
        add("algorithm", "Algoritmo no válido")
    if p["algorithm"] == "mlp":
        if "escalador" not in chain_keys:
            add("algorithm", "El MLP necesita el nodo «Escalador» (minmax o standard)")
        try:
            mlp_clean(p)
        except ValueError as exc:
            add("hidden" if "capas" in str(exc) else None, str(exc))
        return
    kernel = p["kernel"]
    usage = PARAM_USAGE.get(kernel, ())
    if not _kernel_ok(kernel, task, ctx):
        add("kernel", "Kernel no disponible para este tipo de tarea")
    if not (_is_num(p["C"]) and 0 < p["C"] <= 1e9):
        add("C", "C debe ser un número mayor que 0 y menor o igual que 1e9")
    if "gamma" in usage:
        g = p["gamma"]
        if not ((_is_num(g) and 0 < g <= 1e9) or g in ("auto", "scale")):
            add("gamma", "gamma debe ser un número positivo, «auto» o «scale»")
    if "coef0" in usage and not _in_range(p["coef0"], -1e6, 1e6):
        add("coef0", "coef0 debe ser un número entre -1e6 y 1e6")
    elif kernel == "rquadratic" and p["coef0"] <= 0:
        add("coef0", "rquadratic necesita coef0 mayor que 0: con 0 la matriz es la identidad y el modelo no generaliza")
    if "degree" in usage and not _in_range(p["degree"], 1, 10, integer=True):
        add("degree", "degree debe ser un entero entre 1 y 10")
    if task == TASK_REG and not _in_range(p["epsilon"], 0, 1e6):
        add("epsilon", "epsilon debe ser un número entre 0 y 1e6")
    if task == TASK_CLF and p["class_weight"] not in ("", "balanced"):
        add("class_weight", "Pesos de clase no válidos")


def _validate_search(p: dict, task: str, chain_keys: set, ctx: dict, add) -> None:
    optuna = p["method"] != "rejilla"
    if optuna:
        if p["method"] not in METHODS:
            add("method", "Método de búsqueda no válido")
        if p["algorithm"] not in dict(ALGORITHMS):
            add("algorithm", "Algoritmo no válido")
        if not _in_range(p["n_trials"], TRIALS[0], TRIALS[1], integer=True):
            add("n_trials", f"Las evaluaciones deben estar entre {TRIALS[0]} y {TRIALS[1]}")
        if p["scheme"] not in ("espacial", "aleatoria"):
            add("scheme", "Esquema de validación no válido")
    allowed = set(grids_for(task)) if not optuna else {k for k in p["kernels"] if _kernel_ok(k, task, ctx)}
    if optuna and p["algorithm"] == "mlp":
        pass
    elif not p["kernels"]:
        add("kernels", "Seleccione al menos un escalador y un kernel")
    elif any(k not in allowed for k in p["kernels"]):
        add("kernels", "Kernel no disponible para este tipo de tarea" + ("" if optuna else
            " con las rejillas del TFM: " + ", ".join(k for k in p["kernels"] if k not in allowed)))
    if "escalador" not in chain_keys and (not p["scalers"] or any(s not in SCALERS for s in p["scalers"])):
        add("scalers", "Seleccione al menos un escalador y un kernel")
    if not _in_range(p["n_iter"], 1, 100, integer=True):
        add("n_iter", "Las iteraciones deben estar entre 1 y 100")
    if not _in_range(p["cv"], 2, 10, integer=True):
        add("cv", "Los pliegues de CV deben estar entre 2 y 10")
    allowed_scoring = ("r2",) if task == TASK_REG else SCORINGS_CLF
    if p["scoring"] not in allowed_scoring:
        add("scoring", "Métrica de validación no válida")
    if task == TASK_CLF and p["class_weight"] not in ("", "balanced"):
        add("class_weight", "Pesos de clase no válidos")


def _validate_kriging(p: dict, ctx: dict, prev, add) -> None:
    prev_key, prev_props = prev if prev else (None, {})
    if not (prev_key == "evaluacion" and prev_props.get("select") is True):
        add(None, "El kriging requiere un nodo «Evaluación y selección» con «Seleccionar el mejor» activado")
    if not (ctx.get("has_shape") and ctx.get("has_grid")):
        add(None, "El kriging requiere un shape y una malla activos (fase Datos)")
    if not p["sources"] or any(s not in KRIGING_SOURCES for s in p["sources"]):
        add("sources", "Seleccione al menos una capa: predicho u original")
    if p["variogram_model"] not in VARIOGRAMS:
        add("variogram_model", "Modelo de variograma no válido")
    if not _in_range(p["nlags"], *RANGES["nlags"], integer=True):
        add("nlags", "nlags debe estar entre 5 y 1000")
    if not _in_range(p["block_size"], *RANGES["block_size"], integer=True):
        add("block_size", "El tamaño de bloque debe estar entre 500 y 50000")
    if not _in_range(p["opacity"], *RANGES["opacity"]):
        add("opacity", "La opacidad debe estar entre 0,1 y 1")


_STYLE_FIELDS = {"forma": "shape", "tamano": "size", "opacidad": "opacity", "borde": "stroke", "color": "color"}


def _validate_publicacion(p: dict, prev, add) -> None:
    """Reglas de 10.2: requiere kriging justo antes, título 1-150, descripción <= 2000, capa de kriging y estilo."""
    if not (prev and prev[0] == "kriging"):
        add(None, "La publicación requiere un nodo «Kriging y despliegue» conectado a su entrada")
        return
    titulo = p["titulo"]
    if not isinstance(titulo, str) or not 1 <= len(titulo) <= 150:
        add("titulo", "El título de la publicación debe tener entre 1 y 150 caracteres")
    if not isinstance(p["descripcion"], str) or len(p["descripcion"]) > 2000:
        add("descripcion", "La descripción no puede superar 2000 caracteres")
    if p["fuente"] not in (prev[1].get("sources") or []):
        add("fuente", "La fuente de la publicación no está entre las fuentes del kriging")
    for field, style_key in _STYLE_FIELDS.items():
        value = p[field]
        if style_key == "color" and value == "":
            value = None
        try:
            validate_point_style({style_key: value})
        except ValueError as exc:
            add(field, f"{field}: {exc}")


def _summary(key: str, p: dict, scalers_eff: list | None, ctx: dict) -> str:
    if key == "fuente":
        return str(ctx.get("dataset_name") or "")
    if key == "variables":
        return f"{len(p['feature_cols'])} variables"
    if key in ("nulos", "atipicos", "escalador"):
        return str(p[{"nulos": "null_strategy", "atipicos": "outlier_strategy", "escalador": "scaler_name"}[key]])
    if key == "discretizador":
        return f"{p['n_classes']} clases · {p['discretize_strategy']}"
    if key == "particion":
        return f"prueba {p['test_size']} · semilla {p['random_state']}"
    if key == "estimador":
        if p["algorithm"] == "mlp":
            return f"MLP {p['hidden']} · {p['activation']}"
        name = next((c["label"] for c in (ctx or {}).get("composites", []) if c["value"] == p["kernel"]), p["kernel"])
        return f"{name} · C={p['C']:g}"
    if key == "busqueda":
        if p["method"] != "rejilla":
            what = "MLP" if p["algorithm"] == "mlp" else f"{len(p['kernels'])} kernels"
            return f"{METHODS.get(p['method'], p['method'])} · {what} · {p['n_trials']} evaluaciones"
        return f"{len(p['kernels'])} kernels × {len(scalers_eff or [])} escaladores · {p['n_iter']} iter."
    if key == "evaluacion":
        return str(p["criterion"])
    if key == "validacion":
        return f"k={p['k']} · bloques {p['blocks_km']} km"
    if key == "publicacion":
        return str(p["titulo"])
    return f"{p['variogram_model']} · {len(p['sources'])} capa(s)"


def _fail(errors, warnings, order) -> dict:
    return {"ok": False, "errors": errors, "warnings": warnings, "spec": None, "steps": [], "order": order}


def _side_links(graph: dict, nid: int) -> dict[int, int]:
    """Entradas conectadas de un nodo lateral: {posición de la entrada: id del nodo de origen}."""
    return {link[4]: link[1] for link in graph["links"] if link[3] == nid}


def _check_side(graph: dict, nid: int, key_of, chain: list[int], errors: list) -> int | None:
    """El nodo Validación necesita las dos entradas, ambas de la cadena. Devuelve el nodo que entrega el modelo."""
    ins = _side_links(graph, nid)
    if 0 not in ins:
        errors.append(_err(nid, None, "«Validación» necesita el modelo: conecte a su entrada «modelo» la salida del "
                                      "estimador o de «Evaluación y selección»"))
    elif ins[0] not in chain:
        errors.append(_err(nid, None, "El modelo que recibe «Validación» no está conectado a la cadena"))
    if 1 not in ins:
        errors.append(_err(nid, None, "«Validación» necesita el dataset: conecte a su entrada «dataset» la salida de "
                                      "«Fuente de datos»"))
    elif key_of(ins[1]) != "fuente":
        errors.append(_err(nid, None, "La entrada «dataset» de «Validación» se conecta a «Fuente de datos»: la "
                                      "limpieza y el escalado se repiten dentro de cada pliegue"))
    return ins.get(0)


def compile_graph(raw: Any, task: str, ctx: dict) -> dict:
    """Valida el grafo y devuelve el PipelineSpec y los pasos. Acumula todos los errores (tabla 5.5)."""
    ctx = ctx or {}
    try:
        graph, issues = sanitize_graph(raw)
    except ValueError as exc:
        return _fail([_err(None, None, str(exc))], [], [])
    errors = [_err(i["node_id"], i["field"], i["message"]) for i in issues if i["level"] == "error"]
    warnings = [i["message"] for i in issues if i["level"] == "warning"]

    nodes = {n["id"]: n for n in graph["nodes"]}

    def key_of(nid):
        return nodes[nid]["type"][len(TYPE_PREFIX):]

    def tt(nid):
        return title_of(key_of(nid), task)

    by_key: dict[str, list[int]] = {}
    for n in graph["nodes"]:
        by_key.setdefault(key_of(n["id"]), []).append(n["id"])

    # Requeridos, duplicados, estimador y discretizador
    for key in ("fuente", "variables", "particion"):
        if key not in by_key:
            errors.append(_err(None, None, f"Falta el nodo «{title_of(key, task)}»"))
    for key, ids in by_key.items():
        for nid in ids[1:]:
            errors.append(_err(nid, None, f"Solo se permite un nodo «{title_of(key, task)}»"))
    if "estimador" not in by_key and "busqueda" not in by_key:
        errors.append(_err(None, None, "Falta un estimador (KSVR/KSVC) o una búsqueda aleatoria"))
    if "estimador" in by_key and "busqueda" in by_key:
        errors.append(_err(by_key["busqueda"][0], None, "Use solo un estimador o una búsqueda aleatoria, no ambos"))
    if task == TASK_REG:
        for nid in by_key.get("discretizador", []):
            errors.append(_err(nid, None, "El discretizador solo se usa en clasificación"))
    elif "discretizador" not in by_key:
        errors.append(_err(None, None, f"La clasificación requiere un nodo «{title_of('discretizador')}»"))

    # Recorrido de la cadena desde la fuente
    chain: list[int] = []
    if "fuente" in by_key:
        cur = by_key["fuente"][0]
        chain = [cur]
        while True:
            targets = [link[3] for link in graph["links"] if link[1] == cur and key_of(link[3]) not in SIDE_KEYS]
            if not targets:
                break
            if len(targets) > 1:
                errors.append(_err(cur, None, f"La salida de «{tt(cur)}» tiene más de un destino: "
                                              "el flujo debe ser una cadena lineal"))
                break
            nxt = targets[0]
            if nxt in chain:
                errors.append(_err(nxt, None, "El grafo tiene un ciclo"))
                break
            chain.append(nxt)
            cur = nxt
    for nid in [n["id"] for n in graph["nodes"]]:
        if key_of(nid) in SIDE_KEYS:
            _check_side(graph, nid, key_of, chain, errors)
        elif nid not in chain:
            errors.append(_err(nid, None, f"El nodo «{tt(nid)}» no está conectado a la cadena"))
    for i in range(1, len(chain)):
        prev_nid, nid = chain[i - 1], chain[i]
        if NODE_TYPES[key_of(nid)]["rank"] <= NODE_TYPES[key_of(prev_nid)]["rank"]:
            errors.append(_err(nid, None, "El orden de los nodos no es válido: «" + tt(nid)
                               + "» no puede ir después de «" + tt(prev_nid) + "»"))
            break

    chain += [n["id"] for n in graph["nodes"] if key_of(n["id"]) in SIDE_KEYS]   # al final: usan la cadena completa

    # Propiedades (defectos del catálogo) y validación de los nodos de la cadena
    chain_keys = {key_of(nid) for nid in chain}
    props: dict[int, dict] = {}
    for nid in chain:
        spec = NODE_TYPES[key_of(nid)]["props"]
        raw_props = nodes[nid]["properties"]
        props[nid] = {name: (raw_props[name] if name in raw_props else _default_of(pspec, task, ctx))
                      for name, pspec in spec.items() if _applies(pspec, task)}
    for idx, nid in enumerate(chain):
        key = key_of(nid)
        prev = (key_of(chain[idx - 1]), props[chain[idx - 1]]) if idx > 0 else None
        node_errs: list[dict] = []
        _validate_node(key, nid, props[nid], task, ctx, chain_keys, prev, node_errs)
        if key == "busqueda" and "escalador" in chain_keys:
            esc = next(n for n in chain if key_of(n) == "escalador")
            if props[esc]["scaler_name"] == "none":
                node_errs.append(_err(esc, "scaler_name", "La búsqueda aleatoria no admite escalador «none»"))
        errors.extend(node_errs)

    if errors:
        return _fail(errors, warnings, chain)
    return {"ok": True, "errors": [], "warnings": warnings,
            "spec": _build_spec(task, chain, key_of, props, ctx),
            "steps": _build_steps(task, chain, key_of, props, ctx),
            "order": chain}


# ----------------------------------------------------------------------------- ejecución por nodo (sección 9)
JOB_KEYS = ("particion", "estimador", "busqueda", "validacion", "kriging")   # trabajo en segundo plano (9.3)
REQUIRED_FOR_PREP = ("variables", "particion")


def _source_chain(graph: dict, nodes: dict) -> list[int]:
    """Cadena de enlaces desde la fuente, sin validar más que la bifurcación; vacía si no hay fuente."""
    src = next((nid for nid, n in nodes.items() if n["type"] == TYPE_PREFIX + "fuente"), None)
    if src is None:
        return []
    chain, cur = [src], src
    while True:
        targets = [link[3] for link in graph["links"]
                   if link[1] == cur and nodes[link[3]]["type"][len(TYPE_PREFIX):] not in SIDE_KEYS]
        if not targets or targets[0] in chain:
            break
        chain.append(targets[0])
        cur = targets[0]
    return chain


def compile_upto(raw: Any, task: str, ctx: dict, node_id: int) -> dict:
    """Compila solo la cadena necesaria para `node_id` (sección 9.8). Los nodos aguas abajo y los sueltos son
    advertencias. Devuelve {ok, errors, warnings, spec, complete, steps, order, key}; `complete` indica si el tramo
    llega a la preparación (variables y partición); sin ella, `spec` solo sirve a las vistas previas."""
    ctx = ctx or {}
    try:
        graph, issues = sanitize_graph(raw)
    except ValueError as exc:
        return _fail([_err(None, None, str(exc))], [], [])
    warnings = [i["message"] for i in issues if i["level"] == "warning"]
    nodes = {n["id"]: n for n in graph["nodes"]}

    def key_of(nid):
        return nodes[nid]["type"][len(TYPE_PREFIX):]

    if node_id not in nodes:
        return _fail([_err(node_id, None, "El nodo no existe en el grafo")], warnings, [])
    key = key_of(node_id)
    full = _source_chain(graph, nodes)
    if key in SIDE_KEYS:          # la cadena llega hasta el nodo que entrega el modelo
        side_errors: list[dict] = []
        origin = _check_side(graph, node_id, key_of, full, side_errors)
        if side_errors:
            return _fail(side_errors, warnings, full)
        full = full[: full.index(origin) + 1] + [node_id]
    if node_id not in full:
        return _fail([_err(node_id, None, f"El nodo «{title_of(key, task)}» no está conectado a la cadena")],
                     warnings, full)
    chain = full[: full.index(node_id) + 1]
    for nid in nodes:
        if nid not in chain:
            warnings.append(f"El nodo «{title_of(key_of(nid), task)}» no se ejecuta: va después o no está conectado")
    chain_keys = {key_of(nid) for nid in chain}
    errors = [_err(i["node_id"], i["field"], i["message"]) for i in issues
              if i["level"] == "error" and (i["node_id"] is None or i["node_id"] in chain)]
    rank = NODE_TYPES[key]["rank"]
    if rank >= NODE_TYPES["particion"]["rank"]:
        for req in REQUIRED_FOR_PREP:
            if req not in chain_keys:
                errors.append(_err(node_id, None, f"Falta el nodo «{title_of(req, task)}»"))
        if task == TASK_CLF and "discretizador" not in chain_keys:
            errors.append(_err(node_id, None, f"La clasificación requiere un nodo «{title_of('discretizador')}»"))
    if task == TASK_REG and key == "discretizador":
        errors.append(_err(node_id, None, "El discretizador solo se usa en clasificación"))
    if key in ("evaluacion", "validacion", "kriging", "publicacion") and not chain_keys & {"estimador", "busqueda"}:
        errors.append(_err(node_id, None, "Falta un estimador (KSVR/KSVC) o una búsqueda aleatoria"))
    if key == "publicacion" and "kriging" not in chain_keys:
        errors.append(_err(node_id, None, "La publicación requiere un nodo «Kriging y despliegue» conectado a su entrada"))

    props: dict[int, dict] = {}
    for nid in chain:
        spec = NODE_TYPES[key_of(nid)]["props"]
        raw_props = nodes[nid]["properties"]
        props[nid] = {name: (raw_props[name] if name in raw_props else _default_of(pspec, task, ctx))
                      for name, pspec in spec.items() if _applies(pspec, task)}
    for idx, nid in enumerate(chain):
        prev = (key_of(chain[idx - 1]), props[chain[idx - 1]]) if idx > 0 else None
        node_errs: list[dict] = []
        _validate_node(key_of(nid), nid, props[nid], task, ctx, chain_keys, prev, node_errs)
        errors.extend(node_errs)
    if errors:
        return {"ok": False, "errors": errors, "warnings": warnings, "spec": None, "complete": False, "steps": [],
                "order": chain, "key": key}
    complete = {"variables", "particion"} <= chain_keys
    return {"ok": True, "errors": [], "warnings": warnings, "spec": _build_spec(task, chain, key_of, props, ctx),
            "complete": complete, "steps": _build_steps(task, chain, key_of, props, ctx), "order": chain, "key": key}


def fingerprints(raw: Any) -> dict:
    """Huella por nodo (sección 9.5): tipo, propiedades saneadas, esquema y huella de su nodo aguas arriba.
    Un cambio en un nodo cambia su huella y la de todos los nodos aguas abajo. Claves: id del nodo en texto."""
    graph, _ = sanitize_graph(raw)
    nodes = {n["id"]: n for n in graph["nodes"]}
    upstream: dict[int, dict[int, int]] = {}
    for link in graph["links"]:
        upstream.setdefault(link[3], {})[link[4]] = link[1]
    memo: dict[int, str] = {}

    def fp(nid: int, seen: frozenset) -> str:
        if nid in memo:
            return memo[nid]
        def of(up):
            return fp(up, seen | {nid}) if up in nodes and up not in seen else None

        ups = upstream.get(nid, {})
        side = nodes[nid]["type"][len(TYPE_PREFIX):] in SIDE_KEYS          # dos entradas: cuentan ambas
        up_fp = [of(ups.get(i)) for i in (0, 1)] if side else of(ups.get(0))
        blob = json.dumps({"type": nodes[nid]["type"], "schema": SCHEMA,
                           "props": _print_props(nodes[nid]["type"][len(TYPE_PREFIX):], nodes[nid]["properties"]),
                           "up": up_fp}, sort_keys=True, ensure_ascii=False, default=str)
        memo[nid] = hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]
        return memo[nid]

    return {str(nid): fp(nid, frozenset()) for nid in nodes}


def _effective_scalers(task: str, chain: list[int], key_of, props) -> list:
    esc = next((n for n in chain if key_of(n) == "escalador"), None)
    bus = next((n for n in chain if key_of(n) == "busqueda"), None)
    if esc is not None:
        return [props[esc]["scaler_name"]]
    return list(props[bus]["scalers"]) if bus is not None else []


def _build_spec(task: str, chain: list[int], key_of, props, ctx: dict) -> dict:
    by = {}
    for nid in chain:
        by.setdefault(key_of(nid), nid)
    p = {k: props[nid] for k, nid in by.items()}
    # Especificación parcial (sección 9.8): los valores de un nodo ausente toman su defecto del catálogo.
    part = p.get("particion", {})
    prep = {"feature_cols": list(p.get("variables", {}).get("feature_cols", [])),
            "null_strategy": p["nulos"]["null_strategy"] if "nulos" in p else "drop",
            "outlier_strategy": p["atipicos"]["outlier_strategy"] if "atipicos" in p else "none",
            "scaler_name": p["escalador"]["scaler_name"] if "escalador" in p else "none",
            "test_size": float(part.get("test_size", 0.2)),
            "random_state": int(part.get("random_state", 2025))}
    if task == TASK_CLF:
        disc = p.get("discretizador", {})
        prep.update(n_classes=int(disc.get("n_classes", 4)),
                    discretize_strategy=str(disc.get("discretize_strategy", "equal")),
                    stratify=bool(part.get("stratify", False)))
    if "estimador" in p:
        ep = p["estimador"]
        mlp = ep["algorithm"] == "mlp"
        usage = () if mlp else PARAM_USAGE.get(ep["kernel"], ())
        params: dict[str, Any] = mlp_clean(ep) if mlp else {"C": float(ep["C"])}
        if "gamma" in usage:
            params["gamma"] = ep["gamma"]
        if "coef0" in usage:
            params["coef0"] = float(ep["coef0"])
        if "degree" in usage:
            params["degree"] = int(ep["degree"])
        if mlp:
            pass
        elif task == TASK_REG:
            params["epsilon"] = float(ep["epsilon"])
        elif ep["class_weight"] == "balanced":
            params["class_weight"] = "balanced"
        model = {"mode": "manual", "kernel": "mlp" if mlp else ep["kernel"],
                 "scaler_name": p["escalador"]["scaler_name"] if "escalador" in p else "none", "params": params}
    elif "busqueda" in p:
        bp = p["busqueda"]
        model = {"mode": "search", "kernels": list(bp["kernels"]),
                 "scalers": _effective_scalers(task, chain, key_of, props),
                 "n_iter": int(bp["n_iter"]), "cv": int(bp["cv"]),
                 "scoring": bp["scoring"] if task == TASK_CLF else None,
                 "class_weight": "balanced" if task == TASK_CLF and bp["class_weight"] == "balanced" else None}
        if bp["method"] != "rejilla":
            model.update(mode="tuning", method=bp["method"], algorithm=bp["algorithm"], n_trials=int(bp["n_trials"]),
                         scheme=bp["scheme"])
    else:
        model = None
    evaluation = {"criterion": p["evaluacion"]["criterion"], "select": bool(p["evaluacion"]["select"])} \
        if "evaluacion" in p else None
    validation = None
    if "validacion" in p:
        vp = p["validacion"]
        validation = {"k": int(vp["k"]), "seed": int(vp["seed"]), "block_sizes_km": parse_blocks(vp["blocks_km"]),
                      "auto_block": bool(vp["auto_block"]), "buffer_km": float(vp["buffer_km"])}
    deploy = None
    if "kriging" in p:
        kp = p["kriging"]
        deploy = {"sources": list(kp["sources"]), "variogram_model": kp["variogram_model"],
                  "nlags": int(kp["nlags"]), "block_size": int(kp["block_size"]),
                  "opacity": float(kp["opacity"])}
    spec = {"task": task, "prep": prep, "model": model, "evaluation": evaluation, "deploy": deploy,
            "order": list(chain)}
    if validation is not None:   # solo existe con nodo Validación
        spec["validation"] = validation
    if "publicacion" in p:   # solo existe con nodo Publicación (H15)
        pp = p["publicacion"]
        spec["publish"] = {
            "node_id": by["publicacion"], "title": pp["titulo"], "description": pp["descripcion"],
            "source": pp["fuente"], "allow_public_predict": bool(pp["permitir_prediccion_publica"]),
            "keep_url": bool(pp["mantener_url"]),
            "point_style": merge_style("predictions", {
                "shape": pp["forma"], "size": int(pp["tamano"]), "opacity": float(pp["opacidad"]),
                "stroke": bool(pp["borde"]), "color": pp["color"] or None})}
    return spec


def _build_steps(task: str, chain: list[int], key_of, props, ctx: dict) -> list[dict]:
    scalers = _effective_scalers(task, chain, key_of, props)
    steps = []
    for nid in chain:
        key = key_of(nid)
        steps.append({"node_id": nid, "kind": key, "phase": PHASE_OF[key], "status": "pending",
                      "seconds": None, "summary": _summary(key, props[nid], scalers, ctx)})
    return steps


# ----------------------------------------------------------------------------- catálogo y contexto
def pipeline_saved(session, project) -> bool:
    """¿Tiene el proyecto un grafo guardado para su tarea? (aviso en las fases 3, 4 y 6)."""
    row = session.execute(select(PipelineGraph.id).where(PipelineGraph.project_id == project.id,
                                                         PipelineGraph.task_type == project.task_type)).first()
    return row is not None


def build_context(session, project) -> dict:
    """Estado del proyecto que usan el catálogo, la compilación y la plantilla."""
    ds = active_dataset(session, project.id)
    mapping = ds.mapping if ds is not None else None
    shape = session.execute(select(Shape).where(Shape.project_id == project.id,
                                                Shape.is_active.is_(True))).scalars().first()
    grid = session.execute(select(Grid).where(Grid.project_id == project.id,
                                              Grid.is_active.is_(True))).scalars().first()
    return {"task": project.task_type,
            "dataset_ok": bool(mapping is not None and mapping.confirmed and mapping.target_col),
            "dataset_id": ds.id if ds is not None else None,
            "dataset_name": ds.filename if ds is not None else None,
            "features": list(mapping.feature_cols) if mapping is not None else [],
            "target": mapping.target_col if mapping is not None else None,
            "has_shape": shape is not None, "has_grid": grid is not None,
            "units": project.units or "", "project_name": project.name or "",
            "composites": composite_options(session, project.id)}


def _prop_json(pspec: dict, task: str, ctx: dict | None) -> dict:
    out = {"name": pspec["name"], "label": pspec["label"], "kind": pspec["kind"],
           "default": _default_of(pspec, task, ctx), "tasks": pspec.get("tasks")}
    if pspec["kind"] in ("enum", "multi"):
        out["values"] = [{"value": v, "label": lbl} for v, lbl in _values(pspec, task)]
        if pspec["values"] is _kernel_values:
            out["values"] += [{"value": c["value"], "label": c["label"]} for c in (ctx or {}).get("composites", [])]
    if pspec.get("min") is not None:
        out["min"] = pspec["min"]
    if pspec.get("max") is not None:
        out["max"] = pspec["max"]
    if pspec.get("usage"):
        out["usage"] = pspec["usage"]
    return out


def catalog(task: str, ctx: dict | None = None) -> dict:
    """Catálogo para el editor (forma de la sección 6.2 de la arquitectura, sin el campo ok)."""
    ctx = ctx or _EMPTY_CTX
    types = []
    for key in CHAIN_ORDER + SIDE_KEYS:
        spec = NODE_TYPES[key]
        types.append({
            "type": TYPE_PREFIX + key, "key": key, "title": title_of(key, task), "rank": spec["rank"],
            "icon": NODE_ICONS[key][0], "glyph": NODE_ICONS[key][1], "phase": PHASE_OF[key],
            "runnable": True, "has_results": key in HAS_RESULTS,
            "available": not (key == "discretizador" and task == TASK_REG
                              or key == "validacion" and task == TASK_CLF),
            "side": key in SIDE_KEYS,
            "inputs": [{"name": n, "type": t} for n, t in spec["inputs"]],
            "outputs": [{"name": n, "type": t} for n, t in spec["outputs"]],
            "properties": [_prop_json(p, task, ctx) for p in spec["props"].values() if _applies(p, task)],
        })
    return {
        "task": task, "schema": SCHEMA, "limits": {"max_nodes": MAX_NODES, "max_bytes": MAX_BYTES},
        "dataset": {"ok": bool(ctx.get("dataset_ok")), "id": ctx.get("dataset_id"),
                    "filename": ctx.get("dataset_name"), "features": list(ctx.get("features", [])),
                    "target": ctx.get("target"), "has_shape": bool(ctx.get("has_shape")),
                    "has_grid": bool(ctx.get("has_grid"))},
        "param_usage": {k: list(v) for k, v in PARAM_USAGE.items()},
        "types": types,
    }


# ----------------------------------------------------------------------------- plantilla y mejor modelo
def build_chain_graph(task: str, nodes: list[tuple[str, dict]]) -> dict:
    """Grafo lineal con los nodos en orden (ids 1..n, enlaces i->i+1, cuadrícula de 4 columnas)."""
    raw_nodes, raw_links = [], []
    for i, (key, props) in enumerate(nodes):
        full = {}
        for name, pspec in NODE_TYPES[key]["props"].items():
            if _applies(pspec, task):
                full[name] = props[name] if name in props else _default_of(pspec, task, None)
        raw_nodes.append({"id": i + 1, "type": TYPE_PREFIX + key, "pos": grid_pos(i), "properties": full})
    for j in range(1, len(nodes)):
        raw_links.append([j, j, 0, j + 1, 0, "datos"])
    return sanitize_graph({"nodes": raw_nodes, "links": raw_links})[0]


def graph_from_state(session, project) -> tuple[dict, str, list[str]]:
    """Plantilla a partir de la preparación activa, el modelo seleccionado y el último despliegue."""
    ctx = build_context(session, project)
    task = project.task_type
    notes: list[str] = []
    prep = active_preparation(session, project.id, task)
    model = None
    if project.selected_model_id:
        cand = session.get(ModelRun, project.selected_model_id)
        if cand is not None and cand.task_type == task:
            model = cand
    if model is None:
        model = session.execute(select(ModelRun).where(ModelRun.project_id == project.id,
                                                       ModelRun.status == "ok", ModelRun.task_type == task)
                                .order_by(ModelRun.id.desc())).scalars().first()
    dep = session.execute(select(Deployment).where(Deployment.project_id == project.id,
                                                   Deployment.task_type == task)
                          .order_by(Deployment.id.desc())).scalars().first()
    has_state = prep is not None or model is not None or dep is not None
    if not has_state:
        notes.append("No hay preparación, modelo ni despliegue en el proyecto: se usan valores por defecto")
    elif prep is None:
        notes.append("No hay preparación activa: se usan los valores por defecto de la fase Preparación")
    if has_state and model is None:
        notes.append("No hay modelo seleccionado ni entrenado: el estimador usa los valores por defecto")

    nodes: list[tuple[str, dict]] = [
        ("fuente", {}),
        ("variables", {"feature_cols": prep.feature_cols if prep is not None else ctx["features"]}),
        ("nulos", {"null_strategy": prep.null_strategy if prep is not None and prep.null_strategy else "drop"}),
        ("atipicos", {"outlier_strategy": prep.outlier_strategy if prep is not None and prep.outlier_strategy
                      else "none"}),
    ]
    scaler = next((v for v in (model.scaler_name if model else None,
                               prep.scaler_name if prep else None) if v), "minmax")
    nodes.append(("escalador", {"scaler_name": scaler}))
    if task == TASK_CLF:
        nodes.append(("discretizador", {
            "n_classes": prep.n_classes if prep is not None and prep.n_classes else 4,
            "discretize_strategy": prep.discretize_strategy if prep is not None and prep.discretize_strategy
            else "equal"}))
    pprops = {}
    if prep is not None:
        pprops = {"test_size": prep.test_size if prep.test_size is not None else 0.2,
                  "random_state": prep.random_state if prep.random_state is not None else 2025,
                  "stratify": bool(prep.stratify)}
    nodes.append(("particion", pprops))

    est_props: dict = {}
    if model is not None:
        composite = next((c["value"] for c in ctx["composites"] if model.kernel == "composite"
                          and c["label"] == model.params.get("kernel_name")), None)
        if model.kernel == "mlp":
            est_props = {"algorithm": "mlp", **{k: v for k, v in model.params.items() if k in MLP_DEFAULTS}}
        elif model.kernel in kernels_for(task) or composite:
            est_props["kernel"] = composite or model.kernel
            params = model.params
            for name in ("C", "gamma", "coef0", "degree", "epsilon", "class_weight"):
                if name in params:
                    est_props[name] = params[name]
        else:
            notes.append(f"El kernel «{model.kernel}» no está disponible para esta tarea: se usa el defecto")
    nodes.append(("estimador", est_props))

    include_eval = bool(project.selected_model_id or dep is not None) if has_state else True
    if include_eval:
        nodes.append(("evaluacion", {"select": True}))
    include_kriging = (dep is not None) if has_state else (ctx["has_shape"] and ctx["has_grid"])
    if include_kriging and dep is not None:
        sources = [dep.source]
        if dep.job_id is not None:
            srcs = session.execute(select(Deployment.source).where(Deployment.project_id == project.id,
                                                                   Deployment.job_id == dep.job_id)
                                   .order_by(Deployment.id)).scalars().all()
            sources = list(dict.fromkeys(srcs)) or [dep.source]
        nodes.append(("kriging", {
            "sources": sources, "variogram_model": dep.variogram_model or "spherical",
            "nlags": dep.nlags or 450, "block_size": dep.block_size or 5000,
            "opacity": dep.opacity if dep.opacity is not None else 0.6}))
        if not (ctx["has_shape"] and ctx["has_grid"]):
            notes.append("Sin shape o malla activos: el kriging no se podrá ejecutar hasta activarlos")
    elif include_kriging:
        nodes.append(("kriging", {}))

    graph = build_chain_graph(task, nodes)
    return graph, ("state" if has_state else "defaults"), notes


def defaults_graph(task: str, ctx: dict) -> dict:
    """Plantilla con los valores por defecto, sin mirar el estado del proyecto (GET /template?from=defaults)."""
    nodes: list[tuple[str, dict]] = [("fuente", {}), ("variables", {"feature_cols": list(ctx.get("features", []))}),
                                     ("nulos", {}), ("atipicos", {}), ("escalador", {"scaler_name": "minmax"})]
    if task == TASK_CLF:
        nodes.append(("discretizador", {}))
    nodes += [("particion", {}), ("estimador", {}), ("evaluacion", {"select": True})]
    if ctx.get("has_shape") and ctx.get("has_grid"):
        nodes.append(("kriging", {}))
    return build_chain_graph(task, nodes)


def pick_best(runs: list, criterion: str, task: str):
    """Mejor modelo válido según el criterio; desempate por el id más bajo. None si no hay candidatos."""
    if criterion not in CRITERIA.get(task, ()):
        raise ValueError("Criterio de selección no válido")
    higher = criterion != "rmse"
    best, best_key = None, None
    for run in runs:
        if getattr(run, "status", None) != "ok" or not getattr(run, "model_path", None):
            continue
        value = getattr(run, criterion, None)
        if value is None or not _is_num(value):
            continue
        key = (-value if higher else value, run.id)
        if best_key is None or key < best_key:
            best, best_key = run, key
    return best
