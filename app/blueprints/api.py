"""API JSON para Highcharts, Google Maps y polling de jobs (todas exigen administrador)."""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import os

import numpy as np
import pandas as pd
from flask import Blueprint, Response, abort, current_app, jsonify, request, send_file
from sqlalchemy import select

from ..auth_jwt import authenticate, expires_seconds, issue_token
from ..constants import TASK_CLF
from ..extensions import db
from ..geo.colors import class_legend, class_palette, legend_stops, to_hex
from ..geo.crs import bounds_to_4326, to_3857, transformer
from ..ml.discretize import discretize
from ..ml.prepare import PrepConfig, clean_frame
from ..models import Dataset, Deployment, Grid, Job, ModelRun, Preparation, Shape
from ..security import admin_required
from ..services import eda
from ..services.column_groups import load_groups, ordered_groups
from ..services.deployment import legend_for
from ..services.grids import load_grid_xy
from ..services.prep_service import active_dataset, active_preparation
from ._common import fail, get_project, job_dict, json_body, storage_for
from ._predict import form_json, predict_csv_json, predict_json, sample_json

bp = Blueprint("api", __name__, url_prefix="/api")
SEED = 2025
POINTS_MAX_ALL = 250_000        # tope de max=0 ("todos") en format=columns (sección 2.1)
GZIP_MIN_BYTES = 64 * 1024
CACHE_CONTROL = "private, no-cache"


# ---------------------------------------------------------------- token para clientes (Bearer)
@bp.post("/auth/token")
def auth_token():  # endpoint "api.auth_token" (exento de CSRF)
    if not request.is_json:
        return fail("Se requiere Content-Type: application/json", 415)
    body = json_body()
    user, status, msg = authenticate(str(body.get("email") or ""), str(body.get("password") or ""))
    if user is None:
        return fail(msg, status)
    token, _claims = issue_token(user)
    return jsonify(ok=True, access_token=token, token_type="Bearer", expires_in=expires_seconds())


def _sample_frame(pid: int) -> pd.DataFrame:
    ds = active_dataset(db.session, pid)
    if ds is None or ds.mapping is None or not ds.mapping.confirmed:
        abort(400, description="Confirme el mapeo del dataset activo")
    return pd.read_csv(storage_for(get_project(pid)).path("data", "dataset_3857.csv"))


def _target(pid: int) -> str:
    ds = active_dataset(db.session, pid)
    return ds.mapping.target_col if ds and ds.mapping else ""


# ---------------------------------------------------------------- jobs
@bp.get("/jobs/<int:jid>")
@admin_required
def job_status(jid: int):
    job = db.session.get(Job, jid)
    if job is None:
        return fail("Trabajo no encontrado", 404)
    return jsonify_ok(job_dict(job))


@bp.post("/jobs/<int:jid>/cancel")
@admin_required
def job_cancel(jid: int):
    job = db.session.get(Job, jid)
    if job is None:
        return fail("Trabajo no encontrado", 404)
    job.cancel_requested = True
    db.session.commit()
    return jsonify_ok({"ok": True})


def jsonify_ok(payload: dict):
    from flask import jsonify

    if "ok" not in payload:
        payload = {"ok": True, **payload}
    return jsonify(payload)


# ---------------------------------------------------------------- EDA (Highcharts)
def _groups(pid: int) -> dict:
    ds = active_dataset(db.session, pid)
    if ds is None or ds.mapping is None:
        return {}
    return load_groups(storage_for(get_project(pid)), ds.mapping)["groups"]


@bp.get("/projects/<int:pid>/eda/stats")
@admin_required
def eda_stats(pid: int):
    df = _sample_frame(pid)
    groups = _groups(pid)
    out = eda.stats(df, list(df.columns), groups)
    out["groups"] = ordered_groups(groups, eda.numeric_cols(df, list(df.columns)))
    return jsonify_ok(out)


@bp.get("/projects/<int:pid>/eda/box-groups")
@admin_required
def eda_box_groups(pid: int):
    df = _sample_frame(pid)
    groups = _groups(pid)
    charts = []
    for g in ordered_groups(groups, eda.numeric_cols(df, list(df.columns))):
        if g["key"] in ("coordenadas",):
            continue
        box = eda.boxplot(df, g["cols"])
        charts.append({"group": g["key"], "label": g["label"], "categories": box["categories"],
                       "data": box["data"], "outliers": box["outliers"]})
    return jsonify_ok({"charts": charts})


