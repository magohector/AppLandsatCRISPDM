"""Sistemas de referencia. Cálculo en EPSG:3857 (metros); web en EPSG:4326."""
from __future__ import annotations

from functools import lru_cache

import numpy as np
import pyproj

CALC_EPSG = 3857
WEB_EPSG = 4326


@lru_cache(maxsize=None)
def transformer(src: int, dst: int) -> pyproj.Transformer:
    return pyproj.Transformer.from_crs(f"EPSG:{int(src)}", f"EPSG:{int(dst)}", always_xy=True)


def to_3857(x, y, src_epsg: int) -> tuple[np.ndarray, np.ndarray]:
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    if int(src_epsg) == CALC_EPSG:
        return x, y
    tx, ty = transformer(int(src_epsg), CALC_EPSG).transform(x, y)
    return np.asarray(tx, dtype=np.float64), np.asarray(ty, dtype=np.float64)


def bounds_to_4326(west, south, east, north, src_epsg: int = 3857) -> dict:
    w, s, e, n = transformer(int(src_epsg), WEB_EPSG).transform_bounds(west, south, east, north)
    return {"west": float(w), "south": float(s), "east": float(e), "north": float(n)}
