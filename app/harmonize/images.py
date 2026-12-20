"""Características por celda a partir de las imágenes descargadas (módulo 1), sin pasar por ningún CSV ni PostgreSQL.

Cada escena se lee por bloques a una malla fina, submúltiplo de la celda, y se filtra de nubes con el mismo
preprocesamiento del módulo 2 (process_scene). Los píxeles válidos se promedian dentro de la celda: así Landsat (30 m) se
agrega de verdad al píxel de MODIS (500 m). Con varias escenas del periodo, la celda toma la media de las despejadas."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from ..reflectance.preprocess import BAND_COLS, CLASS_NAMES, VALID, Grid, process_scene, recipe_for
from .core import SENSORS

PRODUCTS = {"landsat7": "landsat-c2-l2", "modis": "modis-09A1-061"}      # con filtro de nubes y todas las bandas
TILE_PX = 1024                                                         # lado del bloque fino: acota la memoria


def scene_files(scene) -> dict | None:
    """Archivos de la escena que necesita el preprocesamiento; None si falta alguno."""
    recipe = recipe_for(scene.satellite, scene.product)
    files = {k: (scene.assets.get(k) or {}).get("path") for k in recipe.required}
    return files if all(files.values()) else None


def available(session, pid: int) -> list[dict]:
    """Resumen por satélite de las escenas descargadas y completas del proyecto."""
    out = []
    for sat, scenes in _scenes(session, pid).items():
        dates = sorted(s.acquired_at for s in scenes)
        out.append({"satellite": sat, "label": SENSORS[sat]["label"], "n": len(scenes),
                    "from": f"{dates[0]:%Y-%m-%d}", "to": f"{dates[-1]:%Y-%m-%d}"})
    return out


def _scenes(session, pid: int) -> dict[str, list]:
    from app.models import SatelliteScene

    out: dict[str, list] = {}
    for s in session.query(SatelliteScene).filter_by(project_id=pid).order_by(SatelliteScene.acquired_at):
        if PRODUCTS.get(s.satellite) == s.product and s.acquired_at and scene_files(s):
            out.setdefault(s.satellite, []).append(s)
    return out


def select(session, pid: int, satellite: str, date_from: str | None, date_to: str | None) -> list:
    """Escenas completas de un satélite dentro del periodo (extremos incluidos; vacío = sin límite)."""
    return [s for s in _scenes(session, pid).get(satellite, [])
            if (not date_from or f"{s.acquired_at:%Y-%m-%d}" >= date_from)
            and (not date_to or f"{s.acquired_at:%Y-%m-%d}" <= date_to)]


def aggregate_scene(satellite: str, product: str, files: dict, grid: Grid, min_coverage: float,
                    check=lambda: None) -> tuple[np.ndarray, dict]:
    """Media por celda de los píxeles válidos de una escena: (7 × alto × ancho, NaN si falta) y conteos de píxeles."""
    import rasterio
    from rasterio.transform import from_origin
    from rasterio.warp import transform_bounds

    recipe = recipe_for(satellite, product)
    missing = [k for k in recipe.required if not files.get(k) or not Path(files[k]).exists()]
    if missing:
        raise ValueError(f"faltan archivos: {', '.join(missing)}")
    with rasterio.open(files[recipe.qa]) as ds:
        left, bottom, right, top = transform_bounds(ds.crs, "EPSG:3857", *ds.bounds, densify_pts=21)
    k = max(1, round(grid.res / SENSORS[satellite]["pixel_m"]))          # píxeles finos por lado de celda
    n = max(1, TILE_PX // k)
    x0, y1 = grid.transform.c, grid.transform.f
    out = np.full((len(BAND_COLS), *grid.shape), np.nan)
    counts = dict.fromkeys(["datos_totales", *CLASS_NAMES.values()], 0)
    for r in range(0, grid.height, n):
        for c in range(0, grid.width, n):
            inside = grid.inside[r:r + n, c:c + n]
            h, w = inside.shape
            tx, ty = x0 + c * grid.res, y1 - r * grid.res
            if not inside.any() or tx > right or tx + w * grid.res < left or ty < bottom or ty - h * grid.res > top:
                continue
            check()
            fine = Grid(from_origin(tx, ty, grid.res / k, grid.res / k), w * k, h * k, grid.res / k,
                        inside.repeat(k, axis=0).repeat(k, axis=1))
            p = process_scene(recipe, files, fine)
            for name, v in p["counts"].items():
                counts[name] += v
            good = (p["cls"] == VALID).reshape(h, k, w, k).sum(axis=(1, 3))
            total = np.nansum(p["bands"].reshape(len(BAND_COLS), h, k, w, k), axis=(2, 4))
            keep = (good > 0) & (good >= min_coverage * k * k)
            out[:, r:r + h, c:c + w] = np.where(keep, total / np.maximum(good, 1), np.nan)
    return out, counts


def satellite_table(scenes: list, grid: Grid, min_coverage: float, log, check=lambda: None,
                    on_scene=lambda: None) -> tuple[pd.DataFrame, dict]:
    """Una fila por celda con dato: x, y (centro, EPSG:3857), band1..band7 (media de las escenas despejadas) y escenas."""
    total, count = np.zeros((len(BAND_COLS), *grid.shape)), np.zeros(grid.shape, int)
    info = {"escenas": [], "errores": [], "pixeles": dict.fromkeys(["datos_totales", *CLASS_NAMES.values()], 0)}
    for s in scenes:
        try:
            bands, counts = aggregate_scene(s.satellite, s.product, scene_files(s), grid, min_coverage, check)
        except (ValueError, OSError) as exc:                  # una escena mala no detiene el trabajo
            info["errores"].append(f"{s.item_id}: {exc}")
            log(f"  ERROR {s.item_id}: {exc}")
            on_scene()
            continue
        ok = ~np.isnan(bands).any(axis=0)
        total[:, ok] += bands[:, ok]
        count[ok] += 1
        for name, v in counts.items():
            info["pixeles"][name] += v
        pct = 100 * counts["validos"] / counts["datos_totales"] if counts["datos_totales"] else 0
        info["escenas"].append({"item_id": s.item_id, "fecha": f"{s.acquired_at:%Y-%m-%d}", "celdas": int(ok.sum()),
                                "validos_pct": round(pct, 1)})
        log(f"  {s.item_id}: {pct:.1f} % de píxeles despejados → {int(ok.sum())} celdas")
        on_scene()
    if not info["escenas"]:
        raise ValueError(f"No se pudo leer ninguna escena: {'; '.join(info['errores'])[:300]}")
    cells, x, y = grid.centers()
    n = count.ravel()[cells]
    has = n > 0
    if not has.any():
        raise ValueError("Ninguna celda quedó despejada: agregue escenas al periodo o baje la cobertura mínima")
    out = pd.DataFrame({"x": x[has], "y": y[has]})
    for i, col in enumerate(BAND_COLS):
        out[col] = total[i].ravel()[cells][has] / n[has]
    info.update(celdas=int(has.sum()), celdas_area=int(len(cells)), escenas_por_celda=float(np.median(n[has])))
    return out, info


def add_target(tables: list[pd.DataFrame], stations: pd.DataFrame, target: str, grid: Grid) -> dict:
    """Añade a cada tabla el objetivo medio de las estaciones que caen dentro de cada celda."""
    def cell(x, y):
        return (np.floor((np.asarray(x) - grid.transform.c) / grid.res).astype(np.int64),
                np.floor((grid.transform.f - np.asarray(y)) / grid.res).astype(np.int64))

    st = stations[["x", "y", target]].dropna()
    mean = st[target].groupby(list(cell(st.x, st.y))).mean()
    seen: set = set()
    for t in tables:
        idx = pd.MultiIndex.from_arrays(cell(t.x, t.y))
        t[target] = mean.reindex(idx).to_numpy()
        seen |= set(idx[t[target].notna()])
    return {"estaciones": int(len(st)), "celdas_con_estacion": int(len(mean)), "celdas_con_imagen": len(seen)}
