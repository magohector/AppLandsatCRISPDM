"""Fase 4: entrenamiento manual, importación de búsquedas previas, reentrenos y selección del modelo."""
from __future__ import annotations

import json
import time

import joblib
import numpy as np
import sklearn
from sklearn.metrics import accuracy_score, balanced_accuracy_score, r2_score

from ..constants import SEED, TASK_CLF, TASK_LABELS, TASK_REG
from ..ml.kernels import COMPOSITE, MLP, canonical_name
from ..ml.metrics import classification_metrics, full_scores, regression_metrics
from ..ml.prepare import make_pipeline
from ..ml.search import import_search_csv
from ..models import ModelRun, Preparation
from . import advance_phase, json_dumps, log_action
from .column_groups import current_groups
from .prep_service import class_info, compute_feature_ranges, load_prep_arrays


MLP_SEEDS = 5
MLP_SEEDS_MAX_S = 20.0        # si un ajuste tarda más, no se repite con otras semillas


def resolve_params(kernel: str, params: dict, feature_names) -> dict:
    """Parámetros listos para ajustar: comprueba los del MLP y asocia las variables del kernel compuesto a columnas."""
    if canonical_name(kernel) == MLP:
        from ..ml.mlp import clean_params

        return clean_params(params)
    if canonical_name(kernel) == COMPOSITE:
        from ..ml.compose import validate_tree

        return {**params, "kernel_spec": validate_tree(params.get("kernel_spec"), [str(n) for n in feature_names])}
    return dict(params)


