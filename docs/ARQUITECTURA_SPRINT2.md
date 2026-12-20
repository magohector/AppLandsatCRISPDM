# ARQUITECTURA · Sprint 2: JWT y rediseño institucional UNIR

Autor: arquitecto/diseñador (Sonnet). Lector: Haiku (programador). Fuente: `PLAN_SPRINT2.md` (aprobado).
Regla: seguir este documento al pie de la letra. Si algo no está aquí, NO inventarlo: dejar el código como está.
Ruta base de código: `/home/claude/landsat/app_web/` (en adelante `app_web/`). Línea base: 74 pruebas en verde.

## 0. Decisiones que resuelven ambigüedades del plan
1. `decode_token(raw)` hace TODAS las comprobaciones (firma, `iss`, `exp`, claims obligatorios, jti revocado, `ver`, `is_active`) y devuelve `(claims, user)` o `None`. El rol NO se comprueba ahí: lo comprueba `admin_required` (`g.user.role != "admin"` → 403). Así un `viewer` con token válido recibe 403 y no 401.
2. Si llega cabecera `Authorization: Bearer ...` se usa SOLO ese token (aunque sea inválido) y `g.auth_via="bearer"`; la petición queda exenta de CSRF (si el token es inválido, `admin_required` responde 401).
3. `app/security.py` conserva `new_slug`, `safe_name`, `allowed_file` y re-exporta `admin_required`, `csrf_protect`, `csrf_token` desde `auth_jwt` (así los 7 blueprints no cambian sus `import`).
4. Fases: se añade la clave `"short"` a cada fase de `app/phases.py` (Negocio, Datos, Preparación, Modelado, Evaluación, Despliegue) para la barra negra.
5. Pruebas de entorno: `TestConfig` fija `COOKIE_SECURE=False` (el cliente de pruebas no envía cookies `Secure` por http).

---
## 1. AUTENTICACIÓN JWT

### 1.1 Dependencias y entorno
`requirements.txt`: quitar `Authlib>=1.3` y `requests>=2.31`; añadir `PyJWT>=2.8,<3` (tras `Flask-SQLAlchemy`). Nada más.

`.env.example` (reemplazar TODO el archivo):
```
# Genere secretos con: python -c "import secrets; print(secrets.token_urlsafe(48))"
SECRET_KEY=cambie-esta-clave-larga-y-aleatoria-de-flask
JWT_SECRET=cambie-este-secreto-jwt-de-al-menos-32-bytes
JWT_EXPIRES_HOURS=8
JWT_ISSUER=landsat-unir
COOKIE_SECURE=
DEBUG=true
TRUST_PROXY=false
LOGIN_MAX_ATTEMPTS=5
LOGIN_WINDOW_MIN=15
ADMIN_EMAIL=admin@unir.net
ADMIN_PASSWORD=cambie-esta-clave-minimo-10
GOOGLE_MAPS_API_KEY=
DATABASE_URL=
MAX_UPLOAD_MB=50
MAX_CSV_MB=20
JOB_EXECUTOR=process
JOB_WORKERS=2
APP_NAME=UNIR · Landsat CRISP-DM
```
(`COOKIE_SECURE` vacío = `not DEBUG`.) Quitar `ADMIN_EMAILS`, `GOOGLE_CLIENT_*`.

### 1.2 `app/config.py`
En `Config`: eliminar `ADMIN_EMAILS`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`. Añadir (después de `SECRET_KEY`):
```python
JWT_SECRET = os.getenv("JWT_SECRET", "")
JWT_EXPIRES_HOURS = _env_int("JWT_EXPIRES_HOURS", 8)
JWT_ISSUER = os.getenv("JWT_ISSUER", "landsat-unir")
COOKIE_SECURE = _env_bool("COOKIE_SECURE", not DEBUG)   # DEBUG ya definido arriba
TRUST_PROXY = _env_bool("TRUST_PROXY", False)
LOGIN_MAX_ATTEMPTS = _env_int("LOGIN_MAX_ATTEMPTS", 5)
LOGIN_WINDOW_MIN = _env_int("LOGIN_WINDOW_MIN", 15)
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "").strip().lower()
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
```
`TestConfig`: quitar `ADMIN_EMAILS`, `GOOGLE_CLIENT_*`; añadir `JWT_SECRET = "x" * 40`, `COOKIE_SECURE = False`, `ADMIN_EMAIL = ""`, `ADMIN_PASSWORD = ""`.

### 1.3 `app/models.py`
`User` (añadir, conservar `picture`):
```python
password_hash = db.Column(db.String(255))
role = db.Column(db.String(20), default="admin", nullable=False)
is_active = db.Column(db.Boolean, default=True, nullable=False)
token_version = db.Column(db.Integer, default=0, nullable=False)
```
Nuevas tablas (al final de `User`, antes de `Project`):
```python
class RevokedToken(db.Model):
    __tablename__ = "revoked_token"
    jti = db.Column(db.String(64), primary_key=True)
    expires_at = db.Column(db.DateTime, nullable=False, index=True)

class LoginAttempt(db.Model):
    __tablename__ = "login_attempt"
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), nullable=False, index=True)
    ip = db.Column(db.String(64), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)
```

### 1.4 `ensure_schema()` y siembra (en `app/auth_jwt.py`, ver 1.5)
```python
def ensure_schema() -> None:
    """Añade a la tabla user las columnas del sprint 2 si faltan (idempotente)."""
    insp = inspect(db.engine)
    if "user" not in insp.get_table_names():
        return
    have = {c["name"] for c in insp.get_columns("user")}
    true = "1" if db.engine.dialect.name == "sqlite" else "TRUE"
    wanted = {"password_hash": "VARCHAR(255)", "role": "VARCHAR(20) NOT NULL DEFAULT 'admin'",
              "is_active": f"BOOLEAN NOT NULL DEFAULT {true}", "token_version": "INTEGER NOT NULL DEFAULT 0"}
    with db.engine.begin() as conn:
        for col, ddl in wanted.items():
            if col not in have:
                conn.execute(text(f'ALTER TABLE "user" ADD COLUMN {col} {ddl}'))
                current_app.logger.info("ensure_schema: columna user.%s añadida", col)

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
        current_app.logger.error("ADMIN_PASSWORD no válida: %s", err); return
    create_or_update_admin(email, pw)
    current_app.logger.info("administrador inicial creado")
```

### 1.5 `app/auth_jwt.py` (archivo NUEVO). Constantes e imports
```python
COOKIE_NAME = "access_token"
MIN_PASSWORD = 10
CSRF_EXEMPT_ENDPOINTS = {"api.auth_token"}
REQUIRED = ["exp", "iat", "sub", "jti", "csrf", "ver"]
_DUMMY_HASH = None   # se crea perezosamente con generate_password_hash("dummy-password-1234")
```
Imports: `functools, hmac, math, secrets, time, uuid, datetime/timedelta, jwt, flask (abort, current_app, g, jsonify, redirect, request, session, url_for), sqlalchemy (inspect, select, text, delete, func), werkzeug.security (generate_password_hash, check_password_hash), ..extensions db, .models (User, RevokedToken, LoginAttempt, utcnow)`.

Firmas EXACTAS (todas en este módulo):
| Función | Comportamiento |
|---|---|
| `hash_password(pw: str) -> str` | `generate_password_hash(pw)` (scrypt por defecto; si falla `ValueError/AttributeError`, `method="pbkdf2:sha256"`). |
| `verify_password(pw: str, pw_hash: str \| None) -> bool` | Si `pw_hash` es None: verifica contra `_DUMMY_HASH` y devuelve `False` (iguala tiempos, S11). Si no, `check_password_hash`. |
| `validate_new_password(pw: str) -> str \| None` | `None` si ok; si `len(pw) < 10` → `"La contraseña debe tener al menos 10 caracteres"`. |
| `expires_seconds() -> int` | `int(config["JWT_EXPIRES_HOURS"]) * 3600`. |
| `issue_token(user: User) -> tuple[str, dict]` | ver código abajo. |
| `decode_token(raw: str) -> tuple[dict, User] \| None` | ver código abajo. |
| `revoke_token(claims: dict) -> None` | inserta `RevokedToken(jti, expires_at=datetime.utcfromtimestamp(exp))` si no existe; `db.session.commit()`. |
| `purge_expired() -> None` | borra `RevokedToken.expires_at < utcnow()` y `LoginAttempt.created_at < utcnow()-24h`; commit. |
| `client_ip() -> str` | `(request.remote_addr or "?")[:64]`. |
| `login_blocked_minutes(email: str, ip: str) -> int \| None` | cuenta `LoginAttempt` con ese email e ip y `created_at >= utcnow()-LOGIN_WINDOW_MIN min`; si `count >= LOGIN_MAX_ATTEMPTS` devuelve `max(1, ceil((oldest + ventana - utcnow()).total_seconds()/60))`, si no `None`. |
| `record_login_failure(email, ip) -> None` / `clear_login_failures(email, ip) -> None` | inserta / borra filas de ese email+ip; commit. |
| `authenticate(email: str, password: str) -> tuple[User \| None, int, str]` | Orden: normaliza email (`strip().lower()[:255]`); `login_blocked_minutes` → `(None, 429, f"Demasiados intentos; espere {n} minutos")`; busca usuario; `ok = verify_password(password, user.password_hash if user else None)`; si `not ok or not user or not user.is_active` → `record_login_failure`, `(None, 401, "Correo o contraseña incorrectos")`; si ok → `clear_login_failures`, `purge_expired()`, `user.last_login = utcnow()`, commit, `(user, 200, "")`. |
| `create_or_update_admin(email: str, password: str, name: str \| None = None) -> tuple[User, bool]` | Crea o actualiza: `password_hash`, `role="admin"`, `is_active=True`; si ya existía `token_version += 1`; `name` solo si se da; commit; devuelve `(user, created)`. Lanza `ValueError(msg)` si `validate_new_password` falla o el email no contiene `@`. |
| `safe_next(target: str \| None) -> str` | Devuelve `"/"` salvo que `target` empiece por `/`, NO por `//` ni `/\`, no contenga `\r`/`\n`, y `urlparse(target)` no tenga `scheme` ni `netloc`. Antes quita un `?` final (`full_path` lo añade). |
| `load_current_user() -> None` | before_request, ver abajo. |
| `current_user() -> User \| None` | `g.get("user")`. |
| `current_email() -> str \| None` | `g.user.email` o `None`. |
| `csrf_token() -> str` | `g.claims["csrf"]` si hay JWT válido; si no, token anónimo de `session["csrf"]` (crearlo con `secrets.token_urlsafe(32)` si falta). |
| `csrf_protect() -> response \| None` | before_request, ver abajo. |
| `wants_json() -> bool` | igual que el actual `_wants_json` más `or g.get("auth_via") == "bearer"`. |
| `admin_required(view)` | decorador, ver abajo. |
| `set_auth_cookie(resp, token) -> None` / `clear_auth_cookie(resp) -> None` | ver abajo. |
| `ensure_schema()` / `seed_admin()` | ver 1.4. |
| `validate_secrets(app) -> None` | ver 1.6. |