@bp.get("/projects/<int:pid>/eda/hist")
@admin_required
def eda_hist(pid: int):
    df = _sample_frame(pid)
    col = request.args.get("col", "")
    if col not in df.columns or not eda.numeric_cols(df, [col]):
        return fail("Variable no numérica o inexistente")
    return jsonify_ok(eda.histogram(df, col, int(request.args.get("bins", 20))))


@bp.get("/projects/<int:pid>/eda/box")
@admin_required
def eda_box(pid: int):
    df = _sample_frame(pid)
    return jsonify_ok(eda.boxplot(df, [c for c in _numeric_list(df, pid) if c not in ("x", "y")]))


@bp.get("/projects/<int:pid>/eda/corr")
@admin_required
def eda_corr(pid: int):
    df = _sample_frame(pid)
    groups = _groups(pid)
    cols = [c for g in ordered_groups(groups, _numeric_list(df, pid)) for c in g["cols"]]
    return jsonify_ok(eda.corr(df, cols, groups))


@bp.get("/projects/<int:pid>/eda/scatter")
@admin_required
def eda_scatter(pid: int):
    df = _sample_frame(pid)
    col, target = request.args.get("col", ""), _target(pid)
    if col not in df.columns or target not in df.columns:
        return fail("Variable inexistente")
    return jsonify_ok(eda.scatter(df, col, target))


def _numeric_list(df: pd.DataFrame, pid: int) -> list[str]:
    cols = list(df.columns)
    return eda.numeric_cols(df, cols)


# ---------------------------------------------------------------- geo
@bp.get("/projects/<int:pid>/geo/shape.geojson")
@admin_required
def geo_shape(pid: int):
    shape = db.session.execute(select(Shape).where(Shape.project_id == pid,
                                                   Shape.is_active.is_(True))).scalars().first()
    if shape is None:
        return fail("No hay shape activo", 404)
    return send_file(storage_for(shape.project).abs(shape.geojson_path), mimetype="application/json")


def _bounds_from_xy(x: np.ndarray, y: np.ndarray) -> dict:
    return bounds_to_4326(float(x.min()), float(y.min()), float(x.max()), float(y.max()), 3857)


@bp.get("/projects/<int:pid>/geo/bounds")
@admin_required
def geo_bounds(pid: int):
    shape = db.session.execute(select(Shape).where(Shape.project_id == pid,
                                                   Shape.is_active.is_(True))).scalars().first()
    shape_b = None
    if shape:
        w, s, e, n = shape.bbox_4326
        shape_b = {"west": w, "south": s, "east": e, "north": n}
    ds = active_dataset(db.session, pid)
    ds_b = None
    if ds is not None and ds.mapping is not None and ds.mapping.confirmed:
        df = pd.read_csv(storage_for(get_project(pid)).path("data", "dataset_3857.csv"), usecols=["x", "y"])
        ds_b = _bounds_from_xy(df["x"].to_numpy(float), df["y"].to_numpy(float))
    grid = db.session.execute(select(Grid).where(Grid.project_id == pid,
                                                 Grid.is_active.is_(True))).scalars().first()
    grid_b = None
    if grid is not None:
        gx, gy = load_grid_xy(storage_for(get_project(pid)), grid)
        grid_b = _bounds_from_xy(gx, gy)
    return jsonify_ok({"shape": shape_b, "dataset": ds_b, "grid": grid_b})


