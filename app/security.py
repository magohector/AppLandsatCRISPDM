"""Utilidades de archivos y slugs; la autenticación vive en auth_jwt.py."""
from __future__ import annotations

import secrets
from pathlib import Path

from werkzeug.utils import secure_filename

ALLOWED_EXT = {
    "csv": {".csv"},
    "shape": {".zip", ".shp", ".shx", ".dbf", ".prj", ".cpg"},
}


def new_slug() -> str:
    return secrets.token_urlsafe(12)


def safe_name(filename: str | None) -> str:
    return secure_filename(filename or "") or "archivo"


def allowed_file(filename: str, kind: str) -> bool:
    return Path(filename or "").suffix.lower() in ALLOWED_EXT[kind]


from .auth_jwt import admin_required, csrf_protect, csrf_token  # noqa: E402,F401  (compatibilidad)
