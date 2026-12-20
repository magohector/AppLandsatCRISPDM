"""Lectura de una escena sobre los puntos de la malla de 450 m: primero la banda de calidad y después, solo en los
puntos despejados, las siete bandas."""
from __future__ import annotations

import numpy as np

from ..reflectance.preprocess import AMBIG, BAND_COLS, HOT, VALID, landsat_scale, modis_classes, modis_scale
from .catalog import band_assets, base_of, qa_asset
from .cog import Band, Meter, RangeFile

MIN_POINTS = 50                 # con menos puntos despejados la escena se registra como vacía
REDUCED_LEVEL = 1               # segunda reducción del COG de Landsat: 120 m
READ_MODES = {"completa": "Resolución completa (30 m)", "reducida": "Reducida (promedio de 120 m)"}


def landsat_classes(qa: np.ndarray) -> np.ndarray:
    """Banda QA_PIXEL de la Colección 2 (algoritmo CFMask), igual en Landsat 7, 8 y 9.
    Nube -> HOT; nube dilatada, cirro o sombra -> AMBIG; lo demás -> VALID. El relleno se trata aparte."""
    q = np.nan_to_num(qa, nan=1).astype(np.int64)
    out = np.full(q.shape, VALID, dtype=np.uint8)
    out[(q & 0b10110) != 0] = AMBIG
    out[(q & 0b01000) != 0] = HOT
    return out


class Points:
    """Centros de las celdas de la malla (EPSG:3857) y sus coordenadas en otros sistemas, calculadas una vez por zona."""

    def __init__(self, grid):
        self.grid = grid
        self.ids, self.x, self.y = grid.centers()
        self._cache: dict = {}

    def __len__(self):
        return len(self.ids)

    def to(self, crs):
        from pyproj import CRS, Transformer

        key = crs.to_wkt()
        if key not in self._cache:
            tr = Transformer.from_crs(3857, CRS.from_wkt(key), always_xy=True)
            self._cache[key] = tr.transform(self.x, self.y)
        return self._cache[key]


def read_scene(scene: dict, points: Points, session, sign, meter: Meter, mode: str = "completa",
               should_cancel=lambda: False) -> dict:
    """scene: sensor y archivos {asset: url}. sign(url): url lista para descargar.

    Devuelve ids (puntos válidos), bands (n × 7) y los conteos de calidad."""
    sensor = scene["sensor"]
    modis = base_of(sensor) == "modis"
    assets, qa_name = band_assets(sensor), qa_asset(sensor)
    need = [a for c, a in assets.items() if modis or c != "band6"] + [qa_name]
    missing = [a for a in need if a not in scene["archivos"]]
    if missing:
        raise ValueError("faltan archivos en la escena: " + ", ".join(missing))

    def sample(asset, keep=None, level=None):
        fh = RangeFile(session, lambda: sign(scene["archivos"][asset]), meter, should_cancel, timeout=(15, 45))
        with Band(fh, level) as b:
            x, y = points.to(b.ds.crs)
            row, col = b.locate(x if keep is None else x[keep], y if keep is None else y[keep])
            return b.sample(row, col)

    qa = sample(qa_name)
    covered = ~np.isnan(qa)
    if not modis:
        covered &= (np.nan_to_num(qa, nan=1).astype(np.int64) & 1) == 0
    cls = modis_classes(qa) if modis else landsat_classes(qa)
    keep = np.flatnonzero(covered & (cls == VALID))
    counts = {"datos": int(covered.sum()), "nubosos": int((covered & (cls != VALID) & (cls != AMBIG)).sum()),
              "dudosos": int((covered & (cls == AMBIG)).sum()), "nulos": 0, "validos": 0}
    bands = np.full((len(keep), len(BAND_COLS)), np.nan)
    if len(keep) < MIN_POINTS:
        return {"ids": points.ids[:0], "bands": bands[:0], **counts}
    for col, asset in assets.items():
        if asset not in scene["archivos"]:
            continue                                             # escenas Landsat sin temperatura: band6 queda nula
        raw = sample(asset, keep, REDUCED_LEVEL if mode == "reducida" and not modis else None)
        bands[:, BAND_COLS.index(col)] = modis_scale(col, raw) if modis else landsat_scale(col, raw)
    must = [BAND_COLS.index(c) for c in assets if modis or c != "band6"]
    ok = ~np.isnan(bands[:, must]).any(axis=1)
    counts.update(nulos=int((~ok).sum()), validos=int(ok.sum()))
    return {"ids": points.ids[keep[ok]], "bands": bands[ok], **counts}
