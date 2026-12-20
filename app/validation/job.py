"""Trabajo del sprint 9: carga los datasets elegidos (con su mapeo confirmado), ejecuta el experimento y guarda
resultados en instance/projects/<id>/validation/exp_<job>/ (result.json y oof.csv)."""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

from . import spatial as sp

DEFAULT_MODEL = {"scaler": "minmax", "kernel": "rbf", "C": 10.0, "gamma": 0.6158, "epsilon": 0.1}
DEFAULT_BLOCKS_KM = [5, 10, 20, 40]


class ValidationCancelled(Exception):
    pass


def exp_dir(projects_dir, pid: int, job_id: int) -> Path:
    from app.storage import ProjectStorage

    return Path(ProjectStorage.for_project(projects_dir, pid).path("validation", f"exp_{int(job_id)}"))


def source_name(filename: str, taken: set) -> str:
    """Nombre corto de la fuente: armonizado (sprint 10), landsat o modis si el archivo lo indica; si no, el nombre sin
    extensión."""
    low = filename.lower()
    base = "armonizado" if low.startswith("armonizado") else "landsat" if "landsat" in low else "modis" if "modis" in low else re.sub(r"\W+", "_", Path(low).stem)[:24]
    name, i = base, 2
    while name in taken:
        name, i = f"{base}{i}", i + 1
    return name


SKIP_KEYS = ("class_weight",)              # la validación es de regresión


def model_text(model: dict) -> str:
    """«SVR rbf · C=10 · gamma=0,6158» o «MLP 32 relu»: solo los parámetros que tiene el modelo."""
    if model["kernel"] == "mlp":
        return f"MLP {model.get('hidden')} · {model.get('activation')} · {model.get('solver')} · alpha={model.get('alpha')}"
    name = f"compuesto ({model.get('kernel_name')})" if model["kernel"] == "composite" else model["kernel"]
    return f"SVR {name}" + "".join(f" · {k}={model[k]}" for k in ("C", "gamma", "epsilon", "degree", "coef0") if k in model)


def models_available(session, pid: int, limit: int = 100) -> list[dict]:
    """Modelos de regresión entrenados del proyecto que pueden entrar a la validación (el más reciente primero)."""
    from app.models import ModelRun

    rows = (session.query(ModelRun).filter_by(project_id=pid, status="ok", task_type="regresion")
            .order_by(ModelRun.is_selected.desc(), ModelRun.id.desc()).limit(limit))
    return [{"id": m.id, "kernel": m.kernel_label, "scaler": m.scaler_name, "params": m.params, "r2": m.r2, "rmse": m.rmse,
             "selected": bool(m.is_selected)} for m in rows]


def model_input(session, run) -> dict:
    """Entrada «modelo» de la validación: configuración y variables del modelo entrenado. En cada pliegue se vuelve a
    entrenar con ellas: si se usara el modelo ya ajustado, habría visto las estaciones de prueba."""
    from app.models import Preparation

    prep = session.get(Preparation, run.preparation_id) if run.preparation_id else None
    return {"model_id": run.id, "feature_cols": list(prep.feature_cols) if prep is not None else None,
            "model": {"scaler": run.scaler_name, "kernel": run.kernel,
                      **{k: v for k, v in run.params.items() if v is not None and k not in SKIP_KEYS}}}


def eligible(session, pid: int) -> list[dict]:
    """Datasets del proyecto con mapeo confirmado y objetivo numérico (candidatos a fuente)."""
    from app.models import Dataset

    out = []
    for d in session.query(Dataset).filter_by(project_id=pid).order_by(Dataset.id):
        m = d.mapping
        if m is None or not m.confirmed or not m.target_col:
            continue
        out.append({"id": d.id, "filename": d.filename, "n_rows": d.n_rows, "target": m.target_col,
                    "features": m.feature_cols, "active": bool(d.is_active),
                    "sintetico": "SINTETICA" in d.filename.upper()})
    return out


def load_frame(storage, ds, feature_cols: list[str] | None = None) -> tuple[pd.DataFrame, list[str], str]:
    """DataFrame con x, y (EPSG:3857), objetivo y rasgos del mapeo confirmado de un dataset. Con feature_cols se usan
    exactamente las variables (y el orden) con que se entrenó el modelo."""
    from app.geo.crs import to_3857
    from app.services import read_table

    m = ds.mapping
    df = read_table(storage.abs(ds.stored_path))
    xs, ys = to_3857(df[m.x_col].to_numpy(float), df[m.y_col].to_numpy(float), int(m.epsg or 3857))
    chosen = list(m.feature_cols)
    if feature_cols:
        missing = [c for c in feature_cols if c not in ("x", "y") and c not in df.columns]
        if missing:
            raise ValueError(f"El dataset «{ds.filename}» no tiene las variables del modelo: {', '.join(missing)}")
        chosen = list(feature_cols)
    feats = [c for c in chosen if c not in ("x", "y")]
    out = pd.DataFrame({"x": xs, "y": ys, m.target_col: df[m.target_col].to_numpy(float)})
    for c in feats:
        out[c] = df[c].to_numpy(float)
    out = out.replace([np.inf, -np.inf], np.nan).dropna().reset_index(drop=True)
    use = chosen if feature_cols else [c for c in chosen if c in ("x", "y")] + feats
    return out, use, m.target_col


