"""Lectura de shapefiles, disolución a un polígono y utilidades GeoJSON/área."""
from __future__ import annotations

import shutil
import zipfile
from pathlib import PurePosixPath
from pathlib import Path

import geopandas as gpd
import numpy as np
import shapely
from pyproj import Geod
from shapely.geometry import mapping
from shapely.ops import unary_union
from shapely.validation import make_valid

from .crs import bounds_to_4326, transformer

REQUIRED_EXT = (".shp", ".shx", ".dbf", ".prj")
ALLOWED_EXT = {".shp", ".shx", ".dbf", ".prj", ".cpg"}


def safe_extract_zip(zip_path: Path, dest: Path, max_bytes: int = 200_000_000) -> list[Path]:
    """Extrae solo componentes de shapefile, aplanados en dest (sin rutas ni enlaces)."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []
    total = 0
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            p = PurePosixPath(name)
            if p.is_absolute() or ".." in p.parts or name.startswith("/"):
                raise ValueError("El zip contiene rutas no permitidas")
            if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                raise ValueError("El zip contiene enlaces simbólicos")
            if p.suffix.lower() not in ALLOWED_EXT or not p.name:
                continue
            total += info.file_size
            if total > max_bytes:
                raise ValueError("El contenido descomprimido supera el límite permitido")
            target = dest / p.name
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
            extracted.append(target)
    return extracted


def check_components(files: list[Path]) -> tuple[Path, list[str]]:
    """Devuelve (ruta .shp, extensiones obligatorias faltantes)."""
    by_ext = {Path(f).suffix.lower(): Path(f) for f in files}
    if ".shp" not in by_ext:
        return None, [".shp"]
    missing = [ext for ext in REQUIRED_EXT if ext not in by_ext]
    return by_ext[".shp"], missing


def read_shape_files(shp: Path, epsg_override: int | None = None) -> gpd.GeoDataFrame:
    gdf = gpd.read_file(shp, engine="pyogrio")
    if gdf.crs is None:
        if epsg_override is None:
            raise ValueError("El shapefile no tiene .prj; indique el EPSG")
        gdf = gdf.set_crs(int(epsg_override))
    return gdf


def dissolve_to_polygon(gdf: gpd.GeoDataFrame, target_epsg: int = 3857):
    g = gdf.to_crs(int(target_epsg))
    try:
        union = g.geometry.union_all()
    except AttributeError:  # geopandas < 1.0
        union = unary_union(list(g.geometry))
    geom = make_valid(union)
    if geom.geom_type == "GeometryCollection":
        parts = [x for x in geom.geoms if x.geom_type in ("Polygon", "MultiPolygon")]
        geom = unary_union(parts) if parts else geom
    if geom.geom_type not in ("Polygon", "MultiPolygon"):
        raise ValueError("La geometría del shapefile no contiene polígonos")
    return geom


def _to_4326(geom_3857):
    t = transformer(3857, 4326)

    def fn(coords):
        lon, lat = t.transform(coords[:, 0], coords[:, 1])
        return np.column_stack([np.asarray(lon), np.asarray(lat)])

    return shapely.transform(geom_3857, fn)


def polygon_geojson_4326(poly_3857) -> dict:
    p4 = _to_4326(poly_3857)
    return {
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "properties": {}, "geometry": mapping(p4)}],
    }


def polygon_info(poly_3857) -> dict:
    p4 = _to_4326(poly_3857)
    geod = Geod(ellps="WGS84")
    parts = [p4] if p4.geom_type == "Polygon" else list(p4.geoms)
    area_m2 = sum(abs(geod.geometry_area_perimeter(part)[0]) for part in parts)
    minx, miny, maxx, maxy = poly_3857.bounds
    b4 = bounds_to_4326(minx, miny, maxx, maxy, 3857)
    return {
        "area_km2": float(area_m2 / 1e6),
        "bbox_3857": [float(minx), float(miny), float(maxx), float(maxy)],
        "bbox_4326": [b4["west"], b4["south"], b4["east"], b4["north"]],
    }


def save_polygon(poly, path: Path) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(shapely.to_wkb(poly))


def load_polygon(path: Path):
    return shapely.from_wkb(Path(path).read_bytes())
