"""Composición de kernels: árbol JSON de operaciones permitidas (sprint 12, docs/ARQUITECTURA_SPRINT12.md).

Hoja:      {"op": "kernel", "kernel": "rbf", "gamma": 1, "degree": 2, "coef0": 0, "features": ["x", "y"] | null}
Binarias:  {"op": "sum", "children": [...], "weights": [...]}   {"op": "product", "children": [...]}
Unarias:   {"op": "scale", "a": 2, "child": ...}   {"op": "shift", "c": 1, ...}   {"op": "power", "d": 2, ...}
           {"op": "exp", "child": ...}   {"op": "normalize", "child": ...}

El árbol se valida contra esta lista cerrada: nunca se ejecuta texto como código.
"""
from __future__ import annotations

import copy
import math

import numpy as np

from .estimators import PARAM_USAGE
from .kernels import KERNEL_REGISTRY, SKLEARN_NATIVE, _as2d, make_kernel

MAX_LEAVES = 4
MAX_OPS_DEPTH = 3
NARY, UNARY = ("sum", "product"), ("scale", "shift", "power", "exp", "normalize")
NONNEG = {"chi2", "chisq"}
BLOCK = 512

# Catálogo de la página: grupo, nombre, fórmula y condición para ser semidefinido positivo (SDP).
CATALOG = {
    "linear": ("tradicional", "Lineal", "⟨x, y⟩", "Siempre"),
    "poly": ("tradicional", "Polinómico", "(γ⟨x, y⟩ + c)^d", "c ≥ 0 y d entero"),
    "rbf": ("tradicional", "RBF (gaussiano)", "exp(−γ‖x − y‖²)", "γ > 0"),
    "laplacian": ("tradicional", "Laplaciano", "exp(−γ‖x − y‖₁)", "γ > 0"),
    "cosine": ("tradicional", "Coseno", "⟨x, y⟩ / (‖x‖‖y‖)", "Siempre"),
    "sigmoid": ("tradicional", "Sigmoide", "tanh(γ⟨x, y⟩ + c)", "No en general"),
    "matern32": ("tradicional", "Matérn 3/2", "(1 + √3γr)·exp(−√3γr)", "γ > 0"),
    "matern52": ("tradicional", "Matérn 5/2", "(1 + √5γr + 5γ²r²/3)·exp(−√5γr)", "γ > 0"),
    "chi2": ("tradicional", "Chi cuadrado exponencial", "exp(−γ Σ (xᵢ − yᵢ)²/(xᵢ + yᵢ))", "γ > 0 y datos ≥ 0"),
    "chisq": ("tradicional", "Chi cuadrado aditivo", "−Σ (xᵢ − yᵢ)²/(xᵢ + yᵢ)", "Solo condicionalmente"),
    "triangle": ("propuesto", "Triangular", "máx(0, 1 − ‖x − y‖/γ)", "Garantizado solo con 1 variable"),
    "radial_basic": ("propuesto", "Base radial por variable", "(Σ exp(−γ(xᵢ − yᵢ)²))^d", "γ > 0 y d entero"),
    "rquadratic": ("propuesto", "Cuadrático racional", "1 − r²/(r² + c)", "c > 0"),
    "canberra": ("propuesto", "Canberra", "1 − (γ/n) Σ |xᵢ − yᵢ|/(|xᵢ| + |yᵢ|)", "γ ≤ 1 y datos ≥ 0"),
    "truncated": ("propuesto", "Truncado", "(1/n) Σ máx(0, 1 − |xᵢ − yᵢ|/γ)", "γ > 0"),
    "hyperbolic": ("propuesto", "Hiperbólico", "tanh(γ⟨x, y⟩ + c)", "No en general"),
    "mrbf": ("otro", "RBF de exponente p", "exp(−γ Σ |xᵢ − yᵢ|^p), p = grado", "0 < p ≤ 2"),
    "polynomial": ("otro", "Polinómico con c = 1", "(γ⟨x, y⟩ + 1)^d", "d entero"),
    "wendland": ("otro", "Wendland (soporte compacto)", "(1 − r/γ)₊^m·(m·r/γ + 1), m = ⌊n/2⌋ + 3", "γ > 0"),
}
GROUP_LABELS = {"tradicional": "Tradicionales", "propuesto": "Propuestos en el TFM", "otro": "Otros"}


