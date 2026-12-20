"""Predicción en un punto (formulario, mapa o CSV) con el modelo del despliegue."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import joblib
import numpy as np
from sklearn.pipeline import Pipeline

from ..constants import TASK_CLF
from ..extensions import db
from ..geo.sample import LayerData, lonlat_to_xy, sample_xy
from ..ml.metrics import full_scores
from ..models import Deployment, ModelRun, Preparation
from .column_groups import current_groups, ordered_groups
from .layers import load_layer, sample_response
from .prep_service import class_info, compute_feature_ranges, load_prep_arrays


class PredictError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


@dataclass
class ModelBundle:
    pipe: Pipeline
    feature_names: list[str]
    ranges: dict
    groups: dict
    task_type: str
    class_labels: list[str] = field(default_factory=list)
    class_edges: list[float] = field(default_factory=list)
    class_colors: list[str] = field(default_factory=list)
    target_name: str = "Valor"
    units: str = ""


def load_bundle(storage, run: ModelRun, project) -> ModelBundle:
    """Carga el pipeline. Si el modelo es antiguo y no tiene rangos guardados, los calcula al vuelo (sin persistir)."""
    pipe = joblib.load(storage.abs(run.model_path))
    prep = db.session.get(Preparation, run.preparation_id) if run.preparation_id else None
    ranges = run.feature_ranges
    if ranges is None:
        if prep is None:
            raise PredictError("El modelo no tiene datos de entrenamiento asociados", 400)
        arrays = load_prep_arrays(storage, prep)
        ranges = compute_feature_ranges(arrays["X_train"], arrays["feature_names"],
                                        current_groups(db.session, storage, project))
    info = class_info(prep) if (prep is not None and run.task_type == TASK_CLF) else None
    return ModelBundle(pipe=pipe, feature_names=list(ranges["names"]), ranges=ranges,
                       groups=ranges.get("groups", {}), task_type=run.task_type,
                       class_labels=info["labels"] if info else [],
                       class_edges=info["edges"] if info else [],
                       class_colors=info["colors"] if info else [],
                       target_name=(project.target_name or "Valor"), units=project.units or "")


def _to_float(name: str, raw) -> float:
    try:
        v = float(raw)
    except (TypeError, ValueError):
        raise PredictError(f"La variable '{name}' no es un número válido")
    if not math.isfinite(v):
        raise PredictError(f"La variable '{name}' no es un número válido")
    return v


def validate_features(bundle: ModelBundle, features: dict, x: float, y: float) -> tuple[np.ndarray, list[str]]:
    """Construye la fila de entrada (orden del modelo) y los avisos de extrapolación."""
    ranges = bundle.ranges
    names = bundle.feature_names
    row, warns = [], []
    for i, name in enumerate(names):
        if name == "x":
            v = x
        elif name == "y":
            v = y
        else:
            if name not in features or features[name] in (None, ""):
                raise PredictError(f"Falta la variable '{name}'")
            v = _to_float(name, features[name])
        row.append(v)
        mn, mx = ranges["min"][i], ranges["max"][i]
        if v < mn or v > mx:
            if name in ("x", "y"):
                if not any(w.startswith("El punto está fuera") for w in warns):
                    warns.append("El punto está fuera del rango espacial de entrenamiento")
            else:
                warns.append(f"{name}={v:g} está fuera del rango de entrenamiento [{mn:g}, {mx:g}]")
    return np.asarray([row], dtype=np.float64), warns


def _layer_part(layer: LayerData | None, x: float, y: float) -> dict | None:
    if layer is None:
        return None
    res = sample_xy(layer, x, y)
    if not res["inside"]:
        return None
    return {"value": res["value"], "std": res["std"], "class_index": res["class_index"]}


def _class_label(bundle: ModelBundle, idx) -> str | None:
    if idx is None or idx >= len(bundle.class_labels):
        return None
    return bundle.class_labels[idx]


def _class_color(bundle: ModelBundle, idx) -> str | None:
    if idx is None or idx >= len(bundle.class_colors):
        return None
    return bundle.class_colors[idx]


def _predict_rows(bundle: ModelBundle, X: np.ndarray) -> tuple[np.ndarray, list[dict] | None]:
    """Predicción vectorizada: (valores/clases, probabilidades por fila o None)."""
    pred = bundle.pipe.predict(X)
    if bundle.task_type != TASK_CLF:
        return np.asarray(pred, dtype=np.float64), None
    probs = None
    if hasattr(bundle.pipe, "predict_proba"):
        k = len(bundle.class_labels)
        full = full_scores(bundle.pipe.predict_proba(X), bundle.pipe.classes_, k, fill=0.0)
        probs = [[{"index": i, "label": bundle.class_labels[i], "p": float(full[r, i])} for i in range(k)]
                 for r in range(full.shape[0])]
    return np.asarray(pred, dtype=np.int64), probs


def _assemble(bundle: ModelBundle, lat, lon, x, y, pred_value, probs, layer: LayerData | None,
              warnings: list[str]) -> dict:
    clf = bundle.task_type == TASK_CLF
    inside_layer = _layer_part(layer, x, y)
    if clf:
        idx = int(pred_value)
        value = None
        class_index = idx
        agree = (idx == inside_layer["class_index"]) if inside_layer is not None else None
        diff = None
    else:
        value = float(pred_value)
        class_index = None
        agree = None
        diff = (value - inside_layer["value"]) if inside_layer is not None else None
    return {
        "ok": True, "task_type": bundle.task_type, "lat": float(lat), "lon": float(lon),
        "x": float(x), "y": float(y), "inside": inside_layer is not None,
        "value": value, "class_index": class_index,
        "class_label": _class_label(bundle, class_index), "class_color": _class_color(bundle, class_index),
        "probabilities": probs if clf else None,
        "layer": ({"value": inside_layer["value"], "std": inside_layer["std"],
                   "class_index": inside_layer["class_index"],
                   "class_label": _class_label(bundle, inside_layer["class_index"])}
                  if inside_layer is not None else None),
        "agree": agree, "diff": diff, "warnings": warnings,
    }


def _coords(lat, lon) -> tuple[float, float]:
    try:
        la, lo = float(lat), float(lon)
    except (TypeError, ValueError):
        raise PredictError("lat y lon deben ser números válidos")
    if not (math.isfinite(la) and math.isfinite(lo)) or not (-90 <= la <= 90) or not (-180 <= lo <= 180):
        raise PredictError("lat y lon deben ser números válidos")
    return la, lo


def predict_point(bundle: ModelBundle, layer: LayerData | None, lat, lon, features: dict) -> dict:
    la, lo = _coords(lat, lon)
    x, y = lonlat_to_xy(lo, la)
    X, warns = validate_features(bundle, features, x, y)
    pred, probs = _predict_rows(bundle, X)
    out = _assemble(bundle, la, lo, x, y, pred[0], probs[0] if probs else None, layer, warns)
    out["inputs"] = {n: features.get(n) for n in bundle.feature_names if n not in ("x", "y")}
    return out


def predict_batch(bundle: ModelBundle, layer: LayerData | None, rows: list[dict], max_rows: int) -> list[dict]:
    """rows: [{"row": n, "lat", "lon", "features": {...}}]. Una fila inválida no aborta el lote."""
    if len(rows) > max_rows:
        raise PredictError(f"El archivo supera el máximo de {max_rows} filas")
    good, results = [], []
    for r in rows:
        try:
            la, lo = _coords(r.get("lat"), r.get("lon"))
            x, y = lonlat_to_xy(lo, la)
            X, warns = validate_features(bundle, r.get("features") or {}, x, y)
            good.append((r, la, lo, x, y, X[0], warns))
        except PredictError as exc:
            results.append({"row": r.get("row"), "lat": r.get("lat"), "lon": r.get("lon"), "error": exc.message})
    if good:
        X = np.vstack([g[5] for g in good])
        pred, probs = _predict_rows(bundle, X)
        for i, (r, la, lo, x, y, _row, warns) in enumerate(good):
            res = _assemble(bundle, la, lo, x, y, pred[i], probs[i] if probs else None, layer, warns)
            res.pop("ok", None)
            results.append({"row": r.get("row"), **res, "error": None,
                            "features": {n: r.get("features", {}).get(n) for n in bundle.feature_names
                                         if n not in ("x", "y")}})
    results.sort(key=lambda d: (d.get("row") or 0))
    return results


def form_spec(bundle: ModelBundle) -> dict:
    """Campos del formulario agrupados (excluye coordenadas: se toman del clic en el mapa)."""
    names, ranges = bundle.feature_names, bundle.ranges
    cols = [n for n in names if n not in ("x", "y")]
    feats = {}
    for i, name in enumerate(names):
        if name in ("x", "y"):
            continue
        mn, mx = ranges["min"][i], ranges["max"][i]
        span = max(mx - mn, 0.0)
        step = 10 ** math.floor(math.log10(span / 200)) if span > 0 else 1e-6
        feats[name] = {"name": name, "min": mn, "max": mx, "mean": ranges["mean"][i], "step": max(step, 1e-6)}
    groups = []
    for g in ordered_groups(bundle.groups, cols):
        if g["key"] == "coordenadas":
            continue
        groups.append({"key": g["key"], "label": g["label"], "features": [feats[c] for c in g["cols"]]})
    spec = {"task_type": bundle.task_type, "target_name": bundle.target_name, "units": bundle.units,
            "groups": groups}
    if bundle.task_type == TASK_CLF:
        spec["classes"] = {"labels": bundle.class_labels, "colors": bundle.class_colors}
    return spec


def model_for_deployment(dep: Deployment) -> ModelRun:
    run = dep.model_run
    if run is None or not run.model_path:
        raise PredictError("El despliegue no tiene un modelo entrenado", 400)
    return run


def layer_for(storage, dep: Deployment) -> LayerData | None:
    return load_layer(storage, dep, db.session)


def sample_for(storage, dep: Deployment, lat, lon) -> dict:
    return sample_response(storage, dep, lat, lon, db.session)
