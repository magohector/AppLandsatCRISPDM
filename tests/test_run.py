"""run.py no arranca un segundo servidor en un puerto ocupado."""
import runpy
import socket
from pathlib import Path

import pytest

import app as app_pkg

RUN = str(Path(__file__).resolve().parents[1] / "run.py")


@pytest.fixture
def ocupado():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        yield s.getsockname()[1]


def test_puerto_ocupado_termina_con_aviso(ocupado):
    with pytest.raises(SystemExit, match="Ya hay un servidor"):
        runpy.run_path(RUN)["exigir_puerto_libre"](port=ocupado)


def test_puerto_libre_continua():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        libre = s.getsockname()[1]
    runpy.run_path(RUN)["exigir_puerto_libre"](port=libre)


def test_con_puerto_ocupado_no_crea_la_app(monkeypatch):
    """create_app() marcaría como error los trabajos del servidor que sigue abierto."""
    creada = []
    monkeypatch.setattr(app_pkg, "create_app", lambda *a, **k: creada.append(1))
    monkeypatch.setattr(socket.socket, "connect_ex", lambda self, addr: 0)
    with pytest.raises(SystemExit):
        runpy.run_path(RUN, run_name="__main__")
    assert not creada


def test_paginas_reciben_la_clave_del_mapa(app):
    app.config["GOOGLE_MAPS_API_KEY"] = "clave-de-prueba"
    assert '"mapsKey": "clave-de-prueba"' in app.test_client().get("/auth/login").get_data(as_text=True)