```python
def issue_token(user):
    now = int(time.time())
    claims = {"sub": user.email, "name": user.name or user.email, "role": user.role,
              "jti": uuid.uuid4().hex, "iat": now, "nbf": now, "exp": now + expires_seconds(),
              "csrf": secrets.token_urlsafe(32), "ver": user.token_version,
              "iss": current_app.config["JWT_ISSUER"]}
    return jwt.encode(claims, current_app.config["JWT_SECRET"], algorithm="HS256"), claims

def decode_token(raw):
    cfg = current_app.config
    try:
        claims = jwt.decode(raw, cfg["JWT_SECRET"], algorithms=["HS256"], issuer=cfg["JWT_ISSUER"],
                            leeway=30, options={"require": REQUIRED})
    except jwt.PyJWTError as exc:           # jamás registrar el token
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
```
`load_current_user()`:
```python
g.user = g.claims = g.token_raw = g.auth_via = None
if request.endpoint in (None, "static"): return None
header = request.headers.get("Authorization", "")
if header[:7].lower() == "bearer ":
    g.auth_via, raw = "bearer", header[7:].strip()
else:
    raw = request.cookies.get(COOKIE_NAME)
    g.auth_via = "cookie" if raw else None
if raw and (res := decode_token(raw)):
    g.claims, g.user = res; g.token_raw = raw
```
(Nunca leer `request.args`.)

`csrf_protect()`:
```python
if request.method not in ("POST", "PUT", "PATCH", "DELETE"): return None
if g.get("auth_via") == "bearer" or request.endpoint in CSRF_EXEMPT_ENDPOINTS: return None
expected = csrf_token() if g.get("claims") else session.get("csrf", "")
sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
if not expected or not sent or not hmac.compare_digest(expected, sent):
    return (jsonify(ok=False, error="CSRF inválido"), 400) if wants_json() else abort(400, description="CSRF inválido")
```
(Un token anónimo de sesión NO sirve para una petición con JWT, y viceversa: pruebas "token de otro JWT → 400".)

`admin_required`:
```python
def admin_required(view):
    @functools.wraps(view)
    def wrapper(*a, **kw):
        if g.get("user") is None:
            if wants_json(): return jsonify(ok=False, error="No autenticado"), 401
            return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
        if g.user.role != "admin": abort(403)
        return view(*a, **kw)
    return wrapper
```
Cookies:
```python
def _cookie_kw(): return dict(path="/", httponly=True, samesite="Lax", secure=current_app.config["COOKIE_SECURE"])
def set_auth_cookie(resp, token): resp.set_cookie(COOKIE_NAME, token, max_age=expires_seconds(), **_cookie_kw())
def clear_auth_cookie(resp): resp.delete_cookie(COOKIE_NAME, **_cookie_kw())
```

### 1.6 `validate_secrets(app)` (se llama en `create_app` tras cargar la config)
Si `not (DEBUG or TESTING)`: `secret = config["JWT_SECRET"]`; si `len(secret.encode()) < 32` o `secret.lower().startswith("cambie")` → `RuntimeError("JWT_SECRET debe tener al menos 32 bytes y no ser el valor de ejemplo")`. Si está en DEBUG/TESTING y `JWT_SECRET` vacío: `config["JWT_SECRET"] = config.get("SECRET_KEY") or "dev-insecure-jwt-secret-0123456789abcdef"` y rellenarlo hasta ≥32 bytes (`.ljust(32, "0")`, evita el aviso de PyJWT). Mantener la comprobación existente de `SECRET_KEY`.

### 1.7 `app/__init__.py` (cambios exactos)
1. Imports: quitar `session` de flask y `from .security import csrf_protect, csrf_token`; añadir `from .auth_jwt import csrf_protect, csrf_token, ensure_schema, load_current_user, seed_admin, validate_secrets` y `from .cli import register_cli`; `from flask import g`.
2. Tras la comprobación de `SECRET_KEY`: `validate_secrets(app)`; si `app.config["TRUST_PROXY"]`: `from werkzeug.middleware.proxy_fix import ProxyFix; app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)`.
3. `SESSION_COOKIE_SECURE = app.config["COOKIE_SECURE"]`. Borrar `DEV_LOGIN_ACTIVE`.
4. Context processor: quitar `DEV_LOGIN_ACTIVE` y `user_email`; añadir `"current_user": g.get("user")` y `"JWT_COOKIE": "access_token"` NO (no hace falta). `DEBUG` ya está en `config` de Jinja.
5. `app.before_request(load_current_user)` y DESPUÉS `app.before_request(csrf_protect)`.
6. `security_headers`: añadir `Referrer-Policy: same-origin`, `X-Frame-Options` = `SAMEORIGIN` si `request.endpoint and request.endpoint.startswith("public.")`, si no `DENY`; y `Cache-Control: no-store` solo si `resp.mimetype == "text/html"` y `g.get("user")`.
7. Dentro de `with app.app_context():` → `db.create_all(); ensure_schema(); seed_admin()`.
8. `register_cli(app)` antes del `return app`.

### 1.8 `app/extensions.py`
Solo `db`, `job_runner` e `init_extensions` con `db.init_app(app)` + `job_runner.configure(...)`. Borrar `OAuth`, `oauth` y `oauth.register`. Docstring: "SQLAlchemy y ejecutor de trabajos".

### 1.9 `app/security.py`
Borrar `csrf_token`, `login_user_session`, `_wants_json`, `admin_required`, `csrf_protect` y los imports sobrantes (`functools, hmac, abort, current_app, jsonify, redirect, request, session, url_for`). Dejar `ALLOWED_EXT`, `new_slug`, `safe_name`, `allowed_file` y al final:
```python
from .auth_jwt import admin_required, csrf_protect, csrf_token  # noqa: E402,F401  (compatibilidad)
```
Docstring: "Utilidades de archivos y slugs; la autenticación vive en auth_jwt.py".

