"""Catálogo de escenas sobre el área de estudio: solo metadatos, sin bajar imágenes."""
from __future__ import annotations

from ..reflectance.preprocess import MODIS_BANDS

SR = {"band1": "blue", "band2": "green", "band3": "red", "band4": "nir08", "band5": "swir16", "band7": "swir22"}
QA_LANDSAT, QA_MODIS = "qa_pixel", "sur_refl_state_500m"

# clave -> (nombre, base de datos, colección, plataforma, banda térmica)
SENSORS = {
    "landsat7": ("Landsat 7", "landsat7", "landsat-c2-l2", "landsat-7", "lwir"),
    "landsat8": ("Landsat 8", "landsat7", "landsat-c2-l2", "landsat-8", "lwir11"),
    "landsat9": ("Landsat 9", "landsat7", "landsat-c2-l2", "landsat-9", "lwir11"),
    "terra": ("MODIS Terra (MOD09A1)", "modis", "modis-09A1-061", None, None),
    "aqua": ("MODIS Aqua (MYD09A1)", "modis", "modis-09A1-061", None, None),
}
BASES = {"landsat7": "Landsat", "modis": "MODIS"}


def base_of(sensor: str) -> str:
    """Base de PostgreSQL del sensor: todos los Landsat comparten una, en columnas separadas por sensor."""
    return SENSORS[sensor][1]


def band_assets(sensor: str) -> dict:
    """Columna -> archivo. La banda 6 es la temperatura en Landsat y sur_refl_b06 en MODIS."""
    if base_of(sensor) == "modis":
        return dict(MODIS_BANDS)
    return {**SR, "band6": SENSORS[sensor][4]}


def qa_asset(sensor: str) -> str:
    return QA_MODIS if base_of(sensor) == "modis" else QA_LANDSAT


def _sensor(feat: dict) -> str | None:
    if feat.get("collection") == "modis-09A1-061":
        return {"MOD09A1": "terra", "MYD09A1": "aqua"}.get(str(feat["id"]).split(".")[0])
    return {v[3]: k for k, v in SENSORS.items() if v[3]}.get(str(feat["properties"].get("platform") or "").lower())


def to_scene(feat: dict, area) -> dict | None:
    """Fila de la tabla escena a partir de un ítem STAC. area: polígono de estudio en grados."""
    from shapely.geometry import shape

    sensor = _sensor(feat)
    if sensor is None:
        return None
    p, wanted = feat["properties"], [*band_assets(sensor).values(), qa_asset(sensor)]
    when = p.get("datetime") or p.get("start_datetime")
    path = (f"{p['landsat:wrs_path']}/{p['landsat:wrs_row']}" if p.get("landsat:wrs_path") else str(feat["id"]).split(".")[2])
    cover = shape(feat["geometry"]).buffer(0).intersection(area).area / area.area
    return {"item_id": feat["id"], "coleccion": feat["collection"], "sensor": sensor, "fecha": when[:10], "tesela": path,
            "nivel": p.get("landsat:collection_category"), "nubes": p.get("eo:cloud_cover"), "cobertura": round(100 * cover, 2),
            "archivos": {k: a["href"] for k, a in feat.get("assets", {}).items() if k in wanted}}


def find(provider, poly_3857, sensors, date_from: str, date_to: str, on_page=lambda n: None) -> list[dict]:
    """Todas las escenas de los sensores que tocan el polígono en el periodo."""
    from pyproj import Transformer
    from shapely import transform
    from shapely.geometry import mapping

    area = transform(poly_3857, Transformer.from_crs(3857, 4326, always_xy=True).transform, interleaved=False)
    geom = mapping(area.simplify(0.01))
    out: dict = {}
    for coll in dict.fromkeys(SENSORS[s][2] for s in sensors):
        body = {"collections": [coll], "intersects": geom, "limit": 250, "datetime": f"{date_from}T00:00:00Z/{date_to}T23:59:59Z"}
        url, method = provider.stac_url, "POST"
        while url:
            data = provider._request_json(method, url, body)
            for f in data.get("features") or []:
                s = to_scene(f, area)
                if s is None or s["sensor"] not in sensors or not date_from <= s["fecha"] <= date_to:
                    continue
                # MODIS repite un compuesto si se reprocesó: se conserva la versión más reciente
                key = ".".join(s["item_id"].split(".")[:4])
                if key not in out or out[key]["item_id"] < s["item_id"]:
                    out[key] = s
            on_page(len(out))
            url, method, body = provider._next_link(data, body)
    return sorted(out.values(), key=lambda s: (s["fecha"], s["item_id"]))


def spread(items: list, n: int) -> list:
    """n elementos repartidos a lo largo de la lista: el piloto cubre todo el periodo y no solo el comienzo."""
    if n >= len(items):
        return list(items)
    return [items[round((i + 0.5) * len(items) / n - 0.5)] for i in range(max(0, n))]
