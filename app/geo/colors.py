"""Rampa de color del notebook (azul -> verde -> amarillo -> naranja -> rojo)."""
from __future__ import annotations

import numpy as np

NOTEBOOK_COLORS = [(0, 0, 1), (0, 0.7, 0), (0, 1, 0), (0.9, 1, 0), (1, 0.7, 0), (1, 0.5, 0), (1, 0, 0)]


def to_hex(rgb01) -> str:
    r, g, b = (int(round(float(c) * 255)) for c in list(rgb01)[:3])
    return f"#{r:02x}{g:02x}{b:02x}"


def colorize(values, vmin: float, vmax: float, colors=NOTEBOOK_COLORS,
             n_levels: int = 100) -> np.ndarray:
    """Valores -> RGBA uint8 (...,4). NaN -> alfa 0. Cuantiza a n_levels niveles."""
    v = np.asarray(values, dtype=np.float64)
    finite = np.isfinite(v)
    if vmax == vmin:
        t = np.zeros_like(v)
    else:
        t = np.clip((v - vmin) / (vmax - vmin), 0.0, 1.0)
    t = np.where(finite, t, 0.0)
    if n_levels > 1:
        t = np.round(t * (n_levels - 1)) / (n_levels - 1)
    cols = np.asarray(colors, dtype=np.float64)[:, :3]
    pos = np.linspace(0.0, 1.0, len(cols))
    out = np.empty(v.shape + (4,), dtype=np.uint8)
    for ch in range(3):
        out[..., ch] = np.rint(np.interp(t, pos, cols[:, ch]) * 255).astype(np.uint8)
    out[..., 3] = np.where(finite, 255, 0).astype(np.uint8)
    return out


def legend_stops(vmin: float, vmax: float, colors=NOTEBOOK_COLORS, n: int = 7) -> list[dict]:
    values = np.linspace(vmin, vmax, n)
    rgba = colorize(values, vmin, vmax, colors=colors, n_levels=100)
    return [
        {"value": float(val), "color": to_hex(rgba[i, :3] / 255.0)}
        for i, val in enumerate(values)
    ]


def class_palette(k: int) -> list[tuple[int, int, int]]:
    """K colores ordinales (frío → cálido) tomados de la rampa del notebook en los puntos medios (i+0.5)/K."""
    t = (np.arange(int(k)) + 0.5) / int(k)
    rgba = colorize(t, 0.0, 1.0)
    return [tuple(int(c) for c in rgba[i, :3]) for i in range(int(k))]


def class_legend(edges, labels, palette=None) -> list[dict]:
    """[{value:k, color:'#rrggbb', label:'a–b u', lo:e_k, hi:e_k+1}] (value = índice de clase 0-based)."""
    k = len(edges) - 1
    pal = palette or class_palette(k)
    return [{"value": i, "color": to_hex([c / 255.0 for c in pal[i]]), "label": labels[i],
             "lo": float(edges[i]), "hi": float(edges[i + 1])} for i in range(k)]

