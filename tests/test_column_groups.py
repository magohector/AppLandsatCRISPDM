"""Grupos de columnas (sprint 3): detección, validación y propuesta sobre landsat_model.csv."""
import io

import pandas as pd
import pytest

from app.services.column_groups import detect_groups, ordered_groups, validate_groups


@pytest.fixture
def det(landsat_df):
    return detect_groups(landsat_df, "latitude", "longitude", "value")


def test_detect_groups_landsat(det):
    g = det["groups"]
    assert [g[f"band{i}"] for i in (1, 2, 3, 4, 5, 7)] == ["reflectancia"] * 6
    assert g["band6"] == "termica"
    assert g["latitude"] == g["longitude"] == "coordenadas"
    assert g["value"] == "objetivo"
    assert any(w.startswith("band6: valores") and "parece térmica" in w for w in det["warnings"])


def test_validate_rejects_bad_payloads(landsat_df, det):
    cols = landsat_df.columns
    with pytest.raises(ValueError, match="Grupo no válido: foo"):
        validate_groups({"band1": "foo"}, cols, "latitude", "longitude", "value", det)
    with pytest.raises(ValueError, match="dos grupos"):
        validate_groups({"reflectancia": ["band1"], "termica": ["band1"]}, cols, "latitude", "longitude",
                        "value", det)
    with pytest.raises(ValueError, match="objetivo"):
        validate_groups({"band1": "reflectancia", "value": "reflectancia"}, cols, "latitude", "longitude",
                        "value", det)


def test_validate_forces_coordinates_and_target(landsat_df, det):
    out = validate_groups({"band1": "reflectancia"}, landsat_df.columns, "latitude", "longitude", "value", det)
    assert out["x"] == "coordenadas" and out["y"] == "coordenadas" and out["value"] == "objetivo"
    assert out["band1"] == "reflectancia"


def test_ordered_groups_order_and_default():
    groups = {"band1": "reflectancia", "x": "coordenadas", "band6": "termica"}
    out = ordered_groups(groups, ["x", "band1", "band6", "other"])
    assert [g["key"] for g in out] == ["coordenadas", "reflectancia", "termica", "otras"]
    assert out[-1]["cols"] == ["other"]


def test_mapping_post_persists_groups(admin, landsat_df):
    admin.post("/projects/new", data={"name": "Grupos", "csrf_token": admin.csrf, "target_name": "value"})
    buf = io.BytesIO(landsat_df.to_csv(index=False).encode())
    r = admin.post("/projects/1/datos/csv", data={"file": (buf, "landsat.csv"), "csrf_token": admin.csrf},
                   content_type="multipart/form-data")
    dsid = r.get_json()["dataset_id"]
    payload = {"dataset_id": dsid, "x_col": "latitude", "y_col": "longitude", "epsg": 3857,
               "target_col": "value", "feature_cols": ["x", "y", "band1", "band6"],
               "column_groups": {"band1": "reflectancia", "band6": "termica", "band2": "reflectancia",
                                 "band3": "reflectancia", "band4": "reflectancia", "band5": "reflectancia",
                                 "band7": "reflectancia", "latitude": "coordenadas", "longitude": "coordenadas"}}
    r = admin.post("/projects/1/datos/mapping", json=payload, headers={"X-CSRF-Token": admin.csrf})
    assert r.get_json()["ok"], r.get_json()
    with admin.application.app_context():
        from app.extensions import db
        from app.models import ColumnMapping
        m = db.session.execute(db.select(ColumnMapping).where(ColumnMapping.dataset_id == dsid)).scalars().one()
        assert m.groups_confirmed is True
        assert m.column_groups["band6"] == "termica"


def test_box_groups_endpoint_one_chart_per_group(admin, landsat_df):
    pytest.importorskip("pandas")
    admin.post("/projects/new", data={"name": "Cajas", "csrf_token": admin.csrf, "target_name": "value"})
    buf = io.BytesIO(landsat_df.to_csv(index=False).encode())
    r = admin.post("/projects/1/datos/csv", data={"file": (buf, "landsat.csv"), "csrf_token": admin.csrf},
                   content_type="multipart/form-data")
    dsid = r.get_json()["dataset_id"]
    payload = {"dataset_id": dsid, "x_col": "latitude", "y_col": "longitude", "epsg": 3857,
               "target_col": "value", "feature_cols": ["x", "y", "band1", "band6"]}
    admin.post("/projects/1/datos/mapping", json=payload, headers={"X-CSRF-Token": admin.csrf})
    charts = admin.get("/api/projects/1/eda/box-groups").get_json()["charts"]
    keys = [c["group"] for c in charts]
    assert keys == sorted(set(keys), key=["reflectancia", "termica", "otras", "objetivo"].index)
    assert "coordenadas" not in keys and len(keys) == len(set(keys))