class SpecError(ValueError):
    """Árbol de composición mal formado (mensaje para el usuario)."""


# ------------------------------------------------------------------ validación
def _num(v, name: str, lo: float, hi: float, integer: bool = False) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise SpecError(f"{name} debe ser un número")
    if not lo <= v <= hi:
        raise SpecError(f"{name} debe estar entre {lo:g} y {hi:g}")
    if integer:
        if float(v) != int(v):
            raise SpecError(f"{name} debe ser un entero")
        return int(v)
    return float(v)


def validate_tree(raw, features: list[str] | None = None) -> dict:
    """Devuelve un árbol limpio o lanza SpecError. Con features comprueba los nombres y resuelve las columnas."""
    leaves = [0]

    def walk(node, depth: int) -> dict:
        if not isinstance(node, dict):
            raise SpecError("Cada elemento del kernel debe ser un objeto")
        op = node.get("op")
        if op == "kernel":
            leaves[0] += 1
            if leaves[0] > MAX_LEAVES:
                raise SpecError(f"Se admiten hasta {MAX_LEAVES} kernels")
            name = node.get("kernel")
            if name not in CATALOG:
                raise SpecError(f"Kernel desconocido: {str(name)[:40]}")
            out = {"op": "kernel", "kernel": name}
            usage = PARAM_USAGE[name]
            if "gamma" in usage:
                out["gamma"] = _num(node.get("gamma", 1.0), "gamma", 1e-9, 1e6)
            if "degree" in usage:
                out["degree"] = _num(node.get("degree", 2), "El grado", 1, 10, integer=True)
            if "coef0" in usage:
                out["coef0"] = _num(node.get("coef0", 1.0 if name in ("poly", "rquadratic") else 0.0), "coef0", -1e6, 1e6)
            sel = node.get("features")
            if sel:
                if not isinstance(sel, list) or not all(isinstance(s, str) and len(s) <= 80 for s in sel):
                    raise SpecError("Las variables del kernel deben ser una lista de nombres")
                sel = list(dict.fromkeys(sel))
                out["features"] = sel
                if features is not None:
                    lacking = [s for s in sel if s not in features]
                    if lacking:
                        raise SpecError("El kernel usa variables que no están en los datos: " + ", ".join(lacking))
                    out["cols"] = [features.index(s) for s in sel]
                elif isinstance(node.get("cols"), list) and len(node["cols"]) == len(sel):
                    out["cols"] = [_num(c, "Columna", 0, 10_000, integer=True) for c in node["cols"]]
            return out
        if depth >= MAX_OPS_DEPTH:
            raise SpecError(f"Se admiten hasta {MAX_OPS_DEPTH} niveles de operaciones")
        if op in NARY:
            kids = node.get("children")
            if not isinstance(kids, list) or len(kids) < 2:
                raise SpecError("La suma y el producto necesitan al menos dos kernels")
            out = {"op": op, "children": [walk(k, depth + 1) for k in kids]}
            if op == "sum":
                w = node.get("weights") or [1.0] * len(kids)
                if not isinstance(w, list) or len(w) != len(kids):
                    raise SpecError("La suma necesita un peso por kernel")
                out["weights"] = [_num(v, "El peso", -1e6, 1e6) for v in w]
                if not any(out["weights"]):
                    raise SpecError("Algún peso de la suma debe ser distinto de 0")
            return out
        if op in UNARY:
            out = {"op": op, "child": walk(node.get("child"), depth + 1)}
            if op == "scale":
                out["a"] = _num(node.get("a", 1.0), "La escala", -1e6, 1e6)
                if out["a"] == 0:
                    raise SpecError("La escala debe ser distinta de 0")
            elif op == "shift":
                out["c"] = _num(node.get("c", 1.0), "El desplazamiento", -1e6, 1e6)
            elif op == "power":
                out["d"] = _num(node.get("d", 2), "La potencia", 1, 10, integer=True)
            return out
        raise SpecError(f"Operación no permitida: {str(op)[:40]}")

    return walk(raw, 0)


