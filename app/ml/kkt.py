"""Condiciones de Karush-Kuhn-Tucker de ε-SVR y SVC sobre un kernel ya evaluado (sprint 12).

ε-SVR:  mín ½‖w‖² + C Σ(ξᵢ + ξᵢ*)      dual:  máx −½βᵀKβ − ε Σ|βᵢ| + yᵀβ,  Σβᵢ = 0,  |βᵢ| ≤ C     (β = α − α*)
SVC:    mín ½‖w‖² + C Σξᵢ               dual:  máx Σαᵢ − ½βᵀKβ,            Σβᵢ = 0,  0 ≤ αᵢ ≤ C  (βᵢ = yᵢαᵢ)

En ambos w = Σβᵢφ(xᵢ) y f(x) = Σβᵢ K(xᵢ, x) + b. Con un kernel SDP el problema es convexo y las KKT son necesarias y
suficientes: la brecha de dualidad es 0 en el óptimo. Todo se calcula a partir de la matriz de Gram."""
from __future__ import annotations

import warnings

import numpy as np
from sklearn.exceptions import ConvergenceWarning
from sklearn.svm import SVC, SVR

MAX_ITER = 300_000
GROUPS_REG = ("Dentro del tubo", "Vector de soporte libre", "Vector de soporte acotado")
GROUPS_CLF = ("Fuera del margen", "Vector de soporte libre", "Vector de soporte acotado")


def _fit(K, y, task: str, C: float, eps: float, tol: float):
    est = SVR(kernel="precomputed", C=C, epsilon=eps, tol=tol, max_iter=MAX_ITER) if task == "regresion" else \
        SVC(kernel="precomputed", C=C, tol=tol, max_iter=MAX_ITER)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ConvergenceWarning)
        est.fit(K, y)
    beta = np.zeros(len(y))
    beta[est.support_] = np.ravel(est.dual_coef_)
    return beta, float(np.ravel(est.intercept_)[0]), int(np.max(est.n_iter_)) < MAX_ITER


def solve(K: np.ndarray, y: np.ndarray, task: str, C: float, eps: float = 0.0, tol: float | None = None) -> dict:
    """Ajusta y evalúa cada condición KKT. En clasificación y ∈ {−1, +1}. Sin `tol`, la tolerancia del algoritmo baja al
    crecer C: un error δ en el margen de un vector acotado pesa C·δ en la brecha de dualidad."""
    y = np.asarray(y, float)
    if tol is None:
        tol = float(np.clip(1e-3 / C, 1e-8, 1e-4))
    beta, b, converged = _fit(K, y, task, C, eps, tol)
    f = K @ beta + b
    quad = float(beta @ K @ beta)                       # ‖w‖² si el kernel es SDP
    edge = C * 1e-8
    if task == "regresion":
        r = y - f
        alpha = np.abs(beta)
        slack = np.maximum(0.0, np.abs(r) - eps)
        margin = np.abs(r) - eps                        # < 0 dentro del tubo, 0 en el borde, > 0 fuera
        primal = 0.5 * quad + C * slack.sum()
        dual = -0.5 * quad - eps * alpha.sum() + float(y @ beta)
        sign_bad = np.where(alpha > edge, np.maximum(0.0, eps - np.sign(beta) * r) * (alpha < C - edge), 0.0)
    else:
        r = y * f
        alpha = y * beta
        slack = np.maximum(0.0, 1.0 - r)
        margin = 1.0 - r                                # < 0 fuera del margen, 0 en el borde, > 0 dentro o mal clasificado
        primal = 0.5 * quad + C * slack.sum()
        dual = float(alpha.sum()) - 0.5 * quad
        sign_bad = np.zeros(len(y))
    zero, bound = alpha <= edge, alpha >= C - edge
    free = ~zero & ~bound
    group = np.where(zero, 0, np.where(free, 1, 2))
    # Holgura complementaria: α = 0 ⇒ margen ≤ 0;  0 < α < C ⇒ margen = 0;  α = C ⇒ margen ≥ 0
    comp = np.where(zero, np.maximum(0.0, margin), np.where(free, np.abs(margin), np.maximum(0.0, -margin)))
    comp = np.maximum(comp, np.where(free, sign_bad, 0.0))
    scale = max(1.0, abs(primal), abs(dual))
    tol_res = 10 * max(tol, 1e-4) * max(1.0, float(np.abs(y).max()))
    gap = primal - dual
    conds = [
        _cond("Estacionariedad respecto de b", "Σ βᵢ = 0", abs(float(beta.sum())), 1e-6 * max(1.0, C * len(y))),
        _cond("Factibilidad dual", "0 ≤ αᵢ ≤ C", float(max(0.0, alpha.max() - C, -alpha.min())), 1e-6 * max(1.0, C)),
        _cond("Factibilidad primal", "ξᵢ ≥ 0", 0.0, tol_res),
        _cond("Holgura: puntos con αᵢ = 0", "|rᵢ| ≤ ε" if task == "regresion" else "yᵢ f(xᵢ) ≥ 1", _mx(comp[zero]), tol_res),
        _cond("Holgura: puntos con 0 < αᵢ < C", "|rᵢ| = ε" if task == "regresion" else "yᵢ f(xᵢ) = 1", _mx(comp[free]),
              tol_res),
        _cond("Holgura: puntos con αᵢ = C", "|rᵢ| ≥ ε" if task == "regresion" else "yᵢ f(xᵢ) ≤ 1", _mx(comp[bound]),
              tol_res),
        _cond("Brecha de dualidad relativa", "(primal − dual) / escala ≈ 0", abs(gap) / scale, 1e-3),
    ]
    names = GROUPS_REG if task == "regresion" else GROUPS_CLF
    return {"beta": beta, "b": b, "f": f, "r": r, "alpha": alpha, "slack": slack, "group": group,
            "resumen": {"primal": primal, "dual": dual, "brecha": gap, "brecha_rel": gap / scale, "norma2": quad, "b": b,
                        "convergio": converged, "grupos": [{"nombre": n, "n": int((group == i).sum())}
                                                           for i, n in enumerate(names)],
                        "condiciones": conds, "cumple": all(c["ok"] for c in conds)}}


