"""Publicación de un despliegue en el mapa público (sección 10.3 de ARQUITECTURA_SPRINT5).

Lo usan el endpoint `POST /deploy/<did>/publish` y el nodo «Publicación» del pipeline. No hace commit:
quien llama confirma la transacción.
"""
from __future__ import annotations

from datetime import datetime, timezone

from ..security import new_slug
from . import log_action
from .map_style import dump_style, merge_style

UNCHANGED = object()   # marca "no tocar este campo"


def publish_deployment(session, project, dep, *, title=UNCHANGED, description=UNCHANGED,
                       allow_public_predict=UNCHANGED, point_style=UNCHANGED,
                       user_email, take_slug_from=None) -> dict:
    """Publica el despliegue. No hace commit. Devuelve {"slug": str, "url": "/p/<slug>"}.

    El estilo se valida antes de tocar cualquier campo (si no es válido, no cambia nada).
    `take_slug_from`: otro despliegue cuyo slug pasa a este (la URL pública se mantiene) y que se despublica.
    """
    style_json = UNCHANGED
    if point_style is not UNCHANGED:
        style_json = None if point_style is None else dump_style(merge_style("predictions", point_style))
    title_value = None if title is UNCHANGED else title
    dep.title = (title_value or dep.title or project.name)[:150]
    if description is not UNCHANGED:
        dep.description = description
    if allow_public_predict is not UNCHANGED:
        dep.allow_public_predict = bool(allow_public_predict)
    if style_json is not UNCHANGED:
        dep.point_style_json = style_json
    if take_slug_from is not None and take_slug_from is not dep and take_slug_from.slug:
        old_slug = take_slug_from.slug
        take_slug_from.slug = None
        take_slug_from.published = False
        session.flush()   # el slug es único: se libera antes de asignarlo
        dep.slug = old_slug
        log_action(session, project, user_email, "despublicar_mapa", old_slug)
    elif not dep.slug:
        dep.slug = new_slug()
    dep.published = True
    dep.published_at = datetime.now(timezone.utc).replace(tzinfo=None)
    log_action(session, project, user_email, "publicar_mapa", dep.slug)
    return {"slug": dep.slug, "url": f"/p/{dep.slug}"}
