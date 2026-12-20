"""Opacidad, RGB nulo en alfa 0, paleta de clases y contenido del KMZ (sprint 3, bug KMZ)."""
import io
import re
import zipfile

import numpy as np
import pytest
from PIL import Image

from app.geo.colors import class_legend, class_palette
from app.geo.export import export_all
from app.geo.raster import GridSpec, apply_opacity, classes_to_rgba, matrix_to_rgba


def _field():
    v = np.full((20, 30), np.nan)
    v[3:17, 4:26] = np.linspace(0, 1, 14 * 22).reshape(14, 22)
    return v


SPEC = GridSpec(xmin=-8700000.0, ymax=200000.0, dx=5000.0, dy=5000.0, nx=30, ny=20)


def test_apply_opacity_values():
    base = np.zeros((4, 4, 4), dtype=np.uint8)
    base[..., :3] = 200
    base[..., 3] = 255
    base[0, 0, 3] = 0
    out = apply_opacity(base, 0.6)
    assert set(np.unique(out[..., 3]).tolist()) == {0, 153}
    assert np.all(out[out[..., 3] == 0][:, :3] == 0)
    assert set(np.unique(apply_opacity(base, 1.0)[..., 3]).tolist()) == {0, 255}
    assert set(np.unique(apply_opacity(base, 0.25)[..., 3]).tolist()) == {0, 64}
    with pytest.raises(ValueError):
        apply_opacity(base, 0)
    with pytest.raises(ValueError):
        apply_opacity(base, 1.2)
    before = base.copy()
    apply_opacity(base, 0.6)
    assert np.array_equal(base, before)


def test_matrix_to_rgba_default_opacity_is_255():
    alpha = matrix_to_rgba(_field(), 0, 1)[..., 3]
    assert set(np.unique(alpha).tolist()) <= {0, 255}


@pytest.mark.parametrize("op", [0.6, 1.0])
def test_kmz_alpha(tmp_path, op):
    rgba = matrix_to_rgba(_field(), 0, 1, op)
    info = export_all(rgba, SPEC, tmp_path, "T")
    expected = round(255 * op)
    with zipfile.ZipFile(tmp_path / info["kmz"]) as zf:
        kml = zf.read("doc.kml").decode("utf-8")
        png = Image.open(io.BytesIO(zf.read("overlay.png"))).convert("RGBA")
    arr = np.asarray(png)
    alpha = arr[..., 3]
    assert set(np.unique(alpha).tolist()) <= {0, expected}
    assert (alpha == expected).any()
    assert np.all(arr[alpha == 0][:, :3] == 0), "RGB sin azul en píxeles transparentes"
    assert not np.any(np.all(arr[alpha > 0][:, :3] == 0, axis=1)), "sin borde negro"
    assert "<color>ffffffff</color>" in kml
    assert "<drawOrder>1</drawOrder>" in kml
    for name in ("layer.png", "layer_3857.tif", "layer_4326.tif"):
        path = tmp_path / name
        if name.endswith(".png"):
            a = np.asarray(Image.open(path).convert("RGBA"))
        else:
            import rasterio
            with rasterio.open(path) as src:
                a = np.transpose(src.read(), (1, 2, 0))
        assert set(np.unique(a[..., 3]).tolist()) <= {0, expected}
        assert np.all(a[a[..., 3] == 0][:, :3] == 0), name


def test_classes_to_rgba():
    cls = np.array([[0, 1, -1], [2, 3, 3]], dtype=float)
    pal = [(10, 20, 30), (40, 50, 60), (70, 80, 90), (100, 110, 120)]
    out = classes_to_rgba(cls, pal, 0.6)
    assert out[0, 0, 3] == 153 and out[0, 2, 3] == 0
    assert tuple(out[0, 1, :3]) == pal[1]
    assert tuple(out[1, 1, :3]) == pal[3]


