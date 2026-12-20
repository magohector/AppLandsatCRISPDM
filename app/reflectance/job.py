"""Trabajo en segundo plano del módulo 2. Por cada conjunto de escenas:
componer -> reproyectar y recortar -> convertir -> filtrar nubes -> quitar nulos -> PostgreSQL."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from . import pgstore, quicklook
from .preprocess import BAND_COLS, VALID, compose_set, group_scenes, make_grid, process_scene, recipe_for

PERIODS = {"auto": "Automático (Landsat por mes, MODIS por fecha)", "dia": "Por día", "mes": "Por mes",
           "anio": "Por año"}


class ReflectanceCancelled(Exception):
    pass


def set_dir(projects_dir: str, project_id: int, name: str) -> Path:
    from ..storage import ProjectStorage
    return Path(ProjectStorage.for_project(projects_dir, project_id).path("reflectance", name))


def load_polygon(session, projects_dir: str, project_id: int):
    from sqlalchemy import select

    from ..geo.shapes import load_polygon as _load
    from ..models import Shape
    from ..storage import ProjectStorage

    shape = session.execute(select(Shape).where(Shape.project_id == project_id, Shape.is_active.is_(True))
                            ).scalars().first()
    if shape is None or not shape.polygon_path:
        raise ValueError("El proyecto no tiene un shape activo (fase Datos): se necesita para recortar el área")
    return _load(ProjectStorage.for_project(projects_dir, project_id).abs(shape.polygon_path))


def run_reflectance_job(session, store, job_id: int, ctx: dict) -> dict:
    from pyproj import Transformer
    from sqlalchemy import select

    from ..models import SatelliteScene

    cfg, pid = ctx["config"], ctx["project_id"]
    res_m = float(ctx.get("res_m") or 450)
    poly = load_polygon(session, ctx["projects_dir"], pid)
    grid = make_grid(poly, res_m)
    pid_all, xs, ys = grid.centers()
    lon, lat = Transformer.from_crs(3857, 4326, always_xy=True).transform(xs, ys)
    by_cell = {int(c): k for k, c in enumerate(pid_all)}
    store.append_log(job_id, f"Malla uniforme de {res_m:g} m sobre el shape: {grid.width}×{grid.height} celdas, "
                             f"{len(pid_all)} puntos dentro del área")

    scenes = session.execute(select(SatelliteScene).where(SatelliteScene.project_id == pid,
                                                          SatelliteScene.id.in_(ctx["scene_ids"]))).scalars().all()
    groups = group_scenes(scenes, ctx.get("period") or "auto")
    sats = sorted({s.satellite for s in scenes})
    for sat, info in pgstore.ensure_databases(cfg, sats).items():
        store.append_log(job_id, f"Base {info['database']}: {'creada' if info['created'] else 'existente'}")

    res = {"sets": [], "scenes": len(scenes), "rows": 0, "errors": []}
    total, done = len(scenes), 0
    for name, members in groups.items():
        store.append_log(job_id, f"Conjunto {name}: {len(members)} escena(s) en orden de prioridad (menos nubes primero)")
        processed, used = [], []
        for sc in members:
            if store.is_cancel_requested(job_id):
                raise ReflectanceCancelled()
            store.progress(job_id, done, total, f"{name}: {sc.item_id}")
            try:
                recipe = recipe_for(sc.satellite, sc.product)
                assets = {k: v["path"] for k, v in sc.assets.items() if v.get("path") and Path(v["path"]).exists()}
                p = process_scene(recipe, assets, grid)
            except Exception as exc:  # una escena mala no detiene el conjunto
                res["errors"].append(f"{sc.item_id}: {exc}")
                store.append_log(job_id, f"  ERROR {sc.item_id}: {exc}")
                done += 1
                continue
            c = p["counts"]
            store.append_log(job_id, f"  {sc.item_id} ({sc.acquired_at:%Y-%m-%d}): datos {c['datos_totales']} · "
                                     f"nubes calientes {c['nubes_calientes']} · nubes frías {c['nubes_frias']} · "
                                     f"ambiguos {c['ambiguos']} · nulos {c['nulos']} · válidos {c['validos']}")
            processed.append(p)
            used.append(sc)
            done += 1
        if not processed:
            continue
        comp = compose_set(processed, grid)
        out_dir = set_dir(ctx["projects_dir"], pid, name)
        out_dir.mkdir(parents=True, exist_ok=True)
        quicklook.scenes_png(grid, comp["first_cover"], out_dir / "escenas.png")
        quicklook.composite_png(grid, comp, used[0].satellite, out_dir / "compuesto.png")
        quicklook.composite_tif(grid, comp, out_dir / "compuesto.tif")

        dates = [s.acquired_at.date() for s in used]
        meta = {"proyecto_id": pid, "nombre": name, "producto": used[0].product, "fecha_inicio": min(dates),
                "fecha_fin": max(dates), "resolucion_m": res_m,
                "escenas": [{"item_id": s.item_id, "fecha": str(s.acquired_at.date()), "nubes": s.cloud_cover,
                             "color": i} for i, s in enumerate(used)],
                **comp["totals"], **comp["composite"]}

        def rows(comp=comp, used=used):
            flat_src = comp["source"].ravel()
            flat_cls = comp["cls"].ravel()
            flat_b = comp["bands"].reshape(len(BAND_COLS), -1)
            for cell in np.flatnonzero(flat_cls == VALID):
                k = by_cell.get(int(cell))
                if k is None:
                    continue
                sc = used[int(flat_src[cell])]
                row = {"proyecto_id": pid, "punto_id": int(cell), "x_3857": float(xs[k]), "y_3857": float(ys[k]),
                       "lon": float(lon[k]), "lat": float(lat[k]), "fecha": sc.acquired_at.date(), "escena": sc.item_id}
                for j, col in enumerate(BAND_COLS):
                    v = flat_b[j, cell]
                    row[col] = None if np.isnan(v) else float(v)
                yield row

        try:
            n = pgstore.save_set(cfg, used[0].satellite, meta, rows(), lambda: store.is_cancel_requested(job_id))
        except pgstore.SaveCancelled:
            raise ReflectanceCancelled()
        res["rows"] += n
        t = comp["totals"]
        res["sets"].append({"nombre": name, **t, **comp["composite"], "filas": n})
        store.append_log(job_id, f"  Compuesto {name}: {comp['composite']['puntos_validos']} de "
                                 f"{comp['composite']['puntos_malla']} puntos válidos "
                                 f"({comp['composite']['validos_pct']} %), cobertura {comp['composite']['cobertura_pct']} %"
                                 f" · {n} filas en {pgstore.db_name(cfg, used[0].satellite)}")
    store.progress(job_id, total, total, "Terminado")
    return res
