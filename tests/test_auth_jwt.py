"""Autenticación JWT del sprint 2: login, revocación, CSRF, Bearer, límite de intentos, CLI y migración."""
import base64
import json
import sqlite3
import time
import uuid
from datetime import timedelta

import jwt
import pytest
from sqlalchemy import select, update

from app import create_app
from app.extensions import db
from app.models import LoginAttempt, User, utcnow

from conftest import ADMIN_EMAIL, ADMIN_PASSWORD, claims_of, login

NUEVA = "NuevaClave#2025"


def forge(app, **over):
    """Codifica un JWT válido de administrador; un valor None elimina ese claim."""
    now = int(time.time())
    claims = {"sub": ADMIN_EMAIL, "name": "Admin", "role": "admin", "jti": uuid.uuid4().hex,
              "iat": now, "nbf": now, "exp": now + 3600, "csrf": "csrf-forjado", "ver": 0,
              "iss": app.config["JWT_ISSUER"]}
    for k, v in over.items():
        if v is None:
            claims.pop(k, None)
        else:
            claims[k] = v
    return jwt.encode(claims, app.config["JWT_SECRET"], algorithm="HS256")


def _tamper_payload(tok: str) -> str:
    h, p, s = tok.split(".")
    data = json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
    data["sub"] = "otro@test.com"
    p2 = base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()
    return f"{h}.{p2}.{s}"


def _cookie_client(app, token):
    c = app.test_client()
    c.set_cookie("access_token", token)
    return c


def test_login_ok(app, make_user):
    make_user()
    client = app.test_client()
    resp = login(client)
    assert resp.status_code == 302
    assert resp.headers["Location"] == "/"
    set_cookie = resp.headers.get("Set-Cookie", "")
    assert "access_token=" in set_cookie and "HttpOnly" in set_cookie and "SameSite=Lax" in set_cookie
    c = claims_of(client)
    assert c["sub"] == ADMIN_EMAIL and c["role"] == "admin"
    assert c["jti"] and c["csrf"] and c["ver"] == 0 and c["iss"] == "landsat-unir"
    assert c["exp"] - c["iat"] == 28800


def test_login_fail_generic(app, make_user):
    make_user()
    client = app.test_client()
    r1 = login(client, password="incorrecta-1234")
    r2 = login(client, email="nadie@test.com")
    for r in (r1, r2):
        assert r.status_code == 401
        assert "Correo o contraseña incorrectos" in r.get_data(as_text=True)
        assert client.get_cookie("access_token") is None


def test_inactive_user(app, make_user):
    make_user(active=False)
    assert login(app.test_client()).status_code == 401


def test_next_safe(app, make_user):
    make_user()
    for bad in ("//evil.com", "https://evil.com", "/\\evil.com"):
        r = login(app.test_client(), next_url=bad)
        assert r.headers["Location"] == "/", bad
    assert login(app.test_client(), next_url="/projects/new").headers["Location"] == "/projects/new"


def test_expired_token(app, make_user):
    make_user()
    now = int(time.time())
    tok = forge(app, exp=now - 3600, iat=now - 7200, nbf=now - 7200)
    c = _cookie_client(app, tok)
    r = c.get("/")
    assert r.status_code == 302 and "/auth/login" in r.headers["Location"]
    r = c.get("/api/jobs/1")
    assert r.status_code == 401 and r.get_json()["ok"] is False


@pytest.mark.filterwarnings("ignore:The HMAC key is")
def test_tampered_tokens(app, make_user):
    make_user()
    valid = forge(app)
    other_key = jwt.encode({"sub": ADMIN_EMAIL, "role": "admin"}, "otra-clave-muy-distinta-0123456789abcdef",
                           algorithm="HS256")
    none_alg = jwt.encode(jwt.decode(valid, options={"verify_signature": False}), None, algorithm="none")
    hs512 = jwt.encode(jwt.decode(valid, options={"verify_signature": False}), app.config["JWT_SECRET"],
                       algorithm="HS512")
    for tok in (other_key, _tamper_payload(valid), none_alg, hs512):
        assert _cookie_client(app, tok).get("/").status_code == 302