def test_class_palette_and_legend():
    pal = class_palette(4)
    assert len(set(pal)) == 4
    assert pal[0][2] > pal[0][0]
    assert pal[-1][0] > pal[-1][2]
    edges = [188.5, 203.2, 217.9, 232.6, 247.3]
    labels = ["a", "b", "c", "d"]
    leg = class_legend(edges, labels)
    assert [d["value"] for d in leg] == [0, 1, 2, 3]
    assert all(re.match(r"^#[0-9a-f]{6}$", d["color"]) for d in leg)


# ---------------------------------------------------------------- regenerar capas (§2.5)
@pytest.fixture(scope="module")
def regen(module_app, module_admin):
    from sqlalchemy import select

    from app.extensions import db
    from app.models import Deployment, Preparation
    from helpers import (make_grid, make_project, run_prep, train_one, upload_and_map, upload_shape, wait_job)

    c = module_admin
    pid = make_project(c, "regresion", "Regenerar capas")
    upload_and_map(c, pid)
    upload_shape(c, pid)
    make_grid(c, pid, 8000)
    run_prep(c, pid)
    with module_app.app_context():
        prep_id = db.session.execute(select(Preparation.id).where(Preparation.project_id == pid)
                                     .order_by(Preparation.id.desc())).scalars().first()
    model = train_one(c, pid, preparation_id=prep_id, kernel="rbf")
    c.post(f"/projects/{pid}/evaluacion/select", json={"model_id": model["id"]}, headers={"X-CSRF-Token": c.csrf})
    r = c.post(f"/projects/{pid}/despliegue/kriging",
               json={"sources": ["predicted"], "variogram_model": "spherical", "nlags": 20, "block_size": 5000},
               headers={"X-CSRF-Token": c.csrf})
    status, log = wait_job(module_app, r.get_json()["job_id"])
    assert status == "done", log
    with module_app.app_context():
        did = db.session.execute(select(Deployment.id).where(Deployment.project_id == pid)
                                 .order_by(Deployment.id.desc())).scalars().first()
    return {"pid": pid, "did": did, "app": module_app, "client": c}


def _png_path(app, did):
    from app.blueprints._common import storage_for
    from app.extensions import db
    from app.models import Deployment

    with app.app_context():
        dep = db.session.get(Deployment, did)
        return storage_for(dep.project).abs(dep.png_path), dep.opacity


def test_regenerate_changes_opacity_and_png_without_kriging(regen, monkeypatch):
    import hashlib

    import app.services.deployment as dep_service

    def _no_kriging(*args, **kwargs):
        raise AssertionError("regenerar no debe repetir el kriging")

    monkeypatch.setattr(dep_service, "krige_blocks", _no_kriging)
    png, before = _png_path(regen["app"], regen["did"])
    digest_before = hashlib.sha256(png.read_bytes()).hexdigest()
    c = regen["client"]
    r = c.post(f"/projects/{regen['pid']}/despliegue/{regen['did']}/regenerate", json={"opacity": 0.3},
               headers={"X-CSRF-Token": c.csrf})
    body = r.get_json()
    assert r.status_code == 200 and body["ok"] and body["opacity"] == 0.3, body
    png, after = _png_path(regen["app"], regen["did"])
    assert after == 0.3
    assert hashlib.sha256(png.read_bytes()).hexdigest() != digest_before
    alpha = np.asarray(Image.open(png).convert("RGBA"))[..., 3]
    assert int((alpha == round(255 * 0.3)).sum()) > 0


def test_regenerate_rejects_bad_opacity_and_other_project(regen):
    c = regen["client"]
    for bad in (0.01, 1.5):
        r = c.post(f"/projects/{regen['pid']}/despliegue/{regen['did']}/regenerate", json={"opacity": bad},
                   headers={"X-CSRF-Token": c.csrf})
        assert r.status_code == 400, bad
    r = c.post(f"/projects/{regen['pid']}/despliegue/{regen['did']}/regenerate", json={"opacity": "x"},
               headers={"X-CSRF-Token": c.csrf})
    assert r.status_code == 400
    other = c.post(f"/projects/{regen['pid'] + 999}/despliegue/{regen['did']}/regenerate", json={"opacity": 0.5},
                   headers={"X-CSRF-Token": c.csrf})
    assert other.status_code == 404
