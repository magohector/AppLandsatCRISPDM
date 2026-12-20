"""Kernels compuestos del proyecto como opción de Modelado y del pipeline: valor «composite:<id>»."""
from __future__ import annotations

from sqlalchemy import select

from ..ml.compose import formula
from ..ml.kernels import COMPOSITE
from ..models import KernelSpec


def composite_options(session, project_id: int) -> list[dict]:
    rows = session.execute(select(KernelSpec).where(KernelSpec.project_id == project_id).order_by(KernelSpec.name)).scalars()
    return [{"value": f"{COMPOSITE}:{s.id}", "label": s.name, "formula": formula(s.tree), "verdict": s.verdict} for s in rows]


def composite_tree(session, project_id: int, value: str) -> tuple[str, dict] | None:
    """(nombre, árbol) de «composite:<id>», o None si no es del proyecto."""
    _, _, raw = str(value).partition(":")
    s = session.get(KernelSpec, int(raw)) if raw.isdigit() else None
    return (s.name, s.tree) if s is not None and s.project_id == project_id else None


def kernel_choice(session, project_id: int, value: str) -> tuple[str, dict]:
    """Kernel elegido -> (nombre para el estimador, parámetros que añade)."""
    if not str(value).startswith(COMPOSITE):
        return value, {}
    found = composite_tree(session, project_id, value)
    if found is None:
        raise ValueError("El kernel compuesto ya no existe")
    return COMPOSITE, {"kernel_spec": found[1], "kernel_name": found[0]}
