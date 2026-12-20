"""Humo de páginas tras el rediseño institucional: 200 en cada vista, logo oficial, tipografía y sin residuos."""
import re

import pytest

from conftest import login

PAGINAS_ADMIN = ["/", "/projects/new", "/projects/1", "/projects/1/datos", "/projects/1/preparacion",
                 "/projects/1/modelado", "/projects/1/evaluacion", "/projects/1/despliegue", "/auth/password"]


@pytest.fixture
def admin_con_proyecto(admin):
    admin.post("/projects/new", data={"name": "Humo", "target_name": "value", "units": "u",
                                      "csrf_token": admin.csrf})
    return admin


@pytest.mark.parametrize("ruta", PAGINAS_ADMIN)
def test_pagina_admin_200_y_marca(admin_con_proyecto, ruta):
    resp = admin_con_proyecto.get(ruta)
    assert resp.status_code == 200, ruta
    html = resp.get_data(as_text=True)
    assert re.search(r"logo-unir(-blanco)?\.svg", html), ruta
    assert "vendor/fonts/fonts.css" in html, ruta
    assert 'logo.svg"' not in html and "dev-login" not in html, ruta


def test_admin_404_en_ruta_inexistente(admin_con_proyecto):
    assert admin_con_proyecto.get("/no-existe").status_code == 404


def test_anonimo_login_sin_google(app):
    client = app.test_client()
    resp = client.get("/auth/login")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "Entrar con Google" not in html
    assert re.search(r"logo-unir(-blanco)?\.svg", html)
    assert client.get("/").status_code == 302
    assert client.get("/p/no-existe").status_code == 404


def test_login_redirige_si_ya_hay_sesion(admin):
    resp = admin.get("/auth/login")
    assert resp.status_code == 302


def test_login_con_formulario_correo_y_contrasena(app, make_user):
    make_user()
    client = app.test_client()
    assert login(client).status_code == 302
    assert client.get("/").status_code == 200
