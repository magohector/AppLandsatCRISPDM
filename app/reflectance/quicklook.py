"""Imágenes del conjunto, como la Figura 3 del artículo:
(a) escenas.png:   el conjunto de imágenes que cubre el área. Cada color es una escena y se muestra el contorno de
                   Nariño.
(b) compuesto.png: la imagen recortada y filtrada. Color real en los píxeles válidos; nubes calientes en naranja,
                   nubes frías en cian, ambiguos en amarillo y nulos en gris.
Además guarda compuesto.tif (7 bandas + clase, EPSG:3857), el «bitmap TIFF» del artículo.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .preprocess import AMBIG, BAND_COLS, COLD, HOT, NULL, VALID, Grid

PALETTE = [(31, 119, 180), (255, 127, 14), (44, 160, 44), (214, 39, 40), (148, 103, 189), (140, 86, 75),
           (227, 119, 194), (127, 127, 127), (188, 189, 34), (23, 190, 207)]
CLASS_RGB = {HOT: (255, 140, 0), COLD: (0, 200, 230), AMBIG: (250, 220, 40), NULL: (170, 170, 170)}
OUTSIDE = (255, 255, 255)
MAX_SIDE = 900


def _outline(grid: Grid) -> np.ndarray:
    m = grid.inside
    edge = np.zeros_like(m)
    edge[1:, :] |= m[1:, :] != m[:-1, :]
    edge[:, 1:] |= m[:, 1:] != m[:, :-1]
    return edge & m


def _save(rgb: np.ndarray, path: Path) -> None:
    from PIL import Image
    img = Image.fromarray(rgb.astype(np.uint8), "RGB")
    scale = max(1, int(MAX_SIDE / max(img.size)))
    if scale > 1:
        img = img.resize((img.width * scale, img.height * scale), Image.NEAREST)
    img.save(path, optimize=True)


def scenes_png(grid: Grid, first_cover: np.ndarray, path: Path) -> None:
    rgb = np.full(grid.shape + (3,), OUTSIDE, dtype=np.uint8)
    rgb[grid.inside] = (225, 225, 225)
    for i in range(int(first_cover.max()) + 1 if first_cover.size else 0):
        rgb[first_cover == i] = PALETTE[i % len(PALETTE)]
    rgb[_outline(grid)] = (0, 0, 0)
    _save(rgb, path)


def _stretch(a: np.ndarray) -> np.ndarray:
    v = a[~np.isnan(a)]
    if v.size == 0:
        return np.zeros_like(a)
    lo, hi = np.percentile(v, (2, 98))
    return np.clip((a - lo) / (hi - lo if hi > lo else 1.0), 0, 1)


def composite_png(grid: Grid, comp: dict, satellite: str, path: Path) -> None:
    b = comp["bands"]
    idx = (2, 1, 0) if satellite == "landsat7" else (0, 3, 2)      # rojo, verde, azul
    rgb = np.full(grid.shape + (3,), OUTSIDE, dtype=np.uint8)
    if not np.isnan(b[idx[1]]).all():
        color = np.stack([_stretch(b[i]) for i in idx], axis=-1)
        ok = comp["cls"] == VALID
        rgb[ok] = (np.nan_to_num(color[ok]) * 255).astype(np.uint8)
    for code, c in CLASS_RGB.items():
        rgb[(comp["cls"] == code) & grid.inside] = c
    rgb[_outline(grid)] = (0, 0, 0)
    _save(rgb, path)


def composite_tif(grid: Grid, comp: dict, path: Path) -> None:
    import rasterio
    data = np.concatenate([comp["bands"].astype(np.float32), comp["cls"][None].astype(np.float32)])
    with rasterio.open(path, "w", driver="GTiff", height=grid.height, width=grid.width, count=data.shape[0],
                       dtype="float32", crs="EPSG:3857", transform=grid.transform, nodata=np.nan,
                       compress="deflate") as ds:
        ds.write(data)
        for i, name in enumerate(BAND_COLS + ["clase"], start=1):
            ds.set_band_description(i, name)
