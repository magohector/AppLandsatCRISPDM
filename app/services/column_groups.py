"""Grupos de columnas (reflectancia, térmica, otras, coordenadas, objetivo): detección, validación y carga."""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

GROUP_KEYS = ("coordenadas", "reflectancia", "termica", "otras", "objetivo")
GROUP_LABELS = {"coordenadas": "Coordenadas", "reflectancia": "Reflectancia (0–1)", "termica": "Térmica",
                "otras": "Otras", "objetivo": "Objetivo"}
THERMAL_NAME = re.compile(r"^(b(and)?_?(10|11)|tir\d*|therm\w*|lst\w*|bt\w*|temp\w*|temperatura\w*)$", re.I)
REFLECT_NAME = re.compile(r"^b(and)?_?\d+$", re.I)
REFLECT_RANGE = (-0.01, 1.01)   # >= 99 % de los valores dentro


def detect_groups(df: pd.DataFrame, x_col: str, y_col: str, target_col: str | None) -> dict:
    """-> {"groups": {col: clave}, "warnings": [str], "ranges": {col: [min, max]}}   (solo columnas numéricas)"""
    groups: dict[str, str] = {}
    warns: list[str] = []
    ranges: dict[str, list[float]] = {}
    numeric = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
    for c in numeric:
        vals = df[c].to_numpy(dtype=np.float64)
        fin = vals[np.isfinite(vals)]
        if fin.size:
            ranges[c] = [round(float(fin.min()), 6), round(float(fin.max()), 6)]
    for c in numeric:
        if c in (x_col, y_col):
            groups[c] = "coordenadas"
            continue
        if target_col is not None and c == target_col:
            groups[c] = "objetivo"
            continue
        if THERMAL_NAME.match(str(c)):
            groups[c] = "termica"
            continue
        if REFLECT_NAME.match(str(c)):
            vals = df[c].to_numpy(dtype=np.float64)
            fin = vals[np.isfinite(vals)]
            inside = fin.size > 0 and float(np.mean((fin >= REFLECT_RANGE[0]) & (fin <= REFLECT_RANGE[1]))) >= 0.99
            if inside or fin.size == 0:
                groups[c] = "reflectancia"
            else:
                groups[c] = "termica"
                mn, mx, mean = float(fin.min()), float(fin.max()), float(fin.mean())
                sufijo = " (temperatura de brillo, K)" if 200 <= mean <= 400 else ""
                warns.append(f"{c}: valores {mn:.1f}–{mx:.1f} fuera de [0, 1]; parece térmica{sufijo}")
            continue
        groups[c] = "otras"
    return {"groups": groups, "warnings": warns, "ranges": ranges}


def validate_groups(payload: dict | None, df_columns, x_col: str, y_col: str, target_col: str | None,
                    detected: dict) -> dict:
    """Normaliza lo enviado por la UI: clave desconocida -> ValueError('Grupo no válido: <g>').
    Fuerza x_col/y_col='coordenadas' y target_col='objetivo'. Columnas sin grupo enviado usan `detected`.
    Devuelve {col: clave} con las claves ya renombradas al CSV 3857 (x_col->'x', y_col->'y')."""
    cols = {str(c) for c in df_columns}
    assigned: dict[str, str] = {}
    for key, value in (payload or {}).items():
        if isinstance(value, (list, tuple)):          # formato {grupo: [columnas]}
            group, members = str(key), [str(c) for c in value]
        else:                                          # formato {columna: grupo}
            group, members = str(value), [str(key)]
        if group not in GROUP_KEYS:
            raise ValueError(f"Grupo no válido: {group}")
        for col in members:
            if col not in cols:
                continue
            if col in assigned and assigned[col] != group:
                raise ValueError(f"La variable '{col}' está en dos grupos")
            assigned[col] = group
    for col, group in assigned.items():
        if target_col is not None and col == target_col and group != "objetivo":
            raise ValueError("El objetivo no puede ser una variable predictora")
    result: dict[str, str] = {}
    for col, group in detected.get("groups", {}).items():
        result[col] = group
    for col, group in assigned.items():
        result[col] = group
    result[x_col] = "coordenadas"
    result[y_col] = "coordenadas"
    if target_col is not None:
        result[target_col] = "objetivo"
    out: dict[str, str] = {}
    for col, group in result.items():
        name = "x" if col == x_col else ("y" if col == y_col else col)
        out[name] = group
    return out


def _to_csv_names(groups: dict, x_col: str, y_col: str) -> dict:
    """Traduce las claves de un mapeo (nombres originales) a las del CSV 3857."""
    out = {}
    for col, g in groups.items():
        name = "x" if col == x_col else ("y" if col == y_col else col)
        out[name] = g
    return out


def load_groups(storage, mapping) -> dict:
    """-> {"groups": {col: clave}, "confirmed": bool, "warnings": [str]}. Si mapping.column_groups existe lo usa;
    si no, lee data/dataset_3857.csv y llama detect_groups(df, 'x', 'y', mapping.target_col)."""
    stored = mapping.column_groups
    if stored:
        return {"groups": stored, "confirmed": bool(mapping.groups_confirmed), "warnings": []}
    df = pd.read_csv(storage.path("data", "dataset_3857.csv"))
    det = detect_groups(df, "x", "y", mapping.target_col)
    return {"groups": det["groups"], "confirmed": False, "warnings": det["warnings"]}


def ordered_groups(groups: dict, cols: list[str]) -> list[dict]:
    """-> [{"key","label","cols":[...]}] en el orden GROUP_KEYS, solo grupos no vacíos; columnas sin grupo -> 'otras'."""
    out = []
    for key in GROUP_KEYS:
        members = [c for c in cols if (groups or {}).get(c, "otras") == key]
        if members:
            out.append({"key": key, "label": GROUP_LABELS[key], "cols": members})
    return out


def current_groups(session, storage, project) -> dict:
    """Grupos del dataset activo ({} si no hay mapeo). Para guardar en ModelRun.feature_ranges_json."""
    from ..services.prep_service import active_dataset

    ds = active_dataset(session, project.id)
    if ds is None or ds.mapping is None:
        return {}
    return load_groups(storage, ds.mapping)["groups"]
