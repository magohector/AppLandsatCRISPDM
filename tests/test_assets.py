"""Recursos locales (sin CDN salvo Google Maps), versión de assets y estructura de mapas (sprint 3, §1.7 y §3.6)."""
import re
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[1] / "app"
STATIC = APP_DIR / "static"
TEMPLATES = APP_DIR / "templates"
FORBIDDEN = ("cdn.jsdelivr", "cdnjs", "code.highcharts", "fonts.googleapis", "fonts.gstatic")
ALLOWED_REMOTE = ("maps.googleapis.com",)


def _files(root: Path, suffixes):
    return [p for p in root.rglob("*") if p.is_file() and p.suffix in suffixes]


def test_no_forbidden_cdn_in_templates_css_or_js():
    for path in _files(TEMPLATES, {".html"}) + _files(STATIC / "css", {".css"}) + _files(STATIC / "js", {".js"}):
        text = path.read_text(encoding="utf-8")
        for host in FORBIDDEN:
            assert host not in text, f"{path} referencia {host}"


def test_remote_urls_only_maps_api_in_resources():
    """Las URL http(s) de recursos (src/href de link, script, img; url(); @import) sólo pueden apuntar a Google Maps."""
    pattern = re.compile(r"""(?:<(?:link|script|img)[^>]*\b(?:src|href)\s*=\s*["'](https?:[^"']+)["'])|url\(\s*["']?(https?:[^"')\s]+)|@import\s+["'](https?:[^"']+)""")
    for path in _files(TEMPLATES, {".html"}) + _files(STATIC / "css", {".css"}) + _files(STATIC / "js", {".js"}):
        for m in pattern.finditer(path.read_text(encoding="utf-8")):
            url = next(g for g in m.groups() if g)
            assert any(h in url for h in ALLOWED_REMOTE), f"{path}: recurso remoto {url}"


