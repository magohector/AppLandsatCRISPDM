"""EDA y datos de gráficos en formato listo para Highcharts (§4.8 de la arquitectura)."""
from __future__ import annotations

import numpy as np
import pandas as pd

MAX_SCATTER = 2000


def numeric_cols(df: pd.DataFrame, cols: list[str]) -> list[str]:
    return [c for c in cols if c in df.columns and pd.api.types.is_numeric_dtype(df[c])]


GROUP_ORDER = ("coordenadas", "reflectancia", "termica", "otras", "objetivo")


def stats(df: pd.DataFrame, cols: list[str], groups: dict | None = None) -> dict:
    cols = numeric_cols(df, cols)
    groups = groups or {}
    desc = df[cols].describe().T
    rows = []
    for c in cols:
        s = desc.loc[c]
        rows.append({
            "col": c,
            "group": groups.get(c, "otras"),
            "count": int(s["count"]),
            "mean": _f(s["mean"]), "std": _f(s["std"]), "min": _f(s["min"]),
            "q25": _f(s["25%"]), "q50": _f(s["50%"]), "q75": _f(s["75%"]), "max": _f(s["max"]),
            "nulls": int(df[c].isna().sum()), "dtype": str(df[c].dtype),
        })
    rows.sort(key=lambda r: GROUP_ORDER.index(r["group"]) if r["group"] in GROUP_ORDER else len(GROUP_ORDER))
    return {"rows": rows, "n_rows": int(len(df)), "n_cols": int(len(cols))}


def histogram(df: pd.DataFrame, col: str, bins: int = 20) -> dict:
    v = df[col].dropna().to_numpy(float)
    counts, edges = np.histogram(v, bins=bins)
    cats = [f"{edges[i]:.4g}–{edges[i + 1]:.4g}" for i in range(len(counts))]
    return {"col": col, "categories": cats, "counts": counts.astype(int).tolist(),
            "bin_edges": [float(e) for e in edges]}


def boxplot(df: pd.DataFrame, cols: list[str]) -> dict:
    cols = numeric_cols(df, cols)
    data, outliers = [], []
    for i, c in enumerate(cols):
        v = df[c].dropna().to_numpy(float)
        if v.size == 0:
            data.append([None] * 5)
            continue
        q1, med, q3 = np.percentile(v, [25, 50, 75])
        iqr = q3 - q1
        lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        inside = v[(v >= lo) & (v <= hi)]
        data.append([float(inside.min()), float(q1), float(med), float(q3), float(inside.max())])
        outliers.extend([i, float(o)] for o in v[(v < lo) | (v > hi)][:500])
    return {"categories": cols, "data": data, "outliers": outliers}


def corr(df: pd.DataFrame, cols: list[str], groups: dict | None = None) -> dict:
    cols = numeric_cols(df, cols)
    groups = groups or {}
    m = df[cols].corr(method="pearson").fillna(0.0)
    data = []
    for i, a in enumerate(cols):
        for j, b in enumerate(cols):
            data.append([j, i, round(float(m.loc[a, b]), 4)])
    return {"labels": cols, "data": data, "label_groups": [groups.get(c, "otras") for c in cols]}


def scatter(df: pd.DataFrame, col: str, target: str) -> dict:
    sub = df[[col, target]].dropna()
    r = float(sub[col].corr(sub[target])) if len(sub) > 2 else None
    if len(sub) > MAX_SCATTER:
        sub = sub.sample(n=MAX_SCATTER, random_state=2025)
    pts = sub.to_numpy(float).tolist()
    return {"col": col, "target": target, "points": pts, "r": r}


def _f(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if not np.isfinite(f) else f
