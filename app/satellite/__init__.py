"""Módulo 1: descarga de imágenes satelitales (Landsat 7, MODIS, Sentinel-2) por periodo,
con varios trabajos en segundo plano según los recursos del servidor.

- catalog:   satélites, productos, colecciones STAC y bandas.
- providers: búsqueda STAC y autenticación por proveedor (Planetary Computer, Earthdata, Copernicus).
- resources: CPU, RAM y disco del servidor; descargas simultáneas recomendadas.
- download:  trabajo de descarga (reanudable, cancelable) que registra satellite_scene.
"""
