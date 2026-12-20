"""PA-04 (bbox, .shx faltante, zip seguro) y PA-06 (malla 450x450, dx/dy, generación)."""
import zipfile
from pathlib import Path

import numpy as np
import pytest
import shapely

from app.geo.grid import detect_spacing, generate_grid
from app.geo.shapes import check_components, polygon_info, safe_extract_zip

GRID_CELLS = 109_747


def test_shape_bbox_4326(narino_poly):
    info = polygon_info(narino_poly)
    west, south, east, north = info["bbox_4326"]
    assert -79.2 < west < -78.8
    assert -77.0 < east < -76.6
    assert 0.2 < south < 0.6
    assert 2.5 < north < 2.8
    assert info["area_km2"] > 1000


def test_shape_missing_shx_error():
    shp, missing = check_components([Path("a.shp"), Path("a.dbf"), Path("a.prj")])
    assert shp.name == "a.shp"
    assert missing == [".shx"]


def test_shape_complete_components_ok():
    files = [Path(f"n.{e}") for e in ("shp", "shx", "dbf", "prj")]
    shp, missing = check_components(files)
    assert shp.name == "n.shp" and missing == []


def test_zip_rejects_path_traversal(tmp_path):
    zpath = tmp_path / "bad.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("../evil.shp", b"x")
    with pytest.raises(ValueError, match="no permitidas"):
        safe_extract_zip(zpath, tmp_path / "out")


def test_zip_extracts_only_shape_components(tmp_path):
    zpath = tmp_path / "ok.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("carpeta/n.shp", b"x")
        zf.writestr("carpeta/n.shx", b"x")
        zf.writestr("readme.txt", b"x")
    files = safe_extract_zip(zpath, tmp_path / "out")
    names = sorted(p.name for p in files)
    assert names == ["n.shp", "n.shx"]


def test_grid_spacing(grid_df):
    sp = detect_spacing(grid_df["lat"].to_numpy(), grid_df["lon"].to_numpy())
    assert sp["nx"] == 450
    assert sp["ny"] == 450
    assert abs(sp["dx"] - 523.16) < 0.05
    assert abs(sp["dy"] - 556.24) < 0.05
    assert len(grid_df) == GRID_CELLS


def test_generate_grid_inside_polygon(narino_poly):
    x, y = generate_grid(narino_poly, dx=523.16, dy=556.24)
    assert x.dtype == np.float64
    assert len(x) == len(y)
    assert shapely.contains_xy(narino_poly, x, y).all()
    assert 0.9 * GRID_CELLS < len(x) < 1.1 * GRID_CELLS


def test_generate_grid_too_many_points(narino_poly):
    with pytest.raises(ValueError, match="máximo"):
        generate_grid(narino_poly, dx=100.0, dy=100.0, max_points=1000)
