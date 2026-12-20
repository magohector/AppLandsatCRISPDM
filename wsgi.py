"""Punto de entrada de producción: waitress-serve --listen=0.0.0.0:8000 wsgi:app (Windows)
o gunicorn -w 2 -b 0.0.0.0:8000 wsgi:app (Linux)."""
from app import create_app

app = create_app()
