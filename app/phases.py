"""Fases CRISP-DM (orden, etiquetas, iconos y endpoints de la barra de pasos)."""
from __future__ import annotations

PHASES = [
    {"key": "negocio", "label": "Entendimiento del negocio", "short": "Negocio", "icon": "fa-bullseye", "endpoint": "projects.detail"},
    {"key": "datos", "label": "Entendimiento de los datos", "short": "Datos", "icon": "fa-database", "endpoint": "data.page"},
    {"key": "preparacion", "label": "Preparación de los datos", "short": "Preparación", "icon": "fa-filter", "endpoint": "prep.page"},
    {"key": "modelado", "label": "Modelado", "short": "Modelado", "icon": "fa-gears", "endpoint": "model.page"},
    {"key": "evaluacion", "label": "Evaluación", "short": "Evaluación", "icon": "fa-chart-line", "endpoint": "evaluation.page"},
    {"key": "despliegue", "label": "Despliegue", "short": "Despliegue", "icon": "fa-map-location-dot", "endpoint": "deploy.page"},
]


def phase_index(key: str) -> int:
    for i, p in enumerate(PHASES):
        if p["key"] == key:
            return i
    return 0
