"""Consulta de valores de una capa en un punto (lat/lon -> EPSG:3857 -> interpolación bilineal)."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from pyproj import Transformer

from .raster import GridSpec

_T4326_3857 = Transformer.from_crs(4326, 3857, always_xy=True)


@dataclass
class LayerData:
    z: np.ndarray           # 2D float64 (NaN fuera del polígono), fila 0 = norte
    ss: np.ndarray          # 2D float64 (varianza del kriging)
    cls: np.ndarray | None  # 2D int8 (-1 fuera) o None en regresión
    spec: GridSpec          # xmin, ymax = CENTRO del primer píxel


def lonlat_to_xy(lon: float, lat: float) -> tuple[float, float]:
    x, y = _T4326_3857.transform(lon, lat)
    return float(x), float(y)


def sample_xy(layer: LayerData, x: float, y: float) -> dict:
    """Interpolación bilineal sobre vecinos finitos. Devuelve
    {"inside": bool, "value": float|None, "std": float|None, "class_index": int|None}."""
    empty = {"inside": False, "value": None, "std": None, "class_index": None}
    spec = layer.spec
    ny, nx = layer.z.shape
    fx = (x - spec.xmin) / spec.dx
    fy = (spec.ymax - y) / spec.dy
    if not (math.isfinite(fx) and math.isfinite(fy)):
        return empty
    ri, rj = int(round(fy)), int(round(fx))
    if ri < 0 or ri >= ny or rj < 0 or rj >= nx or not np.isfinite(layer.z[ri, rj]):
        return empty
    i0, j0 = int(math.floor(fy)), int(math.floor(fx))
    weights, zs, vs = [], [], []
    for di in (0, 1):
        for dj in (0, 1):
            i, j = i0 + di, j0 + dj
            if 0 <= i < ny and 0 <= j < nx and np.isfinite(layer.z[i, j]):
                wy = 1.0 - abs(fy - i)
                wx = 1.0 - abs(fx - j)
                w = max(wy, 0.0) * max(wx, 0.0)
                weights.append(w)
                zs.append(float(layer.z[i, j]))
                vs.append(float(layer.ss[i, j]) if np.isfinite(layer.ss[i, j]) else 0.0)
    w = np.asarray(weights, dtype=np.float64)
    if w.size == 0 or w.sum() <= 0:
        w = np.ones(1)
        zs, vs = [float(layer.z[ri, rj])], [float(layer.ss[ri, rj]) if np.isfinite(layer.ss[ri, rj]) else 0.0]
    w = w / w.sum()
    value = float(np.dot(w, zs))
    std = float(math.sqrt(max(float(np.dot(w, vs)), 0.0)))
    cls = None
    if layer.cls is not None:
        c = int(layer.cls[ri, rj])
        cls = c if c >= 0 else None
    return {"inside": True, "value": value, "std": std, "class_index": cls}
