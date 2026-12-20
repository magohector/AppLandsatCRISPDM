"""Sprint 12: laboratorio de kernels. Compone funciones kernel, comprueba la condición de Mercer y muestra las KKT."""
from __future__ import annotations

import json
import math

import numpy as np
from flask import Blueprint, render_template
from sqlalchemy import select

from ..auth_jwt import current_email
from ..constants import TASK_CLF
from ..extensions import db
from ..ml import kkt, mercer
from ..ml.compose import (CATALOG, GROUP_LABELS, MAX_LEAVES, MAX_OPS_DEPTH, SpecError, formula, gram, iter_leaves,
                          validate_tree)
from ..ml.estimators import PARAM_USAGE
from ..models import KernelSpec
from ..security import admin_required
from ..services import log_action
from ..services.prep_service import active_preparation, class_info, load_prep_arrays
from ._common import fail, get_project, json_body, ok, storage_for

bp = Blueprint("kernels", __name__, url_prefix="/projects/<int:pid>/kernels")
PROJECT_ROWS = 300           # filas del proyecto: suficiente para ver las KKT sin ocupar memoria
HEAT = 60


def specs(pid: int) -> list[KernelSpec]:
    return list(db.session.execute(select(KernelSpec).where(KernelSpec.project_id == pid).order_by(KernelSpec.name))
                .scalars())


def spec_dict(s: KernelSpec) -> dict:
    return {"id": s.id, "name": s.name, "tree": s.tree, "formula": formula(s.tree), "verdict": s.verdict}


@bp.get("")
@admin_required
def page(pid: int):
    project = get_project(pid)
    prep = active_preparation(db.session, pid, project.task_type)
    names = [str(c) for c in prep.feature_cols] if prep is not None else []
    info = class_info(prep) if prep is not None else None
    groups = [(GROUP_LABELS[g], [(k, *CATALOG[k][1:]) for k in CATALOG if CATALOG[k][0] == g]) for g in GROUP_LABELS]
    client = {"kernels": {k: {"group": v[0], "label": v[1], "params": list(PARAM_USAGE[k])} for k, v in CATALOG.items()},
              "groups": GROUP_LABELS, "examples": {k: {"task": t, "label": lb} for k, (t, lb) in kkt.EXAMPLES.items()},
              "project": {"features": names, "task": project.task_type, "classes": info["labels"] if info else []},
              "specs": [spec_dict(s) for s in specs(pid)], "max_leaves": MAX_LEAVES, "max_depth": MAX_OPS_DEPTH}
    return render_template("kernels/kernels.html", project=project, groups=groups, examples=kkt.EXAMPLES,
                           has_prep=prep is not None, client=client, classes=client["project"]["classes"])


def _num(body: dict, key: str, default: float, lo: float, hi: float) -> float:
    v = body.get(key, default)
    v = default if v in (None, "") else v
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{key} debe ser un número") from None
    if not math.isfinite(v) or not lo <= v <= hi:
        raise ValueError(f"{key} debe estar entre {lo:g} y {hi:g}")
    return v


def _data(project, body: dict) -> dict:
    """Datos del análisis en [0, 1]: un ejemplo o una muestra de la preparación activa."""
    name = str(body.get("data") or "seno")
    seed = int(_num(body, "seed", 2025, 0, 2147483647))
    if name in kkt.EXAMPLES:
        X, y, names = kkt.example(name, int(_num(body, "n", 60, 20, 200)), seed)
        return {"X": X, "y": y, "names": names, "task": kkt.EXAMPLES[name][0], "note": None, "name": name}
    if name != "proyecto":
        raise ValueError("Elija unos datos de la lista")
    prep = active_preparation(db.session, project.id, project.task_type)
    if prep is None:
        raise ValueError("El proyecto no tiene una preparación activa: créela en Preparación")
    a = load_prep_arrays(storage_for(project), prep)
    X, y = np.asarray(a["X_train"], float), np.asarray(a["y_train"], float)
    total = len(y)
    if total > PROJECT_ROWS:
        pick = np.sort(np.random.default_rng(seed).permutation(total)[:PROJECT_ROWS])
        X, y = X[pick], y[pick]
    span = X.max(axis=0) - X.min(axis=0)
    X = (X - X.min(axis=0)) / np.where(span > 0, span, 1.0)
    note = f"{len(y)} de {total} filas de entrenamiento · variables llevadas a [0, 1]"
    if project.task_type == TASK_CLF:
        labels = class_info(prep)["labels"]
        k = int(_num(body, "class_idx", 0, 0, len(labels) - 1))
        y = np.where(y == k, 1.0, -1.0)
        if len(np.unique(y)) < 2:
            raise ValueError("La clase elegida no aparece en la muestra")
        note += f" · clase «{labels[k]}» frente al resto"
    else:
        sd = float(y.std()) or 1.0
        y = (y - y.mean()) / sd
        note += f" · objetivo estandarizado: ε = 0,1 equivale a {f'{0.1 * sd:.4g}'.replace('.', ',')} unidades"
    return {"X": X, "y": y, "names": [str(n) for n in a["feature_names"]], "task": project.task_type, "note": note,
            "name": name}


