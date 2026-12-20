"""Búsqueda de hiperparámetros con Optuna: aleatoria, genética y bayesiana (sprint 12).

Los tres métodos usan el mismo espacio, los mismos pliegues y el mismo número de evaluaciones. La partición de prueba no
interviene: solo se usa después, con el modelo elegido."""
from __future__ import annotations

import json
import math
import time
import warnings
from typing import Callable

import numpy as np
from sklearn.metrics import accuracy_score, balanced_accuracy_score, f1_score, r2_score

from ..constants import TASK_CLF, TASK_REG
from .compose import iter_leaves, tunables, with_values
from .estimators import PARAM_USAGE
from .kernels import COMPOSITE, MLP
from .prepare import make_pipeline
from .search import SearchCancelled

METHODS = {"aleatoria": "Aleatoria", "genetica": "Genética", "bayesiana": "Bayesiana"}
TRIALS = (20, 200, 60)                  # mínimo, máximo y valor por omisión
SEEDS_REPEAT = 5
POPULATION, CROSSOVER, STARTUP = 12, 0.9, 15
MAX_ROWS = 5000                         # con más filas la búsqueda usa una muestra (la Gram ocupa 8·n² bytes)
SVM_MAX_ITER = 1_000_000                # freno de LIBSVM: C alto con datos sin separar puede no terminar
MLP_MAX_ITER = 500
SCORES = {TASK_REG: ("rmse",), TASK_CLF: ("balanced_accuracy", "accuracy", "f1_macro")}

C_RANGE = (1e-1, 1e4)
EPS_RANGE = (1e-3, 1.0)                 # por la desviación típica del objetivo
COEF0_RQ = (1e-3, 1e2)
GAMMA = {"canberra": (1e-2, 1.0), "triangle": (1e-1, 10.0), "truncated": (1e-1, 10.0), "wendland": (1e-1, 10.0)}
GAMMA_DEFAULT = (1e-3, 1e2)


def gamma_range(kernel: str) -> tuple[float, float]:
    return GAMMA.get(kernel, GAMMA_DEFAULT)


def make_sampler(method: str, seed: int):
    import optuna

    if method == "aleatoria":
        return optuna.samplers.RandomSampler(seed=seed)
    if method == "genetica":
        return optuna.samplers.NSGAIISampler(population_size=POPULATION, crossover_prob=CROSSOVER, seed=seed)
    if method == "bayesiana":
        return optuna.samplers.TPESampler(n_startup_trials=STARTUP, seed=seed)
    raise ValueError("Método de búsqueda no válido")


def suggest(trial, cfg: dict, y_std: float) -> dict:
    """Candidato {scaler, kernel, params} del espacio de la sección 5.2 del plan."""
    scalers = cfg["scalers"]
    scaler = trial.suggest_categorical("escalador", scalers) if len(scalers) > 1 else scalers[0]
    if cfg["algorithm"] == "mlp":
        layers = trial.suggest_int("capas", 1, 2)
        units = [trial.suggest_int("neuronas_1", 8, 128, log=True)]
        if layers == 2:
            units.append(trial.suggest_int("neuronas_2", 8, 128, log=True))
        p = {"hidden": ",".join(map(str, units)), "activation": trial.suggest_categorical("activacion", ["relu", "tanh"]),
             "solver": trial.suggest_categorical("optimizador", ["lbfgs", "adam"]),
             "alpha": trial.suggest_float("alpha", 1e-6, 10, log=True), "max_iter": MLP_MAX_ITER, "seed": cfg["seed"]}
        if p["solver"] == "adam":
            p["learning_rate_init"] = trial.suggest_float("tasa", 1e-4, 1e-1, log=True)
            p["batch_size"], p["early_stopping"] = 32, False
        return {"scaler": scaler, "kernel": MLP, "params": p}

    kernels = cfg["kernels"]
    kernel = trial.suggest_categorical("kernel", kernels) if len(kernels) > 1 else kernels[0]
    p = {"C": trial.suggest_float("C", *C_RANGE, log=True)}
    if cfg["task"] == TASK_REG:
        p["epsilon"] = trial.suggest_float("epsilon", *EPS_RANGE, log=True) * y_std
    elif cfg.get("class_weight"):
        p["class_weight"] = cfg["class_weight"]
    if kernel.startswith(COMPOSITE):
        tree, values = cfg["specs"][kernel], {}
        for t in tunables(tree):
            name = f"{t['key']}" if len(cfg["specs"]) == 1 else f"{kernel}:{t['key']}"
            values[t["key"]] = (trial.suggest_float(name, *gamma_range(t["kernel"]), log=True) if t["kind"] == "gamma"
                                else trial.suggest_float(name, 0.0, 1.0))
        weights = [v for k, v in values.items() if k.startswith("peso")]
        if weights and max(weights) == 0:
            values = {k: (1.0 if k.startswith("peso") else v) for k, v in values.items()}
        p["kernel_spec"] = with_values(tree, values)
        if cfg.get("spec_meta", {}).get(kernel):
            p["kernel_name"] = cfg["spec_meta"][kernel]
        return {"scaler": scaler, "kernel": COMPOSITE, "params": p}
    usage = PARAM_USAGE[kernel]
    suffix = f" ({kernel})" if len(kernels) > 1 else ""
    if "gamma" in usage:
        p["gamma"] = trial.suggest_float(f"gamma{suffix}", *gamma_range(kernel), log=True)
    if "coef0" in usage:
        p["coef0"] = (trial.suggest_float(f"coef0{suffix}", *COEF0_RQ, log=True) if kernel == "rquadratic" else
                      trial.suggest_float(f"coef0{suffix}", 0.0, 2.0))
    if "degree" in usage:
        p["degree"] = trial.suggest_int(f"grado{suffix}", 1, 2 if kernel == "mrbf" else 4)
    return {"scaler": scaler, "kernel": kernel, "params": p}


