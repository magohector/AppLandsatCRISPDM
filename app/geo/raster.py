"""Malla de puntos -> matriz raster (ny, nx) y RGBA. Fila 0 = norte; columna 0 = oeste."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from rasterio.transform import from_origin

from .colors import colorize
from .grid import detect_spacing


@dataclass(frozen=True)
class GridSpec:
    """xmin/ymax = CENTRO del primer píxel (esquina superior izquierda)."""

    xmin: float
    ymax: float
    dx: float
    dy: float
    nx: int
    ny: int

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        """(west, south, east, north) bordes exteriores."""
        west = self.xmin - self.dx / 2
        south = self.ymax - (self.ny - 1) * self.dy - self.dy / 2
        east = self.xmin + (self.nx - 1) * self.dx + self.dx / 2
        north = self.ymax + self.dy / 2
        return (west, south, east, north)

    @property
    def transform(self):
        return from_origin(self.xmin - self.dx / 2, self.ymax + self.dy / 2, self.dx, self.dy)


def grid_spec_from_points(x, y) -> GridSpec:
    sp = detect_spacing(x, y)
    return GridSpec(xmin=sp["xmin"], ymax=sp["ymax"], dx=sp["dx"], dy=sp["dy"],
                    nx=sp["nx"], ny=sp["ny"])


def points_to_matrix(x, y, values, spec: GridSpec) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64).ravel()
    y = np.asarray(y, dtype=np.float64).ravel()
    v = np.asarray(values, dtype=np.float64).ravel()
    col = np.rint((x - spec.xmin) / spec.dx).astype(np.int64)
    row = np.rint((spec.ymax - y) / spec.dy).astype(np.int64)
    if col.size and (col.min() < 0 or col.max() >= spec.nx or row.min() < 0 or row.max() >= spec.ny):
        raise ValueError("Hay puntos fuera de la rejilla del raster")
    mat = np.full((spec.ny, spec.nx), np.nan, dtype=np.float64)
    mat[row, col] = v
    return mat


def apply_opacity(rgba: np.ndarray, opacity: float = 1.0) -> np.ndarray:
    """Alfa interior = round(255*opacity); alfa 0 fuera; RGB = 0 donde el alfa es 0. No modifica la entrada."""
    op = float(opacity)
    if not 0.0 < op <= 1.0:
        raise ValueError("La opacidad debe estar en el intervalo (0, 1]")
    out = np.array(rgba, dtype=np.uint8, copy=True)
    inside = out[..., 3] > 0
    out[..., 3] = np.where(inside, int(round(255 * op)), 0).astype(np.uint8)
    out[~inside, :3] = 0
    return out


def matrix_to_rgba(mat, vmin: float, vmax: float, opacity: float = 1.0) -> np.ndarray:
    return apply_opacity(colorize(mat, vmin, vmax), opacity)


def classes_to_rgba(cls_mat, palette: list[tuple[int, int, int]], opacity: float = 1.0) -> np.ndarray:
    """cls_mat (ny,nx) con índices de clase; <0 o NaN = fuera. palette[k] = (r,g,b) de la clase k."""
    c = np.asarray(cls_mat, dtype=np.float64)
    valid = np.isfinite(c) & (c >= 0)
    idx = np.where(valid, c, 0).astype(np.int64).clip(0, len(palette) - 1)
    pal = np.asarray(palette, dtype=np.uint8)
    out = np.zeros(c.shape + (4,), dtype=np.uint8)
    out[..., :3] = pal[idx]
    out[..., 3] = np.where(valid, 255, 0).astype(np.uint8)
    return apply_opacity(out, opacity)