@bp.get("/projects/<int:pid>/geo/points")
@admin_required
def geo_points(pid: int):
    if request.args.get("format") == "columns":   # formato nuevo (sección 2); sin "format" se responde como antes
        return _geo_points_columns(pid)
    project = get_project(pid)
    storage = storage_for(project)
    source = request.args.get("source", "dataset")
    max_n = max(1, min(int(request.args.get("max", 5000)), 5000))
    t = transformer(3857, 4326)

    def to_web(x, y):
        lng, lat = t.transform(np.asarray(x, float), np.asarray(y, float))
        return np.asarray(lat), np.asarray(lng)

    if source == "grid":
        grid = db.session.execute(select(Grid).where(Grid.project_id == pid,
                                                     Grid.is_active.is_(True))).scalars().first()
        if grid is None:
            return fail("No hay malla activa", 404)
        gx, gy = load_grid_xy(storage, grid)
        rng = np.random.default_rng(SEED)
        pick = rng.choice(len(gx), size=min(max_n, len(gx)), replace=False)
        lat, lng = to_web(gx[pick], gy[pick])
        pts = [{"lat": float(a), "lng": float(b), "v": None} for a, b in zip(lat, lng)]
        return jsonify_ok({"source": "grid", "n_total": int(len(gx)), "n_shown": len(pts),
                           "vmin": None, "vmax": None, "units": project.units, "points": pts, "legend": []})

    df = _sample_frame(pid)
    target = _target(pid)
    if source == "pred":
        model_id = request.args.get("model_id")
        run = db.session.get(ModelRun, int(model_id)) if model_id else None
        if run is None or run.project_id != pid or not run.preds_path:
            return fail("Modelo sin predicciones")
        with np.load(storage.abs(run.preds_path), allow_pickle=False) as npz:
            idx = npz["idx"].astype(int)
            yt, yp = npz["y_true"], npz["y_pred"]
        x, y = df["x"].to_numpy(float)[idx], df["y"].to_numpy(float)[idx]
        lat, lng = to_web(x, y)
        sel = _subsample(len(idx), max_n)
        if run.task_type == TASK_CLF:
            prep = db.session.get(Preparation, run.preparation_id)
            edges, labels = prep.class_edges, prep.class_labels
            pts = [{"lat": float(lat[i]), "lng": float(lng[i]), "v": int(yp[i]), "real": int(yt[i]),
                    "pred": int(yp[i]), "real_label": labels[int(yt[i])], "pred_label": labels[int(yp[i])],
                    "correct": bool(int(yt[i]) == int(yp[i]))} for i in sel]
            return jsonify_ok({"source": "pred", "n_total": int(len(idx)), "n_shown": len(pts),
                               "vmin": float(edges[0]), "vmax": float(edges[-1]), "units": project.units,
                               "points": pts, "discrete": True,
                               "legend": class_legend(edges, labels, class_palette(len(labels)))})
        vals = np.concatenate([yt, yp])
        vmin, vmax = float(np.nanmin(vals)), float(np.nanmax(vals))
        pts = [{"lat": float(lat[i]), "lng": float(lng[i]), "v": float(yp[i]),
                "real": float(yt[i]), "pred": float(yp[i]), "res": float(yt[i] - yp[i])} for i in sel]
        return jsonify_ok({"source": "pred", "n_total": int(len(idx)), "n_shown": len(pts), "vmin": vmin,
                           "vmax": vmax, "units": project.units, "points": pts,
                           "legend": legend_stops(vmin, vmax)})

    sel = _subsample(len(df), max_n)
    x, y = df["x"].to_numpy(float), df["y"].to_numpy(float)
    v = df[target].to_numpy(float) if target in df.columns else np.full(len(df), np.nan)
    lat, lng = to_web(x[sel], y[sel])
    vmin, vmax = float(np.nanmin(v)), float(np.nanmax(v))
    pts = [{"lat": float(a), "lng": float(b), "v": float(c)} for a, b, c in zip(lat, lng, v[sel])]
    return jsonify_ok({"source": "dataset", "n_total": int(len(df)), "n_shown": len(pts), "vmin": vmin,
                       "vmax": vmax, "units": project.units, "points": pts, "legend": legend_stops(vmin, vmax)})


def _finite(value):
    """Número finito o None (NaN e infinitos no son JSON válido)."""
    return float(value) if value is not None and math.isfinite(float(value)) else None


def _jsonable(obj):
    """Convierte tipos numpy a Python y NaN/infinitos a null (partes pequeñas del payload)."""
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, np.generic):
        obj = obj.item()
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    return obj


def _column(values, decimals: int) -> list:
    """Columna float redondeada; NaN -> null (H18)."""
    arr = np.round(np.asarray(values, dtype=float), decimals)
    out = arr.astype(object)
    out[~np.isfinite(arr)] = None
    return out.tolist()


