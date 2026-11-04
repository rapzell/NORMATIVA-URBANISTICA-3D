"""Buscador de oportunidades de reconversión local → vivienda.

Cruza datos OSM (locales comerciales/oficinas), capas oficiales
(ordenanza municipal, PE-1, dotaciones) y reglas del Decreto 128/2023
para puntuar la viabilidad de cada local. Los datos se precalculan
localmente (scripts/build_oportunidades.py) y el servidor solo lee
los GeoJSON resultantes — Render free no ejecuta la ingesta en vivo.

Honestidad de datos: la altura libre interior NO es medible con
LiDAR — nunca se presenta como medida; va como "verificar in situ".
"""
