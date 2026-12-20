"""Fase 6: kriging ordinario de predichos/originales sobre la malla y exportación de capas."""
from __future__ import annotations

import joblib
import numpy as np
import pandas as pd
import shapely
from sqlalchemy import select

from ..constants import TASK_CLF
from ..geo.colors import class_legend, class_palette, legend_stops, to_hex
from ..geo.export import export_all
from ..geo.kriging import krige_blocks
from ..geo.raster import classes_to_rgba, grid_spec_from_points, matrix_to_rgba, points_to_matrix
from ..geo.sample import LayerData
from ..geo.shapes import load_polygon
from ..models import Deployment, Grid, Preparation, Shape
from ..ml.discretize import apply_edges, class_mids
from . import advance_phase, json_dumps, log_action
from .grids import load_grid_xy
from .layers import save_layer
from .prep_service import class_info, load_prep_arrays

SOURCES = ("predicted", "original")
DEFAULT_OPACITY = 0.6


def _check_opacity(opacity: float) -> float:
    op = float(opacity)
    if not 0.1 <= op <= 1.0:
        raise ValueError("La opacidad debe estar entre 0,1 y 1")
    return round(op, 2)


def create_deployments(session, project, model_run, sources: list[str], variogram_model: str,
                       nlags: int, block_size: int, user_email: str | None = None,
                       opacity: float = DEFAULT_OPACITY) -> list[Deployment]:
    op = _check_opacity(opacity)
    deps = []
    for src in sources:
        if src not in SOURCES:
            raise ValueError("Fuente no válida; use 'predicted' u 'original'")
        label = "predicho" if src == "predicted" else "original"
        dep = Deployment(project_id=project.id, model_run_id=model_run.id, source=src,
                         variogram_model=variogram_model, nlags=nlags, block_size=block_size,
                         status="pending", units=project.units or "", title=f"{project.name} · {label}",
                         description=project.description or "", opacity=op,
                         task_type=model_run.task_type)
        session.add(dep)
        deps.append(dep)
    session.flush()
    log_action(session, project, user_email, "kriging_solicitado", ",".join(sources))
    return deps


def render_layers(storage, dep: Deployment, layer: LayerData, vmin: float, vmax: float,
                  opacity: float, name: str, palette=None) -> dict:
    """Genera PNG/TIF/KMZ de dep.task_type a partir de layer.z / layer.cls y actualiza las rutas de dep."""
    ddir = storage.path("kriging", str(dep.id))
    if dep.task_type == TASK_CLF:
        rgba = classes_to_rgba(layer.cls.astype(float), palette or class_palette(int(layer.cls.max()) + 1),
                               opacity)
    else:
        rgba = matrix_to_rgba(layer.z, vmin, vmax, opacity)
    info = export_all(rgba, layer.spec, ddir, name=name)
    dep.png_path = storage.rel(ddir / info["png"])
    dep.tif3857_path = storage.rel(ddir / info["tif3857"])
    dep.tif4326_path = storage.rel(ddir / info["tif4326"])
    dep.kmz_path = storage.rel(ddir / info["kmz"])
    dep.bounds_4326_json = json_dumps(info["bounds_4326"])
    dep.bounds_3857_json = json_dumps(info["bounds_3857"])
    dep.width, dep.height = info["width"], info["height"]
    dep.opacity = round(float(opacity), 2)
    return info


def legend_for(dep: Deployment) -> list[dict]:
    """Leyenda para la UI: rampa continua (regresión) o intervalos de clase (clasificación)."""
    if dep.task_type == TASK_CLF and dep.classes:
        c = dep.classes
        return class_legend(c["edges"], c["labels"], [tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))
                                                     for h in c["colors"]])
    if dep.vmin is None or dep.vmax is None:
        return []
    return legend_stops(dep.vmin, dep.vmax)