def _bounds(lat: np.ndarray, lng: np.ndarray) -> dict:
    la, lo = np.asarray(lat, float), np.asarray(lng, float)
    la, lo = la[np.isfinite(la)], lo[np.isfinite(lo)]
    if la.size == 0 or lo.size == 0:
        return {"min_lat": None, "max_lat": None, "min_lng": None, "max_lng": None}
    return {"min_lat": round(float(la.min()), 5), "max_lat": round(float(la.max()), 5),
            "min_lng": round(float(lo.min()), 5), "max_lng": round(float(lo.max()), 5)}


def _file_mtime(path) -> int:
    try:
        return int(os.path.getmtime(path))
    except OSError:
        return 0


def _etag_matches(header: str, etag: str) -> bool:
    tags = [t.strip() for t in header.split(",") if t.strip()]
    return any(t == etag or t == "W/" + etag for t in tags)


def _geo_points_columns(pid: int):
    """GET geo/points?format=columns: puntos en columnas, gzip y ETag (sección 2 de la arquitectura)."""
    project = get_project(pid)
    storage = storage_for(project)
    source = request.args.get("source", "dataset")
    if source not in ("dataset", "grid", "pred"):
        return fail("Fuente de puntos no válida")
    try:
        max_req = int(request.args.get("max", "0"))
    except ValueError:
        max_req = -1
    if max_req < 0:
        return fail("Parámetro max inválido")
    limit = POINTS_MAX_ALL if max_req == 0 else min(max_req, POINTS_MAX_ALL)

    # Identidad de los datos: se calcula ANTES del payload para responder 304 sin construirlo.
    target = ""
    if source == "grid":
        grid = db.session.execute(select(Grid).where(Grid.project_id == pid,
                                                     Grid.is_active.is_(True))).scalars().first()
        if grid is None:
            return fail("No hay malla activa", 404)
        ident, files = f"grid:{grid.id}", [storage.abs(grid.stored_path)]
    else:
        ds = active_dataset(db.session, pid)
        if ds is None or ds.mapping is None or not ds.mapping.confirmed:
            return fail("Confirme el mapeo del dataset activo")
        target = _target(pid)
        files = [storage.path("data", "dataset_3857.csv")]
        if source == "pred":
            model_id = request.args.get("model_id", "")
            run = db.session.get(ModelRun, int(model_id)) if model_id.isdigit() else None
            if run is None or run.project_id != pid or not run.preds_path:
                return fail("Modelo sin predicciones")
            ident = f"pred:{run.id}"
            files.append(storage.abs(run.preds_path))
        else:
            ident = "dataset"
    key = "|".join(str(v) for v in (source, ident, target, *[_file_mtime(f) for f in files], max_req,
                                    "columns", SEED))
    etag = '"' + hashlib.sha1(key.encode("utf-8")).hexdigest() + '"'
    if _etag_matches(request.headers.get("If-None-Match", ""), etag):
        resp = Response(status=304)
        resp.headers["ETag"], resp.headers["Cache-Control"] = etag, CACHE_CONTROL
        return resp

    meta: dict = {"vmin": None, "vmax": None, "legend": [], "discrete": False, "labels": None}
    if source == "grid":
        gx, gy = load_grid_xy(storage, grid)
        sel = _subsample(len(gx), limit)
        lat, lng = _to_web(gx[sel], gy[sel])
        total, cols = int(len(gx)), {"v": None}
    elif source == "dataset":
        df = _sample_frame(pid)
        sel = _subsample(len(df), limit)
        v = df[target].to_numpy(float) if target in df.columns else np.full(len(df), np.nan)
        lat, lng = _to_web(df["x"].to_numpy(float)[sel], df["y"].to_numpy(float)[sel])
        total, cols = int(len(df)), {"v": v[sel]}
        meta["vmin"], meta["vmax"] = float(np.nanmin(v)), float(np.nanmax(v))
        meta["legend"] = legend_stops(meta["vmin"], meta["vmax"])
    else:
        with np.load(storage.abs(run.preds_path), allow_pickle=False) as npz:
            idx = npz["idx"].astype(int)
            yt, yp = npz["y_true"], npz["y_pred"]
        df = _sample_frame(pid)
        lat_all, lng_all = _to_web(df["x"].to_numpy(float)[idx], df["y"].to_numpy(float)[idx])
        sel = _subsample(len(idx), limit)
        lat, lng, total = lat_all[sel], lng_all[sel], int(len(idx))
        if run.task_type == TASK_CLF:
            prep = db.session.get(Preparation, run.preparation_id)
            edges, labels = prep.class_edges, prep.class_labels
            real, pred = yt[sel].astype(int), yp[sel].astype(int)
            cols = {"v": pred, "real": real, "pred": pred, "correct": (real == pred).astype(int)}
            meta.update(vmin=float(edges[0]), vmax=float(edges[-1]), discrete=True, labels=list(labels),
                        legend=class_legend(edges, labels, class_palette(len(labels))))
        else:
            vals = np.concatenate([yt, yp])
            meta["vmin"], meta["vmax"] = float(np.nanmin(vals)), float(np.nanmax(vals))
            meta["legend"] = legend_stops(meta["vmin"], meta["vmax"])
            real, pred = yt[sel], yp[sel]
            cols = {"v": pred, "real": real, "pred": pred, "res": real - pred}

    payload = {"ok": True, "format": "columns", "source": source, "n": int(len(sel)), "total": total,
               "sampled": len(sel) < total, "lat": _column(lat, 5), "lng": _column(lng, 5), "bounds": _bounds(lat, lng),
               "units": project.units, "vmin": _finite(meta["vmin"]), "vmax": _finite(meta["vmax"]),
               "legend": _jsonable(meta["legend"]), "discrete": meta["discrete"]}
    if meta["labels"] is not None:
        payload["labels"] = meta["labels"]
    for name, values in cols.items():
        if values is None:
            payload[name] = None
        elif name in ("v", "correct", "real", "pred") and meta["discrete"]:
            payload[name] = np.asarray(values).astype(int).tolist()   # índices de clase: enteros
        else:
            payload[name] = _column(values, 6)
    body = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode("utf-8")
    resp = Response(body, mimetype="application/json")
    if "gzip" in request.headers.get("Accept-Encoding", "").lower() and len(body) > GZIP_MIN_BYTES:
        resp.set_data(gzip.compress(body, compresslevel=5))
        resp.headers["Content-Encoding"] = "gzip"
    resp.headers["Vary"] = "Accept-Encoding"
    resp.headers["ETag"], resp.headers["Cache-Control"] = etag, CACHE_CONTROL
    return resp


