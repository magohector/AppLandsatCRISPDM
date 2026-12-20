"""Comprobación de la condición de Mercer de un kernel compuesto (sprint 12).

1. Por reglas: propiedades de cierre de los kernels semidefinidos positivos (SDP). Es la única prueba general.
2. Numérica: valores propios de la matriz de Gram. Puede refutar la propiedad, nunca demostrarla.

Niveles de la regla: "sdp" (semidefinido positivo), "cond" (condicionalmente: Σv = 0 ⇒ vᵀKv ≥ 0, suficiente en una SVM
con término independiente porque el dual exige Σβ = 0) y "sin" (sin garantía)."""
from __future__ import annotations

import numpy as np

MAX_ROWS = 600
RANK = {"sdp": 2, "cond": 1, "sin": 0}


def leaf_rule(leaf: dict, n_features: int, nonneg: bool) -> tuple[str, str]:
    name, g, d, c = leaf["kernel"], leaf.get("gamma"), leaf.get("degree"), leaf.get("coef0")
    dim = len(leaf["features"]) if leaf.get("features") else n_features
    if name in ("linear", "cosine"):
        return "sdp", f"{name} es un producto interno"
    if name in ("rbf", "laplacian", "matern32", "matern52", "wendland", "truncated", "radial_basic", "polynomial"):
        return "sdp", f"{name} es SDP con γ > 0"
    if name == "poly":
        return ("sdp", "poly es SDP con c ≥ 0") if c >= 0 else ("sin", "poly con c < 0 no tiene garantía")
    if name == "rquadratic":
        if c > 0:
            return "sdp", "rquadratic es SDP con c > 0"
        return "sin", ("rquadratic con c = 0 es la matriz identidad: no relaciona puntos distintos" if c == 0
                       else "rquadratic con c < 0 no tiene garantía")
    if name == "canberra":
        if g <= 1 and nonneg:
            return "sdp", "canberra es SDP con γ ≤ 1 y datos ≥ 0"
        return "sin", "canberra con " + ("γ > 1" if g > 1 else "datos negativos") + " no tiene garantía"
    if name == "triangle":
        return (("sdp", "triangle es SDP con una variable") if dim == 1 else
                ("sin", f"triangle con {dim} variables no tiene garantía (use wendland)"))
    if name == "mrbf":
        return ("sdp", "mrbf es SDP con p ≤ 2") if d <= 2 else ("sin", "mrbf con p > 2 no tiene garantía")
    if name == "chi2":
        return ("sdp", "chi2 es SDP con datos ≥ 0") if nonneg else ("sin", "chi2 exige datos ≥ 0")
    if name == "chisq":
        return (("cond", "chisq es condicionalmente SDP con datos ≥ 0") if nonneg else
                ("sin", "chisq exige datos ≥ 0"))
    return "sin", f"{name} (tangente hiperbólica) no es SDP en general"


def rules(tree: dict, n_features: int, nonneg: bool) -> tuple[str, list[str]]:
    """(nivel, razones). Cada razón explica qué kernel u operación conserva o rompe la propiedad."""
    op = tree["op"]
    if op == "kernel":
        level, why = leaf_rule(tree, n_features, nonneg)
        return level, [why]
    if op in ("sum", "product"):
        parts = [rules(k, n_features, nonneg) for k in tree["children"]]
        why = [w for _, ws in parts for w in ws]
        worst = min((lv for lv, _ in parts), key=RANK.get)
        if op == "sum":
            if min(tree["weights"]) < 0:
                return "sin", why + ["La suma tiene un peso negativo: se pierde la garantía"]
            used = [lv for (lv, _), w in zip(parts, tree["weights"]) if w > 0]
            worst = min(used, key=RANK.get)
            return worst, why + ["La suma con pesos ≥ 0 conserva la propiedad"]
        if worst == "sdp":
            return "sdp", why + ["El producto elemento a elemento la conserva (teorema de Schur)"]
        return "sin", why + ["El producto exige que todos los factores sean SDP"]
    level, why = rules(tree["child"], n_features, nonneg)
    if op == "scale":
        return (level, why + ["La escala a > 0 la conserva"]) if tree["a"] > 0 else \
            ("sin", why + ["La escala a < 0 invierte los valores propios"])
    if op == "shift":
        if level == "sdp" and tree["c"] >= 0:
            return "sdp", why + ["El desplazamiento c ≥ 0 la conserva"]
        if level != "sin":
            return "cond", why + ["El desplazamiento negativo solo la conserva condicionalmente"]
        return "sin", why
    if op == "power":
        return ("sdp", why + ["La potencia entera la conserva (producto de K consigo mismo)"]) if level == "sdp" else \
            ("sin", why + ["La potencia exige un kernel SDP"])
    if op == "exp":
        return ("sdp", why + ["La exponencial de un kernel SDP o condicional es SDP (Schoenberg)"]) if level != "sin" \
            else ("sin", why)
    return ("sdp", why + ["La normalización la conserva"]) if level == "sdp" else \
        ("sin", why + ["La normalización exige un kernel SDP"])


