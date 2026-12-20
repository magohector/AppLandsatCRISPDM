"""GET /api/projects/<pid>/geo/points: formato heredado intacto y formato en columnas (sprint 5, sección 2).

Los fixtures de módulo crean un proyecto de regresión y otro de clasificación en Nariño con malla gruesa
(predicciones) y un proyecto con la malla completa de 109 747 puntos (gzip, tamaño).
"""
import gzip
import json

import pytest

from app.blueprints import api as api_module
from sqlalchemy import select

from app.extensions import db
from app.models import Preparation
from helpers import make_grid, make_project, run_prep, train_one, upload_and_map, upload_grid_csv, upload_shape

H = "X-CSRF-Token"
LEGACY_KEYS = {"ok", "source", "n_total", "n_shown", "vmin", "vmax", "units", "points", "legend"}


def _latest_prep(app, pid) -> int:
    with app.app_context():
        return db.session.execute(select(Preparation.id).where(Preparation.project_id == pid)
                                  .order_by(Preparation.id.desc())).scalars().first()


@pytest.fixture(scope="module")
def reg(module_app, module_admin):
    c = module_admin
    pid = make_project(c, "regresion", "Puntos en columnas regresión")
    upload_and_map(c, pid)
    upload_shape(c, pid)
    make_grid(c, pid, 8000)
    run_prep(c, pid)
    model = train_one(c, pid, preparation_id=_latest_prep(module_app, pid), kernel="rbf")
    return {"pid": pid, "model_id": model["id"], "client": c, "app": module_app}


@pytest.fixture(scope="module")
def clf(module_app, module_admin):
    c = module_admin
    pid = make_project(c, "clasificacion", "Puntos en columnas clasificación")
    upload_and_map(c, pid)
    upload_shape(c, pid)
    make_grid(c, pid, 8000)
    run_prep(c, pid, n_classes=4, discretize_strategy="equal", stratify=False)
    model = train_one(c, pid, preparation_id=_latest_prep(module_app, pid), kernel="rbf", C=10, gamma=0.6158)
    return {"pid": pid, "model_id": model["id"], "client": c, "app": module_app}


@pytest.fixture(scope="module")
def full_grid(module_app, module_admin):
    """Proyecto con la malla completa de Nariño (109 747 puntos) y sin datos de muestras."""
    c = module_admin
    pid = make_project(c, "regresion", "Malla completa en columnas")
    upload_grid_csv(c, pid)
    return {"pid": pid, "client": c}


def _get(client, pid, query: str, headers=None):
    return client.get(f"/api/projects/{pid}/geo/points?{query}", headers=headers or {})


# ---------------------------------------------------------------- formato heredado (H19)
def test_geo_points_legacy_unchanged(reg):
    c, pid = reg["client"], reg["pid"]
    body = _get(c, pid, "source=dataset").get_json()
    assert set(body) == LEGACY_KEYS
    assert body["ok"] is True and body["source"] == "dataset" and body["n_shown"] == body["n_total"] == 434
    assert set(body["points"][0]) == {"lat", "lng", "v"}
    grid = _get(c, pid, "source=grid&max=25").get_json()
    assert set(grid) == LEGACY_KEYS and grid["n_shown"] == 25 and grid["points"][0]["v"] is None
    assert grid["legend"] == []


def test_legacy_format_without_format_param_keeps_list_shape(full_grid):
    body = _get(full_grid["client"], full_grid["pid"], "source=grid&max=5000").get_json()
    assert body["n_total"] == 109747 and body["n_shown"] == 5000 and len(body["points"]) == 5000


# ---------------------------------------------------------------- formato en columnas
def test_columns_grid_v_null(full_grid):
    body = _get(full_grid["client"], full_grid["pid"], "source=grid&format=columns&max=0").get_json()
    assert body["ok"] is True and body["format"] == "columns" and body["source"] == "grid"
    assert body["v"] is None and body["n"] == body["total"] == 109747 and body["sampled"] is False
    assert len(body["lat"]) == len(body["lng"]) == 109747
    assert set(body["bounds"]) == {"min_lat", "max_lat", "min_lng", "max_lng"}
    assert body["bounds"]["min_lat"] < body["bounds"]["max_lat"]


def test_columns_dataset_has_v(reg):
    body = _get(reg["client"], reg["pid"], "source=dataset&format=columns&max=0").get_json()
    assert body["format"] == "columns" and body["n"] == body["total"] == 434
    assert len(body["v"]) == 434 and all(isinstance(v, float) for v in body["v"])
    assert body["vmin"] <= body["vmax"] and body["legend"]


