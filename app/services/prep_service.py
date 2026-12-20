"""Fase 3: preparación versionada (nulos, outliers, partición, discretización) -> prep/<v>/data.npz."""
from __future__ import annotations

import numpy as np
from sqlalchemy import func, select, update

from ..constants import TASK_CLF
from ..geo.colors import class_palette, to_hex
from ..ml.prepare import SCALER_NAMES, NULL_STRATEGIES, OUTLIER_STRATEGIES, PrepConfig, prepare_dataset
from ..models import ColumnMapping, Dataset, Preparation
from . import activate_only, advance_phase, json_dumps, log_action, read_table
from .column_groups import current_groups


def active_dataset(session, project_id: int) -> Dataset | None:
    return session.execute(select(Dataset).where(Dataset.project_id == project_id,
                                                 Dataset.is_active.is_(True))).scalars().first()


def compute_feature_ranges(X_train, names, groups: dict | None = None) -> dict:
    """Contrato de rangos de entrenamiento: {"names","min","max","mean","groups"} en el orden de `names`."""
    X = np.asarray(X_train, dtype=np.float64)
    names = [str(n) for n in names]
    gmap = {}
    for n in names:
        g = (groups or {}).get(n)
        if g is None:
            g = "coordenadas" if n in ("x", "y") else "otras"
        gmap[n] = g
    if X.size == 0:
        return {"names": names, "min": [], "max": [], "mean": [], "groups": gmap}
    return {"names": names, "min": [float(v) for v in X.min(axis=0)],
            "max": [float(v) for v in X.max(axis=0)], "mean": [float(v) for v in X.mean(axis=0)],
            "groups": gmap}


def class_info(prep: Preparation) -> dict | None:
    """{"labels","edges","counts","colors"} de una preparación de clasificación; None en regresión."""
    if prep is None or prep.task_type != TASK_CLF:
        return None
    labels = prep.class_labels
    return {"labels": labels, "edges": prep.class_edges, "counts": prep.class_counts,
            "colors": [to_hex([c / 255.0 for c in rgb]) for rgb in class_palette(len(labels))]}


def active_preparation(session, project_id: int, task_type: str | None = None) -> Preparation | None:
    stmt = select(Preparation).where(Preparation.project_id == project_id, Preparation.is_active.is_(True))
    if task_type is not None:
        stmt = stmt.where(Preparation.task_type == task_type)
    return session.execute(stmt).scalars().first()


def run_preparation(session, storage, project, payload: dict, user_email: str | None = None) -> Preparation:
    ds = active_dataset(session, project.id)
    if ds is None or ds.mapping is None or not ds.mapping.confirmed:
        raise ValueError("Confirme primero el mapeo del dataset activo (fase Datos)")
    mapping: ColumnMapping = ds.mapping
    features = [str(c) for c in (payload.get("feature_cols") or mapping.feature_cols)]
    target = mapping.target_col
    if not target:
        raise ValueError("El mapeo no define una variable objetivo")
    null_strategy = payload.get("null_strategy", "drop")
    outlier_strategy = payload.get("outlier_strategy", "none")
    scaler_name = payload.get("scaler_name", "none")
    if null_strategy not in NULL_STRATEGIES or outlier_strategy not in OUTLIER_STRATEGIES:
        raise ValueError("Estrategia de nulos u outliers no válida")
    if scaler_name not in SCALER_NAMES:
        raise ValueError("Escalador no válido")
    test_size = float(payload.get("test_size", 0.2))
    random_state = int(payload.get("random_state", 2025))
    task = project.task_type
    n_classes = int(payload.get("n_classes", 4) or 4)
    discretize_strategy = str(payload.get("discretize_strategy", "equal") or "equal")
    stratify = bool(payload.get("stratify", False))

    import pandas as pd
    df = pd.read_csv(storage.path("data", "dataset_3857.csv"))
    cfg = PrepConfig(target_col=target, feature_cols=features, null_strategy=null_strategy,
                     outlier_strategy=outlier_strategy, test_size=test_size, random_state=random_state,
                     task_type=task, n_classes=n_classes, discretize_strategy=discretize_strategy,
                     stratify=stratify, units=project.units or "")
    arrays, stats = prepare_dataset(df, cfg)
    disc = stats.get("discretization")

    version = int(session.execute(select(func.coalesce(func.max(Preparation.version), 0))
                                  .where(Preparation.project_id == project.id)).scalar()) + 1
    vdir = storage.path("prep", str(version))
    vdir.mkdir(parents=True, exist_ok=True)
    data_path = vdir / "data.npz"
    np.savez(data_path, **arrays)

    prep = Preparation(project_id=project.id, version=version, target_col=target,
                       feature_cols_json=json_dumps(features), null_strategy=null_strategy,
                       outlier_strategy=outlier_strategy, scaler_name=scaler_name, test_size=test_size,
                       random_state=random_state, n_rows_before=stats["n_before"],
                       n_rows_after=stats["n_after"], n_train=int(len(arrays["y_train"])),
                       n_test=int(len(arrays["y_test"])), n_null_removed=stats["n_null_removed"],
                       n_outliers_removed=stats["n_outliers_removed"],
                       data_path=storage.rel(data_path), is_active=False, task_type=task,
                       feature_ranges_json=json_dumps(compute_feature_ranges(
                           arrays["X_train"], arrays["feature_names"], current_groups(session, storage, project))))
    if task == TASK_CLF and disc is not None:
        prep.n_classes = disc["n_effective"]
        prep.discretize_strategy = discretize_strategy
        prep.class_edges_json = json_dumps(disc["edges"])
        prep.class_labels_json = json_dumps(disc["labels"])
        prep.class_counts_json = json_dumps(disc["counts"])
        prep.stratify = stratify
    session.add(prep)
    session.flush()
    activate_only(session, Preparation, project.id, prep.id)
    advance_phase(project, "preparacion")
    log_action(session, project, user_email, "preparar_datos", f"versión {version} ({task})")
    return prep


def load_prep_arrays(storage, prep: Preparation) -> dict:
    with np.load(storage.abs(prep.data_path), allow_pickle=False) as npz:
        return {k: npz[k] for k in npz.files}
