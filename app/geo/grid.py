"""Espaciado de mallas regulares y generación de malla dentro de un polígono."""
from __future__ import annotations

import numpy as np
import shapely

MAX_RAW_CELLS = 20_000_000


def detect_spacing(x, y) -> dict:
    x = np.asarray(x, dtype=np.float64).ravel()
    y = np.asarray(y, dtype=np.float64).ravel()
    ux = np.unique(np.round(x, 3))
    uy = np.unique(np.round(y, 3))
    if ux.size < 2 or uy.size < 2:
        raise ValueError("La malla necesita al menos dos valores distintos en cada eje")
    dx = float(np.min(np.diff(ux)))
    dy = float(np.min(np.diff(uy)))
    xmin, xmax = float(x.min()), float(x.max())
    ymin, ymax = float(y.min()), float(y.max())
    nx = int(round((xmax - xmin) / dx)) + 1
    ny = int(round((ymax - ymin) / dy)) + 1
    return {"dx": dx, "dy": dy, "nx": nx, "ny": ny,
            "xmin": xmin, "xmax": xmax, "ymin": ymin, "ymax": ymax}


def generate_grid(polygon_3857, dx: float, dy: float | None = None,
                  max_points: int = 1_000_000) -> tuple[np.ndarray, np.ndarray]:
    dy = dx if dy is None else dy
    if dx <= 0 or dy <= 0:
        raise ValueError("La resolución debe ser positiva")
    minx, miny, maxx, maxy = polygon_3857.bounds
    xs = np.arange(minx, maxx + dx * 0.5, dx)
    ys = np.arange(miny, maxy + dy * 0.5, dy)
    if xs.size * ys.size > MAX_RAW_CELLS:
        raise ValueError("La resolución es demasiado fina para el polígono")
    XX, YY = np.meshgrid(xs, ys)
    mask = shapely.contains_xy(polygon_3857, XX, YY)
    x = XX[mask].astype(np.float64)
    y = YY[mask].astype(np.float64)
    if x.size == 0:
        raise ValueError("La malla quedó vacía: ninguna celda cae dentro del polígono")
    if x.size > max_points:
        raise ValueError(
            f"La malla tendría {x.size} puntos (máximo {max_points}); aumente la resolución en metros"
        )
    return x, y
