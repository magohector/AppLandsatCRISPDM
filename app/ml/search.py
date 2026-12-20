"""Búsqueda aleatoria de hiperparámetros (rejillas del notebook) e importación de resultados previos."""
from __future__ import annotations

import ast
import re
import time
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd
import warnings

from sklearn.model_selection import ParameterSampler, StratifiedKFold, cross_val_score

from ..constants import TASK_CLF, TASK_REG
from .kernels import canonical_name
from .metrics import basic_clf_scores, regression_metrics
from .prepare import NEEDS_NONNEG, make_pipeline, make_scaler

SCALER_LABELS = {"standard": "SScaler", "minmax": "MMScaler", "normalizer": "NMScaler"}
SCALER_FROM_LABEL = {v: k for k, v in SCALER_LABELS.items()}
SCORINGS_CLF = ("accuracy", "balanced_accuracy", "f1_macro")

_C_RANGE = np.logspace(0, 5, 10).tolist()
_G_RANGE = np.logspace(-4, 4, 20).tolist()

DEFAULT_GRIDS: dict[str, dict[str, list]] = {
    "rquadratic": {"svr__kernel": ["rquadratic"], "svr__C": _C_RANGE,
                   "svr__coef0": _G_RANGE, "svr__gamma": ["auto"]},
    "rbf": {"svr__kernel": ["rbf"], "svr__C": _C_RANGE, "svr__gamma": _G_RANGE},
    "truncated": {"svr__kernel": ["truncated"], "svr__C": _C_RANGE, "svr__gamma": _G_RANGE},
    "canberra": {"svr__kernel": ["canberra"], "svr__C": _C_RANGE, "svr__gamma": _G_RANGE},
    "radial_basic": {"svr__kernel": ["radial_basic"], "svr__C": _C_RANGE, "svr__gamma": _G_RANGE},
    "triangle": {"svr__kernel": ["triangle"], "svr__C": _C_RANGE, "svr__gamma": _G_RANGE},
    "hyperbolic": {"svr__kernel": ["hyperbolic"], "svr__C": _C_RANGE, "svr__gamma": _G_RANGE},
}


