"""PA-03: autodetección de mapeo (nombres invertidos, grados y metros)."""
import numpy as np
import pandas as pd

from app.geo.mapping import detect_xy_mapping


def test_detect_mapping_landsat(landsat_df, narino_bbox):
    p = detect_xy_mapping(landsat_df, shape_bbox_3857=narino_bbox)
    assert p.x_col == "latitude"
    assert p.y_col == "longitude"
    assert p.epsg == 3857
    assert p.names_inverted is True
    assert p.pct_inside is not None and p.pct_inside >= 0.95
    assert p.target_col == "value"
    assert p.feature_cols[:2] == ["x", "y"]
    assert p.feature_cols[2:] == [f"band{i}" for i in range(1, 8)]
    assert any("Nombres invertidos" in w for w in p.warnings)


def test_detect_mapping_grid(grid_df, narino_bbox):
    p = detect_xy_mapping(grid_df, shape_bbox_3857=narino_bbox, is_grid=True)
    assert p.x_col == "lat"
    assert p.y_col == "lon"
    assert p.epsg == 3857
    assert p.names_inverted is True
    assert p.target_col is None
    assert p.pct_inside is not None and p.pct_inside >= 0.95


def test_detect_mapping_degrees_is_4326():
    df = pd.DataFrame({
        "lon": [-77.0, -78.1, -76.9, -77.5],
        "lat": [1.2, 0.9, 2.0, 1.6],
        "value": [1.0, 2.0, 3.0, 4.0],
    })
    p = detect_xy_mapping(df)
    assert p.epsg == 4326
    assert p.x_col == "lon"
    assert p.y_col == "lat"
    assert p.names_inverted is False
    assert p.target_col == "value"


def test_detect_mapping_requires_two_numeric_columns():
    df = pd.DataFrame({"a": ["x", "y"], "b": [1.0, 2.0]})
    try:
        detect_xy_mapping(df)
    except ValueError as exc:
        assert "dos columnas numéricas" in str(exc)
    else:
        raise AssertionError("se esperaba ValueError")


def test_unnamed_columns_are_ignored():
    df = pd.DataFrame(np.arange(12.0).reshape(4, 3), columns=["Unnamed: 0", "lat", "lon"])
    df["lat"] = [-8.6e6, -8.5e6, -8.4e6, -8.3e6]
    df["lon"] = [45000.0, 46000.0, 47000.0, 48000.0]
    p = detect_xy_mapping(df, is_grid=True)
    assert p.x_col == "lat" and p.y_col == "lon"