def test_columns_pred_regression_columns(reg):
    body = _get(reg["client"], reg["pid"],
                f"source=pred&model_id={reg['model_id']}&format=columns&max=0").get_json()
    assert body["ok"] and body["source"] == "pred" and body["discrete"] is False
    for name in ("v", "real", "pred", "res"):
        assert len(body[name]) == body["n"], name
    for real, pred, res in zip(body["real"][:50], body["pred"][:50], body["res"][:50]):
        assert res == pytest.approx(real - pred, abs=1e-5)


def test_columns_pred_classification_labels_correct(clf):
    body = _get(clf["client"], clf["pid"],
                f"source=pred&model_id={clf['model_id']}&format=columns&max=0").get_json()
    assert body["ok"] and body["discrete"] is True and len(body["labels"]) == 4
    assert set(body["correct"]) <= {0, 1} and len(body["correct"]) == body["n"]
    assert all(isinstance(i, int) and 0 <= i < 4 for i in body["real"] + body["pred"])
    assert all(c == int(r == p) for c, r, p in zip(body["correct"], body["real"], body["pred"]))


def test_columns_max_zero_cap_and_seed_determinism(reg, monkeypatch):
    c, pid = reg["client"], reg["pid"]
    monkeypatch.setattr(api_module, "POINTS_MAX_ALL", 50)
    capped = _get(c, pid, "source=dataset&format=columns&max=0").get_json()
    assert capped["n"] == 50 and capped["total"] == 434 and capped["sampled"] is True
    monkeypatch.undo()
    first = _get(c, pid, "source=dataset&format=columns&max=100").get_json()
    second = _get(c, pid, "source=dataset&format=columns&max=100").get_json()
    assert first["n"] == 100 and first["sampled"] is True
    assert first["lat"] == second["lat"] and first["v"] == second["v"]


def test_columns_invalid_max_400(reg):
    c, pid = reg["client"], reg["pid"]
    for bad in ("-1", "abc", "1.5"):
        resp = _get(c, pid, f"source=dataset&format=columns&max={bad}")
        assert resp.status_code == 400, bad
        assert resp.get_json() == {"ok": False, "error": "Parámetro max inválido"}


def test_columns_nan_to_null():
    assert api_module._column([1.25, float("nan"), float("inf")], 6) == [1.25, None, None]
    assert api_module._jsonable({"a": float("nan"), "b": [float("-inf"), 2.5]}) == {"a": None, "b": [None, 2.5]}


def test_columns_gzip_when_accepted_and_large(full_grid):
    c, pid = full_grid["client"], full_grid["pid"]
    resp = _get(c, pid, "source=grid&format=columns&max=0", headers={"Accept-Encoding": "gzip"})
    assert resp.headers.get("Content-Encoding") == "gzip"
    assert "Accept-Encoding" in resp.headers.get("Vary", "")
    body = json.loads(gzip.decompress(resp.data))
    assert body["n"] == 109747
    plain = _get(c, pid, "source=grid&format=columns&max=0")
    assert "Content-Encoding" not in plain.headers and len(plain.data) > 64 * 1024


def test_columns_no_gzip_small_or_not_accepted(reg):
    c, pid = reg["client"], reg["pid"]
    small = _get(c, pid, "source=dataset&format=columns&max=0", headers={"Accept-Encoding": "gzip"})
    assert "Content-Encoding" not in small.headers and small.get_json()["n"] == 434


def test_columns_etag_304(reg):
    c, pid = reg["client"], reg["pid"]
    first = _get(c, pid, "source=dataset&format=columns&max=0")
    etag = first.headers["ETag"]
    assert etag.startswith('"') and first.headers["Cache-Control"] == "private, no-cache"
    again = _get(c, pid, "source=dataset&format=columns&max=0", headers={"If-None-Match": etag})
    assert again.status_code == 304 and again.data == b""
    assert again.headers["ETag"] == etag


def test_columns_etag_changes_with_params(reg):
    c, pid = reg["client"], reg["pid"]
    a = _get(c, pid, "source=dataset&format=columns&max=0").headers["ETag"]
    b = _get(c, pid, "source=dataset&format=columns&max=10").headers["ETag"]
    d = _get(c, pid, "source=grid&format=columns&max=0").headers["ETag"]
    assert len({a, b, d}) == 3


def test_columns_compact_json_separators(reg):
    text = _get(reg["client"], reg["pid"], "source=dataset&format=columns&max=5").get_data(as_text=True)
    assert '": ' not in text and ", " not in text
