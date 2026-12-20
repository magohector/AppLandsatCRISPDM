"""Perceptrón multicapa (scikit-learn) con parámetros simples y objetivo escalado en regresión (sprint 12)."""
from __future__ import annotations

import re
import warnings

import numpy as np
from sklearn.base import BaseEstimator, ClassifierMixin, RegressorMixin
from sklearn.exceptions import ConvergenceWarning, NotFittedError
from sklearn.neural_network import MLPClassifier, MLPRegressor
from sklearn.utils.validation import check_array

ACTIVATIONS = ("relu", "tanh", "logistic")
SOLVERS = ("lbfgs", "adam")
DEFAULTS = {"hidden": "32", "activation": "relu", "solver": "lbfgs", "alpha": 1e-3, "learning_rate_init": 1e-3,
            "batch_size": 32, "max_iter": 1000, "early_stopping": False, "seed": 2025}
ADAM_ONLY = ("learning_rate_init", "batch_size", "early_stopping")      # lbfgs no los usa
MAX_LAYERS, MAX_UNITS = 4, 512
SEED_MAX = 2147483647


def parse_hidden(value) -> tuple[int, ...]:
    """«64, 32» -> (64, 32)."""
    parts = [p for p in re.split(r"[,;\s]+", str(value).strip()) if p]
    if not parts or len(parts) > MAX_LAYERS or not all(p.isdigit() and 1 <= int(p) <= MAX_UNITS for p in parts):
        raise ValueError(f"Escriba de 1 a {MAX_LAYERS} capas con 1 a {MAX_UNITS} neuronas, separadas por comas "
                         "(por ejemplo: 64, 32)")
    return tuple(int(p) for p in parts)


def clean_params(raw: dict) -> dict:
    """Valida los hiperparámetros del formulario, del pipeline o de la búsqueda. Omite los que el solver no usa."""
    p = {**DEFAULTS, **{k: v for k, v in raw.items() if k in DEFAULTS and v not in (None, "")}}
    out = {"hidden": ",".join(map(str, parse_hidden(p["hidden"])))}
    for key, allowed, label in (("activation", ACTIVATIONS, "Activación"), ("solver", SOLVERS, "Optimizador")):
        if p[key] not in allowed:
            raise ValueError(f"{label} no válida" if key == "activation" else f"{label} no válido")
        out[key] = p[key]

    def num(key, label, lo, hi, cast):
        try:
            v = cast(p[key])
        except (TypeError, ValueError):
            raise ValueError(f"{label} debe ser un número") from None
        if not lo <= v <= hi:
            raise ValueError(f"{label} debe estar entre {lo:g} y {hi:g}")
        out[key] = v

    num("alpha", "La regularización (alpha)", 0, 1e4, float)
    if p["solver"] == "adam":
        num("learning_rate_init", "La tasa de aprendizaje", 1e-6, 1, float)
        num("batch_size", "El tamaño de lote", 1, 4096, int)
        out["early_stopping"] = p["early_stopping"] in (True, "true", "1", 1)
    num("max_iter", "Las iteraciones máximas", 10, 20_000, int)
    num("seed", "La semilla", 0, SEED_MAX, int)
    return out


class _KMLPBase(BaseEstimator):
    def __init__(self, hidden="32", activation="relu", solver="lbfgs", alpha=1e-3, learning_rate_init=1e-3,
                 batch_size=32, max_iter=1000, early_stopping=False, seed=2025):
        self.hidden = hidden
        self.activation = activation
        self.solver = solver
        self.alpha = alpha
        self.learning_rate_init = learning_rate_init
        self.batch_size = batch_size
        self.max_iter = max_iter
        self.early_stopping = early_stopping
        self.seed = seed

    def _fit_net(self, cls, X, y):
        X = check_array(X, dtype=np.float64)
        n = len(X)
        stop = bool(self.early_stopping) and self.solver == "adam"
        kw = {}
        if self.solver == "adam":
            kw = dict(learning_rate_init=self.learning_rate_init, batch_size=min(int(self.batch_size), n), early_stopping=stop)
        self.net_ = cls(hidden_layer_sizes=parse_hidden(self.hidden), activation=self.activation, solver=self.solver,
                        alpha=self.alpha, max_iter=self.max_iter, random_state=self.seed, **kw)
        self.n_features_in_ = X.shape[1]
        with warnings.catch_warnings():             # si no converge se informa con converged_, sin llenar el registro
            warnings.simplefilter("ignore", ConvergenceWarning)
            self.net_.fit(X, y)
        self.n_iter_ = int(self.net_.n_iter_)
        self.converged_ = self.n_iter_ < int(self.max_iter)
        self.loss_curve_ = [float(v) for v in getattr(self.net_, "loss_curve_", [])]
        self.n_weights_ = int(sum(c.size for c in self.net_.coefs_) + sum(b.size for b in self.net_.intercepts_))
        return self

    def _net(self):
        if not hasattr(self, "net_"):
            raise NotFittedError("El MLP no está ajustado.")
        return self.net_


class KMLPRegressor(RegressorMixin, _KMLPBase):
    """Estandariza el objetivo al ajustar y lo deshace al predecir: sin eso, con irradiancias de miles la red no converge."""

    def fit(self, X, y):
        y = np.asarray(y, float).ravel()
        self.y_mean_, sd = float(y.mean()), float(y.std())
        self.y_std_ = sd if sd > 0 else 1.0
        return self._fit_net(MLPRegressor, X, (y - self.y_mean_) / self.y_std_)

    def predict(self, X):
        return self._net().predict(check_array(X, dtype=np.float64)) * self.y_std_ + self.y_mean_


class KMLPClassifier(ClassifierMixin, _KMLPBase):
    def fit(self, X, y):
        y = np.asarray(y).ravel()
        if np.unique(y).size < 2:
            raise ValueError("Se necesitan al menos 2 clases en el conjunto de entrenamiento")
        self._fit_net(MLPClassifier, X, y)
        self.classes_ = self.net_.classes_
        return self

    def predict(self, X):
        return self._net().predict(check_array(X, dtype=np.float64))

    def predict_proba(self, X):
        return self._net().predict_proba(check_array(X, dtype=np.float64))
