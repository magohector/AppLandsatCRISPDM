"""Servicios: orquestan base de datos y disco. No dependen de request/app context (usables desde workers)."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
from sqlalchemy import select, update

from ..models import AuditLog
from ..phases import phase_index


def log_action(session, project, user_email: str | None, action: str, detail: str = "") -> None:
    session.add(AuditLog(project_id=project.id if project is not None else None,
                         user_email=user_email or "sistema", action=action, detail=str(detail)[:5000]))


def advance_phase(project, key: str) -> None:
    if phase_index(key) > phase_index(project.phase):
        project.phase = key


def activate_only(session, model_cls, project_id: int, row_id: int | None) -> None:
    """Deja is_active=True solo en row_id dentro del proyecto."""
    session.execute(update(model_cls).where(model_cls.project_id == project_id).values(is_active=False))
    if row_id is not None:
        session.execute(update(model_cls).where(model_cls.id == row_id).values(is_active=True))


def active_row(session, model_cls, project_id: int):
    return session.execute(select(model_cls).where(model_cls.project_id == project_id,
                                                  model_cls.is_active.is_(True))).scalars().first()


def read_table(path: Path | str) -> pd.DataFrame:
    """Lee CSV con separador detectado y descarta columnas índice sin nombre (Unnamed: *)."""
    p = Path(path)
    try:
        df = pd.read_csv(p, sep=None, engine="python", encoding="utf-8-sig")
    except UnicodeDecodeError:
        df = pd.read_csv(p, sep=None, engine="python", encoding="latin-1")
    return df.loc[:, ~df.columns.astype(str).str.startswith("Unnamed")]


def records_json(df: pd.DataFrame, n: int = 20) -> str:
    """Registros como JSON válido (NaN -> null)."""
    return df.head(n).to_json(orient="records", force_ascii=False)


def json_dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)
