"""Capas de un despliegue en memoria (LayerData): carga perezosa y muestreo por punto."""
from __future__ import annotations

from collections import OrderedDict

import numpy as np
from sqlalchemy import select

from ..geo.raster import GridSpec, grid_spec_from_points, points_to_matrix
from ..geo.sample import LayerData, lonlat_to_xy, sample_xy
from ..models import Deployment, Grid
from ..constants import TASK_CLF
from .grids import load_grid_xy

_CACHE: "OrderedDict[tuple[int, float], LayerData]" = OrderedDict()
_CACHE_MAX = 8


def _spec_from_array(arr) -> GridSpec:
    a = np.asarray(arr, dtype=np.float64).ravel()
    return GridSpec(xmin=float(a[0]), ymax=float(a[1]), dx=float(a[2]), dy=float(a[3]),
                    nx=int(a[4]), ny=int(a[5]))


def _rebuild(storage, dep: Deployment, session) -> tuple[LayerData, dict]:
    """Despliegue antiguo sin layer.npz: reconstruye la capa desde z.npy/ss.npy con la malla activa."""
    grid = session.execute(select(Grid).where(Grid.project_id == dep.project_id,
                                              Grid.is_active.is_(True))).scalars().first()
    if grid is None:
        raise ValueError("No hay una malla activa para reconstruir la capa")
    gx, gy = load_grid_xy(storage, grid)
    ddir = storage.path("kriging", str(dep.id))
    z_flat = np.load(ddir / "z.npy")
    ss_flat = np.load(ddir / "ss.npy")
    if len(z_flat) != len(gx):
        raise ValueError("La malla activa cambió; ejecute de nuevo el kriging")
    spec = grid_spec_from_points(gx, gy)
    z = points_to_matrix(gx, gy, z_flat, spec)
    ss = points_to_matrix(gx, gy, ss_flat, spec)
    cls = None
    if dep.task_type == TASK_CLF and (ddir / "cls.npy").exists():
        cls_flat = np.load(ddir / "cls.npy").astype(np.float64)
        cls_m = points_to_matrix(gx, gy, cls_flat, spec)
        cls = np.where(np.isnan(cls_m), -1, cls_m).astype(np.int8)
    return LayerData(z=z, ss=ss, cls=cls, spec=spec), {"gx": gx, "gy": gy, "spec": spec}


def save_layer(storage, dep: Deployment, layer: LayerData) -> None:
    ddir = storage.path("kriging", str(dep.id))
    ddir.mkdir(parents=True, exist_ok=True)
    spec = layer.spec
    arrays = {"z": layer.z, "ss": layer.ss,
              "spec": np.array([spec.xmin, spec.ymax, spec.dx, spec.dy, spec.nx, spec.ny], dtype=np.float64)}
    arrays["cls"] = layer.cls if layer.cls is not None else np.array([])
    np.savez(ddir / "layer.npz", **arrays)
    dep.layer_path = storage.rel(ddir / "layer.npz")


def load_layer(storage, dep: Deployment, session=None) -> LayerData:
    """Carga layer.npz (cacheado por (id, mtime)); si falta, lo reconstruye y lo guarda."""
    if dep.layer_path and storage.abs(dep.layer_path).exists():
        path = storage.abs(dep.layer_path)
        key = (dep.id, path.stat().st_mtime)
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
        with np.load(path, allow_pickle=False) as npz:
            cls = npz["cls"]
            layer = LayerData(z=npz["z"].astype(np.float64), ss=npz["ss"].astype(np.float64),
                              cls=(cls.astype(np.int8) if cls.size else None),
                              spec=_spec_from_array(npz["spec"]))
    else:
        layer, _ = _rebuild(storage, dep, session)
        save_layer(storage, dep, layer)
        if session is not None:
            session.commit()
        key = (dep.id, storage.abs(dep.layer_path).stat().st_mtime)
    _CACHE[key] = layer
    while len(_CACHE) > _CACHE_MAX:
        _CACHE.popitem(last=False)
    return layer


def sample_response(storage, dep: Deployment, lat: float, lon: float, session=None) -> dict:
    """Contrato de 6.3 para un punto (lat/lon en grados) sobre la capa del despliegue."""
    x, y = lonlat_to_xy(lon, lat)
    layer = load_layer(storage, dep, session)
    res = sample_xy(layer, x, y)
    classes = dep.classes or {}
    labels, colors = classes.get("labels") or [], classes.get("colors") or []
    idx = res["class_index"]
    clf = dep.task_type == TASK_CLF
    return {
        "lat": float(lat), "lon": float(lon), "x": x, "y": y,
        "inside": res["inside"],
        "value": res["value"] if res["inside"] else None,
        "std": res["std"] if res["inside"] else None,
        "class_index": idx if clf and res["inside"] else None,
        "class_label": labels[idx] if clf and res["inside"] and idx is not None and idx < len(labels) else None,
        "class_color": colors[idx] if clf and res["inside"] and idx is not None and idx < len(colors) else None,
        "units": dep.units or "",
        "target_name": (dep.project.target_name or "Valor") if dep.project else "Valor",
        "task_type": dep.task_type,
    }
