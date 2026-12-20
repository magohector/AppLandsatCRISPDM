"""Estilo de puntos de los mapas: validación y valores por defecto del servidor (sprint 4, §1.1 y §1.2)."""
import json

import pytest

from app.services import map_style as ms


def test_defaults_match_plan_d3():
    d = ms.DEFAULT_POINT_STYLES
    assert d["samples"] == {"shape": "circle", "size": 12, "opacity": 0.9, "stroke": True, "color": None}
    assert d["grid"] == {"shape": "square", "size": 6, "opacity": 0.6, "stroke": False, "color": None}
    assert d["eval"] == {"shape": "circle", "size": 12, "opacity": 0.9, "stroke": True, "color": None}
    assert d["predictions"] == {"shape": "pin", "size": 22, "opacity": 1.0, "stroke": True, "color": None}
    assert set(d) == set(ms.POINT_LAYERS)


def test_validate_accepts_valid_partial():
    out = ms.validate_point_style({"shape": "star", "size": 18, "opacity": 0.557, "stroke": False, "color": "#aabbcc"})
    assert out == {"shape": "star", "size": 18, "opacity": 0.56, "stroke": False, "color": "#AABBCC"}
    assert ms.validate_point_style({"size": 9}) == {"size": 9}


def test_validate_rejects_unknown_key():
    with pytest.raises(ValueError, match="Propiedad de estilo desconocida: rotacion"):
        ms.validate_point_style({"rotacion": 10})


def test_validate_rejects_bad_shape_message():
    with pytest.raises(ValueError) as exc:
        ms.validate_point_style({"shape": "hexagon"})
    assert str(exc.value) == ("Forma no válida: hexagon. Use: circle, square, triangle, diamond, star, cross, pin")
    with pytest.raises(ValueError, match="debe ser un objeto"):
        ms.validate_point_style(["circle"])


def test_size_bounds_and_integer():
    assert ms.validate_point_style({"size": 12.0}) == {"size": 12}
    assert isinstance(ms.validate_point_style({"size": 12.0})["size"], int)
    assert ms.validate_point_style({"size": 4}) == {"size": 4}
    assert ms.validate_point_style({"size": 40}) == {"size": 40}
    for bad in (3, 41, 12.5, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="El tamaño debe ser un entero entre 4 y 40"):
            ms.validate_point_style({"size": bad})


def test_size_rejects_bool_and_string():
    for bad in (True, False, "12", None, [12]):
        with pytest.raises(ValueError, match="El tamaño debe ser un entero entre 4 y 40"):
            ms.validate_point_style({"size": bad})


def test_opacity_bounds_and_rounding():
    assert ms.validate_point_style({"opacity": 0.2}) == {"opacity": 0.2}
    assert ms.validate_point_style({"opacity": 1}) == {"opacity": 1.0}
    assert isinstance(ms.validate_point_style({"opacity": 1})["opacity"], float)
    assert ms.validate_point_style({"opacity": 0.7654}) == {"opacity": 0.77}
    for bad in (0.19, 1.01, True, "0.5", float("nan")):
        with pytest.raises(ValueError, match="La opacidad debe estar entre 0,2 y 1"):
            ms.validate_point_style({"opacity": bad})


def test_stroke_must_be_bool():
    assert ms.validate_point_style({"stroke": False}) == {"stroke": False}
    for bad in (1, 0, "true", None):
        with pytest.raises(ValueError, match="El borde debe ser verdadero o falso"):
            ms.validate_point_style({"stroke": bad})


def test_color_hex_uppercase_and_null():
    assert ms.validate_point_style({"color": "#0098cd"}) == {"color": "#0098CD"}
    assert ms.validate_point_style({"color": None}) == {"color": None}
    for bad in ("0098CD", "#0098C", "#GGGGGG", "red", 123):
        with pytest.raises(ValueError, match="El color debe ser #RRGGBB o nulo"):
            ms.validate_point_style({"color": bad})


def test_merge_style_fills_missing_keys():
    merged = ms.merge_style("samples", {"size": 20})
    assert merged == {"shape": "circle", "size": 20, "opacity": 0.9, "stroke": True, "color": None}
    assert len(ms.merge_style("grid")) == 5
    assert ms.merge_style("grid", None) == ms.DEFAULT_POINT_STYLES["grid"]


def test_merge_style_unknown_layer():
    with pytest.raises(ValueError, match="Capa de puntos desconocida: mapa"):
        ms.merge_style("mapa", {})
    with pytest.raises(ValueError, match="Capa de puntos desconocida: mapa"):
        ms.default_style("mapa")


def test_style_from_json_tolerant():
    assert ms.style_from_json("predictions", None) == ms.DEFAULT_POINT_STYLES["predictions"]
    assert ms.style_from_json("predictions", "") == ms.DEFAULT_POINT_STYLES["predictions"]
    assert ms.style_from_json("predictions", "{no json") == ms.DEFAULT_POINT_STYLES["predictions"]
    assert ms.style_from_json("predictions", "[1, 2]") == ms.DEFAULT_POINT_STYLES["predictions"]
    assert ms.style_from_json("predictions", '{"size": 99}') == ms.DEFAULT_POINT_STYLES["predictions"]
    got = ms.style_from_json("predictions", '{"shape": "star", "size": 30}')
    assert got["shape"] == "star" and got["size"] == 30 and got["opacity"] == 1.0


def test_dump_style_is_sorted_json():
    style = ms.merge_style("grid", {"color": "#112233"})
    text = ms.dump_style(style)
    assert json.loads(text) == style
    assert list(json.loads(text)) == sorted(style)


def test_client_config_shape():
    cfg = ms.client_config()
    assert set(cfg) == {"defaults", "shapes", "limits", "labels", "paths"}
    assert cfg["shapes"] == list(ms.POINT_SHAPES) and len(cfg["shapes"]) == 7
    assert set(cfg["labels"]) == set(ms.POINT_SHAPES) and set(cfg["paths"]) == set(ms.POINT_SHAPES)
    assert cfg["limits"]["size"] == {"min": 4, "max": 40}
    assert cfg["limits"]["opacity"] == {"min": 0.2, "max": 1.0}
    # copias: modificar la configuración no altera el módulo
    cfg["defaults"]["samples"]["size"] = 99
    assert ms.DEFAULT_POINT_STYLES["samples"]["size"] == 12



def test_maps_js_shapes_match_server():
    import re
    from pathlib import Path

    text = (Path(__file__).resolve().parents[1] / "app" / "static" / "js" / "maps.js").read_text(encoding="utf-8")
    found = dict(re.findall(r'^\s+(\w+): "(M[^"]+)",?$', text, re.M))
    assert set(found) == set(ms.POINT_SHAPES)
    for name, path in found.items():
        assert path == ms.SHAPE_PATHS[name], name


def test_macro_renders_7_shapes(app):
    with app.app_context():
        html = app.jinja_env.from_string(
            '{% from "_macros.html" import point_style_control %}'
            '{{ point_style_control([("samples", "Muestras")], "map-x") }}').render()
    assert html.count("data-ps-shape=") == 7
    assert 'data-point-style data-map="map-x"' in html
    assert 'data-ps="reset"' in html