def evaluate(cand: dict, X, y, folds, task: str, scoring: str, fit_params: dict | None = None) -> dict:
    """Validación cruzada de un candidato con pliegues fijos. Lanza ValueError si algún pliegue no se puede ajustar."""
    rows = []
    for f in np.unique(folds):
        te = folds == f
        pipe = make_pipeline(cand["scaler"], cand["kernel"], task, **cand["params"], **(fit_params or {}))
        pipe.fit(X[~te], y[~te])
        pred = pipe.predict(X[te])
        if task == TASK_REG:
            rows.append((float(np.sqrt(np.mean((y[te] - pred) ** 2))),
                         float(r2_score(y[te], pred)) if te.sum() > 1 else float("nan")))
        else:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                fn = {"accuracy": accuracy_score, "balanced_accuracy": balanced_accuracy_score}.get(scoring)
                rows.append((float(fn(y[te], pred)) if fn else
                             float(f1_score(y[te], pred, average="macro", zero_division=0)),))
    a = np.array(rows)
    if not np.isfinite(a[:, 0]).all():
        raise ValueError("métrica no finita")
    out = {"media": float(a[:, 0].mean()), "sd": float(a[:, 0].std())}
    if task == TASK_REG:
        out.update(r2=float(np.nanmean(a[:, 1])), r2_sd=float(np.nanstd(a[:, 1])))
    return out


def _key(cand: dict) -> str:
    def rnd(v):
        if isinstance(v, float):
            return float(f"{v:.6g}")
        if isinstance(v, dict):
            return {k: rnd(x) for k, x in v.items()}
        if isinstance(v, list):
            return [rnd(x) for x in v]
        return v
    return json.dumps(rnd(cand), sort_keys=True)


def run_study(method: str, seed: int, X, y, folds, cfg: dict, cache: dict, on_trial: Callable, should_cancel: Callable,
              deadline: float | None = None) -> dict:
    """Un estudio. `cache` comparte las evaluaciones repetidas; cuentan igual en el presupuesto del método."""
    import optuna

    optuna.logging.set_verbosity(optuna.logging.ERROR)
    reg = cfg["task"] == TASK_REG
    y_std = (float(np.std(y)) or 1.0) if reg else 1.0
    penalty = 10.0 * y_std if reg else 0.0
    fit_params = {} if cfg["algorithm"] == "mlp" else {"max_iter": SVM_MAX_ITER}
    trials: list[dict] = []

    def objective(trial):
        if should_cancel():
            raise SearchCancelled("Búsqueda cancelada")
        cand = suggest(trial, cfg, y_std)
        k, t0, repeated = _key(cand), time.perf_counter(), False
        if k in cache:
            res, repeated = cache[k], True
        else:
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    res = evaluate(cand, X, y, folds, cfg["task"], cfg["scoring"], fit_params)
            except (ValueError, FloatingPointError) as exc:
                res = {"media": None, "error": str(exc)[:200]}
            cache[k] = res
        value = res["media"] if res["media"] is not None else penalty
        if reg:
            value = min(value, penalty)           # un candidato que diverge no debe deformar la importancia ni la escala
        trials.append({"n": trial.number + 1, "valor": res["media"], "sd": res.get("sd"), "r2": res.get("r2"),
                       "r2_sd": res.get("r2_sd"), "params": {a: _plain(b) for a, b in trial.params.items()}, "cand": cand,
                       "repetida": repeated, "segundos": round(time.perf_counter() - t0, 3), "error": res.get("error")})
        return value

    study = optuna.create_study(direction="minimize" if reg else "maximize", sampler=make_sampler(method, seed))

    def after(st, _trial):
        on_trial(method, seed, trials[-1])
        if deadline is not None and time.monotonic() > deadline:
            st.stop()

    study.optimize(objective, n_trials=cfg["n_trials"], callbacks=[after], gc_after_trial=False)
    good = [t for t in trials if t["valor"] is not None]
    best = (min if reg else max)(good, key=lambda t: t["valor"]) if good else None
    curve, cur = [], None
    for t in trials:
        if t["valor"] is not None and (cur is None or (t["valor"] < cur if reg else t["valor"] > cur)):
            cur = t["valor"]
        curve.append(cur)
    return {"metodo": method, "semilla": seed, "trials": trials, "mejor": best, "curva": curve,
            "importancia": _importance(study), "segundos": round(sum(t["segundos"] for t in trials), 2),
            "repetidas": sum(t["repetida"] for t in trials), "fallidas": sum(t["valor"] is None for t in trials)}


