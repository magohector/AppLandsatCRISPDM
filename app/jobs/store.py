"""JobStore: progreso, log y cancelación de trabajos con SQLAlchemy Core (engine propio por proceso)."""
from __future__ import annotations

import functools
from datetime import datetime, timezone

from sqlalchemy import create_engine, select, update

LOG_LIMIT = 20_000


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def make_engine(db_url: str):
    opts = {}
    if db_url.startswith("sqlite"):
        opts["connect_args"] = {"timeout": 30}
    return create_engine(db_url, future=True, **opts)


class JobStore:
    def __init__(self, engine):
        from ..models import Job

        self.engine = engine
        self.table = Job.__table__

    @classmethod
    def for_url(cls, db_url: str) -> "JobStore":
        return _cached_store(db_url)

    def update(self, job_id: int, **values) -> None:
        with self.engine.begin() as conn:
            conn.execute(update(self.table).where(self.table.c.id == job_id).values(**values))

    def progress(self, job_id: int, done: int, total: int, message: str = "") -> None:
        pct = round(100.0 * done / total, 2) if total else 0.0
        self.update(job_id, done_units=done, total_units=total, progress=pct,
                    message=(message or "")[:255])

    def set_result(self, job_id: int, result: dict) -> None:
        """Guarda result_json sin cambiar el estado (progreso parcial de un trabajo en curso)."""
        import json

        self.update(job_id, result_json=json.dumps(result or {}, ensure_ascii=False, default=str))

    def append_log(self, job_id: int, line: str) -> None:
        with self.engine.begin() as conn:
            current = conn.execute(select(self.table.c.log).where(self.table.c.id == job_id)).scalar() or ""
            text = (current + line.rstrip() + "\n")[-LOG_LIMIT:]
            conn.execute(update(self.table).where(self.table.c.id == job_id).values(log=text))

    def is_cancel_requested(self, job_id: int) -> bool:
        with self.engine.connect() as conn:
            value = conn.execute(select(self.table.c.cancel_requested)
                                 .where(self.table.c.id == job_id)).scalar()
        return bool(value)

    def finish(self, job_id: int, status: str, result: dict | None = None, message: str = "") -> None:
        import json

        values = {
            "status": status,
            "finished_at": _now(),
            "result_json": json.dumps(result or {}, ensure_ascii=False, default=str),
            "message": (message or status)[:255],
        }
        if status == "done":
            values["progress"] = 100.0
        self.update(job_id, **values)

    def mark_orphans(self) -> int:
        with self.engine.begin() as conn:
            res = conn.execute(
                update(self.table)
                .where(self.table.c.status.in_(["pending", "running"]))
                .values(status="error", finished_at=_now(), message="Interrumpido por reinicio")
            )
            return res.rowcount or 0


@functools.lru_cache(maxsize=8)
def _cached_store(db_url: str) -> JobStore:
    return JobStore(make_engine(db_url))
