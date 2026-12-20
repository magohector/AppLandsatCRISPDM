"""Fábrica de la aplicación Flask (app factory)."""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from flask import Flask, current_app, g, jsonify, render_template, request, url_for

from .auth_jwt import csrf_protect, csrf_token, load_current_user, seed_admin, validate_secrets
from .constants import TASK_LABELS

from .cli import register_cli
from .config import BASE_DIR, Config
from .extensions import db, init_extensions
from .phases import PHASES
from .satellite.catalog import seed_catalog
from .schema import ensure_schema
from .services import map_style


def _setup_logging(app: Flask, inst: Path) -> None:
    logs = inst / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(logs / "app.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.setLevel(logging.INFO)
    app.logger.addHandler(handler)
    app.logger.setLevel(logging.INFO)


def _register_errors(app: Flask) -> None:
    def respond(code: int, message: str):
        if request.path.startswith("/api") or request.accept_mimetypes.best == "application/json":
            return jsonify(ok=False, error=message), code
        return render_template("error.html", code=code, message=message), code

    app.register_error_handler(400, lambda e: respond(400, getattr(e, "description", None) or "Solicitud inválida"))
    app.register_error_handler(403, lambda e: respond(403, "No tiene permiso para ver esta página"))
    app.register_error_handler(404, lambda e: respond(404, "La página o el recurso no existe"))
    app.register_error_handler(413, lambda e: respond(413, "El archivo supera el tamaño máximo permitido"))
    app.register_error_handler(500, lambda e: respond(500, "Error interno del servidor"))


def create_app(config=None, instance_path: str | Path | None = None) -> Flask:
    inst = Path(instance_path) if instance_path else BASE_DIR / "instance"
    inst.mkdir(parents=True, exist_ok=True)
    app = Flask(__name__, instance_path=str(inst))

    app.config.from_object(Config)
    if config is not None:
        if isinstance(config, dict):
            app.config.from_mapping(config)
        else:
            app.config.from_object(config)

    if not app.config.get("SECRET_KEY"):
        if app.config.get("DEBUG") or app.config.get("TESTING"):
            app.config["SECRET_KEY"] = "dev-insecure-key"
        else:
            raise RuntimeError("Defina SECRET_KEY en .env (obligatoria fuera de DEBUG)")
    validate_secrets(app)
    if app.config.get("TRUST_PROXY"):
        from werkzeug.middleware.proxy_fix import ProxyFix

        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db_uri = app.config.get("DATABASE_URL") or f"sqlite:///{(inst / 'app.db').as_posix()}"
    app.config["SQLALCHEMY_DATABASE_URI"] = db_uri
    app.config.setdefault("SQLALCHEMY_TRACK_MODIFICATIONS", False)
    if db_uri.startswith("sqlite"):
        app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {"connect_args": {"timeout": 30}}
    app.config["MAX_CONTENT_LENGTH"] = int(app.config.get("MAX_UPLOAD_MB", 50)) * 1024 * 1024
    app.config["SESSION_COOKIE_SECURE"] = app.config["COOKIE_SECURE"]
    app.config["PROJECTS_DIR"] = inst / "projects"

    _setup_logging(app, inst)
    init_extensions(app)

    app.jinja_env.globals["csrf_token"] = csrf_token
    app.jinja_env.filters["fmt"] = lambda v, d=4: "—" if v is None else f"{float(v):.{d}f}"
    app.jinja_env.globals["asset"] = lambda path: url_for("static", filename=path, v=current_app.config["APP_VERSION"])
    app.jinja_env.globals["TASK_LABELS"] = TASK_LABELS
    app.jinja_env.globals["MAP_STYLE"] = map_style.client_config()   # global: las macros importadas lo ven

    @app.context_processor
    def inject_globals():
        return {
            "APP_NAME": current_app.config["APP_NAME"],
            "APP_VERSION": current_app.config["APP_VERSION"],
            "GOOGLE_MAPS_API_KEY": current_app.config.get("GOOGLE_MAPS_API_KEY", ""),
            "PHASES": PHASES,
            "current_user": g.get("user"),
        }

    app.before_request(load_current_user)
    app.before_request(csrf_protect)

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        if request.endpoint and request.endpoint.startswith("public."):
            resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        else:
            resp.headers.setdefault("X-Frame-Options", "DENY")
        if resp.mimetype == "text/html" and g.get("user"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    _register_errors(app)

    from .blueprints import register_blueprints

    register_blueprints(app)

    with app.app_context():
        db.create_all()
        ensure_schema()
        seed_admin()
        seed_catalog(db.session)
    try:
        from .extensions import job_runner

        job_runner.mark_orphans()
    except Exception:  # la base puede no estar lista en la primera ejecución
        app.logger.exception("No se pudieron marcar trabajos huérfanos")
    app.jinja_env.globals['es'] = lambda v: {"done": "terminado", "error": "error", "running": "en ejecución", "queued": "en cola", "pending": "pendiente", "cancelled": "cancelado", "ok": "correcto", "predicted": "predicho", "original": "original", "regresion": "regresión", "clasificacion": "clasificación"}.get(v, v)
    register_cli(app)
    return app
