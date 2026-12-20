"""Catálogo gestionable de descarga: proveedor → producto → satélite (listas dependientes).

Vive en la base de datos (tablas sat_provider, sat_product y sat_satellite) y se edita desde la página Satélite.
Arranca con la base por defecto de este archivo (SEED). Colecciones, claves de archivos y plataformas se comprobaron
con búsquedas reales en los catálogos STAC de cada proveedor el 15/12/2026.

Las claves `landsat7` y `modis` no deben cambiarse: los módulos Reflectancia, Distribuido y Armonización las usan.
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlparse

from sqlalchemy import func, select

# Forma de acceso -> credenciales de .env que exige y servidor al que se pueden enviar (None: cualquiera, sin claves).
AUTH = {
    "none": {"label": "Pública, sin credenciales", "requires": [], "host": None},
    "planetary": {"label": "Planetary Computer (firma anónima)", "requires": [],
                  "host": "planetarycomputer.microsoft.com"},
    "earthdata": {"label": "NASA Earthdata (EARTHDATA_TOKEN)", "requires": ["EARTHDATA_TOKEN"],
                  "host": "cmr.earthdata.nasa.gov"},
    "copernicus": {"label": "Copernicus (CDSE_USER y CDSE_PASSWORD)", "requires": ["CDSE_USER", "CDSE_PASSWORD"],
                   "host": "stac.dataspace.copernicus.eu"},
}
PROVIDERS = {
    "planetary": {"label": "Planetary Computer (sin cuenta)", "auth": "planetary",
                  "stac_url": "https://planetarycomputer.microsoft.com/api/stac/v1/search"},
    "earthsearch": {"label": "Earth Search · AWS (sin cuenta)", "auth": "none",
                    "stac_url": "https://earth-search.aws.element84.com/v1/search"},
    "earthdata": {"label": "NASA Earthdata (LP DAAC)", "auth": "earthdata",
                  "stac_url": "https://cmr.earthdata.nasa.gov/stac/LPCLOUD/search"},
    "copernicus": {"label": "Copernicus Data Space", "auth": "copernicus",
                   "stac_url": "https://stac.dataspace.copernicus.eu/v1/search"},
}

# ------------------------------------------------------------------ bandas
_LS_COMMON = [("qa_pixel", "QA píxel (nubes)"), ("qa_radsat", "Saturación radiométrica"),
              ("atran", "Transmitancia atmosférica"), ("emis", "Emisividad"), ("trad", "Radiancia térmica"),
              ("urad", "Radiancia ascendente"), ("drad", "Radiancia descendente"), ("cdist", "Distancia a nube"),
              ("qa", "QA temperatura"), ("mtl.txt", "Metadatos MTL (txt)"), ("mtl.json", "Metadatos MTL (json)")]
_TM = [("blue", "B1 azul"), ("green", "B2 verde"), ("red", "B3 rojo"), ("nir08", "B4 NIR"), ("swir16", "B5 SWIR 1"),
       ("swir22", "B7 SWIR 2"), ("lwir", "B6 temperatura superficial"), ("cloud_qa", "QA nubes (SR)"),
       ("atmos_opacity", "Opacidad atmosférica"), *_LS_COMMON]
_OLI = [("coastal", "B1 aerosol costero"), ("blue", "B2 azul"), ("green", "B3 verde"), ("red", "B4 rojo"),
        ("nir08", "B5 NIR"), ("swir16", "B6 SWIR 1"), ("swir22", "B7 SWIR 2"), ("lwir11", "B10 temperatura superficial"),
        ("qa_aerosol", "QA aerosoles"), *_LS_COMMON]
_MSS = [("green", "Verde"), ("red", "Rojo"), ("nir08", "NIR 1"), ("nir09", "NIR 2"), ("qa_pixel", "QA píxel (nubes)"),
        ("qa_radsat", "Saturación radiométrica"), ("mtl.json", "Metadatos MTL (json)")]
_HDF = [("hdf", "Archivo HDF original (todas las bandas)")]
_H5 = [("h5", "Archivo HDF5 original (todas las bandas)")]
_MOD09 = [(f"sur_refl_b0{i}", f"Reflectancia banda {i}") for i in range(1, 8)] + [
    ("sur_refl_state_500m", "Estado (nubes)"), ("sur_refl_qc_500m", "Control de calidad"),
    ("sur_refl_szen", "Cenit solar"), ("sur_refl_vzen", "Cenit de vista"), ("sur_refl_raz", "Azimut relativo"),
    ("sur_refl_day_of_year", "Día del año"), *_HDF]
_MOD09Q1 = [("sur_refl_b01", "Reflectancia banda 1 (250 m)"), ("sur_refl_b02", "Reflectancia banda 2 (250 m)"),
            ("sur_refl_state_250m", "Estado (nubes)"), ("sur_refl_qc_250m", "Control de calidad"), *_HDF]
_LST = [("LST_Day_1km", "Temperatura superficial día"), ("LST_Night_1km", "Temperatura superficial noche"),
        ("QC_Day", "QC día"), ("QC_Night", "QC noche"), ("Emis_31", "Emisividad banda 31"),
        ("Emis_32", "Emisividad banda 32"), ("Day_view_time", "Hora de vista día"),
        ("Night_view_time", "Hora de vista noche"), *_HDF]
_MOD21 = [("LST_Day_1KM", "Temperatura superficial día"), ("LST_Night_1KM", "Temperatura superficial noche"),
          ("QC_Day", "QC día"), ("QC_Night", "QC noche"), ("Emis_29", "Emisividad banda 29"),
          ("Emis_31", "Emisividad banda 31"), ("Emis_32", "Emisividad banda 32"), *_HDF]
_MCD43 = [(f"Nadir_Reflectance_Band{i}", f"Reflectancia nadir banda {i}") for i in range(1, 8)] + [
    (f"BRDF_Albedo_Band_Mandatory_Quality_Band{i}", f"Calidad banda {i}") for i in range(1, 8)] + _HDF
_LAI = [("Lai_500m", "Índice de área foliar (LAI)"), ("Fpar_500m", "FPAR"), ("FparLai_QC", "Control de calidad"),
        ("LaiStdDev_500m", "Desviación del LAI"), ("FparStdDev_500m", "Desviación del FPAR"), *_HDF]
_GPP = [("Gpp_500m", "Productividad primaria bruta"), ("PsnNet_500m", "Fotosíntesis neta"),
        ("Psn_QC_500m", "Control de calidad"), *_HDF]
_HLS_QA = [("Fmask", "Máscara de nubes (Fmask)"), ("SZA", "Cenit solar"), ("SAA", "Azimut solar"),
           ("VZA", "Cenit de vista"), ("VAA", "Azimut de vista")]
_HLSL = [("B01", "B1 aerosol"), ("B02", "B2 azul"), ("B03", "B3 verde"), ("B04", "B4 rojo"), ("B05", "B5 NIR"),
         ("B06", "B6 SWIR 1"), ("B07", "B7 SWIR 2"), ("B09", "B9 cirros"), ("B10", "B10 térmica 1"),
         ("B11", "B11 térmica 2"), *_HLS_QA]
_S2_LABELS = {"B01": "B1 aerosol", "B02": "B2 azul", "B03": "B3 verde", "B04": "B4 rojo", "B05": "B5 red edge 1",
              "B06": "B6 red edge 2", "B07": "B7 red edge 3", "B08": "B8 NIR", "B8A": "B8A NIR estrecho",
              "B09": "B9 vapor de agua", "B10": "B10 cirros", "B11": "B11 SWIR 1", "B12": "B12 SWIR 2"}
_HLSS = [*_S2_LABELS.items(), *_HLS_QA]
_S2 = [(k, v) for k, v in _S2_LABELS.items() if k != "B10"] + [
    ("SCL", "Clasificación de escena (nubes)"), ("AOT", "Espesor óptico de aerosoles"), ("WVP", "Vapor de agua"),
    ("visual", "Color verdadero (TCI)")]
_S2_E84 = [("coastal", "B1 aerosol"), ("blue", "B2 azul"), ("green", "B3 verde"), ("red", "B4 rojo"),
           ("rededge1", "B5 red edge 1"), ("rededge2", "B6 red edge 2"), ("rededge3", "B7 red edge 3"),
           ("nir", "B8 NIR"), ("nir08", "B8A NIR estrecho"), ("nir09", "B9 vapor de agua"), ("swir16", "B11 SWIR 1"),
           ("swir22", "B12 SWIR 2"), ("scl", "Clasificación de escena (nubes)"),
           ("aot", "Espesor óptico de aerosoles"), ("wvp", "Vapor de agua"), ("visual", "Color verdadero (TCI)")]
_S2_CDSE = [("B02_10m", "B2 azul (10 m)"), ("B03_10m", "B3 verde (10 m)"), ("B04_10m", "B4 rojo (10 m)"),
            ("B08_10m", "B8 NIR (10 m)"), ("B01_60m", "B1 aerosol (60 m)"), ("B05_20m", "B5 red edge 1 (20 m)"),
            ("B06_20m", "B6 red edge 2 (20 m)"), ("B07_20m", "B7 red edge 3 (20 m)"),
            ("B8A_20m", "B8A NIR estrecho (20 m)"), ("B09_60m", "B9 vapor de agua (60 m)"),
            ("B11_20m", "B11 SWIR 1 (20 m)"), ("B12_20m", "B12 SWIR 2 (20 m)"),
            ("SCL_20m", "Clasificación de escena (nubes)"), ("CLD_20m", "Probabilidad de nube"),
            ("AOT_20m", "Espesor óptico de aerosoles"), ("WVP_20m", "Vapor de agua"), ("TCI_10m", "Color verdadero")]
_S2_L1C = [*_S2_LABELS.items(), ("TCI", "Color verdadero")]
_OLI_L1 = [("B1", "B1 aerosol"), ("B2", "B2 azul"), ("B3", "B3 verde"), ("B4", "B4 rojo"), ("B5", "B5 NIR"),
           ("B6", "B6 SWIR 1"), ("B7", "B7 SWIR 2"), ("B8", "B8 pancromática"), ("B9", "B9 cirros"),
           ("B10", "B10 térmica 1"), ("B11", "B11 térmica 2"), ("qa_pixel", "QA píxel (nubes)")]
_SAR = [("vv", "Polarización VV"), ("vh", "Polarización VH"), ("hh", "Polarización HH"), ("hv", "Polarización HV")]
_S5P = [("no2", "NO₂"), ("co", "CO"), ("o3", "Ozono total"), ("so2", "SO₂"), ("ch4", "CH₄"), ("hcho", "Formaldehído"),
        ("cloud", "Nubes"), ("aer-ai", "Índice de aerosoles"), ("aer-lh", "Altura de aerosoles")]
_V10 = [("b0", "Azul"), ("b2", "Rojo"), ("b3", "NIR"), ("mir", "SWIR"), ("ndvi", "NDVI"), ("sm", "Estado (nubes)"),
        ("sza", "Cenit solar"), ("vza", "Cenit de vista")]


def _vi(res: str):
    p = f"{res}_16_days_"
    return [(p + "NDVI", "NDVI"), (p + "EVI", "EVI"), (p + "VI_Quality", "Control de calidad"),
            (p + "red_reflectance", "Reflectancia rojo"), (p + "NIR_reflectance", "Reflectancia NIR"),
            (p + "blue_reflectance", "Reflectancia azul"), (p + "MIR_reflectance", "Reflectancia MIR"),
            (p + "pixel_reliability", "Fiabilidad del píxel"), *_HDF]


# ------------------------------------------------------------------ satélites: (clave, etiqueta, plataformas STAC)
def _ls(n: int):
    sensor = {1: "MSS", 2: "MSS", 3: "MSS", 4: "TM", 5: "TM", 7: "ETM+", 8: "OLI/TIRS", 9: "OLI-2/TIRS-2"}[n]
    return (f"landsat{n}", f"Landsat {n} ({sensor})", [f"landsat-{n}"])


_MODIS = [("modis", "MODIS (Terra/Aqua)", [])]
_S2SAT = [("sentinel2", "Sentinel-2 (todos)", [])] + [
    (f"sentinel2{x}", f"Sentinel-2{x.upper()}", [f"sentinel-2{x}"]) for x in "abc"]
_S1SAT = [("sentinel1", "Sentinel-1 (todos)", [])] + [
    (f"sentinel1{x}", f"Sentinel-1{x.upper()}", [f"sentinel-1{x}"]) for x in "abc"]
_S3SAT = [("sentinel3", "Sentinel-3 (todos)", []), ("sentinel3a", "Sentinel-3A", ["Sentinel-3A"]),
          ("sentinel3b", "Sentinel-3B", ["Sentinel-3B"])]


def _p(key, label, bands, default, sats, collection=None, cloud=False, static=False):
    """default: número de bandas iniciales o lista de claves."""
    keys = [b[0] for b in bands]
    return {"key": key, "label": label, "collection": collection or key, "bands": [list(b) for b in bands],
            "default_bands": keys[:default] if isinstance(default, int) else list(default),
            "cloud_filter": cloud, "ignore_dates": static,
            "satellites": [{"key": k, "label": lb, "platforms": list(pl)} for k, lb, pl in sats]}


_TM_DEF = ["blue", "green", "red", "nir08", "swir16", "swir22", "lwir", "qa_pixel"]
_S2_DEF = ["B02", "B03", "B04", "B08", "B11", "B12", "SCL"]
_HLSL_DEF = ["B02", "B03", "B04", "B05", "B06", "B07", "Fmask"]
_HLSS_DEF = ["B02", "B03", "B04", "B8A", "B11", "B12", "Fmask"]
_E84_DEF = ["blue", "green", "red", "nir", "swir16", "swir22", "scl"]


def _lp(key, label, collection, sat=None, h5=False):
    return _p(key, label, _H5 if h5 else _HDF, 1, sat or _MODIS, collection=collection)


_VIIRS = [("viirs", "VIIRS (Suomi NPP)", [])]
SEED: dict[str, list[dict]] = {
    "planetary": [
        _p("landsat-c2-l2", "Landsat C2 Nivel 2 TM/ETM+: reflectancia y temperatura (30 m)", _TM, _TM_DEF,
           [_ls(7), _ls(5), _ls(4)], cloud=True),
        _p("landsat-c2-l2-oli", "Landsat C2 Nivel 2 OLI/TIRS: reflectancia y temperatura (30 m)", _OLI,
           ["coastal", "blue", "green", "red", "nir08", "swir16", "swir22", "lwir11", "qa_pixel"],
           [_ls(8), _ls(9)], collection="landsat-c2-l2", cloud=True),
        _p("landsat-c2-l1", "Landsat C2 Nivel 1 MSS: radiancia histórica 1972-2013 (60 m)", _MSS, 5,
           [_ls(n) for n in (1, 2, 3)] + [("landsat4mss", "Landsat 4 (MSS)", ["landsat-4"]),
                                         ("landsat5mss", "Landsat 5 (MSS)", ["landsat-5"])], cloud=True),
        _p("modis-09A1-061", "MOD09A1: reflectancia de superficie 8 días (500 m)", _MOD09, 8, _MODIS),
        _p("modis-09Q1-061", "MOD09Q1: reflectancia de superficie 8 días (250 m)", _MOD09Q1, 3, _MODIS),
        _p("modis-43A4-061", "MCD43A4: reflectancia nadir ajustada (NBAR) diaria (500 m)", _MCD43, 7, _MODIS),
        _p("modis-11A1-061", "MOD11A1: temperatura superficial diaria (1 km)", _LST, 3, _MODIS),
        _p("modis-11A2-061", "MOD11A2: temperatura superficial 8 días (1 km)", _LST, 3, _MODIS),
        _p("modis-21A2-061", "MOD21A2: temperatura superficial y emisividad 8 días (1 km)", _MOD21, 3, _MODIS),
        _p("modis-13Q1-061", "MOD13Q1: índices de vegetación 16 días (250 m)", _vi("250m"), 3, _MODIS),
        _p("modis-13A1-061", "MOD13A1: índices de vegetación 16 días (500 m)", _vi("500m"), 3, _MODIS),
        _p("modis-15A2H-061", "MOD15A2H: LAI y FPAR 8 días (500 m)", _LAI, 3, _MODIS),
        _p("modis-16A3GF-061", "MOD16A3GF: evapotranspiración anual (500 m)",
           [("ET_500m", "Evapotranspiración"), ("LE_500m", "Flujo de calor latente"),
            ("PET_500m", "Evapotranspiración potencial"), ("PLE_500m", "Calor latente potencial"),
            ("ET_QC_500m", "Control de calidad"), *_HDF], 1, _MODIS),
        _p("modis-17A2H-061", "MOD17A2H: productividad primaria bruta 8 días (500 m)", _GPP, 3, _MODIS),
        _p("modis-14A2-061", "MOD14A2: anomalías térmicas e incendios 8 días (1 km)",
           [("FireMask", "Máscara de fuego"), ("QA", "Control de calidad"), *_HDF], 2, _MODIS),
        _p("modis-64A1-061", "MCD64A1: área quemada mensual (500 m)",
           [("Burn_Date", "Día de quema"), ("Burn_Date_Uncertainty", "Incertidumbre"), ("QA", "Control de calidad"),
            ("First_Day", "Primer día"), ("Last_Day", "Último día"), *_HDF], 1, _MODIS),
        _p("sentinel-2-l2a", "Sentinel-2 Nivel 2A: reflectancia de superficie (10–60 m)", _S2, _S2_DEF, _S2SAT,
           cloud=True),
        _p("hls2-l30", "HLS L30: Landsat armonizado con Sentinel-2 (30 m)", _HLSL, _HLSL_DEF, [_ls(8), _ls(9)],
           cloud=True),
        _p("hls2-s30", "HLS S30: Sentinel-2 armonizado con Landsat (30 m)", _HLSS, _HLSS_DEF, _S2SAT, cloud=True),
        _p("sentinel-1-rtc", "Sentinel-1 RTC: radar corregido por terreno (10 m)", _SAR, 2, _S1SAT),
        _p("sentinel-1-grd", "Sentinel-1 GRD: radar de amplitud (10 m)", _SAR, 2, _S1SAT),
        _p("sentinel-3-slstr-lst-l2-netcdf", "Sentinel-3 SLSTR: temperatura superficial (1 km)",
           [("lst-in", "Temperatura superficial"), ("slstr-geodetic-in", "Coordenadas"),
            ("slstr-flags-in", "Banderas"), ("slstr-time-in", "Tiempo")], 3, _S3SAT),
        _p("sentinel-3-synergy-v10-l2-netcdf", "Sentinel-3 SYN V10: reflectancia y NDVI 10 días (1 km)", _V10, 6,
           _S3SAT),
        _p("sentinel-5p-l2-netcdf", "Sentinel-5P TROPOMI: gases y aerosoles (5,5 × 3,5 km)", _S5P, ["no2"],
           [("sentinel5p", "Sentinel-5P", [])]),
        _p("aster-l1t", "ASTER L1T: radiancia 2000-2006 (15–90 m)",
           [("VNIR", "Visible e infrarrojo cercano"), ("SWIR", "Infrarrojo de onda corta"), ("TIR", "Térmico")], 3,
           [("terra-aster", "Terra (ASTER)", [])], cloud=True),
        _p("cop-dem-glo-30", "Copernicus DEM GLO-30: elevación (30 m)", [("data", "Elevación")], 1,
           [("tandemx", "TanDEM-X", [])], static=True),
        _p("alos-dem", "ALOS World 3D: elevación (30 m)", [("data", "Elevación")], 1, [("alos", "ALOS (PRISM)", [])],
           static=True),
        _p("nasadem", "NASADEM: elevación SRTM reprocesada (30 m)", [("elevation", "Elevación")], 1,
           [("srtm", "SRTM", [])], static=True),
        _p("esa-worldcover", "ESA WorldCover: cobertura del suelo 2020-2021 (10 m)",
           [("map", "Clase de cobertura"), ("input_quality", "Calidad de entrada")], 1,
           [("worldcover", "Sentinel-1 y 2", [])], static=True),
        _p("io-lulc-annual-v02", "Esri/IO: uso y cobertura anual 2017-2023 (10 m)", [("data", "Clase de cobertura")], 1,
           [("io-lulc", "Sentinel-2 (clasificado)", [])], static=True),
    ],
    "earthsearch": [
        _p("sentinel-2-c1-l2a", "Sentinel-2 Colección 1 Nivel 2A: reflectancia (10–60 m)", _S2_E84, _E84_DEF, _S2SAT,
           cloud=True),
        _p("sentinel-2-l2a", "Sentinel-2 Nivel 2A: reflectancia de superficie (10–60 m)", _S2_E84, _E84_DEF, _S2SAT,
           cloud=True),
    ],
    "earthdata": [
        _lp("modis-09A1-061", "MOD09A1 (Terra): reflectancia 8 días (500 m)", "MOD09A1_061"),
        _lp("modis-09Q1-061", "MOD09Q1 (Terra): reflectancia 8 días (250 m)", "MOD09Q1_061"),
        _lp("mod09ga-061", "MOD09GA (Terra): reflectancia diaria (500 m)", "MOD09GA_061"),
        _lp("myd09ga-061", "MYD09GA (Aqua): reflectancia diaria (500 m)", "MYD09GA_061"),
        _lp("mod11a1-061", "MOD11A1 (Terra): temperatura superficial diaria (1 km)", "MOD11A1_061"),
        _lp("modis-11A2-061", "MOD11A2 (Terra): temperatura superficial 8 días (1 km)", "MOD11A2_061"),
        _lp("myd11a2-061", "MYD11A2 (Aqua): temperatura superficial 8 días (1 km)", "MYD11A2_061"),
        _lp("mod13q1-061", "MOD13Q1 (Terra): índices de vegetación 16 días (250 m)", "MOD13Q1_061"),
        _lp("myd13q1-061", "MYD13Q1 (Aqua): índices de vegetación 16 días (250 m)", "MYD13Q1_061"),
        _lp("modis-43A4-061", "MCD43A4: reflectancia nadir diaria (500 m)", "MCD43A4_061"),
        _lp("vnp09ga-002", "VNP09GA: reflectancia diaria (500 m – 1 km)", "VNP09GA_002", _VIIRS, True),
        _lp("vnp13a1-002", "VNP13A1: índices de vegetación 16 días (500 m)", "VNP13A1_002", _VIIRS, True),
        _lp("vnp21a1d-002", "VNP21A1D: temperatura superficial diurna (1 km)", "VNP21A1D_002", _VIIRS, True),
        _p("hlsl30", "HLS L30: Landsat armonizado desde 2013 (30 m)", _HLSL, _HLSL_DEF,
           [("landsat8-9", "Landsat 8 y 9", [])], collection="HLSL30_2.0", cloud=True),
        _p("hlss30", "HLS S30: Sentinel-2 armonizado desde 2015 (30 m)", _HLSS, _HLSS_DEF, _S2SAT[:1],
           collection="HLSS30_2.0", cloud=True),
        _p("eco-l2t-lste-002", "ECOSTRESS L2T: temperatura superficial (70 m)",
           [("LST", "Temperatura superficial"), ("LST_err", "Error de la temperatura"), ("cloud", "Máscara de nubes"),
            ("QC", "Control de calidad"), ("EmisWB", "Emisividad"), ("water", "Máscara de agua")], 4,
           [("ecostress", "ECOSTRESS (ISS)", [])], collection="ECO_L2T_LSTE_002"),
    ],
    "copernicus": [
        _p("sentinel-2-l2a", "Sentinel-2 Nivel 2A: reflectancia de superficie (10–60 m)", _S2_CDSE,
           ["B02_10m", "B03_10m", "B04_10m", "B08_10m", "B11_20m", "B12_20m", "SCL_20m"], _S2SAT, cloud=True),
        _p("sentinel-2-l1c", "Sentinel-2 Nivel 1C: reflectancia en el tope de la atmósfera (10–60 m)", _S2_L1C,
           ["B02", "B03", "B04", "B08", "B11", "B12"], _S2SAT, cloud=True),
        _p("sentinel-1-grd", "Sentinel-1 GRD: radar de amplitud (10 m)", _SAR, 2, _S1SAT),
        _p("sentinel-3-sl-2-lst-ntc", "Sentinel-3 SLSTR: temperatura superficial (1 km)",
           [("LST_in", "Temperatura superficial"), ("geodetic_in", "Coordenadas"), ("flags_in", "Banderas")], 3,
           _S3SAT),
        _p("landsat-c2-l1-oli-tirs", "Landsat C2 Nivel 1 OLI/TIRS: radiancia (15–100 m)", _OLI_L1, 7,
           [_ls(8), _ls(9)]),
    ],
}


def seed_entry(satellite: str, product: str, provider: str) -> dict:
    """Entrada de la base por defecto, sin base de datos (la usan las pruebas y la verificación de la base)."""
    for p in SEED.get(provider, []):
        for s in p["satellites"]:
            if p["key"] == product and s["key"] == satellite:
                return _entry({"key": provider, **PROVIDERS[provider]}, p, s)
    raise ValueError(f"{product} / {satellite} no está en la base por defecto de {provider}")


def _entry(prov: dict, prod: dict, sat: dict) -> dict:
    """Todo lo que necesita la descarga, en tipos simples: viaja en ctx y el trabajo no consulta el catálogo."""
    return {"provider": {k: prov[k] for k in ("key", "label", "stac_url", "auth")},
            "product": {k: prod[k] for k in ("key", "label", "collection", "bands", "default_bands", "cloud_filter",
                                             "ignore_dates")},
            "satellite": {k: sat[k] for k in ("key", "label", "platforms")}}


# ------------------------------------------------------------------ base de datos
def _models():
    from ..models import SatProduct, SatProvider, SatSatellite

    return SatProvider, SatProduct, SatSatellite


def seed_catalog(session, only_if_empty: bool = True) -> int:
    """Carga la base por defecto. Con only_if_empty=False agrega solo lo que falte y respeta lo editado."""
    Prov, Prod, Sat = _models()
    if only_if_empty and session.execute(select(func.count()).select_from(Prov)).scalar():
        return 0
    added = 0
    for pos, (pk, spec) in enumerate(PROVIDERS.items()):
        prov = session.execute(select(Prov).where(Prov.key == pk)).scalars().first()
        if prov is None:
            prov = Prov(key=pk, label=spec["label"], stac_url=spec["stac_url"], auth=spec["auth"], position=pos)
            session.add(prov)
            session.flush()
            added += 1
        have = {p.key: p for p in prov.products}
        for i, p in enumerate(SEED[pk]):
            prod = have.get(p["key"])
            if prod is None:
                prod = Prod(provider=prov, key=p["key"], label=p["label"], collection=p["collection"],
                            bands_json=json.dumps(p["bands"], ensure_ascii=False),
                            default_bands_json=json.dumps(p["default_bands"]), cloud_filter=p["cloud_filter"],
                            ignore_dates=p["ignore_dates"], position=i)
                session.add(prod)
                session.flush()
                added += 1
            sats = {s.key for s in prod.satellites}
            for j, s in enumerate(p["satellites"]):
                if s["key"] not in sats:
                    session.add(Sat(product=prod, key=s["key"], label=s["label"], position=j,
                                    platforms_json=json.dumps(s["platforms"])))
                    added += 1
    session.commit()
    return added


def catalog_tree(session) -> list[dict]:
    """Árbol proveedor → producto → satélite para la página."""
    Prov, _, _ = _models()
    rows = session.execute(select(Prov).order_by(Prov.position, Prov.id)).scalars().all()
    return [{**r.to_dict(), "products": [{**p.to_dict(), "satellites": [s.to_dict() for s in p.satellites]}
                                         for p in r.products]} for r in rows]


def resolve(session, provider: str, product: str, satellite: str) -> dict:
    Prov, Prod, Sat = _models()
    prov = session.execute(select(Prov).where(Prov.key == str(provider or ""))).scalars().first()
    if prov is None:
        raise ValueError("Elija un proveedor")
    prod = next((p for p in prov.products if p.key == product), None)
    if prod is None:
        raise ValueError(f"Elija un producto: «{product or ''}» no está disponible en {prov.label}")
    sat = next((s for s in prod.satellites if s.key == satellite), None)
    if sat is None:
        raise ValueError(f"Elija un satélite: «{satellite or ''}» no está disponible para {prod.label}")
    return _entry(prov.to_dict(), prod.to_dict(), sat.to_dict())


def satellite_labels(session) -> dict[str, str]:
    """Clave → etiqueta (la primera que aparezca) para mostrar escenas aunque su satélite ya no esté en las listas."""
    _, _, Sat = _models()
    out: dict[str, str] = {}
    for key, label in session.execute(select(Sat.key, Sat.label).order_by(Sat.id)):
        out.setdefault(key, label)
    return out


# ------------------------------------------------------------------ alta y edición
KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
BAND_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]*$")
KEY_MAX = {"provider": 20, "product": 40, "satellite": 20}     # anchos de satellite_scene


def _text(body, field, label, lo=1, hi=150) -> str:
    v = str(body.get(field) or "").strip()
    if not lo <= len(v) <= hi:
        raise ValueError(f"{label}: entre {lo} y {hi} caracteres")
    return v


def _key(body, level) -> str:
    v = str(body.get("key") or "").strip()
    if not KEY_RE.match(v) or len(v) > KEY_MAX[level] or ".." in v:
        raise ValueError(f"Clave: de 1 a {KEY_MAX[level]} letras, números, punto, guion o guion bajo, sin espacios")
    return v


def clean_provider(body: dict) -> dict:
    auth = str(body.get("auth") or "none")
    if auth not in AUTH:
        raise ValueError("Forma de acceso no válida")
    url = _text(body, "stac_url", "URL de búsqueda STAC", 10, 300)
    parts = urlparse(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or "." not in host or host.replace(".", "").isdigit() or parts.username:
        raise ValueError("La URL de búsqueda STAC debe empezar por https:// y apuntar a un dominio público")
    need = AUTH[auth]["host"]
    if need and host != need:          # las credenciales de .env solo viajan al servidor que las emitió
        raise ValueError(f"El acceso «{AUTH[auth]['label']}» solo se admite con el servidor {need}")
    return {"label": _text(body, "label", "Nombre"), "stac_url": url, "auth": auth}


def clean_product(body: dict) -> dict:
    """bands: lista de [clave, etiqueta] o texto con una banda por línea («clave = etiqueta», * al inicio: por defecto)."""
    raw = body.get("bands")
    bands, default = [], list(body.get("default_bands") or [])
    if isinstance(raw, str):
        default = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            star = line.startswith("*")
            key, _, label = line.lstrip("*").partition("=")
            key = key.strip()
            bands.append([key, label.strip() or key])
            if star:
                default.append(key)
    elif isinstance(raw, list):
        for b in raw:
            if not (isinstance(b, (list, tuple)) and len(b) == 2):
                raise ValueError("Bandas: lista de pares [clave, etiqueta]")
            bands.append([str(b[0]).strip(), str(b[1]).strip() or str(b[0]).strip()])
    keys = [b[0] for b in bands]
    if not bands or len(bands) > 80:
        raise ValueError("Escriba entre 1 y 80 bandas (una por línea)")
    if any(not BAND_RE.match(k) or len(k) > 80 or ".." in k for k in keys) or len(set(keys)) != len(keys):
        raise ValueError("Bandas: claves únicas, con letras, números, punto, guion o guion bajo")
    default = [k for k in keys if k in set(default)] or keys[:1]
    collection = _text(body, "collection", "Colección STAC", 1, 60)
    return {"label": _text(body, "label", "Nombre"), "collection": collection,
            "bands_json": json.dumps(bands, ensure_ascii=False), "default_bands_json": json.dumps(default),
            "cloud_filter": bool(body.get("cloud_filter")), "ignore_dates": bool(body.get("ignore_dates"))}


def clean_satellite(body: dict) -> dict:
    raw = body.get("platforms") or []
    if isinstance(raw, str):
        raw = raw.split(",")
    plats = [str(p).strip() for p in raw if str(p).strip()]
    if len(plats) > 10 or any(len(p) > 60 for p in plats):
        raise ValueError("Plataformas: hasta 10 nombres de 60 caracteres, separados por comas")
    return {"label": _text(body, "label", "Nombre"), "platforms_json": json.dumps(plats, ensure_ascii=False)}


def save_item(session, level: str, body: dict, item_id: int | None = None):
    """Crea (item_id None) o edita un elemento. La clave no cambia al editar: identifica las escenas ya descargadas."""
    Prov, Prod, Sat = _models()
    model, clean = {"provider": (Prov, clean_provider), "product": (Prod, clean_product),
                    "satellite": (Sat, clean_satellite)}[level]
    values = clean(body)
    if item_id is not None:
        row = session.get(model, item_id)
        if row is None:
            raise LookupError("El elemento ya no existe")
    else:
        key = _key(body, level)
        parent = {}
        if level != "provider":
            pmodel, attr, word = (Prov, "provider", "proveedor") if level == "product" else (Prod, "product", "producto")
            try:
                up = session.get(pmodel, int(body.get("parent_id")))
            except (TypeError, ValueError):
                up = None
            if up is None:
                raise ValueError(f"Elija primero el {word}")
            parent = {attr: up}
            siblings = up.products if level == "product" else up.satellites
            taken = {s.key.lower() for s in siblings}
        else:
            taken = {k.lower() for k in session.execute(select(Prov.key)).scalars()}
        if key.lower() in taken:
            raise ValueError(f"La clave «{key}» ya existe en esa lista")
        last = session.execute(select(func.max(model.position))).scalar() or 0
        row = model(key=key, position=last + 1, **parent)
        session.add(row)
    for k, v in values.items():
        setattr(row, k, v)
    session.flush()
    return row


def delete_item(session, level: str, item_id: int) -> str:
    Prov, Prod, Sat = _models()
    row = session.get({"provider": Prov, "product": Prod, "satellite": Sat}[level], item_id)
    if row is None:
        raise LookupError("El elemento ya no existe")
    label = row.label
    session.delete(row)
    session.flush()
    return label
