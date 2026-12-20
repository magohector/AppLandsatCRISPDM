"""Funciones kernel de Belanche, vectorizadas y picklables.

Universidad Internacional de la RIOJA
Autor: Héctor Andrés Mora Paz (2019) V.1.0
Autor: Héctor Andrés Mora Paz (2023) V.2.0
License: GPL

Cada kernel es una clase de nivel módulo con __call__(X, Y) -> ndarray (n, m).
Se evita el doble bucle Python del notebook (proxy_kernel) usando numpy/cdist por bloques.
"""
from __future__ import annotations

import numpy as np
from scipy.spatial.distance import cdist

_BLOCK = 256
SKLEARN_NATIVE = {"linear", "poly", "rbf"}
COMPOSITE = "composite"      # kernel compuesto en Módulos > Kernels (ver compose.py)
MLP = "mlp"                  # no es un kernel: identifica en model_run.kernel a los modelos MLP
_ALIASES = {"can": "canberra", "tru": "truncated"}


def _as2d(X) -> np.ndarray:
    return np.atleast_2d(np.asarray(X, dtype=np.float64))


def _blockwise(X: np.ndarray, Y: np.ndarray, pair_fn) -> np.ndarray:
    out = np.empty((X.shape[0], Y.shape[0]), dtype=np.float64)
    for start in range(0, X.shape[0], _BLOCK):
        out[start:start + _BLOCK] = pair_fn(X[start:start + _BLOCK], Y)
    return out


def _chi_sum(Xb: np.ndarray, Y: np.ndarray) -> np.ndarray:
    """Suma de (x-y)^2/(x+y) por pares, con 0/0 -> 0."""
    num = (Xb[:, None, :] - Y[None, :, :]) ** 2
    den = Xb[:, None, :] + Y[None, :, :]
    frac = np.divide(num, den, out=np.zeros_like(num), where=den != 0)
    return frac.sum(axis=2)


class BaseKernel:
    """Base de kernels propios. Atributos simples => picklable."""

    name: str = ""
    requires_nonneg: bool = False
    needs_positive_gamma: bool = False

    def __init__(self, gamma: float = 0.01, degree: int = 2, coef0: float = 0.0):
        self.gamma = float(gamma)
        self.degree = degree
        self.coef0 = float(coef0)
        if self.needs_positive_gamma and not self.gamma > 0:
            raise ValueError(f"El kernel {self.name} requiere gamma > 0")

    def __call__(self, X, Y) -> np.ndarray:
        X = _as2d(X)
        Y = _as2d(Y)
        if self.requires_nonneg and ((X.size > 0 and X.min() < 0) or (Y.size > 0 and Y.min() < 0)):
            raise ValueError(
                f"El kernel {self.name} requiere datos >= 0; use MinMaxScaler o 'sin escalador'"
            )
        return _blockwise(X, Y, self._pair)

    def _pair(self, Xb: np.ndarray, Y: np.ndarray) -> np.ndarray:
        raise NotImplementedError

    def _key(self):
        return (type(self), self.gamma, self.degree, self.coef0)

    def __repr__(self) -> str:
        return f"{type(self).__name__}(gamma={self.gamma}, degree={self.degree}, coef0={self.coef0})"

    def __eq__(self, other) -> bool:
        return isinstance(other, BaseKernel) and self._key() == other._key()

    def __hash__(self) -> int:
        return hash(self._key())


class PolynomialKernel(BaseKernel):
    name = "polynomial"

    def _pair(self, Xb, Y):
        return (self.gamma * (Xb @ Y.T) + 1.0) ** self.degree


class MRBFKernel(BaseKernel):
    name = "mrbf"

    def _pair(self, Xb, Y):
        diff = np.abs(Xb[:, None, :] - Y[None, :, :])
        return np.exp(-self.gamma * np.sum(diff ** self.degree, axis=2))


class HyperbolicKernel(BaseKernel):
    name = "hyperbolic"

    def _pair(self, Xb, Y):
        return np.tanh(self.gamma * (Xb @ Y.T) + self.coef0)


class SigmoidKernel(HyperbolicKernel):
    name = "sigmoid"


class TriangleKernel(BaseKernel):
    name = "triangle"
    needs_positive_gamma = True

    def _pair(self, Xb, Y):
        dist = cdist(Xb, Y, metric="euclidean")
        return np.maximum(0.0, 1.0 - dist / self.gamma)


class RadialBasicKernel(BaseKernel):
    name = "radial_basic"

    def _pair(self, Xb, Y):
        s = np.sum(np.exp(-self.gamma * (Xb[:, None, :] - Y[None, :, :]) ** 2), axis=2)
        return s ** self.degree