### 1.10 `app/blueprints/auth.py` (reescribir completo)
Imports: `Blueprint, flash, g, jsonify?, redirect, render_template, request, session, url_for`; de `..auth_jwt` lo necesario; `..extensions db`. Rutas:
```python
@bp.get("/login")
def login():
    if g.get("user"): return redirect(url_for("projects.index"))
    return render_template("auth/login.html", next=safe_next(request.args.get("next")), error=None, email="")

@bp.post("/login")
def login_post():          # endpoint "auth.login_post"
    email = (request.form.get("email") or "").strip().lower()
    user, status, msg = authenticate(email, request.form.get("password") or "")
    if user is None:
        return render_template("auth/login.html", next=safe_next(request.form.get("next")), error=msg, email=email), status
    token, claims = issue_token(user)
    session.clear()                                   # rota el CSRF anónimo; no guarda identidad
    resp = redirect(safe_next(request.form.get("next")))
    set_auth_cookie(resp, token)
    return resp

@bp.post("/logout")
def logout():
    if g.get("claims"): revoke_token(g.claims)
    purge_expired(); session.clear()
    resp = redirect(url_for("auth.login")); clear_auth_cookie(resp); return resp

@bp.route("/password", methods=["GET", "POST"])
@admin_required
def password():
    error = None
    if request.method == "POST":
        cur, new, rep = (request.form.get(k) or "" for k in ("current", "new", "repeat"))
        if not verify_password(cur, g.user.password_hash): error = "La contraseña actual no es correcta"
        elif new != rep: error = "La confirmación no coincide"
        else: error = validate_new_password(new)
        if error is None:
            revoke_token(g.claims); g.user.password_hash = hash_password(new)
            g.user.token_version += 1; db.session.commit()
            token, _ = issue_token(g.user)
            flash("Contraseña actualizada. Se cerraron las demás sesiones.", "success")
            resp = redirect(url_for("auth.password")); set_auth_cookie(resp, token); return resp
    return render_template("auth/password.html", error=error), (400 if error else 200)
```
`/auth/dev-login`, `/auth/google`, `/auth/callback` DEJAN de existir (404). El CSRF del `POST /auth/login` lo valida `csrf_protect` con el token anónimo de sesión (el GET previo lo crea al renderizar `csrf_token()`).

### 1.11 `app/blueprints/api.py`
Añadir (importar `request`, `jsonify`, `authenticate`, `issue_token`, `expires_seconds` de `..auth_jwt`):
```python
@bp.post("/auth/token")
def auth_token():            # endpoint "api.auth_token" (exento de CSRF)
    if not request.is_json: return fail("Se requiere Content-Type: application/json", 415)
    body = json_body()
    user, status, msg = authenticate(str(body.get("email") or ""), str(body.get("password") or ""))
    if user is None: return fail(msg, status)
    token, _ = issue_token(user)
    return jsonify(ok=True, access_token=token, token_type="Bearer", expires_in=expires_seconds())
```
Importar también `fail, json_body` desde `._common` (`fail` ya está importado; añadir `json_body`).

### 1.12 `app/cli.py` (NUEVO)
```python
import click
from .auth_jwt import create_or_update_admin

def register_cli(app):
    @app.cli.command("crear-admin")
    @click.option("--email", required=True, help="Correo del administrador")
    @click.option("--nombre", default=None, help="Nombre visible")
    @click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True,
                  help="Contraseña (mínimo 10 caracteres); si se omite se pide de forma oculta")
    def crear_admin(email, nombre, password):
        try:
            user, created = create_or_update_admin(email, password, nombre)
        except ValueError as exc:
            raise click.ClickException(str(exc))
        click.echo(f"Administrador {'creado' if created else 'actualizado'}: {user.email}")
```
Uso: `flask --app wsgi crear-admin --email x@unir.net`. Debe correr dentro del app context (los comandos `app.cli` ya lo hacen).

### 1.13 Reemplazos de `session.get("user_email")` y limpieza (lista cerrada)
Añadir en cada archivo `from ..auth_jwt import current_email` y quitar `session` de los imports de flask:
| Archivo | Cambio |
|---|---|
| `blueprints/projects.py` | línea 4 quitar `session`; `_email()` (≈l.115) → `return current_email()` |
| `blueprints/data.py` | `_email()` (≈l.23-26): borrar el `from flask import session` interno; `return current_email()` |
| `blueprints/model.py` | línea 6 quitar `session`; `_email()` (≈l.24) → `return current_email()` |
| `blueprints/deploy.py` | línea 6 quitar `session`; l.70 `session.get("user_email")` → `current_email()` |
| `blueprints/prep.py` | línea 4 quitar `session`; l.39 → `current_email()` |
| `blueprints/evaluation.py` | línea 4 quitar `session` (import sin uso) |
Borrar: `app/templates/auth/dev_login.html`, `app/static/img/logo.svg`. Verificación final: `grep -rniE "authlib|oauth|dev_login|dev-login|ADMIN_EMAILS|user_email\"\]|DEV_LOGIN|google_ok|login_user_session" app` debe salir vacío (la columna `AuditLog.user_email` y los argumentos `user_email=` de servicios son válidos y se quedan: ajustar el grep a `session.get\("user_email"\)` si molesta).

---
## 2. SISTEMA DE DISEÑO (reemplazar COMPLETO `app/static/css/app.css`)
Fuentes en `<head>` (ver §3): Plus Jakarta Sans 400-800 y Source Serif 4. Texto negro: títulos `#121212`, cuerpo `#1F1F1F`, secundario `#606060`. Enlaces `#006C8F` (AA 5.9:1). Excepciones AA documentadas (igual que UNIR): blanco sobre `#0098CD`/`#EE6946` solo en botones y franja con texto 12-13 px en negrita y MAYÚSCULAS.
Conservar los nombres de clase ya usados por plantillas y JS: `app-card, btn-unir, bg-unir, chip, dropzone, map-box, chart, legend-bar, job-panel, job-log, mini-stepper/.seg, toast-host/.toast-msg, stepper/.step/.step-link/.step-circle/.step-label, public-*`.

