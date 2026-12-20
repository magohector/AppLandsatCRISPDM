"""Selección del mejor modelo para el pipeline (sprint 4, §5.6). Sin base de datos."""
from types import SimpleNamespace

import pytest

from app.services.pipeline_graph import pick_best


def run(rid, status="ok", path="models/x.joblib", **metrics):
    base = {"id": rid, "status": status, "model_path": path, "r2": None, "rmse": None, "cv_mean": None,
            "accuracy": None, "balanced_accuracy": None, "f1_macro": None}
    base.update(metrics)
    return SimpleNamespace(**base)


def test_best_r2_max():
    runs = [run(1, r2=0.5), run(2, r2=0.9), run(3, r2=0.7)]
    assert pick_best(runs, "r2", "regresion").id == 2


def test_best_rmse_min():
    runs = [run(1, rmse=3.0), run(2, rmse=1.5), run(3, rmse=2.0)]
    assert pick_best(runs, "rmse", "regresion").id == 2


def test_best_cv_mean():
    runs = [run(1, cv_mean=0.61), run(2, cv_mean=0.83), run(3, cv_mean=0.79)]
    assert pick_best(runs, "cv_mean", "regresion").id == 2
    assert pick_best(runs, "cv_mean", "clasificacion").id == 2


def test_best_clf_balanced_accuracy():
    runs = [run(1, balanced_accuracy=0.7, accuracy=0.9), run(2, balanced_accuracy=0.85, accuracy=0.8)]
    assert pick_best(runs, "balanced_accuracy", "clasificacion").id == 2
    assert pick_best(runs, "accuracy", "clasificacion").id == 1


def test_ties_pick_lowest_id():
    runs = [run(7, r2=0.9), run(4, r2=0.9), run(9, r2=0.9)]
    assert pick_best(runs, "r2", "regresion").id == 4
    rmse = [run(8, rmse=1.0), run(2, rmse=1.0)]
    assert pick_best(rmse, "rmse", "regresion").id == 2


def test_skips_runs_without_model_or_error():
    runs = [run(1, r2=0.99, path=None), run(2, r2=0.98, status="error"), run(3, r2=0.5)]
    assert pick_best(runs, "r2", "regresion").id == 3


def test_none_when_no_candidates():
    assert pick_best([], "r2", "regresion") is None
    assert pick_best([run(1, r2=None), run(2, r2=float("nan"))], "r2", "regresion") is None


def test_invalid_criterion_for_task():
    with pytest.raises(ValueError, match="Criterio de selección no válido"):
        pick_best([run(1, rmse=1.0)], "rmse", "clasificacion")
    with pytest.raises(ValueError, match="Criterio de selección no válido"):
        pick_best([run(1, r2=1.0)], "r2", "clasificacion")