def _mx(a) -> float:
    return float(a.max()) if len(a) else 0.0


def _cond(name: str, text: str, value: float, tol: float) -> dict:
    return {"nombre": name, "condicion": text, "valor": float(value), "tolerancia": float(tol), "ok": bool(value <= tol)}


def c_path(K, y, task: str, C: float, eps: float, n: int = 9) -> list[dict]:
    """Vectores de soporte libres y acotados al variar C alrededor del valor elegido."""
    out = []
    for c in np.logspace(np.log10(C) - 2, np.log10(C) + 2, n):
        beta, _, ok = _fit(K, np.asarray(y, float), task, float(c), eps, 1e-3)
        a = np.abs(beta)
        out.append({"C": float(c), "libres": int(((a > c * 1e-8) & (a < c * (1 - 1e-8))).sum()),
                    "acotados": int((a >= c * (1 - 1e-8)).sum()), "convergio": ok})
    return out


# ------------------------------------------------------------------ datos de ejemplo
EXAMPLES = {"seno": ("regresion", "Seno con ruido (1 variable)"), "escalon": ("regresion", "Escalón con ruido (1 variable)"),
            "lunas": ("clasificacion", "Dos lunas (2 variables)"), "circulos": ("clasificacion", "Círculos (2 variables)")}


def example(name: str, n: int = 60, seed: int = 2025) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """X en [0, 1] (para que sirvan los kernels que exigen datos no negativos) e y; en clasificación y ∈ {−1, +1}."""
    rng = np.random.default_rng(seed)
    if name in ("seno", "escalon"):
        X = np.sort(rng.uniform(0, 1, n))[:, None]
        base = np.sin(2 * np.pi * X[:, 0]) if name == "seno" else np.where(X[:, 0] > 0.5, 0.8, -0.8)
        return X, base + rng.normal(0, 0.15, n), ["x1"]
    from sklearn.datasets import make_circles, make_moons

    X, c = make_moons(n, noise=0.18, random_state=seed) if name == "lunas" else \
        make_circles(n, noise=0.1, factor=0.45, random_state=seed)
    lo, hi = X.min(axis=0), X.max(axis=0)
    return (X - lo) / (hi - lo), np.where(c == 1, 1.0, -1.0), ["x1", "x2"]