class RQuadraticKernel(BaseKernel):
    """1 - r^2/(r^2+coef0). Usa coef0 (ignora gamma). Si el denominador es 0, el cociente vale 0."""

    name = "rquadratic"

    def _pair(self, Xb, Y):
        r2 = cdist(Xb, Y, metric="sqeuclidean")
        den = r2 + self.coef0
        ratio = np.divide(r2, den, out=np.zeros_like(r2), where=den != 0)
        return 1.0 - ratio


class CanberraKernel(BaseKernel):
    name = "canberra"
    needs_positive_gamma = True

    def _pair(self, Xb, Y):
        d = Xb.shape[1]
        num = np.abs(Xb[:, None, :] - Y[None, :, :])
        den = np.abs(Xb[:, None, :]) + np.abs(Y[None, :, :])
        r = np.divide(self.gamma * num, den, out=np.zeros_like(num), where=den != 0)
        return 1.0 - r.sum(axis=2) / d


class TruncatedKernel(BaseKernel):
    name = "truncated"
    needs_positive_gamma = True

    def _pair(self, Xb, Y):
        d = Xb.shape[1]
        diff = np.abs(Xb[:, None, :] - Y[None, :, :])
        return np.maximum(0.0, 1.0 - diff / self.gamma).sum(axis=2) / d


class ChiSquaredKernel(BaseKernel):
    """Chi cuadrado aditivo: -sum (x-y)^2/(x+y). Exige datos >= 0."""

    name = "chisq"
    requires_nonneg = True

    def _pair(self, Xb, Y):
        return -_chi_sum(Xb, Y)


class Chi2Kernel(BaseKernel):
    """exp(-gamma * sum (x-y)^2/(x+y)). Exige datos >= 0. Devuelve el valor (corrige el notebook)."""

    name = "chi2"
    requires_nonneg = True

    def _pair(self, Xb, Y):
        return np.exp(-self.gamma * _chi_sum(Xb, Y))


class LaplacianKernel(BaseKernel):
    name = "laplacian"

    def _pair(self, Xb, Y):
        return np.exp(-self.gamma * cdist(Xb, Y, metric="cityblock"))


class CosineKernel(BaseKernel):
    name = "cosine"

    def _pair(self, Xb, Y):
        gram = Xb @ Y.T
        den = np.linalg.norm(Xb, axis=1)[:, None] * np.linalg.norm(Y, axis=1)[None, :]
        return np.divide(gram, den, out=np.zeros_like(gram), where=den != 0)


class Matern32Kernel(BaseKernel):
    """Matérn ν = 3/2: (1 + √3·γ·r)·exp(−√3·γ·r)."""

    name = "matern32"
    needs_positive_gamma = True

    def _pair(self, Xb, Y):
        t = np.sqrt(3.0) * self.gamma * cdist(Xb, Y)
        return (1.0 + t) * np.exp(-t)


class Matern52Kernel(BaseKernel):
    """Matérn ν = 5/2: (1 + √5·γ·r + 5·γ²·r²/3)·exp(−√5·γ·r)."""

    name = "matern52"
    needs_positive_gamma = True

    def _pair(self, Xb, Y):
        t = np.sqrt(5.0) * self.gamma * cdist(Xb, Y)
        return (1.0 + t + t ** 2 / 3.0) * np.exp(-t)


class WendlandKernel(BaseKernel):
    """Wendland de soporte compacto (C²): (1 − t)₊^(l+1)·((l+1)·t + 1), con t = r/gamma y l = ⌊d/2⌋ + 2.

    Es la versión del triángulo que sí es semidefinida positiva en dimensión d. gamma es el radio del soporte."""

    name = "wendland"
    needs_positive_gamma = True

    def _pair(self, Xb, Y):
        m = Xb.shape[1] // 2 + 3
        t = cdist(Xb, Y) / self.gamma
        return np.maximum(0.0, 1.0 - t) ** m * (m * t + 1.0)


KERNEL_REGISTRY: dict[str, type[BaseKernel]] = {
    "matern32": Matern32Kernel,
    "matern52": Matern52Kernel,
    "wendland": WendlandKernel,
    "polynomial": PolynomialKernel,
    "mrbf": MRBFKernel,
    "hyperbolic": HyperbolicKernel,
    "triangle": TriangleKernel,
    "radial_basic": RadialBasicKernel,
    "rquadratic": RQuadraticKernel,
    "canberra": CanberraKernel,
    "can": CanberraKernel,
    "truncated": TruncatedKernel,
    "tru": TruncatedKernel,
    "chisq": ChiSquaredKernel,
    "chi2": Chi2Kernel,
    "laplacian": LaplacianKernel,
    "sigmoid": SigmoidKernel,
    "cosine": CosineKernel,
}