def test_vendor_files_listed_in_versions_exist():
    """Cada línea de VERSIONS.txt termina en la ruta (bajo static/vendor) de la licencia o del fichero."""
    lines = [ln for ln in (STATIC / "vendor" / "VERSIONS.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]
    listed = [ln.split()[-1] for ln in lines if "/" in ln.split()[-1]]
    assert len(listed) >= 4, "VERSIONS.txt no lista ficheros"
    for rel in listed:
        assert (STATIC / "vendor" / rel).exists(), f"falta el fichero listado en VERSIONS.txt: {rel}"


def test_fonts_css_uses_existing_relative_paths():
    css = (STATIC / "vendor" / "fonts" / "fonts.css").read_text(encoding="utf-8")
    urls = re.findall(r"url\(\s*['\"]?([^'\")]+)", css)
    assert urls, "fonts.css no declara fuentes"
    for u in urls:
        assert not u.startswith(("http:", "https:", "//")), u
        assert (STATIC / "vendor" / "fonts" / u.lstrip("./")).exists(), f"fuente inexistente: {u}"


def test_asset_helper_adds_version(app):
    with app.test_request_context("/"):
        from flask import current_app

        url = current_app.jinja_env.globals["asset"]("css/app.css")
    assert url.startswith("/static/css/app.css")
    assert url.endswith("?v=" + app.config["APP_VERSION"]) or "?v=3.0.0" in url


def test_base_and_public_map_have_no_cdn(admin, app):
    html = admin.get("/projects/new").get_data(as_text=True)
    for host in FORBIDDEN:
        assert host not in html
    assert "?v=3.0.0" in html
    assert "vendor/fonts/fonts.css" in html


def test_highcharts_modules_and_exporting_offline():
    lib = STATIC / "vendor" / "highcharts"
    for mod in ("heatmap", "exporting", "offline-exporting", "export-data", "accessibility"):
        assert (lib / "modules" / f"{mod}.js").exists(), mod
    charts = (STATIC / "js" / "charts.js").read_text(encoding="utf-8")
    assert "fallbackToExportServer: false" in charts


def _rule(css: str, selector: str) -> str:
    m = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    assert m, f"falta la regla {selector}"
    return m.group(1)


def test_public_layout_css_and_map_box_macro():
    """§3: el contenedor es el que posiciona; el div del mapa sólo fija tamaño y nunca declara position."""
    css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
    assert "position:relative" in _rule(css, ".map-wrap").replace(" ", "")
    canvas = _rule(css, ".map-canvas").replace(" ", "")
    assert "height:100%" in canvas and "width:100%" in canvas and "min-height:360px" in canvas
    assert "position" not in canvas
    public_main = _rule(css, ".public-main").replace(" ", "")
    assert "position:relative" in public_main and "min-height:360px" in public_main
    assert "position" not in _rule(css, ".public-map").replace(" ", "")
    body = _rule(css, ".public-body").replace(" ", "")
    assert "display:flex" in body and "flex-direction:column" in body


def test_public_html_structure():
    """body.public-body > main.public-main > div#public-map (§9.2, sin envoltorio .map-box)."""
    html = (TEMPLATES / "public" / "map.html").read_text(encoding="utf-8")
    assert re.search(r'<body class="public-body">', html)
    assert re.search(r'<main class="public-main"( id="public-main")?>\s*<div id="public-map" class="public-map"></div>', html)


def test_map_box_macro_wraps_canvas(app):
    macro = (TEMPLATES / "_macros.html").read_text(encoding="utf-8")
    assert "map-wrap" in macro and "map-canvas" in macro
    with app.test_request_context("/"):
        from flask import render_template_string

        out = render_template_string("{% from '_macros.html' import map_box %}{{ map_box('mapa-x', 300) }}")
    assert 'class="map-box map-wrap"' in out and 'id="mapa-x"' in out and "--map-h: 300px" in out
    assert "map-canvas" in out


def test_login_page_has_no_cdn_and_uses_local_bootstrap(app):
    html = app.test_client().get("/auth/login").get_data(as_text=True)
    assert "vendor/bootstrap/css/bootstrap.min.css" in html
    for host in FORBIDDEN:
        assert host not in html


def test_no_google_maps_circle_in_js():
    for path in _files(STATIC / "js", {".js"}):
        assert "google.maps.Circle" not in path.read_text(encoding="utf-8"), path


def test_no_eval_in_own_js():
    for path in _files(STATIC / "js", {".js"}):
        assert not re.search(r"(?<![\w.])eval\s*\(", path.read_text(encoding="utf-8")), path


def test_point_style_js_loaded_in_base(admin):
    html = admin.get("/projects/new").get_data(as_text=True)
    assert "js/point_style.js" in html
    assert html.index("js/map_tools.js") < html.index("js/point_style.js")
    assert '"mapStyle"' in html and '"userId"' in html


def test_base_html_has_no_litegraph():
    """LiteGraph se carga solo en el editor del pipeline (§7.1)."""
    base = (TEMPLATES / "base.html").read_text(encoding="utf-8")
    assert "litegraph" not in base.lower()


def test_editor_loads_litegraph_from_vendor():
    editor = (TEMPLATES / "pipeline" / "editor.html").read_text(encoding="utf-8")
    assert "vendor/litegraph/litegraph.css" in editor
    assert "vendor/litegraph/litegraph.js" in editor
    assert editor.index("vendor/litegraph/litegraph.js") < editor.index("js/pipeline_nodes.js")
    assert editor.index("js/pipeline_nodes.js") < editor.index("js/page_pipeline.js")


def test_pipeline_nodes_calls_clear_registered_types():
    js = (STATIC / "js" / "pipeline_nodes.js").read_text(encoding="utf-8")
    assert "LiteGraph.clearRegisteredTypes()" in js
    assert js.index("LiteGraph.clearRegisteredTypes()") < js.index("registerNodeType")


def test_pipeline_pages_have_no_external_urls():
    for name in ("pipeline_nodes.js", "page_pipeline.js"):
        text = (STATIC / "js" / name).read_text(encoding="utf-8")
        assert not re.search(r"https?://(?!maps\.googleapis\.com)", text), name
        assert "google.maps.Circle" not in text and "eval(" not in text


def test_icon_glyphs_exist_in_font():
    """Los glifos del catálogo de nodos (sección 4) existen en la fuente Font Awesome 6 Solid vendorizada."""
    fontTools_ttlib = pytest.importorskip("fontTools.ttLib")
    from app.services.pipeline_graph import NODE_ICONS

    font = fontTools_ttlib.TTFont(STATIC / "vendor" / "fontawesome" / "webfonts" / "fa-solid-900.ttf")
    cmap = font.getBestCmap()
    missing = [(key, glyph) for key, (_icon, glyph) in NODE_ICONS.items() if int(glyph, 16) not in cmap]
    assert missing == []
    assert len(NODE_ICONS) == 12


def test_point_canvas_js_loaded_in_base(admin):
    html = admin.get("/").get_data(as_text=True)
    assert "js/point_canvas.js" in html
    assert html.index("js/maps.js") < html.index("js/point_canvas.js") < html.index("js/map_tools.js")


def test_no_http_literals_in_point_canvas():
    text = (STATIC / "js" / "point_canvas.js").read_text(encoding="utf-8")
    assert "http://" not in text and "https://" not in text
    assert "google.maps.Circle" not in text
