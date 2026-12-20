"""Irradiancia SINTÉTICA para R2 (Ec. 26: R2 = π*(irradiance_grid_450)).

No hay datos reales de estaciones en la app: se generan valores con la misma estructura y distribución que la
variable objetivo `value` de landsat_model.csv (434 estaciones, media 209,9, desv. 17,3, rango 188,5-247,3,
bimodal y creciente hacia el oriente). Cada valor queda marcado como sintético en la base y en el dataset.

Método: se eligen N puntos de la malla con datos de reflectancia (las «estaciones»), se construye un campo
espacial suave (tendencia lineal con el signo observado + bultos gaussianos) y se transforma por rangos a los
cuantiles de la distribución objetivo. Así la distribución marginal coincide con la del dataset de referencia y
los valores vecinos se parecen, como en una variable física.
"""
from __future__ import annotations

import numpy as np

# Cuantiles 0 %, 2,5 %, ..., 100 % de `value` en landsat_model.csv (434 filas) y correlaciones de referencia.
TARGET_QUANTILES = [
    188.50, 192.10, 192.90, 193.30, 194.03, 194.60, 195.00, 195.28, 195.76, 196.10, 196.30, 196.60, 196.70,
    197.10, 197.50, 197.70, 197.90, 198.20, 198.40, 198.80, 199.10, 199.43, 200.80, 202.70, 206.60, 211.72,
    215.32, 221.00, 223.91, 225.68, 228.30, 229.36, 231.70, 232.82, 234.40, 235.00, 236.44, 237.76, 239.77,
    241.77, 247.30]
TARGET_N = 434
TARGET_CORR_X, TARGET_CORR_Y = 0.72, -0.50        # corr(value, x_3857) y corr(value, y_3857) en la referencia


def quantiles_from(values) -> list[float]:
    """Cuantiles (41 niveles) de una serie de referencia, p. ej. la columna value de un CSV del proyecto."""
    v = np.asarray(values, dtype=float)
    v = v[np.isfinite(v)]
    if v.size < 10:
        raise ValueError("La referencia necesita al menos 10 valores de irradiancia")
    return [float(q) for q in np.quantile(v, np.linspace(0, 1, len(TARGET_QUANTILES)))]


def synthetic_field(x: np.ndarray, y: np.ndarray, seed: int) -> np.ndarray:
    """Campo suave: tendencia lineal (oriente ↑, norte ↓) + 6 bultos gaussianos de ancho 10-40 % de la extensión."""
    rng = np.random.default_rng(seed)
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    sx, sy = max(np.ptp(x), 1.0), max(np.ptp(y), 1.0)
    u, v = (x - x.min()) / sx, (y - y.min()) / sy
    f = 1.6 * TARGET_CORR_X * u + 1.6 * TARGET_CORR_Y * v
    for _ in range(6):
        cu, cv, w = rng.uniform(0, 1), rng.uniform(0, 1), rng.uniform(0.1, 0.4)
        f += rng.normal(0, 0.6) * np.exp(-((u - cu) ** 2 + (v - cv) ** 2) / (2 * w * w))
    return f + rng.normal(0, 0.05, size=f.shape)


def to_quantiles(field: np.ndarray, quantiles=TARGET_QUANTILES) -> np.ndarray:
    """Transformación por rangos: el i-ésimo menor valor del campo recibe el cuantil (i / (n-1))."""
    n = field.size
    if n == 1:
        return np.array([float(np.median(quantiles))])
    ranks = np.empty(n)
    ranks[np.argsort(field, kind="stable")] = np.arange(n) / (n - 1)
    levels = np.linspace(0, 1, len(quantiles))
    return np.round(np.interp(ranks, levels, np.asarray(quantiles, float)), 1)


def generate(points_x, points_y, n: int = TARGET_N, seed: int = 2019, quantiles=TARGET_QUANTILES) -> dict:
    """Elige n estaciones entre los puntos dados y les asigna irradiancia sintética. Devuelve x, y, value."""
    px = np.asarray(points_x, float)
    py = np.asarray(points_y, float)
    if px.size == 0:
        raise ValueError("No hay puntos de reflectancia para ubicar estaciones (procese primero en el módulo 2)")
    n = int(max(1, min(n, px.size)))
    rng = np.random.default_rng(seed)
    idx = np.sort(rng.choice(px.size, size=n, replace=False))
    x, y = px[idx], py[idx]
    return {"x": x, "y": y, "value": to_quantiles(synthetic_field(x, y, seed), quantiles)}
