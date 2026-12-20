"""Autenticación por correo y contraseña con JWT (HS256), cookie HttpOnly, CSRF y revocación.

Sustituye al acceso con cuenta externa y al login de desarrollo. Un JWT se acepta desde la
cookie `access_token` o desde la cabecera `Authorization: Bearer`.
"""
from __future__ import annotations

import functools
import hmac
import math
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import jwt
from flask import abort, current_app, g, jsonify, redirect, request, session, url_for
from sqlalchemy import delete, inspect, select, text
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db
from .models import LoginAttempt, RevokedToken, User, utcnow

COOKIE_NAME = "access_token"
MIN_PASSWORD = 10
CSRF_EXEMPT_ENDPOINTS = {"api.auth_token", "public.predict", "public.predict_csv"}
REQUIRED = ["exp", "iat", "sub", "jti", "csrf", "ver"]
_DUMMY_HASH = None


# ---------------------------------------------------------------- contraseñas
def hash_password(pw: str) -> str:
    try:
        return generate_password_hash(pw)
    except (ValueError, AttributeError):
        return generate_password_hash(pw, method="pbkdf2:sha256")


def _dummy_hash() -> str:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("dummy-password-1234")
    return _DUMMY_HASH


def verify_password(pw: str, pw_hash: str | None) -> bool:
    if pw_hash is None:  # usuario inexistente: se gasta el mismo tiempo de cómputo
        check_password_hash(_dummy_hash(), pw)
        return False
    return check_password_hash(pw_hash, pw)


def validate_new_password(pw: str) -> str | None:
    if len(pw or "") < MIN_PASSWORD:
        return "La contraseña debe tener al menos 10 caracteres"
    return None


# ---------------------------------------------------------------- tokens
def expires_seconds() -> int:
    return int(current_app.config["JWT_EXPIRES_HOURS"]) * 3600


def issue_token(user: User) -> tuple[str, dict]:
    now = int(time.time())
    claims = {"sub": user.email, "name": user.name or user.email, "role": user.role,
              "jti": uuid.uuid4().hex, "iat": now, "nbf": now, "exp": now + expires_seconds(),
              "csrf": secrets.token_urlsafe(32), "ver": user.token_version,
              "iss": current_app.config["JWT_ISSUER"]}
    return jwt.encode(claims, current_app.config["JWT_SECRET"], algorithm="HS256"), claims


def decode_token(raw: str):
    """Devuelve (claims, usuario) o None. Comprueba firma, emisor, caducidad, claims obligatorios,
    versión de contraseña, usuario activo y revocación. El rol lo comprueba admin_required."""
    cfg = current_app.config
    try:
        claims = jwt.decode(raw, cfg["JWT_SECRET"], algorithms=["HS256"], issuer=cfg["JWT_ISSUER"],
                            leeway=30, options={"require": REQUIRED})
    except jwt.PyJWTError as exc:  # jamás registrar el token
        current_app.logger.warning("JWT rechazado: %s", type(exc).__name__)
        return None
    if not isinstance(claims.get("ver"), int) or not isinstance(claims.get("sub"), str):
        return None
    user = db.session.execute(select(User).where(User.email == claims["sub"].lower())).scalars().first()
    if user is None or not user.is_active or claims["ver"] != user.token_version:
        return None
    if db.session.get(RevokedToken, claims["jti"]) is not None:
        return None
    return claims, user


def revoke_token(claims: dict) -> None:
    if db.session.get(RevokedToken, claims["jti"]) is None:
        exp = datetime.fromtimestamp(int(claims["exp"]), timezone.utc).replace(tzinfo=None)
        db.session.add(RevokedToken(jti=claims["jti"], expires_at=exp))
    db.session.commit()


def purge_expired() -> None:
    db.session.execute(delete(RevokedToken).where(RevokedToken.expires_at < utcnow()))
    db.session.execute(delete(LoginAttempt).where(LoginAttempt.created_at < utcnow() - timedelta(hours=24)))
    db.session.commit()


# ---------------------------------------------------------------- límite de intentos
def client_ip() -> str:
    return (request.remote_addr or "?")[:64]


def login_blocked_minutes(email: str, ip: str) -> int | None:
    cfg = current_app.config
    window = timedelta(minutes=cfg["LOGIN_WINDOW_MIN"])
    stamps = db.session.execute(
        select(LoginAttempt.created_at).where(LoginAttempt.email == email, LoginAttempt.ip == ip,
                                              LoginAttempt.created_at >= utcnow() - window)
        .order_by(LoginAttempt.created_at)).scalars().all()
    if len(stamps) < cfg["LOGIN_MAX_ATTEMPTS"]:
        return None
    remaining = stamps[0] + window - utcnow()
    return max(1, math.ceil(remaining.total_seconds() / 60))


def record_login_failure(email: str, ip: str) -> None:
    db.session.add(LoginAttempt(email=email, ip=ip))
    db.session.commit()


def clear_login_failures(email: str, ip: str) -> None:
    db.session.execute(delete(LoginAttempt).where(LoginAttempt.email == email, LoginAttempt.ip == ip))
    db.session.commit()


def authenticate(email: str, password: str) -> tuple[User | None, int, str]:
    email = (email or "").strip().lower()[:255]
    ip = client_ip()
    blocked = login_blocked_minutes(email, ip)
    if blocked is not None:
        return None, 429, f"Demasiados intentos; espere {blocked} minutos"
    user = db.session.execute(select(User).where(User.email == email)).scalars().first()
    ok = verify_password(password, user.password_hash if user else None)
    if not ok or user is None or not user.is_active:
        record_login_failure(email, ip)
        return None, 401, "Correo o contraseña incorrectos"
    clear_login_failures(email, ip)
    purge_expired()
    user.last_login = utcnow()
    db.session.commit()
    return user, 200, ""


