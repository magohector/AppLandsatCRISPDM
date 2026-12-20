"""Módulo 2 (sprint 7): preprocesamiento de las escenas del módulo 1 y reflectancia en PostgreSQL.

- preprocess: escalas, máscaras de calidad (nubes, sombras, relleno) y muestreo de píxeles en puntos.
- pgstore:    una base de datos por satélite (landsat, modis) con la tabla reflectancia y vistas
              de promedios mensual y anual.
- job:        trabajo en segundo plano que recorre las escenas y guarda los resultados.

Los pasos se dedujeron de landsat_model.csv y modis_model.csv (texto del artículo no disponible);
ver docs/PLAN_SPRINT7.md §0.
"""
