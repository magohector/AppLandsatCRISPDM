"""Límite de tasa por ventana deslizante (tabla rate_event). Sin dependencias externas."""
from __future__ import annotations

import math
from datetime import timedelta

from flask import Request
from sqlalchemy import delete, select

from ..models import RateEvent, utcnow


def hit(session, key: str, limit: int, window_s: int = 60) -> tuple[bool, int]:
    """Purga eventos > 1 h; cuenta eventos de `key` en los últimos window_s; si count >= limit devuelve (False, retry_after_s);
    si no inserta RateEvent y devuelve (True, 0)."""
    now = utcnow()
    session.execute(delete(RateEvent).where(RateEvent.created_at < now - timedelta(hours=1)))
    since = now - timedelta(seconds=window_s)
    times = session.execute(select(RateEvent.created_at).where(RateEvent.key == key,
                                                               RateEvent.created_at >= since)
                            .order_by(RateEvent.created_at)).scalars().all()
    if len(times) >= limit:
        retry = math.ceil((times[0] + timedelta(seconds=window_s) - now).total_seconds())
        session.commit()
        return False, max(1, int(retry))
    session.add(RateEvent(key=key, created_at=now))
    session.commit()
    return True, 0


def client_ip(request: Request) -> str:
    fwd = request.headers.get("X-Forwarded-For", "")
    if fwd:
        return fwd.split(",")[0].strip()[:64]
    return (request.remote_addr or "desconocida")[:64]