```css
/* ===== 1. TOKENS ===== */
:root {
  --unir-blue:#0098CD; --unir-blue-dark:#006C8F; --unir-blue-deeper:#005A78; --unir-blue-logo:#1868AF;
  --unir-blue-50:#E6F5FB; --unir-blue-100:#CCEBF7; --unir-blue-200:#99D6EF; --unir-blue-300:#7FCBE6;
  --unir-black:#121212; --ink:#1F1F1F; --muted:#606060;
  --coral:#EE6946; --coral-dark:#D9532F; --coral-50:#FDEEE9;
  --green:#48B283; --green-dark:#1E6E4B; --gold:#B6A760; --gold-50:#F7F4E6;
  --bg:#FFFFFF; --bg-alt:#F4F4F4; --line:#E9E9E9; --line-strong:#D3D3D3; --gray-400:#C4C4C4;
  --ok-50:#F0FFF8; --ok-100:#D3F4E4; --ok-bd:#48B283; --ok-tx:#1E6E4B;
  --warn-50:#FFF7E6; --warn-100:#FDE7BD; --warn-bd:#F2A33A; --warn-tx:#7A4F00;
  --err-50:#FDECEA; --err-100:#F8CFCB; --err-bd:#D93025; --err-tx:#A1231B;
  --info-50:#E6F5FB; --info-100:#CCEBF7; --info-bd:#0098CD; --info-tx:#005A78;
  --hero-grad:linear-gradient(120deg,#0098CD 0%,#006C8F 100%);
  --cat-1:#0098CD; --cat-2:#EE6946; --cat-3:#48B283; --cat-4:#1868AF; --cat-5:#B6A760; --cat-6:#121212; --cat-7:#606060; --cat-8:#7FCBE6;
  --font-sans:"Plus Jakarta Sans",Arial,Helvetica,sans-serif;
  --font-serif:"Source Serif 4",Georgia,"Times New Roman",serif;
  --fs-xs:.75rem; --fs-sm:.875rem; --fs-base:1rem; --fs-lg:1.125rem; --fs-h4:1.25rem; --fs-h3:1.5rem; --fs-h2:1.75rem; --fs-h1:2.25rem;
  --fs-hero:clamp(2.25rem,1.2rem + 3.2vw,3.5rem);
  --sp-1:.25rem; --sp-2:.5rem; --sp-3:.75rem; --sp-4:1rem; --sp-5:1.5rem; --sp-6:2rem; --sp-7:3rem; --sp-8:4rem;
  --r-btn:2px; --r-sm:2px; --r-md:4px; --r-lg:8px;
  --sh-1:0 1px 2px rgba(18,18,18,.06); --sh-2:0 4px 12px rgba(18,18,18,.08); --sh-3:0 12px 28px rgba(18,18,18,.14);
  --wrap:1360px;
  /* Bootstrap 5.3 */
  --bs-body-font-family:var(--font-sans); --bs-body-font-size:1rem; --bs-body-line-height:1.55;
  --bs-body-color:#1F1F1F; --bs-body-color-rgb:31,31,31; --bs-heading-color:#121212;
  --bs-secondary-color:#606060; --bs-secondary-color-rgb:96,96,96;
  --bs-border-color:#E9E9E9; --bs-border-radius:4px; --bs-border-radius-sm:2px; --bs-border-radius-lg:8px;
  --bs-link-color:#006C8F; --bs-link-color-rgb:0,108,143; --bs-link-hover-color:#005A78; --bs-link-hover-color-rgb:0,90,120;
  --bs-primary:#0098CD; --bs-primary-rgb:0,152,205; --bs-success:#48B283; --bs-success-rgb:72,178,131;
  --bs-warning:#F2A33A; --bs-warning-rgb:242,163,58; --bs-danger:#D93025; --bs-danger-rgb:217,48,37; --bs-info:#0098CD; --bs-info-rgb:0,152,205;
}

/* ===== 2. BASE ===== */
html { -webkit-text-size-adjust:100%; }
body { font-family:var(--font-sans); color:var(--ink); background:var(--bg); min-height:100vh; display:flex; flex-direction:column; }
h1,h2,h3,h4,h5,h6,.h1,.h2,.h3,.h4,.h5,.h6 { color:var(--unir-black); font-weight:600; line-height:1.2; letter-spacing:-.01em; }
h1,.h1 { font-size:var(--fs-h1); font-weight:700; } h2,.h2 { font-size:var(--fs-h2); } h3,.h3 { font-size:var(--fs-h3); }
h4,.h4 { font-size:var(--fs-h4); } h5,.h5 { font-size:var(--fs-lg); } h6,.h6 { font-size:var(--fs-base); }
a { color:var(--unir-blue-dark); text-underline-offset:2px; } a:hover { color:var(--unir-blue-deeper); }
.text-muted,.small.text-muted { color:var(--muted) !important; }
.font-academic { font-family:var(--font-serif); }
.wrap { width:100%; max-width:var(--wrap); margin:0 auto; padding:0 var(--sp-4); } @media (min-width:992px){ .wrap{ padding:0 var(--sp-5);} }
:focus-visible { outline:2px solid var(--unir-blue-logo); outline-offset:2px; }
.site-main { flex:1 0 auto; } .site-main--padded { padding-top:var(--sp-5); padding-bottom:var(--sp-6); }
.section { padding:var(--sp-6) 0; } .section--alt { background:var(--bg-alt); }
ul.list-unir { list-style:none; padding-left:0; } ul.list-unir li { position:relative; padding-left:1.25rem; margin:.4rem 0; }
ul.list-unir li::before { content:""; position:absolute; left:0; top:.62em; width:7px; height:7px; background:var(--unir-blue); }

/* ===== 3. BOTONES (rectangulares, MAYÚSCULAS) ===== */
.btn { --bs-btn-font-size:.8125rem; --bs-btn-font-weight:700; --bs-btn-padding-x:1.1rem; --bs-btn-padding-y:.55rem; --bs-btn-border-radius:var(--r-btn); border-radius:var(--r-btn); text-transform:uppercase; letter-spacing:.04em; }
.btn-sm { --bs-btn-font-size:.75rem; --bs-btn-padding-x:.8rem; --bs-btn-padding-y:.35rem; }
.btn-lg { --bs-btn-font-size:.875rem; --bs-btn-padding-x:1.6rem; --bs-btn-padding-y:.75rem; }
.btn-primary,.btn-unir { --bs-btn-color:#fff; --bs-btn-bg:var(--unir-blue); --bs-btn-border-color:var(--unir-blue); --bs-btn-hover-color:#fff; --bs-btn-hover-bg:var(--unir-blue-dark); --bs-btn-hover-border-color:var(--unir-blue-dark); --bs-btn-active-color:#fff; --bs-btn-active-bg:var(--unir-blue-deeper); --bs-btn-active-border-color:var(--unir-blue-deeper); --bs-btn-disabled-color:#fff; --bs-btn-disabled-bg:var(--unir-blue); --bs-btn-disabled-border-color:var(--unir-blue); --bs-btn-focus-shadow-rgb:0,152,205; }
.btn-cta { --bs-btn-color:#fff; --bs-btn-bg:var(--coral); --bs-btn-border-color:var(--coral); --bs-btn-hover-color:#fff; --bs-btn-hover-bg:var(--coral-dark); --bs-btn-hover-border-color:var(--coral-dark); --bs-btn-active-color:#fff; --bs-btn-active-bg:var(--coral-dark); --bs-btn-active-border-color:var(--coral-dark); --bs-btn-focus-shadow-rgb:238,105,70; }
.btn-dark { --bs-btn-bg:var(--unir-black); --bs-btn-border-color:var(--unir-black); --bs-btn-hover-bg:#333; --bs-btn-hover-border-color:#333; --bs-btn-active-bg:#000; --bs-btn-active-border-color:#000; }
.btn-outline-dark { --bs-btn-color:var(--unir-black); --bs-btn-border-color:var(--unir-black); --bs-btn-hover-bg:var(--unir-black); --bs-btn-hover-border-color:var(--unir-black); --bs-btn-hover-color:#fff; --bs-btn-active-bg:var(--unir-black); --bs-btn-active-border-color:var(--unir-black); }
.btn-outline-primary { --bs-btn-color:var(--unir-blue-dark); --bs-btn-border-color:var(--unir-blue); --bs-btn-hover-bg:var(--unir-blue); --bs-btn-hover-border-color:var(--unir-blue); --bs-btn-hover-color:#fff; --bs-btn-active-bg:var(--unir-blue-dark); --bs-btn-active-border-color:var(--unir-blue-dark); }
.btn-outline-danger { --bs-btn-color:var(--err-tx); --bs-btn-border-color:var(--err-bd); --bs-btn-hover-bg:var(--err-bd); --bs-btn-hover-border-color:var(--err-bd); --bs-btn-hover-color:#fff; }
.btn-outline-light { --bs-btn-hover-color:var(--unir-black); }
.bg-unir { background-color:var(--unir-blue) !important; }

/* ===== 4. FORMULARIOS, TABS, TARJETAS, TABLAS, ALERTAS, INSIGNIAS ===== */
.form-label { font-weight:600; font-size:var(--fs-sm); color:var(--unir-black); }
.form-control,.form-select { border-radius:var(--r-md); border-color:var(--line-strong); color:var(--ink); }
.form-control:focus,.form-select:focus { border-color:var(--unir-blue); box-shadow:0 0 0 .2rem rgba(0,152,205,.25); }
.form-check-input:checked { background-color:var(--unir-blue); border-color:var(--unir-blue); }
.form-range::-webkit-slider-thumb { background:var(--unir-blue); } .form-range::-moz-range-thumb { background:var(--unir-blue); }
.nav-tabs { border-bottom:1px solid var(--line-strong); }
.nav-tabs .nav-link { color:var(--ink); font-weight:600; border:0; border-bottom:3px solid transparent; border-radius:0; }
.nav-tabs .nav-link:hover { color:var(--unir-blue-dark); border-bottom-color:var(--unir-blue-200); }
.nav-tabs .nav-link.active { color:var(--unir-black); background:transparent; border-bottom-color:var(--unir-blue); }
.card,.app-card { border:1px solid var(--line); border-top:3px solid var(--unir-blue); border-radius:var(--r-md); box-shadow:var(--sh-1); background:#fff; }
.card-header,.app-card > .card-header { background:#fff; color:var(--unir-black); font-weight:700; border-bottom:1px solid var(--line); }
.job-panel { border-top-color:var(--line); border-left:4px solid var(--unir-blue); }
.table { --bs-table-color:var(--ink); --bs-table-border-color:var(--line); }
.table > thead > tr > th { background:var(--bg-alt); color:var(--unir-black); font-weight:700; border-bottom:2px solid var(--line-strong); white-space:nowrap; }
.table-striped > tbody > tr:nth-of-type(odd) > * { --bs-table-bg-type:#FAFAFA; }
.table-primary,.table-info { --bs-table-bg:var(--unir-blue-50); --bs-table-color:var(--unir-black); --bs-table-border-color:var(--unir-blue-100); }
.alert { border-radius:var(--r-md); border-left-width:4px; }
.alert-success { --bs-alert-bg:var(--ok-50); --bs-alert-border-color:var(--ok-bd); --bs-alert-color:var(--ok-tx); }
.alert-warning { --bs-alert-bg:var(--warn-50); --bs-alert-border-color:var(--warn-bd); --bs-alert-color:var(--warn-tx); }
.alert-danger { --bs-alert-bg:var(--err-50); --bs-alert-border-color:var(--err-bd); --bs-alert-color:var(--err-tx); }
.alert-info { --bs-alert-bg:var(--info-50); --bs-alert-border-color:var(--info-bd); --bs-alert-color:var(--info-tx); }
.alert-light { --bs-alert-bg:var(--bg-alt); --bs-alert-border-color:var(--line-strong); --bs-alert-color:var(--ink); }
.badge { border-radius:var(--r-sm); font-weight:700; letter-spacing:.04em; text-transform:uppercase; font-size:.7rem; }
.badge.bg-success { background-color:var(--ok-100) !important; color:var(--ok-tx) !important; }
.badge.bg-warning { background-color:var(--warn-100) !important; color:var(--warn-tx) !important; }
.badge.bg-danger { background-color:var(--err-100) !important; color:var(--err-tx) !important; }
.badge.bg-info,.badge.bg-primary { background-color:var(--info-100) !important; color:var(--info-tx) !important; }
.badge.bg-secondary { background-color:var(--line) !important; color:#404040 !important; }
.progress { border-radius:var(--r-sm); background:var(--line); }

/* ===== 5. CABECERA, FRANJA, BARRA NEGRA, MIGAS, PIE ===== */
.debug-banner { background:var(--err-tx); color:#fff; text-align:center; font-size:var(--fs-xs); font-weight:700; padding:.25rem; }
.site-header { background:#fff; border-bottom:1px solid var(--line); }
.site-header .wrap { display:flex; align-items:center; justify-content:space-between; min-height:76px; }
.site-brand img { height:44px; width:auto; display:block; }
.site-tag { color:var(--unir-blue-dark); font-weight:700; font-size:.78rem; letter-spacing:.08em; text-transform:uppercase; text-align:right; }
.site-strip { background:var(--unir-blue); color:#fff; font-size:.75rem; font-weight:700; text-transform:uppercase; letter-spacing:.04em; }
.site-strip .wrap { display:flex; justify-content:flex-end; align-items:center; gap:1rem; min-height:34px; }
.site-strip a,.strip-btn { color:#fff; text-decoration:none; background:none; border:0; padding:0; font:inherit; text-transform:inherit; letter-spacing:inherit; cursor:pointer; }
.site-strip a:hover,.strip-btn:hover { color:#fff; text-decoration:underline; }
.site-nav { background:var(--unir-black); padding:0; }
.site-nav .wrap { display:flex; align-items:center; flex-wrap:wrap; }
.site-nav .nav-link { color:#fff; font-weight:600; font-size:.875rem; padding:1rem .85rem; border-bottom:3px solid transparent; }
.site-nav .nav-link:hover { color:#fff; border-bottom-color:var(--unir-blue-300); }
.site-nav .nav-link.active { color:#fff; border-bottom-color:var(--unir-blue); }
.site-nav .btn-cta { margin-left:auto; }
.site-breadcrumb { background:var(--bg-alt); border-bottom:1px solid var(--line); font-size:var(--fs-sm); }
.site-breadcrumb .breadcrumb { margin:0; padding:.6rem 0; --bs-breadcrumb-divider-color:var(--muted); }
.site-breadcrumb .breadcrumb-item.active { color:var(--unir-black); font-weight:600; }
.site-footer { background:var(--unir-black); color:#fff; margin-top:var(--sp-7); padding-top:var(--sp-6); font-size:var(--fs-sm); }
.site-footer h2 { color:#fff; font-size:var(--fs-sm); font-weight:700; text-transform:uppercase; letter-spacing:.06em; }
.site-footer a { color:#fff; text-decoration:none; opacity:.9; } .site-footer a:hover { text-decoration:underline; opacity:1; }
.site-footer .muted { color:var(--gray-400); }
.site-footer img { height:40px; width:auto; }
.footer-bottom { border-top:1px solid #333; margin-top:var(--sp-5); padding:var(--sp-4) 0; display:flex; flex-wrap:wrap; justify-content:space-between; gap:1rem; align-items:center; }
.footer-social { display:flex; gap:1.25rem; font-size:1.15rem; }

/* ===== 6. HERO, LOGIN, PROYECTOS ===== */
.hero { background:var(--hero-grad); color:#fff; padding:var(--sp-7) 0; }
.hero h1 { color:#fff; font-size:var(--fs-hero); font-weight:700; line-height:1.08; letter-spacing:-.02em; margin-bottom:var(--sp-3); }
.hero .lead { font-family:var(--font-serif); font-size:1.25rem; color:#fff; opacity:.95; max-width:42rem; }
.hero .eyebrow,.auth-hero .eyebrow { text-transform:uppercase; letter-spacing:.1em; font-size:.75rem; font-weight:700; opacity:.9; }
.auth-split { display:grid; grid-template-columns:1fr 1fr; min-height:calc(100vh - 150px); }
.auth-hero { background:var(--hero-grad); color:#fff; display:flex; align-items:center; padding:var(--sp-7) var(--sp-6); }
.auth-hero h1 { color:#fff; font-size:var(--fs-hero); font-weight:700; line-height:1.08; letter-spacing:-.02em; }
.auth-hero .lead { font-family:var(--font-serif); font-size:1.2rem; opacity:.95; }
.auth-panel { display:flex; align-items:center; justify-content:center; padding:var(--sp-6) var(--sp-4); background:#fff; }
.auth-card { width:100%; max-width:420px; }
.auth-card h2 { font-size:var(--fs-h3); font-weight:700; margin-bottom:var(--sp-4); }
@media (max-width:767.98px){ .auth-split{ grid-template-columns:1fr; min-height:0; } .auth-hero{ padding:var(--sp-6) var(--sp-4); } .site-tag{ display:none; } }
.project-card { transition:box-shadow .15s, transform .15s; } .project-card:hover { box-shadow:var(--sh-2); transform:translateY(-2px); }
.project-card h2 a { color:var(--unir-black); text-decoration:none; } .project-card h2 a:hover { color:var(--unir-blue-dark); }
.mini-stepper { display:flex; gap:3px; } .mini-stepper .seg { flex:1; height:6px; background:var(--line); border-radius:var(--r-sm); } .mini-stepper .seg.on { background:var(--unir-blue); }

/* ===== 7. STEPPER CRISP-DM (mismo marcado de _macros.html) ===== */
.stepper { display:flex; gap:0; padding:0; margin:var(--sp-4) 0 var(--sp-5); list-style:none; }
.step { flex:1 1 0; min-width:110px; position:relative; text-align:center; }
.step + .step::before { content:""; position:absolute; top:21px; left:-50%; width:100%; height:2px; background:var(--line-strong); z-index:0; }
.step.done + .step::before,.step.active + .step::before { background:var(--line-strong); }
.step.done + .step::before { background:var(--green); }
.step-link { position:relative; z-index:1; display:flex; flex-direction:column; align-items:center; gap:.4rem; padding:.25rem; text-decoration:none; color:var(--muted); }
.step-link.disabled { opacity:.55; cursor:not-allowed; }
.step-circle { width:42px; height:42px; border-radius:50%; display:inline-flex; align-items:center; justify-content:center; background:#fff; border:2px solid var(--line-strong); color:var(--muted); font-weight:800; }
.step-label { font-size:.78rem; font-weight:600; line-height:1.25; }
.step.done .step-circle { background:var(--green); border-color:var(--green); color:#fff; }
.step.done .step-label { color:var(--unir-black); }
.step.active .step-circle { background:var(--unir-blue); border-color:var(--unir-blue); color:#fff; box-shadow:0 0 0 4px var(--unir-blue-100); }
.step.active .step-label { color:var(--unir-black); font-weight:800; }
@media (max-width:767.98px){ .stepper{ overflow-x:auto; padding-bottom:.5rem; } .step{ flex:0 0 120px; } }

/* ===== 8. COMPONENTES DE LA APP ===== */
.chip { display:inline-flex; align-items:center; gap:.35rem; border:1px solid var(--unir-blue); color:var(--unir-blue-dark); border-radius:999px; padding:.15rem .65rem; cursor:pointer; background:#fff; font-size:.9rem; } .chip input { accent-color:var(--unir-blue); }
.dropzone { border:2px dashed var(--unir-blue); border-radius:var(--r-md); padding:1.25rem; text-align:center; background:var(--unir-blue-50); }
.map-box { width:100%; border:1px solid var(--line); border-radius:var(--r-md); background:var(--bg-alt); }
.chart { min-height:320px; width:100%; }
.legend-bar { height:14px; border-radius:var(--r-sm); border:1px solid var(--line); margin-bottom:.25rem; }
.job-log { max-height:180px; overflow:auto; background:var(--unir-black); color:#E6F5FB; font-size:.8rem; border-radius:var(--r-md); padding:.5rem; white-space:pre-wrap; }
.toast-host { position:fixed; right:1rem; bottom:1rem; z-index:1080; display:flex; flex-direction:column; gap:.5rem; }
.toast-host .toast-msg { background:var(--unir-black); color:#fff; padding:.5rem .9rem; border-left:4px solid var(--unir-blue); border-radius:var(--r-md); min-width:220px; font-size:.9rem; }
.toast-host .toast-msg.error { border-left-color:var(--err-bd); }

/* ===== 9. MAPA PÚBLICO /p/<slug> ===== */
.public-body { height:100vh; margin:0; display:block; overflow:hidden; }
.public-header { position:fixed; top:0; left:0; right:0; height:56px; background:var(--unir-black); border-bottom:3px solid var(--unir-blue); color:#fff; z-index:10; display:flex; align-items:center; gap:1rem; padding:0 var(--sp-4); }
.public-header img { height:32px; width:auto; } .public-header .title { font-weight:600; font-size:.9rem; color:#fff; }
.public-map { position:fixed; top:59px; bottom:30px; left:0; right:0; }
.public-panel { position:fixed; top:74px; right:14px; width:300px; max-height:calc(100vh - 120px); overflow:auto; z-index:9; }
.public-footer { position:fixed; bottom:0; left:0; right:0; height:30px; background:var(--unir-black); color:var(--gray-400); font-size:.7rem; display:flex; align-items:center; justify-content:center; gap:.5rem; z-index:10; }
@media (max-width:600px){ .public-panel{ left:10px; right:10px; width:auto; top:auto; bottom:40px; max-height:42vh; } }
```
(Si algo de Bootstrap no toma el estilo, usar mayor especificidad antes que `!important`; las únicas excepciones con `!important` son `.text-muted`, `.bg-unir` y las insignias.)

