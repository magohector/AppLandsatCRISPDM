"""Tipo de tarea del proyecto (regresión / clasificación)."""
from __future__ import annotations

from ..constants import TASK_TYPES
from . import log_action


def set_task_type(session, project, new_type: str, user_email: str | None = None) -> dict:
    """Valida new_type ∈ TASK_TYPES. Si cambia y el modelo seleccionado es de otro tipo: is_selected=False,
    project.selected_model_id=None. Auditoría 'cambiar_tarea'. Devuelve {"changed": bool, "deselected": bool}."""
    if new_type not in TASK_TYPES:
        raise ValueError("Tipo de tarea no válido")
    changed = project.task_type != new_type
    deselected = False
    if changed:
        project.task_type = new_type
        selected = project.selected_model_id
        if selected is not None:
            from ..models import ModelRun

            run = session.get(ModelRun, selected)
            if run is not None and run.task_type != new_type:
                run.is_selected = False
                project.selected_model_id = None
                deselected = True
        log_action(session, project, user_email, "cambiar_tarea", new_type)
    return {"changed": changed, "deselected": deselected}