def run_validation_job(session, store, job_id: int, ctx: dict) -> dict:
    from app.models import Dataset
    from app.storage import ProjectStorage

    pid = int(ctx["project_id"])
    storage = ProjectStorage.for_project(ctx["projects_dir"], pid)

    def log(msg):
        store.append_log(job_id, msg)

    frames, features, meta, targets = {}, {}, [], set()
    for did in ctx["dataset_ids"]:
        ds = session.get(Dataset, int(did))
        if ds is None or ds.project_id != pid or ds.mapping is None or not ds.mapping.confirmed:
            raise ValueError(f"Dataset {did} no válido (debe ser del proyecto y tener el mapeo confirmado)")
        df, feats, target = load_frame(storage, ds, ctx.get("feature_cols"))
        name = source_name(ds.filename, set(frames))
        frames[name], features[name] = df, feats
        targets.add(target)
        meta.append({"fuente": name, "dataset_id": ds.id, "archivo": ds.filename, "filas": int(len(df)),
                     "rasgos": feats, "sintetico": "SINTETICA" in ds.filename.upper()})
        log(f"Fuente «{name}»: {ds.filename} · {len(df)} estaciones · rasgos {', '.join(feats)}"
            + (" · objetivo SINTÉTICO" if meta[-1]["sintetico"] else ""))
    if len(targets) != 1:
        raise ValueError("Los datasets deben tener la misma variable objetivo")
    target = targets.pop()
    given = ctx.get("model") or {}
    model = dict(given) if given.get("kernel") in ("mlp", "composite") else {**DEFAULT_MODEL, **given}
    if model.get("kernel_spec"):
        from app.ml.compose import validate_tree

        names = next(iter(features.values()))              # con kernel compuesto todas las fuentes usan las mismas variables
        model["kernel_spec"] = validate_tree(model["kernel_spec"], list(names))
    cfg = {"k": ctx.get("k", 5), "seed": ctx.get("seed", 2025), "paired": ctx.get("paired", True),
           "block_sizes": [float(b) * 1000 for b in ctx.get("block_sizes_km", DEFAULT_BLOCKS_KM)],
           "auto_block": ctx.get("auto_block", True), "buffer_m": float(ctx.get("buffer_km") or 0) * 1000,
           "model": model}
    if ctx.get("model_id"):
        log(f"Entrada «modelo»: modelo #{ctx['model_id']} del proyecto (se reentrena en cada pliegue)")
    log(f"Modelo: {model_text(model)} · "
        f"escalador {model['scaler']} (ajustado solo con el pliegue de entrenamiento) · k={cfg['k']} · "
        f"semilla {cfg['seed']}")

    def progress(done, total):
        store.progress(job_id, done, total, f"{done}/{total} validaciones")

    def cancelled():
        return store.is_cancel_requested(job_id)

    try:
        res = sp.run_experiment(frames, features, target, cfg, log, progress, cancelled)
    except sp.Cancelled:
        raise ValidationCancelled()
    out = exp_dir(ctx["projects_dir"], pid, job_id)
    out.mkdir(parents=True, exist_ok=True)
    res.pop("oof").to_csv(out / "oof.csv", index=False)
    summary = {"fuentes_info": meta, "objetivo": target, "modelo": model, "modelo_id": ctx.get("model_id"), "config": {k: v for k, v in cfg.items()
                                                                              if k != "model"}, **res}
    summary = _finite(json.loads(json.dumps(summary, default=_py)))       # NaN/inf → null (JSON válido)
    (out / "result.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, allow_nan=False),
                                     encoding="utf-8")
    best = min((r for r in res["resultados"] if r["esquema"] == res["esquemas"][-1]), key=lambda r: r["rmse"])
    return {"experimento": int(job_id), "fuentes": [m["fuente"] for m in meta], "esquemas": res["esquemas"],
            "mejor": best["fuente"], "rmse_mejor": best["rmse"], "esquema_mejor": best["esquema"]}


def _py(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(type(o).__name__)


def _finite(o):
    if isinstance(o, float):
        return o if np.isfinite(o) else None
    if isinstance(o, dict):
        return {k: _finite(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_finite(v) for v in o]
    return o


def load_result(projects_dir, pid: int, job_id: int) -> dict | None:
    p = exp_dir(projects_dir, pid, job_id) / "result.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
