"""Configuración desde variables de entorno y .env (python-dotenv)."""
from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[1]
load_dotenv(BASE_DIR / ".env")


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


class Config:
    DEBUG = _env_bool("DEBUG", False)
    TESTING = False
    SECRET_KEY = os.getenv("SECRET_KEY", "")
    JWT_SECRET = os.getenv("JWT_SECRET", "")
    JWT_EXPIRES_HOURS = _env_int("JWT_EXPIRES_HOURS", 8)
    JWT_ISSUER = os.getenv("JWT_ISSUER", "landsat-unir")
    COOKIE_SECURE = _env_bool("COOKIE_SECURE", not DEBUG)
    TRUST_PROXY = _env_bool("TRUST_PROXY", False)
    LOGIN_MAX_ATTEMPTS = _env_int("LOGIN_MAX_ATTEMPTS", 5)
    LOGIN_WINDOW_MIN = _env_int("LOGIN_WINDOW_MIN", 15)
    ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "").strip().lower()
    ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
    GOOGLE_MAPS_API_KEY = os.getenv("GOOGLE_MAPS_API_KEY", "")
    DATABASE_URL = os.getenv("DATABASE_URL", "")
    MAX_UPLOAD_MB = _env_int("MAX_UPLOAD_MB", 50)
    MAX_CSV_MB = _env_int("MAX_CSV_MB", 20)
    JOB_EXECUTOR = os.getenv("JOB_EXECUTOR", "process").strip().lower()
    JOB_WORKERS = _env_int("JOB_WORKERS", 2)
    APP_NAME = os.getenv("APP_NAME", "UNIR · Landsat CRISP-DM")
    APP_VERSION = "3.0.0"
    PUBLIC_PREDICT_PER_MIN = _env_int("PUBLIC_PREDICT_PER_MIN", 30)
    PUBLIC_SAMPLE_PER_MIN = _env_int("PUBLIC_SAMPLE_PER_MIN", 120)
    PUBLIC_BATCH_MAX_ROWS = _env_int("PUBLIC_BATCH_MAX_ROWS", 200)
    ADMIN_BATCH_MAX_ROWS = _env_int("ADMIN_BATCH_MAX_ROWS", 2000)
    PREDICT_CSV_MAX_KB = _env_int("PREDICT_CSV_MAX_KB", 1024)
    # Módulo 1: descarga de imágenes satelitales (sprint 6, docs/ARQUITECTURA_SPRINT6.md)
    SAT_DOWNLOAD_WORKERS = os.getenv("SAT_DOWNLOAD_WORKERS", "auto").strip().lower()  # "auto" o un entero
    SAT_MAX_WORKERS = _env_int("SAT_MAX_WORKERS", 4)          # tope del modo auto
    SAT_MIN_FREE_GB = float(os.getenv("SAT_MIN_FREE_GB", "2") or 2)
    SAT_MAX_SCENES = _env_int("SAT_MAX_SCENES", 200)          # escenas máximas por descarga
    SAT_HTTP_TIMEOUT = _env_int("SAT_HTTP_TIMEOUT", 120)
    SAT_DOWNLOAD_DIR = os.getenv("SAT_DOWNLOAD_DIR", "").strip()  # vacío: instance/projects/<id>/satellite
    PC_SUBSCRIPTION_KEY = os.getenv("PC_SUBSCRIPTION_KEY", "").strip()  # opcional (Planetary Computer)
    EARTHDATA_TOKEN = os.getenv("EARTHDATA_TOKEN", "").strip()          # NASA Earthdata (opcional)
    CDSE_USER = os.getenv("CDSE_USER", "").strip()                      # Copernicus Data Space (opcional)
    CDSE_PASSWORD = os.getenv("CDSE_PASSWORD", "")
    # Módulo 2: preprocesamiento y reflectancia en PostgreSQL (sprint 7, docs/ARQUITECTURA_SPRINT7.md)
    PG_HOST = os.getenv("PG_HOST", "localhost").strip()
    PG_PORT = _env_int("PG_PORT", 5432)
    PG_USER = os.getenv("PG_USER", "").strip()
    PG_PASSWORD = os.getenv("PG_PASSWORD", "")
    PG_ADMIN_DB = os.getenv("PG_ADMIN_DB", "postgres").strip()      # para CREATE DATABASE
    PG_DB_LANDSAT = os.getenv("PG_DB_LANDSAT", "landsat").strip()
    PG_DB_MODIS = os.getenv("PG_DB_MODIS", "modis").strip()
    RF_GRID_M = float(os.getenv("RF_GRID_M", "450"))    # malla uniforme del artículo (450 m)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)


class TestConfig(Config):
    TESTING = True
    DEBUG = True
    SECRET_KEY = "test-secret-key"
    JWT_SECRET = "x" * 40
    COOKIE_SECURE = False
    ADMIN_EMAIL = ""
    ADMIN_PASSWORD = ""
    GOOGLE_MAPS_API_KEY = ""
    DATABASE_URL = ""
    JOB_EXECUTOR = "thread"
    JOB_WORKERS = 2
    SAT_DOWNLOAD_WORKERS = "2"
    SAT_MIN_FREE_GB = 0.0
    SAT_DOWNLOAD_DIR = ""
    PC_SUBSCRIPTION_KEY = ""
    EARTHDATA_TOKEN = ""
    CDSE_USER = ""
    CDSE_PASSWORD = ""
    PG_USER = ""        # las pruebas de PostgreSQL usan PG_TEST_* (se omiten si no existen)
    PG_PASSWORD = ""