def create_or_update_admin(email: str, password: str, name: str | None = None) -> tuple[User, bool]:
    email = (email or "").strip().lower()
    if "@" not in email:
        raise ValueError("Correo no válido")
    if (err := validate_new_password(password)):
        raise ValueError(err)
    user = db.session.execute(select(User).where(User.email == email)).scalars().first()
    created = user is None
    if created:
        user = User(email=email, token_version=0)
        db.session.add(user)
    else:
        user.token_version = (user.token_version or 0) + 1
    user.password_hash = hash_password(password)
    user.role = "admin"
    user.is_active = True
    if name:
        user.name = name
    db.session.commit()
    return user, created


def safe_next(target: str | None) -> str:
    if not target:
        return "/"
    if target.endswith("?"):
        target = target[:-1]
    if not target.startswith("/") or target.startswith("//") or target.startswith("/\\"):
        return "/"
    if "\r" in target or "\n" in target:
        return "/"
    parsed = urlparse(target)
    if parsed.scheme or parsed.netloc:
        return "/"
    return target


# ---------------------------------------------------------------- peticiones
def load_current_user() -> None:
    g.user = g.claims = g.token_raw = g.auth_via = None
    if request.endpoint in (None, "static"):
        return None
    header = request.headers.get("Authorization", "")
    if header[:7].lower() == "bearer ":
        g.auth_via, raw = "bearer", header[7:].strip()
    else:
        raw = request.cookies.get(COOKIE_NAME)
        g.auth_via = "cookie" if raw else None
    if raw and (res := decode_token(raw)):
        g.claims, g.user = res
        g.token_raw = raw
    return None


def current_user() -> User | None:
    return g.get("user")


def current_email() -> str | None:
    return g.user.email if g.get("user") else None


def csrf_token() -> str:
    if g.get("claims"):
        return g.claims["csrf"]
    tok = session.get("csrf")
    if not tok:
        tok = secrets.token_urlsafe(32)
        session["csrf"] = tok
    return tok


def csrf_protect():
    """before_request: exige token en POST/PUT/PATCH/DELETE. Las peticiones con Bearer quedan exentas."""
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return None
    if g.get("auth_via") == "bearer" or request.endpoint in CSRF_EXEMPT_ENDPOINTS:
        return None
    expected = csrf_token() if g.get("claims") else session.get("csrf", "")
    sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
    if not expected or not sent or not hmac.compare_digest(expected, sent):
        if wants_json():
            return jsonify(ok=False, error="CSRF inválido"), 400
        abort(400, description="CSRF inválido")
    return None


def wants_json() -> bool:
    return (request.path.startswith("/api") or request.headers.get("X-CSRF-Token") is not None
            or request.accept_mimetypes.best == "application/json" or g.get("auth_via") == "bearer")


def admin_required(view):
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        if g.get("user") is None:
            if wants_json():
                return jsonify(ok=False, error="No autenticado"), 401
            return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
        if g.user.role != "admin":
            abort(403)
        return view(*args, **kwargs)

    return wrapper


def _cookie_kw() -> dict:
    return dict(path="/", httponly=True, samesite="Lax", secure=current_app.config["COOKIE_SECURE"])


def set_auth_cookie(resp, token: str) -> None:
    resp.set_cookie(COOKIE_NAME, token, max_age=expires_seconds(), **_cookie_kw())


def clear_auth_cookie(resp) -> None:
    resp.delete_cookie(COOKIE_NAME, **_cookie_kw())


# ---------------------------------------------------------------- arranque
# ensure_schema vive en app/schema.py (sprint 3); se re-exporta para los llamadores existentes.
from .schema import ensure_schema  # noqa: E402,F401


def seed_admin() -> None:
    cfg = current_app.config
    email, pw = cfg.get("ADMIN_EMAIL"), cfg.get("ADMIN_PASSWORD")
    if not email or not pw:
        return
    if db.session.execute(select(User.id).where(User.password_hash.is_not(None)).limit(1)).first():
        return
    if not (cfg["DEBUG"] or cfg["TESTING"]) and pw.lower().startswith("cambie"):
        current_app.logger.error("ADMIN_PASSWORD es el valor de ejemplo; no se crea el administrador")
        return
    if (err := validate_new_password(pw)):
        current_app.logger.error("ADMIN_PASSWORD no válida: %s", err)
        return
    create_or_update_admin(email, pw)
    current_app.logger.info("administrador inicial creado")


def validate_secrets(app) -> None:
    cfg = app.config
    if cfg.get("DEBUG") or cfg.get("TESTING"):
        if not cfg.get("JWT_SECRET"):
            cfg["JWT_SECRET"] = cfg.get("SECRET_KEY") or "dev-insecure-jwt-secret-0123456789abcdef"
        if len(cfg["JWT_SECRET"].encode()) < 32:
            cfg["JWT_SECRET"] = cfg["JWT_SECRET"].ljust(32, "0")
        return
    secret = cfg.get("JWT_SECRET") or ""
    if len(secret.encode()) < 32 or secret.lower().startswith("cambie"):
        raise RuntimeError("JWT_SECRET debe tener al menos 32 bytes y no ser el valor de ejemplo")