def test_missing_required_claims(app, make_user):
    make_user()
    for tok in (forge(app, jti=None), forge(app, exp=None)):
        assert _cookie_client(app, tok).get("/").status_code == 302


def test_logout_revokes(app, make_user):
    make_user()
    client = app.test_client()
    login(client)
    csrf = claims_of(client)["csrf"]
    token = client.get_cookie("access_token").value
    r = client.post("/auth/logout", data={"csrf_token": csrf})
    assert r.status_code == 302 and "/auth/login" in r.headers["Location"]
    assert "access_token=;" in r.headers.get("Set-Cookie", "") or "Max-Age=0" in r.headers.get("Set-Cookie", "")
    assert _cookie_client(app, token).get("/").status_code == 302
    bearer = app.test_client().get("/api/jobs/1", headers={"Authorization": f"Bearer {token}"})
    assert bearer.status_code == 401


def test_password_change(app, make_user):
    make_user()
    client = app.test_client()
    login(client)
    old_token = client.get_cookie("access_token").value
    csrf = claims_of(client)["csrf"]
    r = client.post("/auth/password", data={"current": "mal-clave-0000", "new": NUEVA, "repeat": NUEVA,
                                            "csrf_token": csrf})
    assert r.status_code == 400
    r = client.post("/auth/password", data={"current": ADMIN_PASSWORD, "new": NUEVA, "repeat": NUEVA,
                                            "csrf_token": csrf})
    assert r.status_code == 302
    with app.app_context():
        user = db.session.execute(select(User).where(User.email == ADMIN_EMAIL)).scalars().first()
        assert user.token_version == 1
    assert _cookie_client(app, old_token).get("/api/jobs/1").status_code == 401
    assert client.get("/api/jobs/1").status_code == 404  # cookie nueva: autorizado (trabajo inexistente)
    csrf2 = claims_of(client)["csrf"]
    r = client.post("/auth/password", data={"current": NUEVA, "new": "corta", "repeat": "corta",
                                            "csrf_token": csrf2})
    assert r.status_code == 400


def test_csrf_rules(app, make_user):
    make_user()
    client = app.test_client()
    login(client)
    csrf = claims_of(client)["csrf"]
    assert client.post("/projects/new", data={"name": "Sin token"}).status_code == 400
    assert client.post("/projects/new", data={"name": "Otro", "csrf_token": "csrf-de-otro-jwt"}).status_code == 400
    r = client.post("/projects/new", data={"name": "Con cabecera"}, headers={"X-CSRF-Token": csrf})
    assert r.status_code != 400
    anon = app.test_client()
    anon.get("/auth/login")
    assert anon.post("/auth/login", data={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}).status_code == 400


def test_bearer_api(app, make_user):
    make_user()
    client = app.test_client()
    r = client.post("/api/auth/token", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    assert r.status_code == 200
    body = r.get_json()
    assert body["token_type"] == "Bearer" and body["access_token"]
    assert app.test_client().post("/api/auth/token", data="x", content_type="text/plain").status_code == 415

    bearer = {"Authorization": f"Bearer {body['access_token']}"}
    clean = app.test_client()
    assert clean.get("/api/jobs/1", headers=bearer).status_code == 404
    assert clean.post("/projects/new", data={"name": "Bearer P"}, headers=bearer).status_code == 302

    login(client)
    assert client.get("/api/jobs/1", headers={"Authorization": "Bearer invalido"}).status_code == 401


def test_rate_limit(app, make_user):
    make_user()
    make_user(email="otro@test.com")
    client = app.test_client()
    for _ in range(5):
        assert login(client, password="mal-clave-0000").status_code == 401
    r = login(client)
    assert r.status_code == 429 and "Demasiados intentos" in r.get_data(as_text=True)
    assert login(app.test_client(), email="otro@test.com").status_code == 302
    assert login(app.test_client(), environ_overrides={"REMOTE_ADDR": "10.0.0.9"}).status_code == 302

    with app.app_context():
        db.session.execute(update(LoginAttempt).values(created_at=utcnow() - timedelta(minutes=20)))
        db.session.commit()
    assert login(app.test_client()).status_code == 302

    api = app.test_client()
    for _ in range(5):
        api.post("/api/auth/token", json={"email": ADMIN_EMAIL, "password": "mal-clave-0000"})
    assert api.post("/api/auth/token", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}).status_code == 429