---
## 3. LAYOUT HTML EXACTO

### 3.1 `app/templates/base.html` (reemplazar completo)
```html
<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{% block title %}{{ APP_NAME }}{% endblock %}</title>
  <link rel="icon" type="image/svg+xml" href="{{ url_for('static', filename='img/favicon.svg') }}">
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&family=Source+Serif+4:ital,wght@0,400;0,600;1,400&display=swap" rel="stylesheet">
  <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css" rel="stylesheet">
  <link href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.2/css/all.min.css" rel="stylesheet">
  <link href="{{ url_for('static', filename='css/app.css') }}" rel="stylesheet">
  {% block head %}{% endblock %}
</head>
<body>
{% from "_macros.html" import flashes %}
{% if config.get('DEBUG') %}<div class="debug-banner"><i class="fa-solid fa-triangle-exclamation me-1"></i>Modo DEBUG activo: no usar en producción</div>{% endif %}

<header class="site-header">
  <div class="wrap">
    <a class="site-brand" href="{{ url_for('projects.index') if current_user else url_for('auth.login') }}">
      <img src="{{ url_for('static', filename='img/logo-unir.svg') }}" alt="UNIR - La Universidad en Internet">
    </a>
    <span class="site-tag">Plataforma geoespacial CRISP-DM</span>
  </div>
</header>

<div class="site-strip">
  <div class="wrap">
    {% if current_user %}
      <div class="dropdown">
        <button class="strip-btn dropdown-toggle" type="button" data-bs-toggle="dropdown" aria-expanded="false"><i class="fa-solid fa-user me-1"></i>{{ current_user.name or current_user.email }}</button>
        <ul class="dropdown-menu dropdown-menu-end">
          <li><span class="dropdown-item-text small text-muted">{{ current_user.email }}</span></li>
          <li><a class="dropdown-item" href="{{ url_for('auth.password') }}">Cambiar contraseña</a></li>
        </ul>
      </div>
      <form method="post" action="{{ url_for('auth.logout') }}" class="m-0">
        <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
        <button type="submit" class="strip-btn">Cerrar sesión</button>
      </form>
    {% else %}
      <a href="{{ url_for('auth.login') }}"><i class="fa-solid fa-lock me-1"></i>Acceso administradores</a>
    {% endif %}
  </div>
</div>

{% if current_user %}
<nav class="navbar navbar-expand-md navbar-dark site-nav" aria-label="Principal">
  <div class="wrap">
    <button class="navbar-toggler my-2" type="button" data-bs-toggle="collapse" data-bs-target="#mainNav" aria-controls="mainNav" aria-expanded="false" aria-label="Abrir menú"><span class="navbar-toggler-icon"></span></button>
    <div class="collapse navbar-collapse" id="mainNav">
      <ul class="navbar-nav me-2">
        <li class="nav-item"><a class="nav-link {{ 'active' if request.endpoint == 'projects.index' }}" href="{{ url_for('projects.index') }}"><i class="fa-solid fa-folder-open me-1"></i>Proyectos</a></li>
        {% if project is defined and project and project.id %}
          {% for p in PHASES %}
          <li class="nav-item"><a class="nav-link {{ 'active' if request.endpoint == p.endpoint }}" href="{{ url_for(p.endpoint, pid=project.id) }}" title="{{ p.label }}"><i class="fa-solid {{ p.icon }} me-1"></i>{{ p.short }}</a></li>
          {% endfor %}
        {% endif %}
      </ul>
      <a class="btn btn-cta btn-sm my-2 ms-md-auto" href="{{ url_for('projects.create') }}"><i class="fa-solid fa-plus me-1"></i>Nuevo proyecto</a>
    </div>
  </div>
</nav>
{% block breadcrumb %}
<nav class="site-breadcrumb" aria-label="Ruta de navegación">
  <div class="wrap"><ol class="breadcrumb">
    <li class="breadcrumb-item"><a href="{{ url_for('projects.index') }}">Proyectos</a></li>
    {% if project is defined and project and project.id %}
      <li class="breadcrumb-item"><a href="{{ url_for('projects.detail', pid=project.id) }}">{{ project.name }}</a></li>
      {% for p in PHASES %}{% if request.endpoint == p.endpoint %}<li class="breadcrumb-item active" aria-current="page">{{ p.label }}</li>{% endif %}{% endfor %}
    {% endif %}
    {% block crumb_tail %}{% endblock %}
  </ol></div>
</nav>
{% endblock %}
{% endif %}

<main class="site-main {% block main_class %}site-main--padded wrap{% endblock %}">
  {% block flashes %}{{ flashes() }}{% endblock %}
  {% block content %}{% endblock %}
</main>

<footer class="site-footer">
  <div class="wrap">
    <div class="row row-cols-1 row-cols-md-3 g-4">
      <div class="col">
        <img src="{{ url_for('static', filename='img/logo-unir-blanco.svg') }}" alt="UNIR - La Universidad en Internet">
        <p class="muted mt-3 mb-0">{{ APP_NAME }}: modelado SVR y kriging de variables geoespaciales con metodología CRISP-DM.</p>
      </div>
      <div class="col">
        <h2>Enlaces</h2>
        <ul class="list-unstyled mb-0">
          <li><a href="{{ url_for('projects.index') if current_user else url_for('auth.login') }}">{{ 'Proyectos' if current_user else 'Acceso administradores' }}</a></li>
          {% if current_user %}<li><a href="{{ url_for('auth.password') }}">Cambiar contraseña</a></li>{% endif %}
          <li><a href="https://colombia.unir.net/" target="_blank" rel="noopener">UNIR Colombia</a></li>
          <li><a href="https://www.highcharts.com/" target="_blank" rel="noopener">Highcharts</a></li>
        </ul>
      </div>
      <div class="col">
        <h2>Créditos</h2>
        <p class="muted mb-2">Gráficos con Highcharts (licencia no comercial/académica; el uso comercial requiere licencia de Highsoft).</p>
        <p class="muted mb-0">Mapas: Google Maps. Datos: Landsat.</p>
      </div>
    </div>
    <div class="footer-bottom">
      <div class="footer-social">
        {% for ico, nom in [('facebook-f','Facebook'),('x-twitter','X'),('instagram','Instagram'),('linkedin-in','LinkedIn'),('youtube','YouTube')] %}
        <a href="https://colombia.unir.net/" target="_blank" rel="noopener" aria-label="{{ nom }}"><i class="fa-brands fa-{{ ico }}"></i></a>
        {% endfor %}
      </div>
      <div class="muted">© UNIR - Universidad Internacional de La Rioja</div>
    </div>
  </div>
</footer>

<script>
  window.APP = {{ {'csrf': csrf_token(), 'pid': (project.id if (project is defined and project) else None), 'mapsKey': GOOGLE_MAPS_API_KEY}|tojson }};
</script>
<script src="https://code.highcharts.com/highcharts.js"></script>
<script src="https://code.highcharts.com/highcharts-more.js"></script>
<script src="https://code.highcharts.com/modules/heatmap.js"></script>
<script src="https://code.highcharts.com/modules/exporting.js"></script>
<script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/js/bootstrap.bundle.min.js"></script>
<script src="{{ url_for('static', filename='js/common.js') }}"></script>
<script src="{{ url_for('static', filename='js/charts.js') }}"></script>
<script src="{{ url_for('static', filename='js/maps.js') }}"></script>
{% block scripts %}{% endblock %}
</body>
</html>
```
Notas: el `{% from ... import flashes %}` va dentro de `<body>` pero es válido; si Jinja se queja por el orden, moverlo a la primera línea del archivo. Las plantillas hijas que ya tienen su propio `h1` no cambian. Añadir `{% block crumb_tail %}<li class="breadcrumb-item active">Nuevo proyecto</li>{% endblock %}` en `projects/form.html` (solo si no hay `project`) y `<li class="breadcrumb-item active">Cambiar contraseña</li>` en `auth/password.html`.

