"""KSVR: SVR de sklearn con kernels de Belanche.

Universidad Internacional de la RIOJA
Autor: Héctor Andrés Mora Paz (2019) V.1.0
Autor: Héctor Andrés Mora Paz (2023) V.2.0
License: GPL

Corrige el notebook: el parámetro `kernel` conserva su valor str (clone/get_params funcionan);
el kernel invocable se guarda en el atributo ajustado `kernel_fn_`.
"""
from __future__ import annotations

import warnings

import numpy as np
from sklearn.base import BaseEstimator, ClassifierMixin, RegressorMixin
from sklearn.exceptions import NotFittedError
from sklearn.svm import SVC, SVR
from sklearn.utils.metaestimators import available_if
from sklearn.utils.multiclass import check_classification_targets
from sklearn.utils.validation import check_array

from .kernels import COMPOSITE, MLP, SKLEARN_NATIVE, canonical_name, make_kernel

PREDICT_BLOCK = 5000

# Parámetros aplicables por kernel (la UI muestra solo estos campos).
PARAM_USAGE = {
    "triangle": ("gamma",),
    "rquadratic": ("coef0",),
    "hyperbolic": ("gamma", "coef0"),
    "polynomial": ("gamma", "degree"),
    "mrbf": ("gamma", "degree"),
    "radial_basic": ("gamma", "degree"),
    "canberra": ("gamma",),
    "truncated": ("gamma",),
    "chi2": ("gamma",),
    "chisq": (),
    "laplacian": ("gamma",),
    "sigmoid": ("gamma", "coef0"),
    "cosine": (),
    "rbf": ("gamma",),
    "linear": (),
    "poly": ("gamma", "degree", "coef0"),
    "matern32": ("gamma",),
    "matern52": ("gamma",),
    "wendland": ("gamma",),
}


def _kernel_fn(name: str, gamma: float, degree, coef0, spec):
    """Kernel invocable de una SVM: del catálogo o compuesto (spec = árbol de compose.py)."""
    if name == MLP:
        raise ValueError("MLP no es un kernel: elija el algoritmo MLP")
    if name == COMPOSITE:
        from .compose import CompositeKernel

        if not spec:
            raise ValueError("Falta la definición del kernel compuesto")
        return CompositeKernel(spec)
    return make_kernel(name, gamma, degree=degree, coef0=coef0)


def resolve_gamma(gamma, X: np.ndarray) -> float:
    n_features = X.shape[1]
    if isinstance(gamma, str):
        if gamma == "auto":
            return 1.0 / n_features
        if gamma == "scale":
            var = float(X.var())
            return 1.0 / (n_features * var) if var > 0 else 1.0 / n_features
        raise ValueError(f"gamma desconocido: {gamma}")
    return float(gamma)


class KSVR(RegressorMixin, BaseEstimator):
    """Regresor SVR con kernels propios. Solo asigna parámetros en __init__."""

    def __init__(self, kernel="rbf", degree=2, gamma="scale", coef0=0.0, tol=1e-3, C=1.0,
                 epsilon=0.1, shrinking=True, cache_size=200, verbose=False, max_iter=-1, kernel_spec=None):
        self.kernel = kernel
        self.degree = degree
        self.gamma = gamma
        self.coef0 = coef0
        self.tol = tol
        self.C = C
        self.epsilon = epsilon
        self.shrinking = shrinking
        self.cache_size = cache_size
        self.verbose = verbose
        self.max_iter = max_iter
        self.kernel_spec = kernel_spec

    def _resolve_gamma(self, X: np.ndarray) -> float:
        return resolve_gamma(self.gamma, X)

    def fit(self, X, y, sample_weight=None):
        X = check_array(X, dtype=np.float64)
        y = np.asarray(y, dtype=np.float64).ravel()
        name = canonical_name(self.kernel)
        gamma_ = self._resolve_gamma(X)
        common = dict(C=self.C, epsilon=self.epsilon, tol=self.tol, shrinking=self.shrinking,
                      cache_size=self.cache_size, verbose=self.verbose, max_iter=self.max_iter)

        self.kernel_name_ = name
        self.gamma_ = gamma_
        self.n_features_in_ = X.shape[1]

        if name in SKLEARN_NATIVE:
            self.kernel_fn_ = None
            self.X_fit_ = None
            self.svr_ = SVR(kernel=name, degree=self.degree, gamma=self.gamma,
                            coef0=self.coef0, **common)
            self.svr_.fit(X, y, sample_weight=sample_weight)
        else:
            self.kernel_fn_ = _kernel_fn(name, gamma_, self.degree, self.coef0, getattr(self, "kernel_spec", None))
            K = self.kernel_fn_(X, X)
            self.svr_ = SVR(kernel="precomputed", **common)
            self.svr_.fit(K, y, sample_weight=sample_weight)
            self.X_fit_ = X
        return self

    def predict(self, X) -> np.ndarray:
        if not hasattr(self, "svr_"):
            raise NotFittedError("El estimador KSVR no está ajustado.")
        X = check_array(X, dtype=np.float64)
        if self.kernel_fn_ is None:
            return self.svr_.predict(X)
        out = np.empty(X.shape[0], dtype=np.float64)
        for start in range(0, X.shape[0], PREDICT_BLOCK):
            Xb = X[start:start + PREDICT_BLOCK]
            out[start:start + PREDICT_BLOCK] = self.svr_.predict(self.kernel_fn_(Xb, self.X_fit_))
        return out