def _importance(study) -> dict | None:
    """fANOVA sobre los parámetros comunes a todas las evaluaciones (los condicionales no se pueden comparar)."""
    import optuna

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            imp = optuna.importance.get_param_importances(
                study, evaluator=optuna.importance.FanovaImportanceEvaluator(n_trees=32, seed=2025))
        return {k: round(float(v), 4) for k, v in imp.items() if math.isfinite(v)} or None
    except Exception:
        return None


def _plain(v):
    return v.item() if hasattr(v, "item") else v


def run_tuning(X, y, folds, cfg: dict, progress_cb: Callable | None = None, should_cancel: Callable = lambda: False) -> dict:
    """Corre los métodos elegidos, cada uno con las mismas semillas, y elige la mejor evaluación de todas."""
    X, y, folds = np.asarray(X, float), np.asarray(y), np.asarray(folds)
    if cfg["algorithm"] == "svm" and any(k.startswith(COMPOSITE) for k in cfg["kernels"]):
        for k, t in cfg["specs"].items():
            if not any(True for _ in iter_leaves(t)):
                raise ValueError(f"El kernel {k} está vacío")
    seeds = [cfg["seed"] + i for i in range(cfg.get("repeats", 1))]
    total = len(cfg["methods"]) * len(seeds) * cfg["n_trials"]
    state, cache, studies = {"done": 0}, {}, []
    reg = cfg["task"] == TASK_REG
    deadline = time.monotonic() + cfg["max_minutes"] * 60 if cfg.get("max_minutes") else None

    def on_trial(method, seed, t):
        state["done"] += 1
        if progress_cb:
            val = "falló" if t["valor"] is None else f"{t['valor']:.4g}"
            progress_cb(state["done"], total, f"{METHODS[method]} · semilla {seed} · {t['n']}/{cfg['n_trials']}: {val}")

    for s in seeds:                 # por semilla y no por método: si se agota el tiempo, los métodos quedan parejos
        for m in cfg["methods"]:
            if deadline is not None and time.monotonic() > deadline and studies:
                break
            studies.append(run_study(m, s, X, y, folds, cfg, cache, on_trial, should_cancel, deadline))
    good = [s for s in studies if s["mejor"]]
    if not good:
        raise ValueError("Ninguna combinación se pudo evaluar: " + (studies[0]["trials"][0].get("error") or "sin detalle"))
    winner = (min if reg else max)(good, key=lambda s: s["mejor"]["valor"])
    summary = []
    for m in cfg["methods"]:
        own = [s for s in good if s["metodo"] == m]
        if own:
            v = np.array([s["mejor"]["valor"] for s in own])
            summary.append({"metodo": m, "etiqueta": METHODS[m], "corridas": len(own), "mejor": float(v.min() if reg else v.max()),
                            "media": float(v.mean()), "sd": float(v.std(ddof=1)) if len(v) > 1 else None,
                            "evaluaciones": int(sum(len(s["trials"]) for s in own)),
                            "segundos": round(sum(s["segundos"] for s in own), 1)})
    return {"estudios": studies, "resumen": summary, "ganador": {"metodo": winner["metodo"], "semilla": winner["semilla"],
                                                                  **winner["mejor"]},
            "incompleta": state["done"] < total}


def make_folds(scheme: str, k: int, seed: int, y, task: str, xy=None, block_m: float = 20_000.0) -> np.ndarray:
    """Pliegues por bloques espaciales (necesita coordenadas) o al azar; al azar se estratifica en clasificación."""
    from ..validation.spatial import folds_random, folds_spatial

    if scheme == "espacial":
        if xy is None:
            raise ValueError("La validación por bloques necesita las coordenadas de los datos: use la aleatoria")
        return folds_spatial(xy[:, 0], xy[:, 1], block_m, k, seed)
    if task == TASK_CLF:
        from sklearn.model_selection import StratifiedKFold

        counts = np.bincount(np.asarray(y, int))
        k = max(2, min(k, int(counts[counts > 0].min())))
        out = np.zeros(len(y), int)
        for i, (_, te) in enumerate(StratifiedKFold(k, shuffle=True, random_state=seed).split(np.zeros(len(y)), y)):
            out[te] = i
        return out
    return folds_random(len(y), k, seed)