def _to_web(x, y):
    """Coordenadas EPSG:3857 -> (lat, lng) en grados."""
    lng, lat = transformer(3857, 4326).transform(np.asarray(x, float), np.asarray(y, float))
    return np.asarray(lat), np.asarray(lng)


def _subsample(n: int, max_n: int) -> np.ndarray:
    if n <= max_n:
        return np.arange(n)
    return np.sort(np.random.default_rng(SEED).choice(n, size=max_n, replace=False))


# ---------------------------------------------------------------- modelos (Evaluación)
@bp.get("/projects/<int:pid>/models/compare")
@admin_required
def models_compare(pid: int):
    get_project(pid)
    project = get_project(pid)
    runs = db.session.execute(select(ModelRun).where(ModelRun.project_id == pid, ModelRun.status == "ok",
                                                     ModelRun.task_type == project.task_type)
                              .order_by(ModelRun.id)).scalars().all()
    from ._common import model_dict

    rows = [{**model_dict(r), "id": r.id} for r in runs]
    labels = [f"#{r.id} {r.kernel_label}/{r.scaler_name}" for r in runs]
    if project.task_type == TASK_CLF:
        chart = {"categories": labels, "accuracy": [r.accuracy for r in runs],
                 "balanced_accuracy": [r.balanced_accuracy for r in runs],
                 "f1_macro": [r.f1_macro for r in runs], "roc_auc_macro": [r.roc_auc_macro for r in runs]}
    else:
        chart = {"categories": labels, "r2": [r.r2 for r in runs], "mae": [r.mae for r in runs],
                 "rmse": [r.rmse for r in runs]}
    return jsonify_ok({"rows": rows, "chart": chart})


@bp.get("/models/<int:mid>/clf-metrics")
@admin_required
def model_clf_metrics(mid: int):
    run = db.session.get(ModelRun, mid)
    if run is None:
        abort(404)
    if not run.metrics_path:
        return fail("El modelo no tiene métricas detalladas; reentrénelo", 404)
    doc = json.loads(storage_for(run.project).abs(run.metrics_path).read_text(encoding="utf-8"))
    colors = [to_hex([c / 255.0 for c in rgb]) for rgb in class_palette(int(doc["n_classes"]))]
    return jsonify_ok({**doc, "colors": colors,
                       "model": {"id": run.id, "kernel": run.kernel_label, "scaler": run.scaler_name}})