def iter_leaves(tree: dict):
    if tree["op"] == "kernel":
        yield tree
    else:
        for k in tree.get("children") or [tree["child"]]:
            yield from iter_leaves(k)


def needs_nonneg(tree: dict) -> bool:
    return any(leaf["kernel"] in NONNEG for leaf in iter_leaves(tree))


# ------------------------------------------------------------------ evaluación
def leaf_gram(leaf: dict, X: np.ndarray, Y: np.ndarray) -> np.ndarray:
    cols = leaf.get("cols")
    if cols is not None:
        X, Y = X[:, cols], Y[:, cols]
    elif leaf.get("features"):
        raise SpecError("Las variables del kernel no se han asociado a columnas de los datos")
    name, g, d, c = leaf["kernel"], leaf.get("gamma", 1.0), leaf.get("degree", 2), leaf.get("coef0", 0.0)
    if name == "linear":
        return X @ Y.T
    if name == "poly":
        return (g * (X @ Y.T) + c) ** d
    if name == "rbf":
        from scipy.spatial.distance import cdist

        return np.exp(-g * cdist(X, Y, "sqeuclidean"))
    return make_kernel(name, g, degree=d, coef0=c)(X, Y)


def _leaf_diag(leaf: dict, X: np.ndarray) -> np.ndarray:
    """K(x, x) sin formar la matriz."""
    if leaf.get("cols") is not None:
        X = X[:, leaf["cols"]]
    name, g, d, c = leaf["kernel"], leaf.get("gamma", 1.0), leaf.get("degree", 2), leaf.get("coef0", 0.0)
    sq = np.einsum("ij,ij->i", X, X)
    if name == "linear":
        return sq
    if name == "poly":
        return (g * sq + c) ** d
    if name == "polynomial":
        return (g * sq + 1.0) ** d
    if name in ("sigmoid", "hyperbolic"):
        return np.tanh(g * sq + c)
    if name == "cosine":
        return (sq > 0).astype(float)
    if name == "radial_basic":
        return np.full(len(X), float(X.shape[1]) ** d)
    if name == "chisq":
        return np.zeros(len(X))
    return np.ones(len(X))


def gram(tree: dict, X: np.ndarray, Y: np.ndarray) -> np.ndarray:
    op = tree["op"]
    if op == "kernel":
        return leaf_gram(tree, X, Y)
    if op == "sum":
        out = None
        for w, k in zip(tree["weights"], tree["children"]):
            G = w * gram(k, X, Y)
            out = G if out is None else out + G
        return out
    if op == "product":
        out = None
        for k in tree["children"]:
            G = gram(k, X, Y)
            out = G if out is None else out * G
        return out
    K = gram(tree["child"], X, Y)
    if op == "scale":
        return tree["a"] * K
    if op == "shift":
        return K + tree["c"]
    if op == "power":
        return K ** tree["d"]
    if op == "exp":
        if K.size and K.max() > 500:
            raise SpecError("exp(K) desborda: reduzca la escala del kernel interior")
        return np.exp(K)
    dx, dy = diag(tree["child"], X), diag(tree["child"], Y)
    if (dx <= 0).any() or (dy <= 0).any():
        raise SpecError("No se puede normalizar: K(x, x) debe ser positivo en todos los puntos")
    return K / np.sqrt(dx)[:, None] / np.sqrt(dy)[None, :]


