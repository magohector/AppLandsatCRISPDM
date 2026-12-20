"""Trabajo del sprint 10. Obtiene las características de los dos satélites (de las imágenes descargadas o de dos
datasets del proyecto), las armoniza y une, guarda los resultados en
instance/projects/<id>/harmonize/arm_<job>/ (result.json y celdas.csv) y registra el dataset nuevo, activo y con el
mapeo confirmado, para Preparación y Modelado. El objetivo es opcional: sin él, el dataset solo lleva características."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from ..validation.job import _finite, _py
from . import core, images

CHART_POINTS = 1500          # máximo de celdas coincidentes que se envían a los gráficos


class HarmonizeCancelled(Exception):
    pass


def run_dir(projects_dir, pid: int, job_id: int) -> Path:
    from app.storage import ProjectStorage

    return Path(ProjectStorage.for_project(projects_dir, pid).path("harmonize", f"arm_{int(job_id)}"))


def eligible(session, pid: int) -> list[dict]:
    """Datasets del proyecto con mapeo confirmado. El objetivo es opcional: basta con que lo tenga uno de los dos."""
    from app.models import Dataset

    out = []
    for d in session.query(Dataset).filter_by(project_id=pid).order_by(Dataset.id):
        m = d.mapping
        if m is None or not m.confirmed:
            continue
        out.append({"id": d.id, "filename": d.filename, "n_rows": d.n_rows, "target": m.target_col,
                    "sensor": core.detect_sensor(d.filename), "active": bool(d.is_active),
                    "sintetico": "SINTETICA" in d.filename.upper()})
    return out


def load_frame(storage, ds) -> pd.DataFrame:
    """x, y en EPSG:3857 y las demás columnas numéricas. A diferencia de Validación, no descarta filas con nulos:
    una celda puede tener reflectancia en un satélite y el objetivo en el otro."""
    from app.geo.crs import to_3857
    from app.services import read_table

    m = ds.mapping
    df = read_table(storage.abs(ds.stored_path))
    xs, ys = to_3857(df[m.x_col].to_numpy(float), df[m.y_col].to_numpy(float), int(m.epsg or 3857))
    out = pd.DataFrame({"x": xs, "y": ys})
    for c in df.columns:
        if c not in (m.x_col, m.y_col, "x", "y") and pd.api.types.is_numeric_dtype(df[c]):
            out[str(c)] = df[c].to_numpy(float)
    return out[np.isfinite(out.x) & np.isfinite(out.y)].reset_index(drop=True)


def output_name(sensor_ref: str, sensor_other: str, job_id: int, synthetic: bool) -> str:
    return (f"armonizado_{sensor_ref}_{sensor_other}_{int(job_id)}"
            + ("_IRRADIANCIA_SINTETICA" if synthetic else "") + ".csv")


def run_harmonize_job(session, store, job_id: int, ctx: dict) -> dict:
    from app.models import Project
    from app.services.datasets import ingest_csv, save_dataset_mapping
    from app.storage import ProjectStorage

    pid = int(ctx["project_id"])
    storage = ProjectStorage.for_project(ctx["projects_dir"], pid)

    def log(msg):
        store.append_log(job_id, msg)

    def check():
        if store.is_cancel_requested(job_id):
            raise HarmonizeCancelled()

    units = {"antes": 0, "total": 5}                 # con imágenes, cada escena es una unidad de avance

    def step(i, msg):
        check()
        store.progress(job_id, units["antes"] + i, units["total"], msg)

    if ctx.get("source") == "imagenes":
        frames, meta, target, synthetic, extra = _from_images(session, storage, ctx, pid, units, log, step, check)
    else:
        frames, meta, target, synthetic, extra = _from_datasets(session, storage, ctx, pid, log, step)
    res = core.harmonize(frames[0], frames[1], ctx["sensor_ref"], ctx["sensor_other"], target, ctx["cfg"], log, step)

    step(4, "Registrando el dataset")
    out = run_dir(ctx["projects_dir"], pid, job_id)
    out.mkdir(parents=True, exist_ok=True)
    cells = res["celdas"]
    cells.round(6).to_csv(out / "celdas.csv", index=False)
    df = res["dataset"].round({c: 6 for c in res["resumen"]["columnas"]})
    ds_new = _register(session, storage, session.get(Project, pid), df, target,
                       output_name(ctx["sensor_ref"], ctx["sensor_other"], job_id, synthetic), out, ctx,
                       ingest_csv, save_dataset_mapping)
    log(f"Dataset «{ds_new.filename}» registrado y activo: {len(df)} filas × {len(res['resumen']['columnas'])} bandas. "
        + ("Listo para Preparación" if target else "Solo lleva características: Preparación necesita además una "
           "variable objetivo"))

    s = res["resumen"]
    pts = cells[cells.conjunto == "validacion"]
    if len(pts) > CHART_POINTS:
        pts = pts.sample(CHART_POINTS, random_state=0)
    regions = [b["banda"] for b in s["bandas"]]
    where = cells[cells[target].notna()] if target else cells
    if ctx["cfg"].get("only_common", True):
        where = where[where.origen == "ambos"]
    if len(where) > CHART_POINTS:
        where = where.sample(CHART_POINTS, random_state=0)
    s.update(fuentes=meta, sintetico=synthetic, config=ctx["cfg"], dataset_id=ds_new.id, dataset=ds_new.filename,
             origen=ctx.get("source") or "datasets", **extra,
             puntos={r: pts[[f"{r}_referencia", f"{r}_otro", f"{r}_otro_ajustado"]].to_numpy().tolist()
                     for r in regions},
             mapa=[[float(a), float(b), o] for a, b, o in zip(where.x, where.y, where.origen)])
    s = _finite(json.loads(json.dumps(s, default=_py)))
    (out / "result.json").write_text(json.dumps(s, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    ok = sum(1 for b in s["bandas"] if b["fiable"])
    return {"armonizacion": int(job_id), "dataset_id": ds_new.id, "dataset": ds_new.filename, "filas": s["filas"],
            "celda_m": s["malla"]["celda_m"], "bandas": len(s["bandas"]), "bandas_fiables": ok,
            "caracteristicas": len(s["columnas"])}


def _own_dataset(session, pid: int, did):
    from app.models import Dataset

    ds = session.get(Dataset, int(did))
    if ds is None or ds.project_id != pid or ds.mapping is None or not ds.mapping.confirmed:
        raise ValueError(f"Dataset {did} no válido (debe ser del proyecto y tener el mapeo confirmado)")
    return ds


def _from_images(session, storage, ctx, pid, units, log, step, check):
    """Características de las escenas descargadas, en una malla común sobre el shape del proyecto."""
    from ..reflectance.job import load_polygon
    from ..reflectance.preprocess import make_grid

    d0, d1, cell = ctx.get("date_from"), ctx.get("date_to"), ctx["cfg"]["cell_m"]
    chosen = [images.select(session, pid, s, d0, d1) for s in (ctx["sensor_ref"], ctx["sensor_other"])]
    for sat, scenes in zip((ctx["sensor_ref"], ctx["sensor_other"]), chosen):
        if not scenes:
            raise ValueError(f"No hay escenas completas de {core.SENSORS[sat]['label']} en ese periodo: descárguelas en "
                             "Satélite")
    grid = make_grid(load_polygon(session, ctx["projects_dir"], pid), cell)
    log(f"Malla común sobre el shape: celda de {cell:g} m, {int(grid.inside.sum())} celdas")
    units["total"] = sum(map(len, chosen)) + 5
    frames, meta = [], []
    for role, sat, scenes in zip(("referencia", "otro"), (ctx["sensor_ref"], ctx["sensor_other"]), chosen):
        label = core.SENSORS[sat]["label"]
        log(f"{role.capitalize()}: {label}, {len(scenes)} escena(s)")
        step(0, f"Leyendo {label}")

        def advance(label=label):
            units["antes"] += 1
            step(0, f"Leyendo {label}")

        df, info = images.satellite_table(scenes, grid, float(ctx["cfg"].get("min_coverage", 0.5)), log, check, advance)
        log(f"  {label}: {info['celdas']} de {info['celdas_area']} celdas con dato despejado")
        frames.append(df)
        meta.append({"rol": role, "satelite": sat, "etiqueta": label, **info})
    ranges = [(m["escenas"][0]["fecha"], m["escenas"][-1]["fecha"]) for m in meta]
    overlap = ranges[0][0] <= ranges[1][1] and ranges[1][0] <= ranges[0][1]
    if not overlap:
        log("AVISO: las fechas de los dos satélites no se solapan; parte de la diferencia será cambio del terreno")
    target, synthetic, extra = None, False, {"fechas_solapadas": overlap}
    if ctx.get("target_id"):
        ds = _own_dataset(session, pid, ctx["target_id"])
        target = ds.mapping.target_col
        if not target:
            raise ValueError("El dataset elegido para la variable objetivo no la tiene")
        info = images.add_target(frames, load_frame(storage, ds), target, grid)
        synthetic = "SINTETICA" in ds.filename.upper()
        extra["estaciones"] = {**info, "archivo": ds.filename}
        log(f"Objetivo «{target}» de {ds.filename}: {info['estaciones']} estaciones en {info['celdas_con_estacion']} "
            f"celdas, {info['celdas_con_imagen']} con imagen" + (" · SINTÉTICO" if synthetic else ""))
    return frames, meta, target, synthetic, extra


def _from_datasets(session, storage, ctx, pid, log, step):
    """Características de dos datasets cualesquiera del proyecto."""
    step(0, "Cargando datasets")
    frames, meta = [], []
    for role, did, sensor in (("referencia", ctx["ref_id"], ctx["sensor_ref"]),
                              ("otro", ctx["other_id"], ctx["sensor_other"])):
        ds = _own_dataset(session, pid, did)
        df = load_frame(storage, ds)
        syn = "SINTETICA" in ds.filename.upper()
        frames.append(df)
        meta.append({"rol": role, "dataset_id": ds.id, "archivo": ds.filename, "filas": int(len(df)),
                     "satelite": sensor, "etiqueta": core.SENSORS[sensor]["label"], "objetivo": ds.mapping.target_col,
                     "sintetico": syn})
        log(f"{role.capitalize()}: {ds.filename} · {core.SENSORS[sensor]['label']} · {len(df)} filas"
            + (" · objetivo SINTÉTICO" if syn else ""))
    targets = {m["objetivo"] for m in meta if m["objetivo"]}
    if len(targets) > 1:
        raise ValueError("Los datasets deben tener la misma variable objetivo")
    # sintético solo si el objetivo del resultado puede venir de un dataset sintético
    return (frames, meta, targets.pop() if targets else None, any(m["sintetico"] and m["objetivo"] for m in meta), {})


def _register(session, storage, project, df, target, name, out, ctx, ingest_csv, save_dataset_mapping):
    """Registra el dataset. Si algo falla se deshace todo: base de datos, copia en raw/ y data/dataset_3857.csv."""
    storage.ensure()
    tmp = out / name
    df.to_csv(tmp, index=False)
    feats = [c for c in df.columns if c not in ("latitude", "longitude", target)]
    groups = {c: "termica" if df[c].median() > 100 else "reflectancia" for c in feats}
    current = storage.path("data", "dataset_3857.csv")
    previous = current.read_bytes() if current.exists() else None
    try:
        ds, _ = ingest_csv(session, storage, project, tmp, name, 500,
                           ctx.get("user_email"))
        save_dataset_mapping(session, storage, project, ds, {
            "dataset_id": ds.id, "x_col": "latitude", "y_col": "longitude", "epsg": 3857, "target_col": target,
            "feature_cols": ["x", "y", *feats], "column_groups": groups},
            ctx.get("user_email"))
        session.commit()
    except Exception:
        session.rollback()
        storage.path("raw", name).unlink(missing_ok=True)
        if previous is not None:
            current.write_bytes(previous)
        raise
    finally:
        tmp.unlink(missing_ok=True)
    return ds


def load_result(projects_dir, pid: int, job_id: int) -> dict | None:
    p = run_dir(projects_dir, pid, job_id) / "result.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