@bp.post("/projects/<int:pid>/prep/discretize-preview")
@admin_required
def discretize_preview(pid: int):
    project = get_project(pid)
    body = json_body()
    ds = active_dataset(db.session, pid)
    if ds is None or ds.mapping is None or not ds.mapping.confirmed:
        return fail("Confirme el mapeo del dataset activo")
    target = ds.mapping.target_col
    feats = [str(c) for c in (body.get("feature_cols") or ds.mapping.feature_cols)]
    cfg = PrepConfig(target_col=target, feature_cols=feats,
                     null_strategy=body.get("null_strategy", "drop"),
                     outlier_strategy=body.get("outlier_strategy", "none"), task_type=TASK_CLF,
                     n_classes=int(body.get("n_classes", 4)),
                     discretize_strategy=body.get("discretize_strategy", "equal"), units=project.units or "")
    df = pd.read_csv(storage_for(project).path("data", "dataset_3857.csv"))
    try:
        clean, _stats = clean_frame(df, cfg)
        disc = discretize(clean[target].to_numpy(), cfg.n_classes, cfg.discretize_strategy, cfg.units)
    except ValueError as exc:
        return fail(str(exc))
    counts, hedges = np.histogram(clean[target].to_numpy(float), bins=30)
    d = disc.to_dict()
    colors = [to_hex([c / 255.0 for c in rgb]) for rgb in class_palette(disc.n_effective)]
    return jsonify_ok({**d, "n_requested": disc.n_requested, "n_effective": disc.n_effective,
                       "n_rows": int(len(clean)), "colors": colors, "target_name": target,
                       "units": project.units or "",
                       "hist": {"centers": ((hedges[:-1] + hedges[1:]) / 2).tolist(),
                                "counts": counts.astype(int).tolist(),
                                "width": float(hedges[1] - hedges[0])}})


@bp.get("/models/<int:mid>/real-vs-pred")
@admin_required
def model_real_vs_pred(mid: int):
    run = _run_or_404(mid)
    if (bad := _reject_clf(run)) is not None:
        return bad
    arr = _preds(run)
    tr = np.column_stack([arr["y_true"][arr["is_test"] == 0], arr["y_pred"][arr["is_test"] == 0]])
    te = np.column_stack([arr["y_true"][arr["is_test"] == 1], arr["y_pred"][arr["is_test"] == 1]])
    lo = float(min(arr["y_true"].min(), arr["y_pred"].min()))
    hi = float(max(arr["y_true"].max(), arr["y_pred"].max()))
    return jsonify_ok({"train": tr.tolist(), "test": te.tolist(), "line": [[lo, lo], [hi, hi]], "r2": run.r2})


@bp.get("/models/<int:mid>/residuals")
@admin_required
def model_residuals(mid: int):
    run = _run_or_404(mid)
    if (bad := _reject_clf(run)) is not None:
        return bad
    arr = _preds(run)
    res = arr["y_true"] - arr["y_pred"]
    counts, edges = np.histogram(res, bins=20)
    cats = [f"{edges[i]:.3g}–{edges[i + 1]:.3g}" for i in range(len(counts))]
    return jsonify_ok({"scatter": np.column_stack([arr["y_pred"], res]).tolist(),
                       "hist": {"categories": cats, "counts": counts.astype(int).tolist()},
                       "mean": float(res.mean()), "std": float(res.std())})


def _run_or_404(mid: int) -> ModelRun:
    run = db.session.get(ModelRun, mid)
    if run is None or not run.preds_path:
        abort(404)
    return run


def _reject_clf(run: ModelRun):
    if run.task_type == TASK_CLF:
        return fail("No disponible para modelos de clasificación", 400)
    return None


def _preds(run: ModelRun) -> dict:
    with np.load(storage_for(run.project).abs(run.preds_path), allow_pickle=False) as npz:
        return {k: npz[k] for k in npz.files}


# ---------------------------------------------------------------- despliegue
def _overlay_version(dep: Deployment) -> int:
    import os

    try:
        return int(os.path.getmtime(storage_for(dep.project).abs(dep.png_path)))
    except (OSError, TypeError):
        return 0