### 3.2 `_macros.html`
Añadir al principio (los demás macros, incluido `stepper`, NO cambian: el estilo va en CSS §2.7):
```html
{% macro flashes() -%}
{% with messages = get_flashed_messages(with_categories=true) %}{% for cat, msg in messages %}
<div class="alert alert-{{ 'danger' if cat in ('danger','error') else ('success' if cat == 'success' else ('warning' if cat == 'warning' else 'info')) }} alert-dismissible fade show" role="alert">{{ msg }}<button type="button" class="btn-close" data-bs-dismiss="alert" aria-label="Cerrar"></button></div>
{% endfor %}{% endwith %}
{%- endmacro %}
```
Los avisos antes estaban en `base.html`; ahora los pinta `{% block flashes %}`.

### 3.3 `auth/login.html` (reemplazar; contexto `next`, `error`, `email`)
```html
{% extends "base.html" %}
{% from "_macros.html" import flashes %}
{% block title %}Entrar · {{ APP_NAME }}{% endblock %}
{% block main_class %}{% endblock %}
{% block flashes %}{% endblock %}
{% block content %}
<section class="auth-split">
  <div class="auth-hero"><div>
    <p class="eyebrow">Plataforma geoespacial CRISP-DM</p>
    <h1>Modele, evalúe y publique mapas de su territorio</h1>
    <p class="lead">Del dato satelital al mapa de kriging, con trazabilidad en cada fase.</p>
  </div></div>
  <div class="auth-panel"><div class="auth-card">
    <h2>Acceso de administradores</h2>
    {{ flashes() }}
    {% if error %}<div class="alert alert-danger" role="alert">{{ error }}</div>{% endif %}
    <form method="post" action="{{ url_for('auth.login_post') }}" novalidate>
      <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
      <input type="hidden" name="next" value="{{ next }}">
      <div class="mb-3"><label class="form-label" for="email">Correo electrónico</label>
        <input class="form-control" type="email" id="email" name="email" value="{{ email }}" autocomplete="username" required autofocus></div>
      <div class="mb-4"><label class="form-label" for="password">Contraseña</label>
        <input class="form-control" type="password" id="password" name="password" autocomplete="current-password" required></div>
      <button class="btn btn-primary btn-lg w-100" type="submit">Entrar</button>
    </form>
  </div></div>
</section>
{% endblock %}
```
No debe aparecer la palabra "Google" ni "dev-login" en esta plantilla.

