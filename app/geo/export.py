"""Exportación: PNG (Pillow), GeoTIFF 3857 y 4326 (rasterio), KMZ (KML GroundOverlay manual)."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np
import rasterio
from PIL import Image
from rasterio.enums import ColorInterp, Resampling
from rasterio.transform import array_bounds
from rasterio.warp import calculate_default_transform, reproject
from scipy import ndimage

from .crs import bounds_to_4326
from .raster import GridSpec, apply_opacity  # noqa: F401


def _rgba_to_png_bytes(rgba: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(np.ascontiguousarray(rgba, dtype=np.uint8)).save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def write_png(rgba: np.ndarray, path: Path) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.ascontiguousarray(rgba, dtype=np.uint8)).save(path, optimize=True)


def write_geotiff_3857(rgba: np.ndarray, spec: GridSpec, path: Path,
                       values: np.ndarray | None = None) -> None:
    """GeoTIFF EPSG:3857 de 4 bandas uint8 (R,G,B,A). El parámetro values se omite en el MVP."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    ny, nx = rgba.shape[:2]
    with rasterio.open(
        path, "w", driver="GTiff", height=ny, width=nx, count=4, dtype="uint8",
        crs="EPSG:3857", transform=spec.transform, compress="deflate",
    ) as dst:
        for band in range(4):
            dst.write(np.ascontiguousarray(rgba[:, :, band]), band + 1)
        dst.colorinterp = (ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha)


def bleed_rgb(rgba: np.ndarray) -> np.ndarray:
    """Copia el color del píxel válido más cercano a los píxeles con alfa 0 (evita halos al interpolar)."""
    out = np.array(rgba, dtype=np.uint8, copy=True)
    inside = out[..., 3] > 0
    if inside.all() or not inside.any():
        return out
    idx = ndimage.distance_transform_edt(~inside, return_distances=False, return_indices=True)
    out[..., :3] = out[idx[0], idx[1], :3]
    return out


def reproject_to_4326(src_tif: Path, dst_tif: Path) -> dict:
    """Reproyecta el GeoTIFF a 4326: bilineal en RGB, vecino más próximo en alfa."""
    Path(dst_tif).parent.mkdir(parents=True, exist_ok=True)
    dst_crs = "EPSG:4326"
    with rasterio.open(src_tif) as src:
        transform, width, height = calculate_default_transform(
            src.crs, dst_crs, src.width, src.height, *src.bounds
        )
        profile = src.profile.copy()
        profile.update(crs=dst_crs, transform=transform, width=width, height=height,
                       count=4, dtype="uint8", compress="deflate")
        with rasterio.open(dst_tif, "w", **profile) as dst:
            for band in range(1, 5):
                resamp = Resampling.nearest if band == 4 else Resampling.bilinear
                reproject(
                    source=rasterio.band(src, band),
                    destination=rasterio.band(dst, band),
                    src_transform=src.transform,
                    src_crs=src.crs,
                    dst_transform=transform,
                    dst_crs=dst_crs,
                    resampling=resamp,
                )
            dst.colorinterp = src.colorinterp
    with rasterio.open(dst_tif, "r+") as dst:
        arr = dst.read()
        arr[:3, arr[3] == 0] = 0
        dst.write(arr)
    west, south, east, north = array_bounds(height, width, transform)
    return {"west": west, "south": south, "east": east, "north": north,
            "width": int(width), "height": int(height)}


def rgba_from_tif(path: Path) -> np.ndarray:
    with rasterio.open(path) as src:
        arr = src.read()  # (4, h, w)
    return np.transpose(arr, (1, 2, 0)).astype(np.uint8)


def write_kmz(png_4326, bounds_4326: dict, path: Path, name: str = "Mapa") -> None:
    """KMZ = doc.kml (GroundOverlay) + overlay.png."""
    if isinstance(png_4326, np.ndarray):
        png_bytes = _rgba_to_png_bytes(png_4326)
    else:
        png_bytes = Path(png_4326).read_bytes()
    kml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<kml xmlns="http://www.opengis.net/kml/2.2">\n'
        "  <Document>\n"
        f"    <name>{escape(name)}</name>\n"
        "    <GroundOverlay>\n"
        f"      <name>{escape(name)}</name>\n"
        "      <color>ffffffff</color>\n"
        "      <drawOrder>1</drawOrder>\n"
        "      <Icon><href>overlay.png</href></Icon>\n"
        "      <LatLonBox>\n"
        f"        <north>{bounds_4326['north']}</north>\n"
        f"        <south>{bounds_4326['south']}</south>\n"
        f"        <east>{bounds_4326['east']}</east>\n"
        f"        <west>{bounds_4326['west']}</west>\n"
        "        <rotation>0</rotation>\n"
        "      </LatLonBox>\n"
        "    </GroundOverlay>\n"
        "  </Document>\n"
        "</kml>\n"
    )
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("doc.kml", kml)
        zf.writestr("overlay.png", png_bytes)


def export_all(rgba: np.ndarray, spec: GridSpec, out_dir: Path, name: str) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    png = out / "layer.png"
    tif3857 = out / "layer_3857.tif"
    tif4326 = out / "layer_4326.tif"
    kmz = out / "layer.kmz"

    write_png(rgba, png)
    write_geotiff_3857(rgba, spec, tif3857)
    bled = out / "layer_3857_bleed.tmp.tif"
    write_geotiff_3857(bleed_rgb(rgba), spec, bled)
    info4326 = reproject_to_4326(bled, tif4326)
    bled.unlink(missing_ok=True)
    rgba4326 = rgba_from_tif(tif4326)
    write_kmz(rgba4326, {k: info4326[k] for k in ("west", "south", "east", "north")}, kmz, name=name)

    b3857 = dict(zip(("west", "south", "east", "north"), spec.bounds))
    b4326 = bounds_to_4326(*spec.bounds, src_epsg=3857)
    return {
        "png": png.name,
        "tif3857": tif3857.name,
        "tif4326": tif4326.name,
        "kmz": kmz.name,
        "bounds_3857": {k: float(v) for k, v in b3857.items()},
        "bounds_4326": b4326,
        "width": int(spec.nx),
        "height": int(spec.ny),
    }
