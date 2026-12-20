"""PA-12: alineación del raster, transparencia fuera de la malla, GeoTIFF 3857/4326, KMZ."""
import zipfile

import numpy as np
import rasterio

from app.geo.colors import colorize
from app.geo.export import (export_all, reproject_to_4326, rgba_from_tif, write_geotiff_3857,
                            write_kmz)
from app.geo.raster import GridSpec, grid_spec_from_points, matrix_to_rgba, points_to_matrix


def _grid_values(grid_df):
    x = grid_df["lat"].to_numpy(dtype=float)
    y = grid_df["lon"].to_numpy(dtype=float)
    v = (x - x.min()) / (x.max() - x.min()) + (y - y.min()) / (y.max() - y.min())
    return x, y, v


def test_raster_alignment_and_alpha(grid_df):
    x, y, v = _grid_values(grid_df)
    spec = grid_spec_from_points(x, y)
    assert (spec.nx, spec.ny) == (450, 450)
    mat = points_to_matrix(x, y, v, spec)
    assert mat.shape == (450, 450)
    # fila 0 = norte, columna 0 = oeste: cada punto cae en la celda calculada a mano
    for i in (0, 1000, 50000, 109746):
        col = int(round((x[i] - spec.xmin) / spec.dx))
        row = int(round((spec.ymax - y[i]) / spec.dy))
        assert mat[row, col] == v[i]
    assert np.isnan(mat).sum() == 450 * 450 - x.size
    rgba = matrix_to_rgba(mat, np.nanmin(v), np.nanmax(v))
    assert rgba.shape == (450, 450, 4)
    assert np.all(rgba[np.isnan(mat), 3] == 0)
    assert np.all(rgba[~np.isnan(mat), 3] == 255)
    west, south, east, north = spec.bounds
    assert np.isclose(west, spec.xmin - spec.dx / 2)
    assert np.isclose(north, spec.ymax + spec.dy / 2)


def test_gridspec_bounds_and_transform_are_consistent():
    spec = GridSpec(xmin=0.0, ymax=100.0, dx=10.0, dy=20.0, nx=3, ny=2)
    assert spec.bounds == (-5.0, 70.0, 25.0, 110.0)
    assert spec.transform.c == -5.0
    assert spec.transform.f == 110.0


def test_colorize_nan_transparent_and_ramp_endpoints():
    vals = np.array([0.0, 0.5, 1.0, np.nan])
    rgba = colorize(vals, 0.0, 1.0)
    assert tuple(rgba[0, :3]) == (0, 0, 255)      # azul
    assert tuple(rgba[2, :3]) == (255, 0, 0)      # rojo
    assert rgba[3, 3] == 0


def test_geotiff_transform(grid_df, tmp_path):
    x, y, v = _grid_values(grid_df)
    spec = grid_spec_from_points(x, y)
    rgba = matrix_to_rgba(points_to_matrix(x, y, v, spec), 0.0, 2.0)
    path = tmp_path / "layer_3857.tif"
    write_geotiff_3857(rgba, spec, path)
    with rasterio.open(path) as src:
        assert src.crs.to_epsg() == 3857
        assert src.count == 4
        assert (src.height, src.width) == (450, 450)
        assert src.transform.almost_equals(spec.transform)
        assert np.array_equal(src.read(4), rgba[:, :, 3])


def test_reproject_4326(grid_df, tmp_path):
    x, y, v = _grid_values(grid_df)
    spec = grid_spec_from_points(x, y)
    rgba = matrix_to_rgba(points_to_matrix(x, y, v, spec), 0.0, 2.0)
    src = tmp_path / "a3857.tif"
    dst = tmp_path / "a4326.tif"
    write_geotiff_3857(rgba, spec, src)
    info = reproject_to_4326(src, dst)
    with rasterio.open(dst) as ds:
        assert ds.crs.to_epsg() == 4326
        assert ds.count == 4
    assert -79.2 < info["west"] < -78.8
    assert -77.0 < info["east"] < -76.6
    back = rgba_from_tif(dst)
    assert back.shape[2] == 4 and back.dtype == np.uint8


def test_kmz_contents(tmp_path):
    rgba = np.zeros((4, 5, 4), dtype=np.uint8)
    rgba[..., 3] = 255
    path = tmp_path / "layer.kmz"
    bounds = {"west": -79.0, "south": 0.3, "east": -76.8, "north": 2.7}
    write_kmz(rgba, bounds, path, name="Irradiancia & Nariño")
    with zipfile.ZipFile(path) as zf:
        assert set(zf.namelist()) == {"doc.kml", "overlay.png"}
        kml = zf.read("doc.kml").decode("utf-8")
    assert "<north>2.7</north>" in kml
    assert "<west>-79.0</west>" in kml
    assert "Irradiancia &amp; Nariño" in kml


def test_export_all_writes_four_artifacts(grid_df, tmp_path):
    x, y, v = _grid_values(grid_df)
    spec = grid_spec_from_points(x, y)
    rgba = matrix_to_rgba(points_to_matrix(x, y, v, spec), 0.0, 2.0)
    out = export_all(rgba, spec, tmp_path, name="Prueba")
    for key in ("png", "tif3857", "tif4326", "kmz"):
        assert (tmp_path / out[key]).exists()
    assert out["width"] == 450 and out["height"] == 450
    assert out["bounds_4326"]["west"] < out["bounds_4326"]["east"]
