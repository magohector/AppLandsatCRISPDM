"""Vistas comunes de predicción (admin y público): formulario, punto, lote CSV, consulta por punto."""
from __future__ import annotations

import io

import pandas as pd
from flask import current_app, jsonify, request

from ..models import Deployment
from ..services.predict import (PredictError, _coords as coords, form_spec, layer_for, load_bundle,
                                model_for_deployment, predict_batch, predict_point, sample_for)
from ..services.ratelimit import client_ip, hit
from ._common import fail, storage_for

LAT_ALIASES = ("lat", "latitude", "latitud")
LON_ALIASES = ("lon", "lng", "long", "longitude", "longitud")


def error_response(exc: PredictError):
    return jsonify(ok=False, error=exc.message), exc.status


def _bundle(dep: Deployment):
    run = model_for_deployment(dep)
    return load_bundle(storage_for(dep.project), run, dep.project)


def sample_json(dep: Deployment, lat, lon):
    try:
        la, lo = coords(lat, lon)
    except PredictError as exc:
        return error_response(exc)
    out = sample_for(storage_for(dep.project), dep, la, lo)
    return jsonify(ok=True, **out)


def predict_json(dep: Deployment, body: dict):
    try:
        bundle = _bundle(dep)
        layer = layer_for(storage_for(dep.project), dep)
        lat, lon = body.get("lat"), body.get("lon")
        feats = body.get("features") or {}
        if not isinstance(feats, dict):
            raise PredictError("features debe ser un objeto")
        out = predict_point(bundle, layer, lat, lon, feats)
    except PredictError as exc:
        return error_response(exc)
    return jsonify(out)


def form_json(dep: Deployment):
    try:
        bundle = _bundle(dep)
    except PredictError as exc:
        return error_response(exc)
    return jsonify(ok=True, **form_spec(bundle))


def _header_map(columns) -> dict:
    out = {}
    for c in columns:
        key = str(c).strip().lower()
        if key in LAT_ALIASES and "lat" not in out:
            out["lat"] = c
        elif key in LON_ALIASES and "lon" not in out:
            out["lon"] = c
        else:
            out[key] = c
    return out


def predict_csv_json(dep: Deployment, public: bool):
    limit_rows = current_app.config["PUBLIC_BATCH_MAX_ROWS"] if public else current_app.config["ADMIN_BATCH_MAX_ROWS"]
    f = request.files.get("file")
    if f is None or not f.filename:
        return fail("Seleccione un archivo CSV")
    raw = f.read()
    if len(raw) > current_app.config["PREDICT_CSV_MAX_KB"] * 1024:
        return jsonify(ok=False, error="El archivo supera el tamaño máximo permitido"), 413
    text = raw.decode("utf-8-sig", errors="replace")
    first = text.splitlines()[0] if text.strip() else ""
    sep = ";" if first.count(";") > first.count(",") else ","
    try:
        df = pd.read_csv(io.StringIO(text), sep=sep, dtype=str, keep_default_na=True)
    except Exception:
        return fail("No se pudo leer el CSV")
    if df.empty and len(df.columns) == 0:
        return fail("El CSV está vacío")
    if len(df) > limit_rows:
        return fail(f"El archivo supera el máximo de {limit_rows} filas")
    try:
        bundle = _bundle(dep)
        layer = layer_for(storage_for(dep.project), dep)
    except PredictError as exc:
        return error_response(exc)
    headers = _header_map(df.columns)
    needed = [n for n in bundle.feature_names if n not in ("x", "y")]
    missing = [c for c in ["lat", "lon"] if c not in headers] + [n for n in needed if n not in df.columns]
    if missing:
        return fail("Faltan columnas: " + ", ".join(missing))
    rows = []
    for i, rec in enumerate(df.to_dict("records"), start=1):
        rows.append({"row": i, "lat": rec.get(headers["lat"]), "lon": rec.get(headers["lon"]),
                     "features": {n: rec.get(n) for n in needed}})
    try:
        results = predict_batch(bundle, layer, [_num_row(r) for r in rows], limit_rows)
    except PredictError as exc:
        return error_response(exc)
    flat = [_flatten(r, bundle) for r in results]
    columns = ["row", "lat", "lon", "x", "y", "inside", "task_type", "value", "class_index", "class_label",
               "layer_value", "layer_class_index", "diff", "agree", "error"] + needed
    n_errors = sum(1 for r in flat if r.get("error"))
    return jsonify(ok=True, n=len(flat), n_errors=n_errors, task_type=bundle.task_type, columns=columns,
                   rows=flat)


def _num_row(r: dict) -> dict:
    def clean(v):
        if v is None:
            return None
        if isinstance(v, float) and v != v:
            return None
        s = str(v).strip().replace(",", ".") if isinstance(v, str) else v
        return s
    feats = {k: clean(v) for k, v in r["features"].items()}
    lat, lon = clean(r["lat"]), clean(r["lon"])
    return {"row": r["row"], "lat": lat, "lon": lon, "features": feats}


def _flatten(r: dict, bundle) -> dict:
    layer = r.get("layer") or {}
    out = {"row": r.get("row"), "lat": r.get("lat"), "lon": r.get("lon"), "x": r.get("x"), "y": r.get("y"),
           "inside": r.get("inside"), "task_type": bundle.task_type, "value": r.get("value"),
           "class_index": r.get("class_index"), "class_label": r.get("class_label"),
           "layer_value": layer.get("value"), "layer_class_index": layer.get("class_index"),
           "diff": r.get("diff"), "agree": r.get("agree"), "warnings": r.get("warnings", []),
           "error": r.get("error")}
    for name, val in (r.get("features") or {}).items():
        out[name] = val
    return out


def rate_limited(dep: Deployment, kind: str, limit: int):
    """Devuelve una respuesta 429 si se supera el límite de la IP para este despliegue; None si pasa."""
    ok_, retry = hit(db_session(), f"{kind}:{dep.slug}:{client_ip(request)}", limit, 60)
    if ok_:
        return None
    resp = jsonify(ok=False, error=f"Demasiadas solicitudes; intente de nuevo en {retry} s")
    resp.status_code = 429
    resp.headers["Retry-After"] = str(retry)
    return resp


def db_session():
    from ..extensions import db

    return db.session