DEFAULT_CLF_GRIDS: dict[str, dict[str, list]] = {       # rejillas del notebook (+ linear, poly, mrbf)
    "linear":       {"svc__kernel": ["linear"], "svc__C": _C_RANGE},
    "poly":         {"svc__kernel": ["poly"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE, "svc__degree": [2, 3]},
    "rbf":          {"svc__kernel": ["rbf"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE},
    "mrbf":         {"svc__kernel": ["mrbf"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE, "svc__degree": [1, 2, 3]},
    "hyperbolic":   {"svc__kernel": ["hyperbolic"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE},
    "triangle":     {"svc__kernel": ["triangle"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE},
    "radial_basic": {"svc__kernel": ["radial_basic"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE},
    "rquadratic":   {"svc__kernel": ["rquadratic"], "svc__C": _C_RANGE, "svc__coef0": _G_RANGE, "svc__gamma": ["auto"]},
    "canberra":     {"svc__kernel": ["canberra"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE},
    "truncated":    {"svc__kernel": ["truncated"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE},
    "chisq":        {"svc__kernel": ["chisq"], "svc__C": _C_RANGE},
    "chi2":         {"svc__kernel": ["chi2"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE},
    "laplacian":    {"svc__kernel": ["laplacian"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE},
    "sigmoid":      {"svc__kernel": ["sigmoid"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE},
    "cosine":       {"svc__kernel": ["cosine"], "svc__C": _C_RANGE},
}


class SearchCancelled(Exception):
    """La búsqueda fue cancelada por el usuario."""


def _py(value):
    if isinstance(value, (np.floating, float)):
        return float(value)
    if isinstance(value, (np.integer, int)) and not isinstance(value, bool):
        return int(value)
    return value


def _clean_params(params: dict, step: str = "svr") -> dict:
    prefix = f"{step}__"
    return {k[len(prefix):]: _py(v) for k, v in params.items()
            if k.startswith(prefix) and k != f"{step}__kernel"}


def _pair_valid(scaler_name: str, kernel: str, X_train: np.ndarray) -> tuple[bool, str]:
    if kernel not in NEEDS_NONNEG:
        return True, ""
    scaler = make_scaler(scaler_name)
    Xt = X_train if scaler is None else scaler.fit_transform(X_train)
    if np.nanmin(Xt) < 0:
        label = SCALER_LABELS.get(scaler_name, scaler_name)
        return False, f"{label} con {kernel} produce datos negativos"
    return True, ""


def run_random_search(X_train, y_train, X_test, y_test, scalers: list[str], kernels: list[str],
                      n_iter: int = 10, cv: int = 5, random_state: int = 2025,
                      grids: dict | None = None,
                      progress_cb: Callable[[int, int, str], None] | None = None,
                      should_cancel: Callable[[], bool] | None = None,
                      task: str = TASK_REG, scoring: str | None = None,
                      fixed_params: dict | None = None) -> list[dict]:
    """Búsqueda aleatoria por candidato con progreso y cancelación.

    Por cada par (escalador, kernel): muestrea n_iter candidatos, valida con CV,
    reajusta el mejor en train y evalúa en test.
    """
    clf = task == TASK_CLF
    step = "svc" if clf else "svr"
    grids = grids or (DEFAULT_CLF_GRIDS if clf else DEFAULT_GRIDS)
    scoring = scoring or ("accuracy" if clf else "r2")
    if clf and scoring not in SCORINGS_CLF:
        raise ValueError("Métrica de validación no válida")
    X_train = np.asarray(X_train, dtype=np.float64)
    X_test = np.asarray(X_test, dtype=np.float64)
    if clf:
        y_train = np.asarray(y_train).astype(int)
        y_test = np.asarray(y_test).astype(int)
    else:
        y_train = np.asarray(y_train, dtype=np.float64)
        y_test = np.asarray(y_test, dtype=np.float64)

    pairs: list[tuple[str, str]] = []
    messages: list[str] = []
    for scaler_name in scalers:
        for kernel in kernels:
            kc = canonical_name(kernel)
            if kc not in grids:
                messages.append(f"Sin rejilla para {kc}")
                continue
            if not clf:
                ok, why = _pair_valid(scaler_name, kc, X_train)
                if not ok:
                    messages.append(f"Omitido: {why}")
                    continue
            pairs.append((scaler_name, kc))

    # Candidatos de todos los pares antes del bucle: rejillas pequeñas dan menos de n_iter (H8).
    plans = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for scaler_name, kc in pairs:
            plans.append((scaler_name, kc, list(ParameterSampler(grids[kc], n_iter=n_iter,
                                                                  random_state=random_state))))
    total = sum(len(cands) for *_, cands in plans)
    if total == 0:
        raise ValueError("Ninguna combinación válida de escalador y kernel")
    if progress_cb:
        progress_cb(0, total, "; ".join(messages) or "Iniciando búsqueda")

    if clf:
        counts = np.bincount(y_train)
        cv_eff = max(2, min(int(cv), int(counts[counts > 0].min())))
        splitter = StratifiedKFold(n_splits=cv_eff)
        cv_arg = splitter
        cv_scoring = scoring
    else:
        cv_arg = cv
        cv_scoring = "r2"

    results: list[dict] = []
    done = 0
    for scaler_name, kc, candidates in plans:
        cv_results: list[dict] = []
        best = None
        label = SCALER_LABELS.get(scaler_name, scaler_name)
        for cand in candidates:
            if should_cancel and should_cancel():
                raise SearchCancelled("Búsqueda cancelada")
            pipe = make_pipeline(scaler_name, kc, task, **(fixed_params or {})).set_params(**cand)
            # error_score=nan: un fold que falla (p. ej. chi con valores negativos) no detiene la búsqueda
            scores = cross_val_score(pipe, X_train, y_train, cv=cv_arg, scoring=cv_scoring,
                                     n_jobs=1, error_score=np.nan)
            finite = scores[np.isfinite(scores)]
            valid = finite.size == scores.size
            mean = float(np.mean(finite)) if finite.size else float("nan")
            std = float(np.std(finite)) if finite.size else float("nan")
            cv_results.append({"params": _clean_params(cand, step),
                               "mean": mean if valid else None, "std": std if valid else None})
            if valid and (best is None or mean > best[0]):
                best = (mean, std, cand)
            done += 1
            if progress_cb:
                progress_cb(done, total, f"{label} · {kc}: {done}/{total}")

        if best is None:
            if progress_cb:
                progress_cb(done, total, f"Omitido: {label} · {kc} sin candidatos válidos")
            continue
        best_mean, best_std, best_cand = best
        final = make_pipeline(scaler_name, kc, task, **(fixed_params or {})).set_params(**best_cand)
        t0 = time.perf_counter()
        final.fit(X_train, y_train)
        fit_seconds = time.perf_counter() - t0
        try:
            if clf:
                metrics = basic_clf_scores(y_test, final.predict(X_test))
            else:
                metrics = regression_metrics(y_test, final.predict(X_test))
        except ValueError as exc:
            if progress_cb:
                progress_cb(done, total, f"Omitido en test: {label} · {kc} ({exc})")
            continue
        base = {
            "scaler_name": scaler_name,
            "kernel": kc,
            "params": _clean_params(best_cand, step),
            "cv_mean": best_mean,
            "cv_std": best_std,
        }
        results.append({**base, **metrics, "fit_seconds": float(fit_seconds), "cv_results": cv_results})
    return results


_NP_CALL = re.compile(r"np\.(?:float|int)\d*\((.*?)\)")


def parse_best_param(text) -> dict:
    """Parser seguro de best_param (p. ej. con np.float64(...)). Nunca usa eval."""
    s = _NP_CALL.sub(r"\1", str(text))
    value = ast.literal_eval(s)
    if not isinstance(value, dict):
        raise ValueError("best_param no es un diccionario")
    return value


def import_search_csv(path_or_df) -> list[dict]:
    """Lee regresor_search.csv o clasificador (equal.csv, …) del notebook. Devuelve una dict por fila."""
    if isinstance(path_or_df, pd.DataFrame):
        df = path_or_df
    else:
        df = pd.read_csv(Path(path_or_df))
    df = df.loc[:, ~df.columns.astype(str).str.startswith("Unnamed")]
    rows: list[dict] = []
    for rec in df.to_dict("records"):
        label = str(rec["Scaler"]).strip()
        if label not in SCALER_FROM_LABEL:
            raise ValueError(f"Escalador desconocido en el CSV: {label}")
        bp = parse_best_param(rec["best_param"])
        step = "svc" if "svc__" in str(rec["best_param"]) else "svr"
        kernel = canonical_name(bp.get(f"{step}__kernel", rec["kernel"]))
        params = _clean_params(bp, step)
        row = {
            "scaler_name": SCALER_FROM_LABEL[label],
            "kernel": kernel,
            "params": params,
            "cv_mean": float(rec["mean_test_score"]),
            "cv_std": float(rec["std_test_score"]),
            "task_type": TASK_CLF if step == "svc" else TASK_REG,
        }
        if step == "svc":
            row["accuracy"] = float(rec["score"])
        else:
            row["r2"] = float(rec["score"])
        rows.append(row)
    return rows