def canonical_name(name: str) -> str:
    """Nombre canónico (resuelve alias). Acepta kernels nativos de sklearn."""
    key = str(name).strip().lower()
    key = _ALIASES.get(key, key)
    if key in SKLEARN_NATIVE or key in KERNEL_REGISTRY or key in (COMPOSITE, MLP):
        return key
    raise ValueError(f"Kernel desconocido: {name}")


def make_kernel(name: str, gamma: float, degree: int = 2, coef0: float = 0.0) -> BaseKernel:
    key = canonical_name(name)
    if key in SKLEARN_NATIVE:
        raise ValueError(f"'{key}' es un kernel nativo de sklearn, no un kernel propio")
    if key not in KERNEL_REGISTRY:
        raise ValueError(f"'{key}' no es un kernel del catálogo")
    return KERNEL_REGISTRY[key](gamma=gamma, degree=degree, coef0=coef0)


# ---------------------------------------------------------------------------
# Versiones escalares de referencia (solo para pruebas). Chi2 corregida.
# ---------------------------------------------------------------------------
def _s_polynomial(x, y, degree, gamma, coef0):
    return float((gamma * np.dot(x, y) + 1.0) ** degree)


def _s_mrbf(x, y, degree, gamma, coef0):
    return float(np.exp(-np.sum(gamma * np.abs(x - y) ** degree)))


def _s_hyperbolic(x, y, degree, gamma, coef0):
    return float(np.tanh(gamma * np.dot(x, y) + coef0))


def _s_triangle(x, y, degree, gamma, coef0):
    n = float(np.linalg.norm(x - y))
    return 1.0 - n / gamma if n <= gamma else 0.0


def _s_radial_basic(x, y, degree, gamma, coef0):
    return float(np.sum(np.exp(-gamma * (x - y) ** 2)) ** degree)


def _s_rquadratic(x, y, degree, gamma, coef0):
    r2 = float(np.sum((x - y) ** 2))
    den = r2 + coef0
    return 1.0 - (r2 / den if den != 0 else 0.0)


def _s_canberra(x, y, degree, gamma, coef0):
    s = 0.0
    for a, b in zip(x, y):
        den = abs(a) + abs(b)
        if den != 0:
            s += gamma * abs(a - b) / den
    return 1.0 - s / len(x)


def _s_truncated(x, y, degree, gamma, coef0):
    return sum(max(0.0, 1.0 - abs(a - b) / gamma) for a, b in zip(x, y)) / len(x)


def _s_chi_sum(x, y):
    return float(sum((a - b) ** 2 / (a + b) for a, b in zip(x, y) if (a + b) != 0))


def _s_chisq(x, y, degree, gamma, coef0):
    return -_s_chi_sum(x, y)


def _s_chi2(x, y, degree, gamma, coef0):
    return float(np.exp(-gamma * _s_chi_sum(x, y)))


def _s_laplacian(x, y, degree, gamma, coef0):
    return float(np.exp(-gamma * np.sum(np.abs(x - y))))


def _s_cosine(x, y, degree, gamma, coef0):
    nx, ny = np.linalg.norm(x), np.linalg.norm(y)
    if nx == 0 or ny == 0:
        return 0.0
    return float(np.dot(x, y) / (nx * ny))


_SCALAR = {
    "polynomial": _s_polynomial,
    "mrbf": _s_mrbf,
    "hyperbolic": _s_hyperbolic,
    "sigmoid": _s_hyperbolic,
    "triangle": _s_triangle,
    "radial_basic": _s_radial_basic,
    "rquadratic": _s_rquadratic,
    "canberra": _s_canberra,
    "truncated": _s_truncated,
    "chisq": _s_chisq,
    "chi2": _s_chi2,
    "laplacian": _s_laplacian,
    "cosine": _s_cosine,
    "matern32": lambda x, y, degree, gamma, coef0: _s_matern(x, y, gamma, 3),
    "matern52": lambda x, y, degree, gamma, coef0: _s_matern(x, y, gamma, 5),
    "wendland": lambda x, y, degree, gamma, coef0: _s_wendland(x, y, gamma),
}


def _s_matern(x, y, gamma, nu2):
    t = np.sqrt(nu2) * gamma * float(np.linalg.norm(x - y))
    return float((1 + t + (t * t / 3 if nu2 == 5 else 0.0)) * np.exp(-t))


def _s_wendland(x, y, gamma):
    t = float(np.linalg.norm(x - y)) / gamma
    m = len(x) // 2 + 3
    return 0.0 if t >= 1 else (1 - t) ** m * (m * t + 1)


def scalar_reference(name: str):
    """Devuelve f(x, y, degree, gamma, coef0) escalar. SOLO para pruebas."""
    key = canonical_name(name)
    if key not in _SCALAR:
        raise ValueError(f"Sin referencia escalar para {key}")
    return _SCALAR[key]
