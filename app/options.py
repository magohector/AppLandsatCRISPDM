"""Opciones y rangos compartidos por blueprints y servicios (fuente única del catálogo del pipeline)."""
from __future__ import annotations

from .constants import TASK_CLF
from .ml.discretize import MAX_CLASSES, MIN_CLASSES, STRATEGIES as DISCRETIZE_KEYS
from .ml.estimators import PARAM_USAGE
from .ml.prepare import NULL_STRATEGIES, OUTLIER_STRATEGIES, SCALER_NAMES
from .ml.search import DEFAULT_CLF_GRIDS, DEFAULT_GRIDS, SCORINGS_CLF

SCALERS = ["standard", "minmax", "normalizer"]                       # escaladores de modelado/búsqueda
SCORING_LABELS = {"accuracy": "Accuracy", "balanced_accuracy": "Accuracy balanceada", "f1_macro": "F1 macro"}
DISCRETIZE_STRATEGIES = [("equal", "Rangos iguales (targeter)"), ("kmeans", "K-means"),
                         ("quantile", "Cuantiles"), ("uniform", "Uniforme")]
VARIOGRAMS = ("spherical", "exponential", "gaussian", "linear")
KRIGING_SOURCES = ("predicted", "original")
RANGES = {"test_size": (0.05, 0.5), "n_classes": (MIN_CLASSES, MAX_CLASSES), "n_iter": (1, 100), "cv": (2, 10),
          "nlags": (5, 1000), "block_size": (500, 50_000), "opacity": (0.1, 1.0)}
DEFAULT_RANDOM_STATE = 2025
ALGORITHMS = [("svm", "SVM (kernel)"), ("mlp", "MLP (red neuronal)")]


def grids_for(task: str) -> dict:
    return DEFAULT_CLF_GRIDS if task == TASK_CLF else DEFAULT_GRIDS


def kernels_for(task: str) -> list[str]:
    """Kernels del catálogo que se pueden elegir al entrenar (las rejillas del TFM solo cubren una parte)."""
    from .ml.compose import CATALOG

    return sorted(CATALOG)


def parse_gamma(value):
    if isinstance(value, str) and value.strip() in ("auto", "scale"):
        return value.strip()
    return float(value)