### 3.4 `auth/password.html` (nuevo; extiende base, usa `error`)
Dentro de `content`: `<div class="row justify-content-center"><div class="col-md-6 col-lg-4"><div class="card app-card"><div class="card-header">Cambiar contraseña</div><div class="card-body">` + alerta `error` si existe + formulario `POST` a `url_for('auth.password')` con `csrf_token` y tres campos `current` (autocomplete `current-password`), `new` y `repeat` (autocomplete `new-password`, `minlength=10`), texto de ayuda "Mínimo 10 caracteres. Al cambiarla se cierran las demás sesiones." y botón `btn btn-primary`.

### 3.5 `projects/index.html` (hero + tarjetas)
`{% block main_class %}{% endblock %}`, `{% block flashes %}{% endblock %}`. Contenido:
```html
<section class="hero"><div class="wrap">
  <p class="eyebrow">Plataforma geoespacial CRISP-DM</p>
  <h1>Proyectos de modelado geoespacial</h1>
  <p class="lead">Seis fases, del entendimiento del negocio al mapa publicado.</p>
  <a class="btn btn-cta btn-lg mt-2" href="{{ url_for('projects.create') }}"><i class="fa-solid fa-plus me-1"></i>Nuevo proyecto</a>
</div></section>
<section class="section section--alt"><div class="wrap">
  {{ flashes() }}
  (aquí la fila de "Mostrar/Ocultar archivados" y la rejilla de tarjetas EXISTENTES; la tarjeta usa class="card app-card project-card h-100"; el h1 de la página se elimina porque el hero ya lo tiene)
</div></section>
```
Importar `flashes` en la línea `{% from "_macros.html" import form_csrf, flashes %}`.

### 3.6 `public/map.html` (cabecera/pie simplificados; el mapa no cambia)
En `<head>`: mismos `<link>` de fuentes/Bootstrap/FA/app.css y favicon que `base.html`. Sustituir el `<header>` por:
```html
<header class="public-header">
  <a href="{{ url_for('projects.index') }}"><img src="{{ url_for('static', filename='img/logo-unir-blanco.svg') }}" alt="UNIR - La Universidad en Internet"></a>
  <span class="title text-truncate">{{ dep.title }}</span>
</header>
```
y antes de los `<script>`, tras `</aside>`: `<footer class="public-footer"><span>© UNIR - Universidad Internacional de La Rioja</span><span>· {{ APP_NAME }}</span></footer>`. Las demás partes del mapa, panel, leyenda y scripts quedan idénticos. Botón KMZ: `btn btn-sm btn-primary`.

### 3.7 `error.html`
Cambiar el `h1` a `class="display-4 fw-bold"` sin `text-dark`, el botón a `btn btn-primary` y envolver en `<div class="text-center py-5">` (ya está). Nada más.

### 3.8 Recursos estáticos
```
cp docs/referencia/logo-unir.svg        app_web/app/static/img/logo-unir.svg
cp docs/referencia/logo-unir-blanco.svg app_web/app/static/img/logo-unir-blanco.svg
rm app_web/app/static/img/logo.svg
```
Crear `app_web/app/static/img/favicon.svg`:
`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="8" fill="#0098CD"/><text x="32" y="47" text-anchor="middle" font-family="Arial,Helvetica,sans-serif" font-weight="700" font-size="46" fill="#fff">u</text></svg>`
`app/phases.py`: añadir a cada dict `"short"`: negocio→"Negocio", datos→"Datos", preparacion→"Preparación", modelado→"Modelado", evaluacion→"Evaluación", despliegue→"Despliegue".

### 3.9 Otros reemplazos de clases en plantillas existentes (búsqueda y reemplazo exacto)
En `projects/index.html`, `fase1_negocio.html` y demás: `text-dark` en enlaces de tarjeta se elimina; `btn-unir` se deja (alias de primary). No tocar nada más de las fases 2-6.

---
## 4. HIGHCHARTS (`app/static/js/charts.js`)
Reemplazar SOLO el bloque `if (window.Highcharts) { Highcharts.setOptions({...}); }` (líneas 5-11) por:
```js
if (window.Highcharts) {
  const AX = { labels: { style: { color: "#606060", fontSize: "12px" } }, title: { style: { color: "#1F1F1F", fontWeight: "600" } },
               lineColor: "#D3D3D3", tickColor: "#D3D3D3", gridLineColor: "#E9E9E9" };
  Highcharts.setOptions({
    colors: ["#0098CD", "#EE6946", "#48B283", "#1868AF", "#B6A760", "#121212", "#606060", "#7FCBE6"],
    credits: { enabled: false },
    chart: { backgroundColor: "transparent", style: { fontFamily: '"Plus Jakarta Sans", Arial, sans-serif' } },
    title: { style: { color: "#121212", fontWeight: "700", fontSize: "16px" } },
    subtitle: { style: { color: "#606060" } },
    xAxis: AX, yAxis: AX,
    legend: { itemStyle: { color: "#1F1F1F", fontWeight: "600" }, itemHoverStyle: { color: "#006C8F" } },
    tooltip: { backgroundColor: "#FFFFFF", borderColor: "#D3D3D3", style: { color: "#1F1F1F" } },
  });
}
```
En el resto del archivo: reemplazar el literal `"#1a1a1a"` por `"#121212"` y `"#6b7280"` por `"#606060"`. NO tocar `colorAxis.stops` del mapa de calor de correlación ni nada de `app/geo/colors.py`, `maps.js` ni la leyenda del kriging. `common.js` no cambia.

---
## 5. ORDEN DE IMPLEMENTACIÓN (ejecutar `cd app_web && python3 -m pytest -q` tras los pasos 7 y 10)
1. `requirements.txt`, `.env.example`, `config.py` (§1.1-1.2). `pip install "PyJWT>=2.8,<3"`.
2. `models.py` (§1.3).
3. `auth_jwt.py` completo (§1.4-1.6).
4. `extensions.py`, `security.py` (§1.8-1.9).
5. `__init__.py` (§1.7), `phases.py` (`short`).
6. `blueprints/auth.py`, `api.py`, `cli.py` (§1.10-1.12) y reemplazos de `session.get` (§1.13).
7. Recursos y plantillas: §3.8, CSS §2, `base.html`, macros, login, password, index, map, error (§3). Borrar `dev_login.html`. Ejecutar pytest: las pruebas de rutas aún fallarán hasta adaptar fixtures (paso 8).
8. `charts.js` (§4).
9. Pruebas (§6): `conftest.py`, `test_routes.py`, `test_auth_jwt.py`, `test_pages_smoke.py`.
10. README: sección "Crear administrador" (`flask --app wsgi crear-admin --email ...`, variables de §1.1, copia de `instance/app.db` antes de actualizar, HTTPS obligatorio en producción con `COOKIE_SECURE=true`); `ARQUITECTURA.md`: secciones de autenticación, modelo de datos y estilos con resumen de este documento.
11. Verificaciones: grep de §1.13, `pytest -q` (≥100 pruebas, sin avisos nuevos de PyJWT), arranque manual con `DEBUG=true`, `ADMIN_EMAIL`/`ADMIN_PASSWORD` y capturas del plan §10 (1440×900 y 390×844) en `docs/capturas_sprint2/`.

