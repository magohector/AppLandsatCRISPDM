"""Estilo de puntos de los mapas: fuente única de formas, límites, valores por defecto y validación."""
from __future__ import annotations

import copy
import json
import math
import re
from typing import Any

POINT_SHAPES = ("circle", "square", "triangle", "diamond", "star", "cross", "pin")
SHAPE_LABELS = {"circle": "Círculo", "square": "Cuadrado", "triangle": "Triángulo", "diamond": "Rombo",
                "star": "Estrella", "cross": "Cruz", "pin": "Chincheta"}
POINT_LAYERS = ("samples", "grid", "eval", "predictions")
STYLE_KEYS = ("shape", "size", "opacity", "stroke", "color")
SIZE_MIN, SIZE_MAX = 4, 40
OPACITY_MIN, OPACITY_MAX = 0.2, 1.0
HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
LIMITS = {"size": {"min": SIZE_MIN, "max": SIZE_MAX}, "opacity": {"min": OPACITY_MIN, "max": OPACITY_MAX}}
DEFAULT_POINT_STYLES = {
    "samples":     {"shape": "circle", "size": 12, "opacity": 0.9, "stroke": True,  "color": None},
    "grid":        {"shape": "square", "size": 6,  "opacity": 0.6, "stroke": False, "color": None},
    "eval":        {"shape": "circle", "size": 12, "opacity": 0.9, "stroke": True,  "color": None},
    "predictions": {"shape": "pin",    "size": 22, "opacity": 1.0, "stroke": True,  "color": None},
}
SHAPE_PATHS = {  # coordenadas -1..1; y crece hacia abajo; ver 1.2 para el ancla
    "circle":   "M 0,-1 C 0.5523,-1 1,-0.5523 1,0 C 1,0.5523 0.5523,1 0,1 C -0.5523,1 -1,0.5523 -1,0 C -1,-0.5523 -0.5523,-1 0,-1 Z",
    "square":   "M -1,-1 L 1,-1 L 1,1 L -1,1 Z",
    "triangle": "M 0,-1 L 1,0.8 L -1,0.8 Z",
    "diamond":  "M 0,-1 L 1,0 L 0,1 L -1,0 Z",
    "star":     "M 0,-1 L 0.2351,-0.3236 L 0.9511,-0.309 L 0.3804,0.1236 L 0.5878,0.809 L 0,0.4 L -0.5878,0.809 L -0.3804,0.1236 L -0.9511,-0.309 L -0.2351,-0.3236 Z",
    "cross":    "M -0.3,-1 L 0.3,-1 L 0.3,-0.3 L 1,-0.3 L 1,0.3 L 0.3,0.3 L 0.3,1 L -0.3,1 L -0.3,0.3 L -1,0.3 L -1,-0.3 L -0.3,-0.3 Z",
    "pin":      "M 0,1 C -0.35,0.45 -0.9,0.1 -0.9,-0.4 C -0.9,-0.8 -0.5,-1 0,-1 C 0.5,-1 0.9,-0.8 0.9,-0.4 C 0.9,0.1 0.35,0.45 0,1 Z",
}


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def default_style(layer: str) -> dict:
    """Copia del estilo por defecto de la capa."""
    if layer not in DEFAULT_POINT_STYLES:
        raise ValueError(f"Capa de puntos desconocida: {layer}")
    return dict(DEFAULT_POINT_STYLES[layer])


def validate_point_style(value: Any) -> dict:
    """Valida un estilo parcial y devuelve solo las claves recibidas, normalizadas."""
    if not isinstance(value, dict):
        raise ValueError("El estilo de puntos debe ser un objeto")
    for key in value:
        if key not in STYLE_KEYS:
            raise ValueError(f"Propiedad de estilo desconocida: {key}")
    out: dict = {}
    for key, item in value.items():
        if key == "shape":
            if item not in POINT_SHAPES:
                raise ValueError(f"Forma no válida: {item}. Use: circle, square, triangle, diamond, star, cross, pin")
            out[key] = item
        elif key == "size":
            if not _is_number(item) or float(item) != int(item) or not SIZE_MIN <= item <= SIZE_MAX:
                raise ValueError(f"El tamaño debe ser un entero entre {SIZE_MIN} y {SIZE_MAX}")
            out[key] = int(item)
        elif key == "opacity":
            if not _is_number(item) or not OPACITY_MIN <= round(float(item), 2) <= OPACITY_MAX:
                raise ValueError("La opacidad debe estar entre 0,2 y 1")
            out[key] = round(float(item), 2)
        elif key == "stroke":
            if not isinstance(item, bool):
                raise ValueError("El borde debe ser verdadero o falso")
            out[key] = item
        else:  # color
            if item is None:
                out[key] = None
            elif isinstance(item, str) and HEX_RE.match(item):
                out[key] = item.upper()
            else:
                raise ValueError("El color debe ser #RRGGBB o nulo")
    return out


def merge_style(layer: str, partial: Any = None) -> dict:
    """Estilo por defecto de la capa actualizado con el parcial validado (siempre 5 claves)."""
    style = default_style(layer)
    if partial is not None:
        style.update(validate_point_style(partial))
    return style


def dump_style(style: dict) -> str:
    return json.dumps(style, ensure_ascii=False, sort_keys=True)


def style_from_json(layer: str, text: str | None) -> dict:
    """Lee un estilo guardado; ante cualquier dato corrupto devuelve el estilo por defecto."""
    if not text:
        return default_style(layer)
    try:
        return merge_style(layer, json.loads(text))
    except (ValueError, TypeError):
        return default_style(layer)


def client_config() -> dict:
    """Configuración que recibe el cliente (window.APP.mapStyle y el global Jinja MAP_STYLE)."""
    return {"defaults": copy.deepcopy(DEFAULT_POINT_STYLES), "shapes": list(POINT_SHAPES),
            "limits": copy.deepcopy(LIMITS), "labels": dict(SHAPE_LABELS), "paths": dict(SHAPE_PATHS)}
