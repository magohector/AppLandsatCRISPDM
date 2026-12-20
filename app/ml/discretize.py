"""Discretización del objetivo continuo en clases ordinales (targeter + KBinsDiscretizer)."""
from __future__ import annotations

import warnings
from dataclasses import dataclass, field

import numpy as np
from sklearn.preprocessing import KBinsDiscretizer

STRATEGIES = ("equal", "kmeans", "quantile", "uniform")
MIN_CLASSES, MAX_CLASSES = 2, 10
MIN_PER_CLASS = 5


@dataclass
class Discretization:
    labels_idx: np.ndarray
    edges: list
    counts: list
    mids: list
    labels_txt: list
    n_requested: int
    n_effective: int
    strategy: str
    warnings: list = field(default_factory=list)

    def to_dict(self) -> dict:
        n = int(sum(self.counts))
        return {"strategy": self.strategy, "n_requested": self.n_requested, "n_effective": self.n_effective,
                "edges": self.edges, "counts": self.counts, "mids": self.mids, "labels": self.labels_txt,
                "percents": [round(100.0 * c / n, 2) if n else 0.0 for c in self.counts],
                "warnings": list(self.warnings)}


def format_interval(lo: float, hi: float, units: str = "", decimals: int = 1) -> str:
    return f"{lo:.{decimals}f}–{hi:.{decimals}f} {units}".strip()


def apply_edges(values, edges) -> np.ndarray:
    """Clase de cada valor: [e_i, e_i+1), el máximo y todo lo superior en la última; NaN -> -1."""
    v = np.asarray(values, dtype=np.float64)
    out = np.digitize(v, np.asarray(edges, dtype=np.float64)[1:-1]).astype(np.int64)
    out[~np.isfinite(v)] = -1
    return out


def class_mids(edges) -> np.ndarray:
    e = np.asarray(edges, dtype=np.float64)
    return (e[:-1] + e[1:]) / 2.0


def discretize(y, n_classes: int = 4, strategy: str = "equal", units: str = "") -> Discretization:
    y = np.asarray(y, dtype=np.float64).ravel()
    if strategy not in STRATEGIES:
        raise ValueError(f"Estrategia de discretización desconocida: {strategy}")
    if not MIN_CLASSES <= int(n_classes) <= MAX_CLASSES:
        raise ValueError(f"El número de clases debe estar entre {MIN_CLASSES} y {MAX_CLASSES}")
    if not np.all(np.isfinite(y)):
        raise ValueError("El objetivo contiene valores no finitos")
    n_classes = int(n_classes)
    if float(y.max()) == float(y.min()):
        raise ValueError("El objetivo es constante: no se puede discretizar")
    warns: list[str] = []
    if strategy == "equal":                      # equivale a la función targeter del notebook
        edges = np.linspace(y.min(), y.max(), n_classes + 1)
    else:
        kw = {"subsample": None} if strategy == "kmeans" else (
            {"quantile_method": "linear"} if strategy == "quantile" else {})
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            kb = KBinsDiscretizer(n_bins=n_classes, encode="ordinal", strategy=strategy, **kw)
            kb.fit(y.reshape(-1, 1))
        edges = np.asarray(kb.bin_edges_[0], dtype=np.float64)
        if len(edges) - 1 < n_classes:
            warns.append(f"Se pidieron {n_classes} clases pero solo hay {len(edges) - 1} "
                         "(intervalos de anchura casi nula descartados)")
    k = len(edges) - 1
    if k < MIN_CLASSES:
        raise ValueError("La discretización produjo menos de 2 clases; use otra estrategia o menos clases")
    idx = apply_edges(y, edges)
    counts = np.bincount(idx, minlength=k).astype(int)
    decimals = 1 if float(np.min(np.diff(edges))) >= 0.5 else 3
    labels = [format_interval(edges[i], edges[i + 1], units, decimals) for i in range(k)]
    for i, c in enumerate(counts):
        if c == 0:
            warns.append(f"La clase {i + 1} ({labels[i]}) no tiene muestras")
        elif c < MIN_PER_CLASS:
            warns.append(f"La clase {i + 1} ({labels[i]}) tiene solo {c} muestras (< {MIN_PER_CLASS}): "
                         "la validación cruzada puede ser inestable")
    return Discretization(labels_idx=idx, edges=[float(e) for e in edges], counts=[int(c) for c in counts],
                          mids=[float(m) for m in class_mids(edges)], labels_txt=labels,
                          n_requested=n_classes, n_effective=k, strategy=strategy, warnings=warns)