class KSVC(ClassifierMixin, BaseEstimator):
    """Clasificador SVC con los kernels de Belanche (+ chisq, chi2, laplacian, sigmoid, cosine).
    Solo asigna parámetros en __init__ y no muta kernel/gamma (clone y get_params funcionan)."""

    def __init__(self, kernel="rbf", degree=2, gamma="scale", coef0=0.0, tol=1e-3, C=1.0, shrinking=True,
                 probability=False, cache_size=200, class_weight=None, verbose=False, max_iter=-1,
                 decision_function_shape="ovr", random_state=None, kernel_spec=None):
        self.kernel = kernel
        self.degree = degree
        self.gamma = gamma
        self.coef0 = coef0
        self.tol = tol
        self.C = C
        self.shrinking = shrinking
        self.probability = probability
        self.cache_size = cache_size
        self.class_weight = class_weight
        self.verbose = verbose
        self.max_iter = max_iter
        self.decision_function_shape = decision_function_shape
        self.random_state = random_state
        self.kernel_spec = kernel_spec

    def fit(self, X, y, sample_weight=None):
        X = check_array(X, dtype=np.float64)
        y = np.asarray(y).ravel()
        check_classification_targets(y)
        if np.unique(y).size < 2:
            raise ValueError("Se necesitan al menos 2 clases en el conjunto de entrenamiento")
        name = canonical_name(self.kernel)
        self.kernel_name_ = name
        self.gamma_ = resolve_gamma(self.gamma, X)
        self.n_features_in_ = X.shape[1]
        common = dict(C=self.C, tol=self.tol, shrinking=self.shrinking, probability=self.probability,
                      cache_size=self.cache_size, class_weight=self.class_weight, verbose=self.verbose,
                      max_iter=self.max_iter, decision_function_shape=self.decision_function_shape,
                      random_state=self.random_state)
        with warnings.catch_warnings():     # SVC(probability=True) está deprecado en sklearn >= 1.9
            warnings.filterwarnings("ignore", category=FutureWarning, message=".*probability.*")
            if name in SKLEARN_NATIVE:
                self.kernel_fn_, self.X_fit_ = None, None
                self.svc_ = SVC(kernel=name, degree=self.degree, gamma=self.gamma, coef0=self.coef0, **common)
                self.svc_.fit(X, y, sample_weight=sample_weight)
            else:
                self.kernel_fn_ = _kernel_fn(name, self.gamma_, self.degree, self.coef0,
                                             getattr(self, "kernel_spec", None))
                self.svc_ = SVC(kernel="precomputed", **common)
                self.svc_.fit(self.kernel_fn_(X, X), y, sample_weight=sample_weight)
                self.X_fit_ = X
        self.classes_ = self.svc_.classes_
        return self

    def _apply(self, X, method: str) -> np.ndarray:
        if not hasattr(self, "svc_"):
            raise NotFittedError("El estimador KSVC no está ajustado.")
        X = check_array(X, dtype=np.float64)
        fn = getattr(self.svc_, method)
        if self.kernel_fn_ is None:
            return fn(X)
        parts = [fn(self.kernel_fn_(X[s:s + PREDICT_BLOCK], self.X_fit_)) for s in range(0, X.shape[0], PREDICT_BLOCK)]
        return np.concatenate(parts, axis=0)

    def predict(self, X):
        return self._apply(X, "predict")

    def decision_function(self, X):
        return self._apply(X, "decision_function")   # (n,K) si K>2; (n,) si K=2

    @available_if(lambda self: self.probability)
    def predict_proba(self, X):
        return self._apply(X, "predict_proba")