def _r(a, d: int = 6) -> list[float]:
    return [float(f"{v:.{d}g}") for v in np.ravel(a)]


def analyze_data(d: dict, raw_tree, C: float, eps: float) -> dict:
    X, y = d["X"], d["y"]
    tree = validate_tree(raw_tree, d["names"])
    K = gram(tree, X, X)
    if not np.isfinite(K).all():
        raise SpecError("El kernel produce valores no finitos con estos datos: reduzca su escala o su grado")
    K = (K + K.T) / 2
    check = mercer.check(tree, K, X.shape[1], bool(X.min() >= 0))
    sol = kkt.solve(K, y, d["task"], C, eps)
    order = np.argsort(X[:, 0]) if X.shape[1] == 1 else np.argsort(y, kind="stable")
    pick = order[np.unique(np.linspace(0, len(y) - 1, min(HEAT, len(y))).astype(int))]
    out = {"formula": formula(tree), "tarea": d["task"], "datos": d["name"], "nota": d["note"], "variables": d["names"],
           "C": C, "eps": eps, "mercer": check, "kkt": sol["resumen"],
           "puntos": {"y": _r(y), "f": _r(sol["f"]), "r": _r(sol["r"]), "alfa": _r(sol["alpha"]), "xi": _r(sol["slack"]),
                      "grupo": sol["group"].tolist()},
           "camino": kkt.c_path(K, y, d["task"], C, eps),
           "gram": [_r(row, 4) for row in K[np.ix_(pick, pick)]]}
    if X.shape[1] <= 2:
        out["puntos"]["x"] = [_r(row) for row in X]
    if X.shape[1] == 1:
        g = np.linspace(0, 1, 200)[:, None]
        out["curva"] = {"x": _r(g), "f": _r(gram(tree, g, X) @ sol["beta"] + sol["b"])}
    elif X.shape[1] == 2:
        t = np.linspace(0, 1, 45)
        gx, gy = np.meshgrid(t, t)
        f = gram(tree, np.column_stack([gx.ravel(), gy.ravel()]), X) @ sol["beta"] + sol["b"]
        out["plano"] = {"t": _r(t, 4), "f": [_r(row, 4) for row in f.reshape(gx.shape)]}
    return out


@bp.post("/analizar")
@admin_required
def analyze(pid: int):
    project = get_project(pid)
    body = json_body()
    try:
        d = _data(project, body)
        res = analyze_data(d, body.get("tree"), _num(body, "C", 10, 1e-3, 1e5), _num(body, "eps", 0.1, 0, 10))
    except (ValueError, FloatingPointError) as exc:
        return fail(str(exc))
    return ok(**res)


@bp.post("/guardar")
@admin_required
def save(pid: int):
    """Guarda (o reemplaza por nombre) un kernel compuesto para usarlo en Modelado y en el pipeline."""
    project = get_project(pid)
    body = json_body()
    name = " ".join(str(body.get("name") or "").split())
    if not 1 <= len(name) <= 60:
        return fail("Escriba un nombre de hasta 60 caracteres")
    prep = active_preparation(db.session, pid, project.task_type)
    cols = [str(c) for c in prep.feature_cols] if prep is not None else None
    try:
        tree = validate_tree(body.get("tree"), cols)
    except SpecError as exc:
        hint = ". Para guardarlo, elija «Datos del proyecto» o deje todas las variables" if "no están en los datos" in \
            str(exc) else ""
        return fail(str(exc) + hint)
    for leaf in iter_leaves(tree):
        leaf.pop("cols", None)                    # las columnas se resuelven por nombre al entrenar
    level, _ = mercer.rules(tree, len(cols) if cols else 2, True)
    s = db.session.execute(select(KernelSpec).where(KernelSpec.project_id == pid, KernelSpec.name == name)).scalar()
    if s is None:
        s = KernelSpec(project_id=pid, name=name)
        db.session.add(s)
    s.spec_json, s.verdict = json.dumps(tree, ensure_ascii=False), level
    log_action(db.session, project, current_email(), "guardar_kernel", f"{name}: {formula(tree)}"[:250])
    db.session.commit()
    return ok(spec=spec_dict(s), specs=[spec_dict(x) for x in specs(pid)])


@bp.post("/<int:sid>/eliminar")
@admin_required
def delete(pid: int, sid: int):
    get_project(pid)
    s = db.session.get(KernelSpec, sid)
    if s is None or s.project_id != pid:
        return fail("El kernel no existe", 404)
    db.session.delete(s)                          # los modelos ya entrenados guardan su propia copia del árbol
    db.session.commit()
    return ok(specs=[spec_dict(x) for x in specs(pid)])