def diag(tree: dict, X: np.ndarray) -> np.ndarray:
    op = tree["op"]
    if op == "kernel":
        return _leaf_diag(tree, X)
    if op == "sum":
        return sum(w * diag(k, X) for w, k in zip(tree["weights"], tree["children"]))
    if op == "product":
        out = np.ones(len(X))
        for k in tree["children"]:
            out = out * diag(k, X)
        return out
    d = diag(tree["child"], X)
    if op == "scale":
        return tree["a"] * d
    if op == "shift":
        return d + tree["c"]
    if op == "power":
        return d ** tree["d"]
    if op == "exp":
        return np.exp(d)
    return np.ones(len(X))


class CompositeKernel:
    """Kernel compuesto invocable y picklable: K = CompositeKernel(árbol)(X, Y)."""

    def __init__(self, tree: dict):
        self.tree = validate_tree(tree)

    def __call__(self, X, Y) -> np.ndarray:
        X, Y = _as2d(X), _as2d(Y)
        out = np.empty((X.shape[0], Y.shape[0]))
        for s in range(0, X.shape[0], BLOCK):
            out[s:s + BLOCK] = gram(self.tree, X[s:s + BLOCK], Y)
        return out


# ------------------------------------------------------------------ texto
def _fmt(v) -> str:
    return f"{v:.4g}".replace(".", ",")


def formula(tree: dict) -> str:
    op = tree["op"]
    if op == "kernel":
        sym = {"gamma": "γ", "degree": "d", "coef0": "c"}
        args = [f"{sym[k]}={_fmt(tree[k])}" for k in ("gamma", "degree", "coef0") if k in tree]
        if tree.get("features"):
            args.append("{" + ", ".join(tree["features"]) + "}")
        return tree["kernel"] + (f"({'; '.join(args)})" if args else "")
    if op == "sum":
        return " + ".join((f"{_fmt(w)}·" if w != 1 else "") + _paren(k, "sum") for w, k in
                          zip(tree["weights"], tree["children"])).replace("+ -", "− ")
    if op == "product":
        return " × ".join(_paren(k, "product") for k in tree["children"])
    inner = formula(tree["child"])
    if op == "scale":
        return f"{_fmt(tree['a'])}·{_paren(tree['child'], 'product')}"
    if op == "shift":
        return f"({inner} + {_fmt(tree['c'])})"
    if op == "power":
        return f"({inner})^{tree['d']}"
    return f"{'exp' if op == 'exp' else 'norm'}({inner})"


def _paren(node: dict, parent: str) -> str:
    text = formula(node)
    return f"({text})" if node["op"] == "sum" else text


# ------------------------------------------------------------------ parámetros ajustables en la búsqueda
def tunables(tree: dict) -> list[dict]:
    """Pesos de las sumas y gamma de las hojas, con una ruta estable para ponerlos de nuevo."""
    out = []

    def walk(node, path):
        if node["op"] == "kernel":
            if "gamma" in node:
                out.append({"key": f"gamma{path or '/'}", "path": path, "kind": "gamma", "kernel": node["kernel"]})
            return
        if node["op"] == "sum":
            for i in range(len(node["weights"])):
                out.append({"key": f"peso{path}/{i}", "path": path, "kind": "weight", "index": i})
        for i, k in enumerate(node.get("children") or [node["child"]]):
            walk(k, f"{path}/{i}")

    walk(tree, "")
    return out


def with_values(tree: dict, values: dict) -> dict:
    """Copia del árbol con los valores ajustables {clave: valor}."""
    new = copy.deepcopy(tree)
    for t in tunables(tree):
        if t["key"] not in values:
            continue
        node = new
        for i in [int(p) for p in t["path"].split("/") if p]:
            node = (node.get("children") or [node.get("child")])[i]
        if t["kind"] == "gamma":
            node["gamma"] = float(values[t["key"]])
        else:
            node["weights"][t["index"]] = float(values[t["key"]])
    return new


assert set(CATALOG) == (set(KERNEL_REGISTRY) - {"can", "tru"}) | SKLEARN_NATIVE