def _meta(dep: Deployment) -> dict:
    from flask import url_for

    return {
        "id": dep.id, "source": dep.source, "status": dep.status, "title": dep.title,
        "description": dep.description, "vmin": dep.vmin, "vmax": dep.vmax, "units": dep.units,
        "bounds_4326": dep.bounds_4326, "width": dep.width, "height": dep.height,
        "overlay_url": url_for("api.deployment_overlay", did=dep.id, v=_overlay_version(dep)),
        "task_type": dep.task_type, "opacity": dep.opacity, "needs_regenerate": dep.opacity is None,
        "discrete": dep.task_type == TASK_CLF, "classes": dep.classes,
        "allow_public_predict": bool(dep.allow_public_predict),
        "point_style": dep.point_style,
        "legend": legend_for(dep),
        "published": bool(dep.published), "slug": dep.slug,
        "public_url": f"/p/{dep.slug}" if dep.slug and dep.published else None,
        "downloads": {k: bool(getattr(dep, v)) for k, v in
                      {"png": "png_path", "tif3857": "tif3857_path", "tif4326": "tif4326_path",
                       "kmz": "kmz_path"}.items()},
        "error_msg": dep.error_msg,
    }


@bp.get("/deployments/<int:did>/meta")
@admin_required
def deployment_meta(did: int):
    dep = _dep_or_404(did)
    return jsonify_ok(_meta(dep))


@bp.get("/deployments/<int:did>/overlay.png")
@admin_required
def deployment_overlay(did: int):
    dep = _dep_or_404(did)
    if not dep.png_path:
        abort(404)
    resp = send_file(storage_for(dep.project).abs(dep.png_path), mimetype="image/png")
    resp.headers["Cache-Control"] = "private"
    return resp


@bp.get("/deployments/<int:did>/sample")
@admin_required
def deployment_sample(did: int):
    dep = _dep_or_404(did)
    return sample_json(dep, request.args.get("lat"), request.args.get("lon"))


@bp.get("/deployments/<int:did>/predict-form")
@admin_required
def deployment_predict_form(did: int):
    return form_json(_dep_or_404(did))


@bp.post("/deployments/<int:did>/predict")
@admin_required
def deployment_predict(did: int):
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return fail("El cuerpo debe ser JSON válido")
    return predict_json(_dep_or_404(did), body)


@bp.post("/deployments/<int:did>/predict-csv")
@admin_required
def deployment_predict_csv(did: int):
    return predict_csv_json(_dep_or_404(did), public=False)


@bp.get("/deployments/<int:did>/variogram")
@admin_required
def deployment_variogram(did: int):
    dep = _dep_or_404(did)
    return jsonify_ok(json.loads(dep.variogram_json or "{}"))


@bp.get("/projects/<int:pid>/deployments/compare")
@admin_required
def deployments_compare(pid: int):
    get_project(pid)
    pred = db.session.execute(select(Deployment).where(Deployment.project_id == pid,
                                                       Deployment.source == "predicted",
                                                       Deployment.status == "done")
                              .order_by(Deployment.id.desc())).scalars().first()
    orig = db.session.execute(select(Deployment).where(Deployment.project_id == pid,
                                                       Deployment.source == "original",
                                                       Deployment.status == "done")
                              .order_by(Deployment.id.desc())).scalars().first()
    if pred is None or orig is None:
        return jsonify_ok({"mean_abs_diff": None, "reason": "Se necesitan los mapas predicho y original terminados"})
    storage = storage_for(pred.project)
    zp = np.load(storage.abs(pred.z_path))
    zo = np.load(storage.abs(orig.z_path))
    both = np.isfinite(zp) & np.isfinite(zo)
    mad = float(np.mean(np.abs(zp[both] - zo[both]))) if both.any() else None
    vmin = float(min(pred.vmin, orig.vmin))
    vmax = float(max(pred.vmax, orig.vmax))
    return jsonify_ok({"predicted": _meta(pred), "original": _meta(orig), "mean_abs_diff": mad,
                       "vmin": vmin, "vmax": vmax})


def _dep_or_404(did: int) -> Deployment:
    dep = db.session.get(Deployment, did)
    if dep is None:
        abort(404)
    return dep
