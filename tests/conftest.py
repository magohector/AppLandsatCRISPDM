"""Fixtures compartidas. Datos de prueba: carpeta hermana 'Conferencia UDENAR' o variable LANDSAT_TEST_DATA."""
from __future__ import annotations

from pathlib import Path

import jwt
import pandas as pd
import pytest

from app import create_app
from app.auth_jwt import hash_password
from app.config import TestConfig
from app.extensions import db
from app.geo.shapes import dissolve_to_polygon, read_shape_files
from app.models import User

ADMIN_EMAIL, ADMIN_PASSWORD = "admin@test.com", "ClaveSegura#2025"

ROOT = (lambda r: next((p for p in (Path(__import__("os").environ.get("LANDSAT_TEST_DATA", "")), r / "Conferencia UDENAR", r / "insumos") if str(p) and (p / "Datasets").exists()), r / "insumos"))(Path(__file__).resolve().parents[2])


def _drop_unnamed(df: pd.DataFrame) -> pd.DataFrame:
    return df.loc[:, ~df.columns.astype(str).str.startswith("Unnamed")]


@pytest.fixture(scope="session")
def landsat_df() -> pd.DataFrame:
    return _drop_unnamed(pd.read_csv(ROOT / "Datasets" / "landsat_model.csv"))


@pytest.fixture(scope="session")
def narino_poly():
    gdf = read_shape_files(ROOT / "narino" / "narino_3857.shp")
    return dissolve_to_polygon(gdf)


@pytest.fixture(scope="session")
def narino_bbox(narino_poly):
    return narino_poly.bounds


@pytest.fixture(scope="session")
def grid_df() -> pd.DataFrame:
    return _drop_unnamed(pd.read_csv(ROOT / "narino" / "gridNarinio.csv"))


# ---------------------------------------------------------------- autenticación JWT (sprint 2)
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
            db.session.add(u)
            db.session.commit()
            return u.id
    return _make


def login(client, email=ADMIN_EMAIL, password=ADMIN_PASSWORD, next_url=None, **kw):
    """GET /auth/login (crea el CSRF anónimo) + POST. Devuelve la respuesta del POST."""
    client.get("/auth/login")
    with client.session_transaction() as s:
        anon = s["csrf"]
    data = {"email": email, "password": password, "csrf_token": anon}
    if next_url:
        data["next"] = next_url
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


# ---------------------------------------------------------------- fixtures de alcance módulo (sprint 3)
# Crear la app y el kriging es costoso: se comparten entre las pruebas de un mismo módulo.
@pytest.fixture(scope="module")
def module_app(tmp_path_factory):
    application = create_app(TestConfig, instance_path=tmp_path_factory.mktemp("inst") / "instance")
    with application.app_context():
        if db.session.get(User, 1) is None:
            db.session.add(User(email=ADMIN_EMAIL, name="Admin Prueba", role="admin", is_active=True,
                                password_hash=hash_password(ADMIN_PASSWORD)))
            db.session.commit()
    yield application
    with application.app_context():
        db.session.remove()


@pytest.fixture(scope="module")
def module_admin(module_app):
    client = module_app.test_client()
    assert login(client).status_code == 302
    client.claims = claims_of(client)
    client.csrf = client.claims["csrf"]
    return client
