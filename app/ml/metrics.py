"""Métricas de regresión y de clasificación (informe, matriz, ROC y PR)."""
from __future__ import annotations

import warnings

import numpy as np
from sklearn.metrics import (accuracy_score, average_precision_score, balanced_accuracy_score,
                             classification_report, confusion_matrix, f1_score, precision_recall_curve,
                             precision_score, recall_score, roc_auc_score, roc_curve,
                             mean_absolute_error, mean_squared_error, median_absolute_error, r2_score)


def regression_metrics(y_true, y_pred) -> dict:
    yt = np.asarray(y_true, dtype=np.float64).ravel()
    yp = np.asarray(y_pred, dtype=np.float64).ravel()
    return {
        "r2": float(r2_score(yt, yp)),
        "mae": float(mean_absolute_error(yt, yp)),
        "rmse": float(np.sqrt(mean_squared_error(yt, yp))),
        "medae": float(median_absolute_error(yt, yp)),
    }


MAX_CURVE_POINTS = 200
MACRO_GRID = 101


def _thin(a, b, max_points=MAX_CURVE_POINTS):
    n = len(a)
    if n <= max_points:
        return a, b
    idx = np.unique(np.linspace(0, n - 1, max_points).round().astype(int))
    return a[idx], b[idx]


def full_scores(scores, model_classes, n_classes: int, fill: float | None = None) -> np.ndarray:
    """Lleva la salida del modelo (columnas = model_classes) a (n, n_classes); binario 1-D -> [-s, s].
    Las clases ausentes del entrenamiento reciben `fill` (por defecto min-1; use 0.0 con probabilidades)."""
    s = np.asarray(scores, dtype=np.float64)
    if s.ndim == 1:
        s = np.column_stack([-s, s])
    if fill is None:
        fill = float(s.min()) - 1.0 if s.size else -1.0
    out = np.full((s.shape[0], int(n_classes)), fill, dtype=np.float64)
    for j, c in enumerate(model_classes):
        out[:, int(c)] = s[:, j]
    return out


def basic_clf_scores(y_true, y_pred) -> dict:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return {"accuracy": float(accuracy_score(y_true, y_pred)),
                "balanced_accuracy": float(balanced_accuracy_score(y_true, y_pred)),
                "f1_macro": float(f1_score(y_true, y_pred, average="macro", zero_division=0)),
                "f1_weighted": float(f1_score(y_true, y_pred, average="weighted", zero_division=0))}


def classification_metrics(y_true, y_pred, scores=None, n_classes: int | None = None,
                           labels_txt: list[str] | None = None) -> dict:
    yt = np.asarray(y_true, dtype=np.int64).ravel()
    yp = np.asarray(y_pred, dtype=np.int64).ravel()
    k = int(n_classes if n_classes is not None else max(yt.max(), yp.max()) + 1)
    labels = list(labels_txt) if labels_txt else [f"Clase {i + 1}" for i in range(k)]
    idx = list(range(k))
    warns: list[str] = []
    support = np.bincount(yt, minlength=k)
    for i in idx:
        if support[i] == 0:
            warns.append(f"La clase {i + 1} ({labels[i]}) no tiene muestras en el conjunto evaluado")
    out = {"n_samples": int(len(yt)), "n_classes": k, **basic_clf_scores(yt, yp)}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        out["precision_macro"] = float(precision_score(yt, yp, labels=idx, average="macro", zero_division=0))
        out["recall_macro"] = float(recall_score(yt, yp, labels=idx, average="macro", zero_division=0))
        rep = classification_report(yt, yp, labels=idx, output_dict=True, zero_division=0)
    trio = (("precision", "precision"), ("recall", "recall"), ("f1", "f1-score"))
    out["report"] = {
        "classes": [{"index": i, "label": labels[i], "precision": float(rep[str(i)]["precision"]),
                     "recall": float(rep[str(i)]["recall"]), "f1": float(rep[str(i)]["f1-score"]),
                     "support": int(rep[str(i)]["support"])} for i in idx],
        "macro avg": {m: float(rep["macro avg"][s]) for m, s in trio} | {"support": int(rep["macro avg"]["support"])},
        "weighted avg": {m: float(rep["weighted avg"][s]) for m, s in trio} | {"support": int(rep["weighted avg"]["support"])},
        "accuracy": float(rep["accuracy"]),
    }
    cm = confusion_matrix(yt, yp, labels=idx)
    rows = cm.sum(axis=1, keepdims=True)
    norm = np.divide(cm, rows, out=np.zeros(cm.shape, dtype=np.float64), where=rows > 0)
    out["confusion"] = {"labels": labels, "matrix": cm.astype(int).tolist(), "normalized": np.round(norm, 6).tolist()}

    out["roc"] = out["pr"] = None
    out["roc_auc_macro"] = out["pr_auc_macro"] = None
    present = [i for i in idx if 0 < support[i] < len(yt)]
    if scores is not None and present and len(set(yt.tolist())) >= 2:
        sc = np.asarray(scores, dtype=np.float64)
        roc_cls, pr_cls, aucs, aps, tprs = [], [], [], [], []
        grid = np.linspace(0.0, 1.0, MACRO_GRID)
        for i in idx:
            if i not in present:
                roc_cls.append({"index": i, "label": labels[i], "auc": None, "fpr": [], "tpr": []})
                pr_cls.append({"index": i, "label": labels[i], "ap": None, "recall": [], "precision": [],
                               "prevalence": float(support[i] / len(yt))})
                continue
            yb = (yt == i).astype(int)
            fpr, tpr, _ = roc_curve(yb, sc[:, i])
            auc = float(roc_auc_score(yb, sc[:, i]))
            pre, rec, _ = precision_recall_curve(yb, sc[:, i])
            ap = float(average_precision_score(yb, sc[:, i]))
            aucs.append(auc); aps.append(ap); tprs.append(np.interp(grid, fpr, tpr))
            f2, t2 = _thin(fpr, tpr)
            order = np.argsort(rec, kind="stable")
            r2, p2 = _thin(rec[order], pre[order])
            roc_cls.append({"index": i, "label": labels[i], "auc": auc,
                            "fpr": np.round(f2, 5).tolist(), "tpr": np.round(t2, 5).tolist()})
            pr_cls.append({"index": i, "label": labels[i], "ap": ap, "recall": np.round(r2, 5).tolist(),
                           "precision": np.round(p2, 5).tolist(), "prevalence": float(support[i] / len(yt))})
        out["roc_auc_macro"] = float(np.mean(aucs))
        out["pr_auc_macro"] = float(np.mean(aps))
        out["roc"] = {"classes": roc_cls, "macro": {"auc": out["roc_auc_macro"], "fpr": grid.tolist(),
                                                    "tpr": np.round(np.mean(tprs, axis=0), 5).tolist()}}
        out["pr"] = {"classes": pr_cls, "macro_ap": out["pr_auc_macro"]}
    else:
        warns.append("No se calcularon las curvas ROC/PR: se necesitan al menos dos clases en el conjunto evaluado")
    out["warnings"] = warns
    return out

