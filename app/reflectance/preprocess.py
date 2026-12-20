"""Preprocesamiento del artículo (Cabrera et al., STSIVA 2016), rama satelital de la Figura 1,
«Processing and Data Cleaning»:

    conjunto de imágenes -> Reproject to EPSG:3857 -> Clipper (Nariño) -> Convert to DN / reflectancia
    -> Apply filter (nubes) -> Remove data null -> puntos de una malla uniforme de 450 m

1. Componer el conjunto (compose_set): se agrupan las escenas que cubren Nariño en un periodo y se forma un mosaico.
   Cada píxel toma el primer valor válido, recorriendo las escenas de menor a mayor nubosidad.
2. Reproyectar y recortar (warp_to_grid): cada banda se lleva a EPSG:3857, a una malla de 450 m alineada al
   polígono de Nariño, con vecino más cercano (como gdalwarp). Lo que queda fuera del polígono se descarta.
3. Convertir: Landsat C2 L2 a reflectancia (DN × 0,0000275 − 0,2) y temperatura (DN × 0,00341802 + 149).
   MODIS se deja sin escalar (DN × 10 000), como en modis_model.csv.
4. Filtrar:
   Landsat: ACCA, primera pasada (Irish 2000), con 8 filtros de umbral secuenciales. Clasifica en no nube,
            ambiguo, nube caliente y nube fría.
   MODIS:   banderas de nube de MOD09 (algoritmo MODIS Cloud Mask). Estado «nublado» es nube: fría si hay cirro,
            caliente si no. Estado «mixto», sombra o la bandera interna de nube cuentan como ambiguos.
5. Quitar nulos: se descartan el relleno, lo que está fuera de cobertura y cualquier banda inválida.

Adaptación: el artículo aplica ACCA sobre DN de Landsat 7 L1 y usa MOD09GA. El módulo 1 descarga Landsat
Colección 2 L2 (reflectancia de superficie y temperatura) y MOD09A1/Q1. Por eso los umbrales de ACCA se aplican
sobre esa reflectancia y temperatura, y MODIS usa las mismas banderas de estado de MOD09.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

# banda de la tabla -> clave del asset del módulo 1
LANDSAT7_BANDS = {"band1": "blue", "band2": "green", "band3": "red", "band4": "nir08",
                  "band5": "swir16", "band6": "lwir", "band7": "swir22"}
LANDSAT7_QA = "qa_pixel"
MODIS_BANDS = {f"band{i}": f"sur_refl_b0{i}" for i in range(1, 8)}
MODIS_Q1_BANDS = {"band1": "sur_refl_b01", "band2": "sur_refl_b02"}
MODIS_QA = {"modis-09A1-061": "sur_refl_state_500m", "modis-09Q1-061": "sur_refl_state_250m"}

L7_SR_MULT, L7_SR_ADD = 2.75e-05, -0.2
L7_ST_MULT, L7_ST_ADD = 0.00341802, 149.0
L7_SR_VALID = (7273, 43636)
MODIS_FILL = -28672
MODIS_VALID = (-100, 16000)

SUPPORTED = {"landsat7": ("landsat-c2-l2",), "modis": ("modis-09A1-061", "modis-09Q1-061")}
BAND_COLS = [f"band{i}" for i in range(1, 8)]

# Clases de cada píxel (Tabla 1 del artículo)
NULL, VALID, HOT, COLD, AMBIG = 0, 1, 2, 3, 4
CLASS_NAMES = {NULL: "nulos", VALID: "validos", HOT: "nubes_calientes", COLD: "nubes_frias", AMBIG: "ambiguos"}

# ACCA, primera pasada (Irish, 2000; Irish et al., 2006)
ACCA = {"b3_min": 0.08, "ndsi_max": 0.7, "temp_max": 300.0, "b56_max": 225.0, "b43_max": 2.0,
        "b42_max": 2.16248, "b45_min": 1.0, "b56_warm": 210.0}


@dataclass
class Recipe:
    satellite: str
    product: str
    bands: dict          # columna -> asset
    qa: str

    @property
    def required(self) -> list[str]:
        return list(self.bands.values()) + [self.qa]


def recipe_for(satellite: str, product: str) -> Recipe:
    if satellite == "landsat7" and product == "landsat-c2-l2":
        return Recipe(satellite, product, LANDSAT7_BANDS, LANDSAT7_QA)
    if satellite == "modis" and product == "modis-09A1-061":
        return Recipe(satellite, product, MODIS_BANDS, MODIS_QA[product])
    if satellite == "modis" and product == "modis-09Q1-061":
        return Recipe(satellite, product, MODIS_Q1_BANDS, MODIS_QA[product])
    raise ValueError(f"El preprocesamiento no está definido para {satellite}/{product}. "
                     f"Productos soportados: Landsat 7 C2 L2, MODIS MOD09A1 y MOD09Q1.")


# ------------------------------------------------------------------ malla destino (reproyección + recorte)
@dataclass
class Grid:
    """Malla uniforme en EPSG:3857 alineada al polígono de estudio. inside = píxel dentro del polígono."""
    transform: object
    width: int
    height: int
    res: float
    inside: np.ndarray = field(repr=False)

    @property
    def shape(self):
        return (self.height, self.width)

    def centers(self):
        rows, cols = np.nonzero(self.inside)
        x = self.transform.c + (cols + 0.5) * self.res
        y = self.transform.f - (rows + 0.5) * self.res
        return rows * self.width + cols, x, y


def make_grid(poly_3857, res: float = 450.0) -> Grid:
    from rasterio.features import geometry_mask
    from rasterio.transform import from_origin

    minx, miny, maxx, maxy = poly_3857.bounds
    x0, y1 = np.floor(minx / res) * res, np.ceil(maxy / res) * res
    width = int(np.ceil((maxx - x0) / res))
    height = int(np.ceil((y1 - miny) / res))
    tr = from_origin(x0, y1, res, res)
    inside = geometry_mask([poly_3857], out_shape=(height, width), transform=tr, invert=True)
    return Grid(tr, width, height, res, inside)


def warp_to_grid(path: str, grid: Grid) -> np.ndarray:
    """Reproyecta una banda a la malla (vecino más cercano). NaN donde la escena no cubre o hay nodata."""
    import rasterio
    from rasterio.warp import Resampling, reproject

    out = np.full(grid.shape, np.nan, dtype=np.float64)
    with rasterio.open(path) as ds:
        if ds.crs is None:
            raise ValueError(f"{path}: el raster no tiene CRS")
        reproject(source=rasterio.band(ds, 1), destination=out, src_transform=ds.transform, src_crs=ds.crs,
                  src_nodata=ds.nodata, dst_transform=grid.transform, dst_crs="EPSG:3857", dst_nodata=np.nan,
                  resampling=Resampling.nearest)
    out[~grid.inside] = np.nan                           # Clipper
    return out


# ------------------------------------------------------------------ conversión
def landsat_scale(col: str, dn: np.ndarray) -> np.ndarray:
    dn = np.asarray(dn, dtype=np.float64)
    if col == "band6":
        out = dn * L7_ST_MULT + L7_ST_ADD
        out[~(dn > 0)] = np.nan
        return out
    out = dn * L7_SR_MULT + L7_SR_ADD
    out[~((dn >= L7_SR_VALID[0]) & (dn <= L7_SR_VALID[1]))] = np.nan
    return out


def modis_scale(col: str, dn: np.ndarray) -> np.ndarray:
    out = np.asarray(dn, dtype=np.float64).copy()
    out[~((out >= MODIS_VALID[0]) & (out <= MODIS_VALID[1]))] = np.nan     # incluye relleno −28672
    return out


def convert(satellite: str, col: str, dn: np.ndarray) -> np.ndarray:
    return landsat_scale(col, dn) if satellite == "landsat7" else modis_scale(col, dn)


# ------------------------------------------------------------------ filtros de nubes
def acca_classes(b: dict) -> np.ndarray:
    """ACCA, primera pasada. b: band2..band6 (reflectancia 0–1; band6 en K). Devuelve VALID, AMBIG, HOT o COLD."""
    with np.errstate(divide="ignore", invalid="ignore"):
        b2, b3, b4, b5, b6 = (b[k] for k in ("band2", "band3", "band4", "band5", "band6"))
        ndsi = (b2 - b5) / (b2 + b5)
        b56 = (1.0 - b5) * b6
        out = np.full(b3.shape, VALID, dtype=np.uint8)
        cand = (b3 > ACCA["b3_min"]) & (ndsi < ACCA["ndsi_max"]) & (b6 < ACCA["temp_max"])      # filtros 1–3
        ambig = cand & ~((b56 < ACCA["b56_max"]) & (b4 / b3 < ACCA["b43_max"])                   # filtros 4–7
                         & (b4 / b2 < ACCA["b42_max"]) & (b4 / b5 > ACCA["b45_min"]))
        cloud = cand & ~ambig
        out[ambig] = AMBIG
        out[cloud & (b56 > ACCA["b56_warm"])] = HOT                                              # filtro 8
        out[cloud & ~(b56 > ACCA["b56_warm"])] = COLD
    return out


def modis_classes(state: np.ndarray) -> np.ndarray:
    """Banderas MOD09 (estado de nube, sombra, cirro, nube interna) -> VALID, AMBIG, HOT o COLD."""
    s = np.nan_to_num(state, nan=0).astype(np.int64) & 0xFFFF
    cloud = s & 0b11
    shadow = (s >> 2) & 1
    cirrus = (s >> 8) & 0b11
    internal = (s >> 10) & 1
    out = np.full(s.shape, VALID, dtype=np.uint8)
    out[(cloud == 2) | (shadow == 1) | (internal == 1)] = AMBIG
    out[(cloud == 1) & (cirrus >= 2)] = COLD          # nube con cirro medio/alto: nube alta y fría
    out[(cloud == 1) & (cirrus < 2)] = HOT
    return out


# ------------------------------------------------------------------ una escena
def process_scene(recipe: Recipe, assets: dict, grid: Grid) -> dict:
    """Reproyecta, recorta, convierte y filtra una escena sobre la malla.
    Devuelve bands (7×H×W, NaN si no es válido), cls (H×W) y conteos de la Tabla 1 dentro del polígono."""
    missing = [a for a in recipe.required if a not in assets]
    if missing:
        raise ValueError(f"faltan bandas en la escena: {', '.join(missing)}")
    bands = np.full((len(BAND_COLS),) + grid.shape, np.nan)
    for col, asset in recipe.bands.items():
        bands[BAND_COLS.index(col)] = convert(recipe.satellite, col, warp_to_grid(assets[asset], grid))
    qa = warp_to_grid(assets[recipe.qa], grid)
    covered = grid.inside & ~np.isnan(qa)
    if recipe.satellite == "landsat7":
        covered &= (np.nan_to_num(qa, nan=1).astype(np.int64) & 1) == 0          # bit 0 relleno
        cls = acca_classes({c: bands[BAND_COLS.index(c)] for c in ("band2", "band3", "band4", "band5", "band6")})
    else:
        cls = modis_classes(qa)
    used = [BAND_COLS.index(c) for c in recipe.bands]
    complete = ~np.isnan(bands[used]).any(axis=0)
    cls = np.where(covered, cls, NULL).astype(np.uint8)
    cls[(cls == VALID) & ~complete] = NULL                                       # Remove data null
    bands[:, cls != VALID] = np.nan
    counts = {"datos_totales": int(covered.sum())}
    for code, name in CLASS_NAMES.items():
        counts[name] = int(((cls == code) & covered).sum())
    return {"bands": bands, "cls": cls, "covered": covered, "counts": counts}


# ------------------------------------------------------------------ conjunto (mosaico)
def period_key(date, period: str) -> str:
    return {"dia": date.strftime("%Y-%m-%d"), "mes": date.strftime("%Y-%m"), "anio": date.strftime("%Y")}[period]


def group_scenes(scenes: list, period: str = "auto") -> dict:
    """Agrupa escenas en conjuntos por satélite, producto y periodo.
    scenes: objetos con satellite, product, acquired_at y cloud_cover.
    auto: Landsat por mes (las órbitas que cubren Nariño pasan en días distintos); MODIS por fecha (las teselas
    h10v08 y h10v09 de una misma fecha)."""
    groups: dict = {}
    for s in scenes:
        p = period if period != "auto" else ("mes" if s.satellite == "landsat7" else "dia")
        key = f"{s.satellite}_{period_key(s.acquired_at, p)}"
        if s.satellite == "modis" and s.product != "modis-09A1-061":
            key += "_" + s.product.split("-")[1].lower()
        groups.setdefault(key, []).append(s)
    for members in groups.values():
        members.sort(key=lambda s: (s.cloud_cover if s.cloud_cover is not None else 101, s.acquired_at))
    return dict(sorted(groups.items()))


def compose_set(processed: list[dict], grid: Grid) -> dict:
    """Mosaico: recorre las escenas en orden de prioridad y llena cada píxel con el primer valor válido.
    Los píxeles que nunca son válidos conservan la primera clase observada (nube o ambiguo), o nulo si ninguna
    escena los cubre. source[i] = índice de la escena que aportó el píxel (−1 si ninguna)."""
    bands = np.full((len(BAND_COLS),) + grid.shape, np.nan)
    cls = np.zeros(grid.shape, dtype=np.uint8)
    source = np.full(grid.shape, -1, dtype=np.int16)
    first_cover = np.full(grid.shape, -1, dtype=np.int16)
    for i, p in enumerate(processed):
        take = (p["cls"] == VALID) & (cls != VALID)
        bands[:, take] = p["bands"][:, take]
        source[take] = i
        cls[take] = VALID
        other = (cls == NULL) & (p["cls"] != NULL)
        cls[other] = p["cls"][other]
        first_cover[(first_cover < 0) & p["covered"]] = i
    totals = {"imagenes": len(processed)}
    for k in ("datos_totales", "nubes_calientes", "nubes_frias", "ambiguos", "validos", "nulos"):
        totals[k] = int(sum(p["counts"][k] for p in processed))
    n_inside = int(grid.inside.sum())
    comp = {"puntos_malla": n_inside, "puntos_validos": int((cls == VALID).sum()),
            "cobertura_pct": round(100.0 * int((first_cover >= 0).sum()) / n_inside, 2) if n_inside else 0.0}
    comp["validos_pct"] = round(100.0 * comp["puntos_validos"] / n_inside, 2) if n_inside else 0.0
    return {"bands": bands, "cls": cls, "source": source, "first_cover": first_cover, "totals": totals,
            "composite": comp}
