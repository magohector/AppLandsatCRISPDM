"""Fase 2: shapefile (zip o componentes sueltos) -> polígono 3857, GeoJSON 4326, área y bbox."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from ..geo.shapes import (check_components, dissolve_to_polygon, polygon_geojson_4326,
                          polygon_info, read_shape_files, safe_extract_zip, save_polygon)
from ..models import Shape
from ..security import safe_name
from . import activate_only, json_dumps, log_action

ALLOWED_PARTS = {".shp", ".shx", ".dbf", ".prj", ".cpg"}


def ingest_shape(session, storage, project, files: list[tuple[str, Path]],
                 epsg_override: int | None = None, user_email: str | None = None) -> tuple[Shape, dict]:
    """files: lista de (nombre original, ruta temporal). Un .zip o los componentes sueltos."""
    storage.ensure()
    upload = storage.path("shape", "upload")
    if upload.exists():
        shutil.rmtree(upload)
    upload.mkdir(parents=True, exist_ok=True)

    if len(files) == 1 and Path(files[0][0]).suffix.lower() == ".zip":
        extracted = safe_extract_zip(files[0][1], upload)
    else:
        extracted = []
        for name, tmp in files:
            ext = Path(name).suffix.lower()
            if ext not in ALLOWED_PARTS:
                raise ValueError(f"Archivo no admitido para shapefile: {name}")
            dest = upload / safe_name(name)
            shutil.copyfile(tmp, dest)
            extracted.append(dest)

    shp, missing = check_components(extracted)
    if shp is None:
        raise ValueError("Falta el componente .shp")
    if epsg_override is not None:
        missing = [m for m in missing if m != ".prj"]
    if missing:
        raise ValueError(f"Falta el componente {missing[0]}")

    gdf = read_shape_files(shp, epsg_override)
    poly = dissolve_to_polygon(gdf, 3857)
    info = polygon_info(poly)
    poly_path = storage.path("shape", "polygon_3857.wkb")
    save_polygon(poly, poly_path)
    geo_path = storage.path("shape", "polygon_4326.geojson")
    geo_path.write_text(json.dumps(polygon_geojson_4326(poly), ensure_ascii=False), encoding="utf-8")

    src_epsg = gdf.crs.to_epsg() if gdf.crs is not None else None
    shape = Shape(project_id=project.id, original_name=files[0][0], source_epsg=src_epsg or epsg_override,
                  area_km2=info["area_km2"], bbox_4326_json=json_dumps(info["bbox_4326"]),
                  bbox_3857_json=json_dumps(info["bbox_3857"]),
                  polygon_path=storage.rel(poly_path), geojson_path=storage.rel(geo_path), is_active=False)
    session.add(shape)
    session.flush()
    activate_only(session, Shape, project.id, shape.id)
    log_action(session, project, user_email, "subir_shape", f"área {info['area_km2']:.1f} km²")
    return shape, info