def numeric(K: np.ndarray) -> dict:
    """Simetría y menor valor propio de la Gram sin centrar y centrada (la que importa con Σβ = 0)."""
    n = len(K)
    asym = float(np.abs(K - K.T).max()) if n else 0.0
    S = (K + K.T) / 2
    ev = np.linalg.eigvalsh(S)
    m = S.mean(axis=0)
    C = S - m[None, :] - m[:, None] + m.mean()
    ec = np.linalg.eigvalsh(C)
    top = max(abs(ev[0]), abs(ev[-1]), np.finfo(float).tiny)
    tol = 10 * n * np.finfo(float).eps * top         # redondeo del cálculo de la Gram y de los valores propios
    tol_c = 10 * n * np.finfo(float).eps * max(top, abs(ec[0]), abs(ec[-1]))
    return {"n": n, "asimetria": asym, "min": float(ev[0]), "max": float(ev[-1]), "min_centrada": float(ec[0]),
            "tolerancia": float(tol), "sdp": bool(ev[0] >= -tol), "cond": bool(ec[0] >= -tol_c),
            "negativos": int((ev < -tol).sum()), "rango": int((ev > tol).sum()),
            "condicion": float(ev[-1] / ev[0]) if ev[0] > tol else None, "espectro": [float(v) for v in ev[::-1]]}


VERDICTS = {
    "construccion": ("ok", "Válido por construcción",
                     "Sus partes y operaciones garantizan que es semidefinido positivo con cualquier conjunto de datos."),
    "condicional": ("ok", "Condicionalmente válido",
                    "No es semidefinido positivo, pero sí sobre vectores que suman 0. Basta en una SVM con término "
                    "independiente, porque el dual exige Σβ = 0."),
    "sin_contraejemplo": ("warn", "Sin contraejemplo en estos datos",
                          "No hay garantía general. En esta muestra no aparecen valores propios negativos, pero con "
                          "otros datos podrían aparecer."),
    "condicional_datos": ("warn", "Solo condicional en estos datos",
                          "Tiene valores propios negativos, pero ninguno tras centrar la matriz. En esta muestra el dual "
                          "con término independiente es convexo; con otros datos podría no serlo."),
    "no_sdp": ("bad", "No es semidefinido positivo",
               "La matriz tiene valores propios negativos: el dual deja de ser convexo. El algoritmo puede parar en un "
               "punto estacionario, y cumplir las KKT ya no asegura el óptimo global."),
}


def verdict(level: str, num: dict) -> dict:
    key = ("construccion" if level == "sdp" else "condicional" if level == "cond" else
           "sin_contraejemplo" if num["sdp"] else "condicional_datos" if num["cond"] else "no_sdp")
    tone, title, text = VERDICTS[key]
    return {"clave": key, "tono": tone, "titulo": title, "texto": text,
            "convexo": key in ("construccion", "condicional") or bool(num["cond"])}


def check(tree: dict, K: np.ndarray, n_features: int, nonneg: bool) -> dict:
    level, why = rules(tree, n_features, nonneg)
    num = numeric(K)
    return {"regla": level, "razones": list(dict.fromkeys(why)), "numerico": num, "veredicto": verdict(level, num)}
