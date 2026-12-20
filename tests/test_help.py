"""Todo campo visible de las plantillas y toda propiedad del pipeline tiene texto de ayuda (static/js/help.js)."""
import re
from pathlib import Path

from app.services.pipeline_graph import NODE_TYPES

APP = Path(__file__).resolve().parents[1] / "app"
HELP = dict(re.findall(r'^    "([^"]+)": "(.+?)",?$', (APP / "static/js/help.js").read_text(encoding="utf-8"), flags=re.M))


def _has(key: str) -> bool:
    return bool(key) and (key in HELP or any(k.endswith("*") and key.startswith(k[:-1]) for k in HELP))


def test_todos_los_campos_tienen_ayuda():
    lacking, seen = [], 0
    for f in (APP / "templates").rglob("*.html"):
        for tag in re.findall(r"<(?:input|select|textarea)\b[^>]*>", f.read_text(encoding="utf-8")):
            if 'type="hidden"' in tag:
                continue
            seen += 1
            keys = [m.group(1) if (m := re.search(rf'(?<![\w-]){a}="([^"]+)"', tag)) else "" for a in ("id", "data-help", "name")]
            keys = [re.sub(r"\{\{.*?\}\}", "w", k) for k in keys]
            if not any(_has(k) for k in keys):
                lacking.append(f"{f.name}: {tag[:110]}")
    assert seen > 100 and not lacking, lacking


def test_todas_las_propiedades_del_pipeline_tienen_ayuda():
    lacking = [f"{k}.{p}" for k, t in NODE_TYPES.items() for p in t["props"] if not _has(f"pl.{k}.{p}")]
    assert not lacking, lacking