def run_kriging_job(session, storage, deployment_ids: list[int], progress_cb, should_cancel) -> dict:
    deps = session.execute(select(Deployment).where(Deployment.id.in_(deployment_ids))
                           .order_by(Deployment.id)).scalars().all()
    if not deps:
        raise ValueError("No hay despliegues para procesar")
    project = deps[0].project
    model = deps[0].model_run
    task = model.task_type
    prep = session.get(Preparation, model.preparation_id)
    arrays = load_prep_arrays(storage, prep)
    pipe = joblib.load(storage.abs(model.model_path))

    sample = pd.read_csv(storage.path("data", "dataset_3857.csv"))
    X_all = np.concatenate([arrays["X_train"], arrays["X_test"]])
    y_all = np.concatenate([arrays["y_train"], arrays["y_test"]])
    idx_all = np.concatenate([arrays["idx_train"], arrays["idx_test"]]).astype(int)
    xs = sample["x"].to_numpy(float)[idx_all]
    ys = sample["y"].to_numpy(float)[idx_all]
    yp_all = pipe.predict(X_all)

    info = class_info(prep) if task == TASK_CLF else None
    if task == TASK_CLF:
        edges = np.asarray(prep.class_edges, dtype=np.float64)
        mids = class_mids(edges)
        values_pred = mids[np.asarray(yp_all, dtype=int)]
        values_orig = mids[np.asarray(y_all, dtype=int)]
        palette = class_palette(len(info["labels"]))
    else:
        values_pred, values_orig = yp_all, y_all
        palette = None

    grid = session.execute(select(Grid).where(Grid.project_id == project.id,
                                              Grid.is_active.is_(True))).scalars().first()
    shape = session.execute(select(Shape).where(Shape.project_id == project.id,
                                                Shape.is_active.is_(True))).scalars().first()
    if grid is None or shape is None:
        raise ValueError("Se requiere una malla y un shape activos")
    gx, gy = load_grid_xy(storage, grid)
    poly = load_polygon(storage.abs(shape.polygon_path))
    mask = shapely.contains_xy(poly, gx, gy)
    spec = grid_spec_from_points(gx, gy)
    n_valid = int(mask.sum())
    total = n_valid * len(deps)

    results: dict[int, dict] = {}
    offset = 0
    for dep in deps:
        values = values_pred if dep.source == "predicted" else values_orig
        base = offset
        ddir = storage.path("kriging", str(dep.id))
        ddir.mkdir(parents=True, exist_ok=True)
        if np.ptp(values) == 0:
            z = np.where(mask, float(values[0]), np.nan)
            ss = np.where(mask, 0.0, np.nan)
            variogram = {"model": dep.variogram_model, "lags": [], "semivariance": [],
                         "fitted": {"lags": [], "values": []}, "params": [], "sill": None, "range": None,
                         "nugget": None, "warning": "Todas las muestras tienen el mismo valor: la capa es constante."}
        else:
            def cb(done, _t, base=base):
                progress_cb(base + done, total)

            res = krige_blocks(xs, ys, values, gx, gy, mask=mask, variogram_model=dep.variogram_model,
                               nlags=dep.nlags, block_size=dep.block_size, progress_cb=cb,
                               should_cancel=should_cancel)
            z, ss, variogram = res.z, res.ss, res.variogram
        offset += n_valid
        np.save(ddir / "z.npy", z)
        np.save(ddir / "ss.npy", ss)
        dep.z_path = storage.rel(ddir / "z.npy")
        dep.ss_path = storage.rel(ddir / "ss.npy")
        dep.variogram_json = json_dumps(variogram)
        cls = None
        if task == TASK_CLF:
            cls = np.full(z.shape, -1, np.int8)
            fin = np.isfinite(z)
            cls[fin] = apply_edges(z[fin], edges)
            np.save(ddir / "cls.npy", cls)
            dep.cls_path = storage.rel(ddir / "cls.npy")
            dep.classes_json = json_dumps({"edges": info["edges"], "labels": info["labels"],
                                           "mids": mids.tolist(), "colors": info["colors"],
                                           "counts": info["counts"]})
        results[dep.id] = {"z": z, "ss": ss, "cls": cls, "ddir": ddir}

    if task == TASK_CLF:
        vmin, vmax = float(edges[0]), float(edges[-1])
    else:
        zs = [r["z"] for r in results.values()]
        vmin = float(min(np.nanmin(z) for z in zs))
        vmax = float(max(np.nanmax(z) for z in zs))

    for dep in deps:
        r = results[dep.id]
        layer_cls = None
        if task == TASK_CLF:
            cm = points_to_matrix(gx, gy, r["cls"].astype(float), spec)
            layer_cls = np.where(np.isnan(cm), -1, cm).astype(np.int8)
        layer = LayerData(z=points_to_matrix(gx, gy, r["z"], spec), ss=points_to_matrix(gx, gy, r["ss"], spec),
                          cls=layer_cls, spec=spec)
        save_layer(storage, dep, layer)
        op = dep.opacity if dep.opacity is not None else DEFAULT_OPACITY
        render_layers(storage, dep, layer, vmin, vmax, op, name=dep.title or project.name, palette=palette)
        dep.vmin, dep.vmax = vmin, vmax
        dep.status = "done"
        dep.error_msg = None
    advance_phase(project, "despliegue")
    return {"deployment_ids": [d.id for d in deps], "vmin": vmin, "vmax": vmax}