---
## 6. PRUEBAS

### 6.1 `tests/conftest.py` (añadir; conservar lo existente)
```python
import jwt
from app import create_app
from app.config import TestConfig
from app.extensions import db
from app.models import User
from app.auth_jwt import hash_password

ADMIN_EMAIL, ADMIN_PASSWORD = "admin@test.com", "ClaveSegura#2025"

@pytest.fixture
def app(tmp_path):
    application = create_app(TestConfig, instance_path=tmp_path / "instance")
    yield application
    with application.app_context():
        db.session.remove()

@pytest.fixture
def make_user(app):
    def _make(email=ADMIN_EMAIL, password=ADMIN_PASSWORD, role="admin", active=True, name="Admin Prueba"):
        with app.app_context():
            u = User(email=email, name=name, role=role, is_active=active, password_hash=hash_password(password))
            db.session.add(u); db.session.commit()
            return u.id
    return _make

def login(client, email=ADMIN_EMAIL, password=ADMIN_PASSWORD, next_url=None, **kw):
    """GET /auth/login (crea el CSRF anónimo) + POST. Devuelve la respuesta del POST."""
    client.get("/auth/login")
    with client.session_transaction() as s:
        anon = s["csrf"]
    data = {"email": email, "password": password, "csrf_token": anon}
    if next_url: data["next"] = next_url
    return client.post("/auth/login", data=data, **kw)

def claims_of(client):
    app = client.application
    tok = client.get_cookie("access_token").value
    return jwt.decode(tok, app.config["JWT_SECRET"], algorithms=["HS256"], issuer=app.config["JWT_ISSUER"])

@pytest.fixture
def admin(app, make_user):
    make_user()
    client = app.test_client()
    assert login(client).status_code == 302
    client.claims = claims_of(client)
    client.csrf = client.claims["csrf"]
    return client
```
### 6.2 Adaptación de `tests/test_routes.py`
Borrar las fixtures locales `app` y `admin`; importar de conftest: `from conftest import ADMIN_EMAIL, login` solo si hace falta. `_csrf(client, data=None)` → `data["csrf_token"] = client.csrf`. Reemplazar `_csrf({...})` por `_csrf(admin, {...})` y `headers={"X-CSRF-Token": "t"}` por `headers={"X-CSRF-Token": admin.csrf}` (en `test_end_to_end_flow` y demás). Cambios de pruebas:
- `test_non_admin_gets_403`: `make_user("viewer@test.com", role="viewer")`, `login(client, "viewer@test.com")` → 302; `client.get("/")` → 403.
- Sustituir `test_dev_login_404_when_debug_false` y `test_dev_login_works_in_debug` por `test_dev_login_removed` (GET a `/auth/dev-login`, `/auth/google`, `/auth/callback` → 404) y `test_login_page_renders` (GET `/auth/login` → 200, contiene `type="password"`, no contiene `Entrar con Google`).
- `test_csrf_required_on_post` sin cambios (admin POST sin token → 400).
- `test_anonymous_redirected_to_login`, `test_api_anonymous_gets_401`, `test_public_404_for_unknown_slug` sin cambios.

### 6.3 `tests/test_auth_jwt.py` (nuevo; helper `forge(app, **over)` que codifica un JWT válido con `jwt.encode` y permite pisar/quitar claims)
| Prueba | Aserciones clave |
|---|---|
| `test_login_ok` | POST login → 302 a `/`; cabecera `Set-Cookie` contiene `access_token`, `HttpOnly`, `SameSite=Lax`; claims: `sub`, `role=="admin"`, `jti`, `exp-iat==28800`, `csrf`, `ver==0`, `iss`. |
| `test_login_fail_generic` | clave errónea y correo inexistente → 401, ambos con "Correo o contraseña incorrectos", sin cookie. |
| `test_inactive_user` | usuario `active=False` con clave correcta → 401. |
| `test_next_safe` | `next=//evil.com`, `https://evil.com`, `/\evil.com` → `Location == "/"`; `next=/projects/new` → ese valor. |
| `test_expired_token` | `exp` pasado como cookie → GET `/` 302 a login; GET `/api/jobs/1` → 401 JSON. |
| `test_tampered_tokens` | firma con otra clave, payload modificado, `alg:none` (`jwt.encode(..., algorithm="none")` con clave None) y HS512 → GET `/` 302 (anónimo). |
| `test_missing_required_claims` | sin `jti`, y sin `exp` → anónimo. |
| `test_logout_revokes` | tras POST `/auth/logout` con CSRF: 302 a login y cookie borrada; reinyectar el token en cookie → 302; como Bearer en `/api/jobs/1` → 401. |
| `test_password_change` | POST `/auth/password` con clave actual errónea → 400; correcta → 302, `token_version==1`; token viejo da 401 en API, cookie nueva funciona; clave de 5 caracteres → 400. |
| `test_csrf_rules` | POST autenticado sin token → 400; con `csrf` de otro JWT → 400; con `X-CSRF-Token` correcto → no 400; POST `/auth/login` sin CSRF → 400. |
| `test_bearer_api` | `POST /api/auth/token` JSON correcto → 200 con `access_token`, `token_type=="Bearer"`; sin `Content-Type: json` → 415; con ese token en cliente nuevo (sin cookie) `GET /api/jobs/1` → 404 (no 401); `POST /projects/new` con Bearer sin CSRF → 302; Bearer inválido + cookie válida → 401. |
| `test_rate_limit` | 5 POST fallidos → 6.º con clave correcta → 429 y texto "Demasiados intentos"; otro correo no bloqueado; otra IP (`environ_overrides={"REMOTE_ADDR":"10.0.0.9"}`) no bloqueada; envejecer `LoginAttempt.created_at` 20 min → permite; login ok limpia contador; también 429 en `/api/auth/token`. |
| `test_cli_crear_admin` | `app.test_cli_runner().invoke(args=["crear-admin","--email","a@b.co","--password","x"*12])` → exit 0 y usuario con hash; `--password` corta → exit ≠ 0; repetir actualiza el hash y sube `token_version`. |
| `test_seed_admin` | `create_app` con `ADMIN_EMAIL/ADMIN_PASSWORD` y BD vacía → usuario existe y puede entrar; con otro usuario con `password_hash` previo no se crea. |
| `test_schema_migration` | BD SQLite creada con `sqlite3` con la tabla `user` antigua (id, email, name, picture, last_login, created_at) y una fila; `create_app({... "DATABASE_URL": f"sqlite:///{ruta}"})` → columnas nuevas presentes (`PRAGMA table_info`) y la fila intacta (`is_active==1`, `role=="admin"`, `password_hash IS NULL`). |
| `test_secret_validation` | config `{"DEBUG":False,"TESTING":False,"SECRET_KEY":"x"*40,"JWT_SECRET":"corto"}` → `RuntimeError`; con `"x"*40` → arranca. |
| `test_session_clean` | tras login, `client.session_transaction()` no contiene `user_email`. |

### 6.4 `tests/test_pages_smoke.py` (nuevo)
- Fixture que como `admin` crea un proyecto (`POST /projects/new` con `_csrf`) y devuelve el cliente.
- Parametrizar como admin: `/`, `/projects/new`, `/projects/1`, `/projects/1/datos`, `/projects/1/preparacion`, `/projects/1/modelado`, `/projects/1/evaluacion`, `/projects/1/despliegue`, `/auth/password` → 200; `/no-existe` → 404. Cada HTML 200 cumple `re.search(r"logo-unir(-blanco)?\.svg", html)`, contiene `Plus+Jakarta+Sans`, y NO contiene `logo.svg"` ni `dev-login`.
- Sin sesión: `/auth/login` → 200 y sin `Entrar con Google`; `/` → 302; un `/p/<slug>` publicado (crear `Deployment` publicado con la BD directamente o reutilizar el flujo del e2e si es costoso: en ese caso omitir y dejar solo `/p/no-existe` → 404) → 200 sin cookie.

### 6.5 Criterio final
`cd app_web && python3 -m pytest -q` verde, ≥100 pruebas, y `grep -rniE "authlib|oauth|dev_login|dev-login|ADMIN_EMAILS|DEV_LOGIN|session\.get\(.user_email" app` vacío. Mapa de kriging, `colors.py` y rutas `/p/<slug>` sin cambios funcionales.