def test_cli_crear_admin(app):
    runner = app.test_cli_runner()
    res = runner.invoke(args=["crear-admin", "--email", "a@b.co", "--password", "x" * 12])
    assert res.exit_code == 0, res.output
    with app.app_context():
        user = db.session.execute(select(User).where(User.email == "a@b.co")).scalars().first()
        assert user.password_hash and user.role == "admin"
        primera_hash = user.password_hash
    assert runner.invoke(args=["crear-admin", "--email", "c@b.co", "--password", "corta"]).exit_code != 0
    res = runner.invoke(args=["crear-admin", "--email", "a@b.co", "--password", "y" * 12])
    assert res.exit_code == 0
    with app.app_context():
        user = db.session.execute(select(User).where(User.email == "a@b.co")).scalars().first()
        assert user.password_hash != primera_hash and user.token_version == 1


def test_seed_admin(tmp_path):
    cfg = {"TESTING": True, "DEBUG": True, "SECRET_KEY": "test-secret-key", "JWT_SECRET": "x" * 40,
           "COOKIE_SECURE": False, "DATABASE_URL": "", "JOB_EXECUTOR": "thread",
           "ADMIN_EMAIL": "semilla@test.com", "ADMIN_PASSWORD": "SemillaClave#2025"}
    inst = tmp_path / "semilla"
    app = create_app(cfg, instance_path=inst)
    assert login(app.test_client(), "semilla@test.com", "SemillaClave#2025").status_code == 302
    cfg2 = dict(cfg, ADMIN_EMAIL="otro@test.com")
    app2 = create_app(cfg2, instance_path=inst)
    with app2.app_context():
        assert db.session.execute(select(User).where(User.email == "otro@test.com")).first() is None


def test_schema_migration(tmp_path):
    ruta = tmp_path / "vieja.db"
    con = sqlite3.connect(ruta)
    con.execute("CREATE TABLE user (id INTEGER PRIMARY KEY, email VARCHAR(255) NOT NULL UNIQUE, name VARCHAR(255), "
                "picture VARCHAR(500), last_login DATETIME, created_at DATETIME NOT NULL)")
    con.execute("INSERT INTO user (email, name, created_at) VALUES ('viejo@unir.net', 'Viejo', '2025-01-01 00:00:00')")
    con.commit()
    con.close()
    create_app({"TESTING": True, "DEBUG": True, "SECRET_KEY": "test-secret-key", "JWT_SECRET": "x" * 40,
                "DATABASE_URL": f"sqlite:///{ruta.as_posix()}", "JOB_EXECUTOR": "thread"},
               instance_path=tmp_path / "inst")
    con = sqlite3.connect(ruta)
    cols = {r[1] for r in con.execute('PRAGMA table_info("user")')}
    assert {"password_hash", "role", "is_active", "token_version"} <= cols
    email, active, role, pw_hash = con.execute('SELECT email, is_active, role, password_hash FROM "user"').fetchone()
    con.close()
    assert email == "viejo@unir.net" and active == 1 and role == "admin" and pw_hash is None


def test_secret_validation(tmp_path):
    base = {"DEBUG": False, "TESTING": False, "SECRET_KEY": "x" * 40, "DATABASE_URL": "", "JOB_EXECUTOR": "thread"}
    with pytest.raises(RuntimeError):
        create_app(dict(base, JWT_SECRET="corto"), instance_path=tmp_path / "a")
    create_app(dict(base, JWT_SECRET="x" * 40), instance_path=tmp_path / "b")


def test_session_clean(app, make_user):
    make_user()
    client = app.test_client()
    login(client)
    with client.session_transaction() as s:
        assert "user_email" not in s
