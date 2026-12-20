"""Módulo 3 (sprint 8): procesamiento distribuido del TFM (Mora Paz, UNIR 2019, §4.1.3).

Agrupa la reflectancia por punto de la malla fragmentando la agregación en particiones que se ejecutan en
paralelo, cada una en un proceso (backend) distinto de PostgreSQL (Ec. 28-30), y une el resultado con la
irradiancia de las estaciones (Ec. 26-27) para obtener R3, el dataset de entrada al pipeline de modelado.
"""