def _mlp_extra(pipe, build, task, arrays, params: dict, seconds: float) -> dict:
    """El MLP depende de la semilla: métrica de prueba con 5 semillas, además de la del modelo guardado."""
    net = pipe.named_steps["mlp"]
    curve = net.loss_curve_
    step = max(1, len(curve) // 200)
    extra = {"iteraciones": net.n_iter_, "convergio": net.converged_, "pesos": net.n_weights_, "perdida": curve[::step]}
    if seconds > MLP_SEEDS_MAX_S:
        return extra
    vals = []
    for s in range(params["seed"], params["seed"] + MLP_SEEDS):
        p = pipe if s == params["seed"] else build({**params, "seed": s}).fit(arrays["X_train"], arrays["y_train"])
        pred, yte = p.predict(arrays["X_test"]), arrays["y_test"]
        vals.append(float(balanced_accuracy_score(yte, pred)) if task == TASK_CLF else
                    float(np.sqrt(np.mean((yte - pred) ** 2))))
    extra["semillas"] = {"metrica": "exactitud balanceada" if task == TASK_CLF else "RMSE", "n": len(vals),
                         "valores": vals, "media": float(np.mean(vals)), "sd": float(np.std(vals, ddof=1))}
    return extra


def fit_and_store(storage, run: ModelRun, arrays: dict, scaler: str, kernel: str, params: dict,
                  groups: dict | None = None, class_info_: dict | None = None) -> ModelRun:
    """Ajusta el pipeline, guarda joblib y predicciones y completa las métricas del ModelRun (ya con id)."""
    task = run.task_type or TASK_REG
    Xtr, Xte = arrays["X_train"], arrays["X_test"]
    ytr, yte = arrays["y_train"], arrays["y_test"]
    params = resolve_params(kernel, params, arrays["feature_names"])
    mlp = canonical_name(kernel) == MLP
    est_params = dict(params)
    if task == TASK_CLF and not mlp:
        est_params.update(probability=True, random_state=SEED)
    pipe = make_pipeline(scaler, kernel, task, **est_params)
    t0 = time.perf_counter()
    pipe.fit(Xtr, ytr)
    fit_seconds = time.perf_counter() - t0
    p_tr = pipe.predict(Xtr)
    p_te = pipe.predict(Xte)

    mdir = storage.path("models")
    mdir.mkdir(parents=True, exist_ok=True)
    model_path = mdir / f"{run.id}.joblib"
    preds_path = mdir / f"{run.id}_preds.npz"
    joblib.dump(pipe, model_path)

    if task == TASK_CLF:
        k = len(class_info_["labels"])
        if hasattr(pipe, "predict_proba"):
            scores = full_scores(pipe.predict_proba(Xte), pipe.classes_, k, fill=0.0)
            source = "predict_proba"
        else:
            scores = full_scores(pipe.decision_function(Xte), pipe.classes_, k)
            source = "decision_function"
        m = classification_metrics(yte, p_te, scores, k, class_info_["labels"])
        metrics_doc = {**m, "score_source": source,
                       "train": {"accuracy": float(accuracy_score(ytr, p_tr))},
                       "classes": {"labels": class_info_["labels"], "edges": class_info_["edges"],
                                   "colors": class_info_["colors"], "counts": class_info_["counts"],
                                   "counts_train": np.bincount(np.asarray(ytr, int), minlength=k).tolist(),
                                   "counts_test": np.bincount(np.asarray(yte, int), minlength=k).tolist()}}
        mpath = mdir / f"{run.id}_metrics.json"
        mpath.write_text(json.dumps(metrics_doc, ensure_ascii=False, default=float), encoding="utf-8")
        run.metrics_path = storage.rel(mpath)
        run.accuracy = m["accuracy"]
        run.balanced_accuracy = m["balanced_accuracy"]
        run.f1_macro = m["f1_macro"]
        run.f1_weighted = m["f1_weighted"]
        run.roc_auc_macro = m["roc_auc_macro"]
        run.pr_auc_macro = m["pr_auc_macro"]
        run.accuracy_train = float(accuracy_score(ytr, p_tr))
        run.cv_scoring = run.cv_scoring or "accuracy"
    else:
        m = regression_metrics(yte, p_te)
        run.r2 = m["r2"]
        run.mae = m["mae"]
        run.rmse = m["rmse"]
        run.medae = m["medae"]
        run.r2_train = float(r2_score(ytr, p_tr))

    np.savez(
        preds_path,
        y_true=np.concatenate([ytr, yte]),
        y_pred=np.concatenate([p_tr, p_te]),
        idx=np.concatenate([arrays["idx_train"], arrays["idx_test"]]),
        is_test=np.concatenate([np.zeros(len(ytr), dtype=bool), np.ones(len(yte), dtype=bool)]),
    )
    run.kernel = canonical_name(kernel)
    run.algorithm = "mlp" if mlp else "svm"
    extra = {k: v for k, v in run.extra.items() if k == "busqueda"}
    if mlp:
        extra["mlp"] = _mlp_extra(pipe, lambda p: make_pipeline(scaler, kernel, task, **p), task, arrays, params,
                                  fit_seconds)
    run.extra_json = json_dumps(extra) if extra else None
    run.scaler_name = scaler
    run.params_json = json_dumps(params)
    run.fit_seconds = float(fit_seconds)
    run.model_path = storage.rel(model_path)
    run.preds_path = storage.rel(preds_path)
    run.feature_ranges_json = json_dumps(compute_feature_ranges(Xtr, arrays["feature_names"], groups))
    run.sklearn_version = sklearn.__version__
    run.status = "ok"
    run.error_msg = None
    return run


def train_manual(session, storage, project, prep: Preparation, scaler: str, kernel: str, params: dict,
                 origin: str = "manual", job_id: int | None = None, user_email: str | None = None,
                 extra: dict | None = None) -> ModelRun:
    if prep.task_type != project.task_type:
        raise ValueError("La preparación es de otro tipo de tarea")
    run = ModelRun(project_id=project.id, preparation_id=prep.id, job_id=job_id, origin=origin,
                   scaler_name=scaler, kernel=canonical_name(kernel), params_json=json_dumps(params),
                   status="ok", task_type=prep.task_type, extra_json=json_dumps(extra) if extra else None)
    session.add(run)
    session.flush()
    try:
        fit_and_store(storage, run, load_prep_arrays(storage, prep), scaler, kernel, params,
                      groups=current_groups(session, storage, project), class_info_=class_info(prep))
    except Exception as exc:  # el error queda registrado en la tabla de modelos
        run.status = "error"
        run.error_msg = str(exc)
        raise
    finally:
        log_action(session, project, user_email, "entrenar_modelo", f"{origin} {kernel} {scaler}")
    return run


def import_search_results(session, storage, project, prep: Preparation | None, csv_path,
                          user_email: str | None = None) -> list[ModelRun]:
    rows = import_search_csv(csv_path)
    if rows and rows[0]["task_type"] != project.task_type:
        raise ValueError(f"El CSV es de {TASK_LABELS[rows[0]['task_type']]} y el proyecto es de "
                         f"{TASK_LABELS[project.task_type]}")
    created = []
    for row in rows:
        clf = row["task_type"] == TASK_CLF
        run = ModelRun(project_id=project.id, preparation_id=prep.id if prep else None, origin="imported",
                       scaler_name=row["scaler_name"], kernel=row["kernel"],
                       params_json=json_dumps(row["params"]), cv_mean=row["cv_mean"], cv_std=row["cv_std"],
                       r2=None if clf else row["r2"], accuracy=row.get("accuracy") if clf else None,
                       cv_scoring="accuracy" if clf else None, status="ok", task_type=row["task_type"])
        session.add(run)
        created.append(run)
    session.flush()
    log_action(session, project, user_email, "importar_busqueda", f"{len(created)} filas")
    return created


def retrain(session, storage, project, run: ModelRun, prep: Preparation) -> ModelRun:
    if run.task_type != prep.task_type:
        raise ValueError("La preparación es de otro tipo de tarea")
    params = json.loads(run.params_json or "{}")
    run.preparation_id = prep.id
    session.flush()
    try:
        fit_and_store(storage, run, load_prep_arrays(storage, prep), run.scaler_name, run.kernel, params,
                      groups=current_groups(session, storage, project), class_info_=class_info(prep))
    except Exception as exc:
        run.status = "error"
        run.error_msg = str(exc)
        raise
    return run


def delete_model(session, storage, project, run: ModelRun) -> None:
    for rel in (run.model_path, run.preds_path, run.metrics_path):
        if rel:
            p = storage.abs(rel)
            if p.exists():
                p.unlink()
    if project.selected_model_id == run.id:
        project.selected_model_id = None
    session.delete(run)


def select_model(session, project, run: ModelRun, user_email: str | None = None) -> None:
    if run.status != "ok" or not run.model_path:
        raise ValueError("Solo puede seleccionar un modelo entrenado con archivo joblib")
    if run.task_type != project.task_type:
        raise ValueError("El modelo es de otro tipo de tarea que el proyecto")
    for other in project.model_runs.all():
        other.is_selected = False
    run.is_selected = True
    project.selected_model_id = run.id
    advance_phase(project, "evaluacion")
    log_action(session, project, user_email, "seleccionar_modelo", f"modelo {run.id}")


def run_search_job(session, storage, job_id: int, project, prep_id: int, scalers: list[str],
                   kernels: list[str], n_iter: int, cv: int, progress_cb, should_cancel,
                   task: str = TASK_REG, scoring: str | None = None,
                   class_weight: str | None = None) -> dict:
    """Búsqueda aleatoria (trabajo en segundo plano): crea un ModelRun por par con joblib."""
    from ..ml.search import run_random_search
    from ..models import Preparation as _Prep

    prep = session.get(_Prep, prep_id)
    if prep is None or prep.task_type != task:
        raise ValueError("La preparación es de otro tipo de tarea")
    arrays = load_prep_arrays(storage, prep)
    fixed = {"class_weight": class_weight} if class_weight else None
    results = run_random_search(arrays["X_train"], arrays["y_train"], arrays["X_test"], arrays["y_test"],
                                scalers=scalers, kernels=kernels, n_iter=n_iter, cv=cv,
                                random_state=SEED, progress_cb=progress_cb, should_cancel=should_cancel,
                                task=task, scoring=scoring, fixed_params=fixed)
    cv_dump, run_ids = [], []
    for r in results:
        params = {**r["params"], **(fixed or {})}
        run = train_manual(session, storage, project, prep, r["scaler_name"], r["kernel"], params,
                           origin="search", job_id=job_id)
        run.cv_mean = r["cv_mean"]
        run.cv_std = r["cv_std"]
        if task == TASK_CLF:
            run.cv_scoring = scoring or "accuracy"
        run_ids.append(run.id)
        cv_dump.append({"scaler": r["scaler_name"], "kernel": r["kernel"], "cv_results": r["cv_results"]})
    session.flush()
    out = storage.path("models", f"search_{job_id}_cv.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(cv_dump, ensure_ascii=False, default=str), encoding="utf-8")
    advance_phase(project, "modelado")
    return {"model_ids": run_ids, "pairs": len(results), "cv_file": storage.rel(out)}


def _train_coords(storage, arrays) -> np.ndarray | None:
    """Coordenadas (EPSG:3857) de las filas de entrenamiento, para los bloques espaciales."""
    import pandas as pd

    path = storage.path("data", "dataset_3857.csv")
    if not path.exists():
        return None
    df = pd.read_csv(path)
    idx = np.asarray(arrays["idx_train"])
    if not {"x", "y"} <= set(df.columns) or (len(idx) and idx.max() >= len(df)):
        return None
    xy = df.loc[idx, ["x", "y"]].to_numpy(float)
    return xy if np.isfinite(xy).all() else None


def run_tuning_job(session, storage, job_id: int, project, prep_id: int, cfg: dict, progress_cb, should_cancel,
                   user_email: str | None = None) -> dict:
    """Búsqueda aleatoria, genética o bayesiana. Entrena un solo modelo final: el de mejor validación cruzada."""
    from threadpoolctl import threadpool_limits

    from ..ml import tuning as tn

    prep = session.get(Preparation, prep_id)
    if prep is None or prep.task_type != project.task_type:
        raise ValueError("La preparación es de otro tipo de tarea")
    arrays = load_prep_arrays(storage, prep)
    X, y = arrays["X_train"], arrays["y_train"]
    xy = _train_coords(storage, arrays) if cfg["scheme"] == "espacial" else None
    names = [str(n) for n in arrays["feature_names"]]
    if cfg.get("specs"):
        from ..ml.compose import validate_tree

        cfg = {**cfg, "specs": {k: validate_tree(t, names) for k, t in cfg["specs"].items()}}
    notes = []
    if len(y) > tn.MAX_ROWS:
        pick = np.sort(np.random.default_rng(cfg["seed"]).permutation(len(y))[:tn.MAX_ROWS])
        notes.append(f"La búsqueda usa una muestra de {tn.MAX_ROWS} de las {len(y)} filas de entrenamiento")
        X, y, xy = X[pick], y[pick], xy[pick] if xy is not None else None
    folds = tn.make_folds(cfg["scheme"], cfg["cv"], cfg["seed"], y, project.task_type, xy, cfg["block_km"] * 1000)
    n_folds = int(len(np.unique(folds)))
    if n_folds < cfg["cv"]:
        notes.append(f"Se usan {n_folds} pliegues: no hay bloques o casos para {cfg['cv']}")
    with threadpool_limits(1):               # un hilo: la memoria y la CPU del equipo son limitadas
        res = tn.run_tuning(X, y, folds, {**cfg, "task": project.task_type}, progress_cb, should_cancel)
        win = res["ganador"]
        params = dict(win["cand"]["params"])
        if cfg["algorithm"] == "svm":
            params["max_iter"] = tn.SVM_MAX_ITER
        head = {"busqueda": {"metodo": win["metodo"], "semilla": win["semilla"], "valor": win["valor"], "sd": win["sd"],
                             "metrica": cfg["scoring"], "esquema": cfg["scheme"], "pliegues": n_folds, "job": job_id}}
        run = train_manual(session, storage, project, prep, win["cand"]["scaler"], win["cand"]["kernel"], params,
                           origin="tuning", job_id=job_id, user_email=user_email, extra=head)
    if project.task_type == TASK_CLF:
        run.cv_mean, run.cv_std, run.cv_scoring = win["valor"], win["sd"], cfg["scoring"]
    else:
        run.cv_mean, run.cv_std, run.cv_scoring = win["r2"], win["r2_sd"], "r2"
    if res["incompleta"]:
        notes.append("Se agotó el tiempo: no se hicieron todas las evaluaciones")
    out = storage.path("models", f"tuning_{job_id}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    for s in res["estudios"]:
        for t in s["trials"]:
            t.pop("cand")
        s["mejor"] = {k: v for k, v in (s["mejor"] or {}).items() if k != "cand"} or None
    doc = {**res, "ganador": {k: v for k, v in win.items()}, "modelo_id": run.id, "notas": notes, "pliegues": n_folds,
           "config": {k: v for k, v in cfg.items() if k != "specs"}, "tarea": project.task_type,
           "filas": int(len(y)), "prueba": {"rmse": run.rmse, "r2": run.r2, "balanced_accuracy": run.balanced_accuracy,
                                           "accuracy": run.accuracy, "f1_macro": run.f1_macro}}
    out.write_text(json.dumps(doc, ensure_ascii=False, default=str), encoding="utf-8")
    advance_phase(project, "modelado")
    return {"model_ids": [run.id], "cv_file": storage.rel(out), "mejor": win["valor"], "metodo": win["metodo"],
            "notas": notes}
