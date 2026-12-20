"""PostgreSQL: una base de datos por satélite (PG_DB_LANDSAT, PG_DB_MODIS), como en el artículo («two databases,
one per each image source»). Cada base tiene:
  conjunto      un registro por conjunto compuesto, con los conteos de la Tabla 1 del artículo
  reflectancia  reflectancia de los puntos válidos de la malla uniforme (450 m): banda, coordenadas y fecha
  vistas        reflectancia_mensual y reflectancia_anual
La conexión se toma de .env (PG_*), sin valores inventados.
"""
from __future__ import annotations

import functools
import json

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

PG_KEYS = ("PG_HOST", "PG_PORT", "PG_USER", "PG_PASSWORD", "PG_ADMIN_DB", "PG_DB_LANDSAT", "PG_DB_MODIS")
SATELLITE_DB_KEY = {"landsat7": "PG_DB_LANDSAT", "modis": "PG_DB_MODIS"}
BANDS = [f"band{i}" for i in range(1, 8)]
COUNTS = ["imagenes", "datos_totales", "nubes_calientes", "nubes_frias", "ambiguos", "validos", "nulos"]


class PgError(RuntimeError):
    """Error de configuración o conexión con PostgreSQL (mensaje para el usuario)."""


class SaveCancelled(Exception):
    pass


def pg_config(config) -> dict:
    return {k: config.get(k) for k in PG_KEYS}


def missing(cfg: dict) -> list[str]:
    return [k for k in ("PG_HOST", "PG_USER") if not str(cfg.get(k) or "").strip()]


def db_name(cfg: dict, satellite: str) -> str:
    if satellite not in SATELLITE_DB_KEY:
        raise PgError(f"No hay base de datos definida para el satélite {satellite}")
    name = str(cfg.get(SATELLITE_DB_KEY[satellite]) or "").strip()
    if not name.replace("_", "").isalnum():
        raise PgError(f"Nombre de base de datos no válido: {name!r} (solo letras, números y _)")
    return name


def url(cfg: dict, database: str) -> URL:
    if missing(cfg):
        raise PgError("Configure la conexión a PostgreSQL en .env: " + ", ".join(missing(cfg)) +
                      " (y PG_PASSWORD si el servidor la pide)")
    return URL.create("postgresql+psycopg", username=cfg["PG_USER"], password=cfg.get("PG_PASSWORD") or None,
                      host=cfg["PG_HOST"], port=int(cfg.get("PG_PORT") or 5432), database=database)


@functools.lru_cache(maxsize=16)
def _engine_cached(u: str):
    return create_engine(u, future=True, pool_pre_ping=True, connect_args={"connect_timeout": 10})


def engine(cfg: dict, satellite: str):
    return _engine_cached(url(cfg, db_name(cfg, satellite)).render_as_string(hide_password=False))


_BAND_DDL = ", ".join(f"{b} DOUBLE PRECISION" for b in BANDS)
DDL = [
    f"""CREATE TABLE IF NOT EXISTS conjunto (
        id SERIAL PRIMARY KEY,
        proyecto_id INTEGER NOT NULL,
        nombre TEXT NOT NULL,
        producto TEXT NOT NULL,
        fecha_inicio DATE NOT NULL,
        fecha_fin DATE NOT NULL,
        escenas JSONB NOT NULL,
        resolucion_m DOUBLE PRECISION NOT NULL,
        {", ".join(f"{c} INTEGER NOT NULL DEFAULT 0" for c in COUNTS)},
        puntos_malla INTEGER, puntos_validos INTEGER, cobertura_pct DOUBLE PRECISION, validos_pct DOUBLE PRECISION,
        creado TIMESTAMP NOT NULL DEFAULT now(),
        CONSTRAINT uq_conjunto UNIQUE (proyecto_id, nombre))""",
    f"""CREATE TABLE IF NOT EXISTS reflectancia (
        id BIGSERIAL PRIMARY KEY,
        conjunto_id INTEGER NOT NULL REFERENCES conjunto(id) ON DELETE CASCADE,
        proyecto_id INTEGER NOT NULL,
        punto_id INTEGER NOT NULL,
        x_3857 DOUBLE PRECISION NOT NULL,
        y_3857 DOUBLE PRECISION NOT NULL,
        lon DOUBLE PRECISION,
        lat DOUBLE PRECISION,
        fecha DATE NOT NULL,
        escena TEXT NOT NULL,
        {_BAND_DDL},
        CONSTRAINT uq_reflectancia_punto UNIQUE (conjunto_id, punto_id))""",
    "CREATE INDEX IF NOT EXISTS ix_reflectancia_consulta ON reflectancia (proyecto_id, fecha)",
    "COMMENT ON TABLE reflectancia IS 'Reflectancia de los puntos válidos de la malla uniforme (módulo 2). "
    "Landsat 7: band1-5,7 reflectancia 0-1, band6 temperatura K. MODIS: sur_refl b01-b07 sin escalar (x10000).'",
]
_AVG = ", ".join(f"avg({b}) AS {b}" for b in BANDS)
VIEWS = [
    f"""CREATE OR REPLACE VIEW reflectancia_mensual AS
        SELECT proyecto_id, punto_id, x_3857, y_3857,
               CAST(EXTRACT(YEAR FROM fecha) AS INTEGER) AS anio, CAST(EXTRACT(MONTH FROM fecha) AS INTEGER) AS mes,
               count(*) AS n_datos, {_AVG}
        FROM reflectancia GROUP BY proyecto_id, punto_id, x_3857, y_3857, anio, mes""",
    f"""CREATE OR REPLACE VIEW reflectancia_anual AS
        SELECT proyecto_id, punto_id, x_3857, y_3857, CAST(EXTRACT(YEAR FROM fecha) AS INTEGER) AS anio,
               count(*) AS n_datos, {_AVG}
        FROM reflectancia GROUP BY proyecto_id, punto_id, x_3857, y_3857, anio""",
]


def _admin_engine(cfg: dict, **kw):
    return create_engine(url(cfg, cfg.get("PG_ADMIN_DB") or "postgres"), future=True,
                         connect_args={"connect_timeout": 10}, **kw)


def ensure_databases(cfg: dict, satellites=("landsat7", "modis")) -> dict:
    """Crea (si faltan) las bases por satélite, las tablas y las vistas. Idempotente."""
    out = {}
    admin = _admin_engine(cfg, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            for sat in satellites:
                name = db_name(cfg, sat)
                exists = conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}).scalar()
                if not exists:
                    conn.execute(text(f'CREATE DATABASE "{name}" ENCODING \'UTF8\' TEMPLATE template0'))
                out[sat] = {"database": name, "created": not exists}
    except PgError:
        raise
    except Exception as exc:
        raise PgError(f"No se pudo conectar o crear las bases en {cfg.get('PG_HOST')}:{cfg.get('PG_PORT')}: "
                      f"{_short(exc)}")
    finally:
        admin.dispose()
    for sat in satellites:
        with engine(cfg, sat).begin() as conn:
            for ddl in DDL + VIEWS:
                conn.execute(text(ddl))
    return out


def _existing_databases(cfg: dict) -> set:
    eng = _admin_engine(cfg)
    try:
        with eng.connect() as conn:
            return {r[0] for r in conn.execute(text("SELECT datname FROM pg_database"))}
    finally:
        eng.dispose()


def status(cfg: dict, project_id: int) -> dict:
    """Por satélite: existe, lista, conjuntos, filas, periodo y Tabla 1 acumulada. Nunca lanza."""
    if missing(cfg):
        return {"configured": False, "missing": missing(cfg)}
    res = {"configured": True, "host": f"{cfg.get('PG_HOST')}:{cfg.get('PG_PORT')}", "satellites": {}}
    try:
        existing = _existing_databases(cfg)
    except Exception as exc:
        res["error"] = _short(exc)
        existing = None
    for sat in SATELLITE_DB_KEY:
        info = {"database": cfg.get(SATELLITE_DB_KEY[sat])}
        res["satellites"][sat] = info
        if existing is None:
            info.update(ready=False, error=res["error"])
            continue
        if info["database"] not in existing:
            info.update(ready=False, exists=False)
            continue
        try:
            with engine(cfg, sat).connect() as conn:
                has = conn.execute(text("SELECT to_regclass('public.conjunto') IS NOT NULL "
                                        "AND to_regclass('public.reflectancia') IS NOT NULL")).scalar()
                info["ready"] = bool(has)
                if has:
                    row = conn.execute(text(
                        "SELECT count(*), min(fecha_inicio), max(fecha_fin), "
                        + ", ".join(f"coalesce(sum({c}),0)" for c in COUNTS)
                        + " FROM conjunto WHERE proyecto_id = :p"), {"p": project_id}).one()
                    info.update(sets=row[0], first=str(row[1] or ""), last=str(row[2] or ""),
                                tabla1={c: int(v) for c, v in zip(COUNTS, row[3:])})
                    info["rows"] = conn.execute(text("SELECT count(*) FROM reflectancia WHERE proyecto_id = :p"),
                                                {"p": project_id}).scalar()
        except Exception as exc:
            info["ready"] = False
            info["error"] = _short(exc)
    return res


def save_set(cfg: dict, satellite: str, meta: dict, rows_iter, should_cancel=lambda: False, batch: int = 5000) -> int:
    """Reemplaza el conjunto (proyecto, nombre) y sus filas en una sola transacción. Devuelve las filas escritas."""
    cols = ["conjunto_id", "proyecto_id", "punto_id", "x_3857", "y_3857", "lon", "lat", "fecha", "escena", *BANDS]
    ins = text(f"INSERT INTO reflectancia ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})")
    fields = ["proyecto_id", "nombre", "producto", "fecha_inicio", "fecha_fin", "escenas", "resolucion_m",
              *COUNTS, "puntos_malla", "puntos_validos", "cobertura_pct", "validos_pct"]
    written = 0
    with engine(cfg, satellite).begin() as conn:
        conn.execute(text("DELETE FROM conjunto WHERE proyecto_id = :p AND nombre = :n"),
                     {"p": meta["proyecto_id"], "n": meta["nombre"]})
        params = {k: meta[k] for k in fields}
        params["escenas"] = json.dumps(meta["escenas"])
        set_id = conn.execute(text(
            f"INSERT INTO conjunto ({', '.join(fields)}) VALUES "
            f"({', '.join(('CAST(:escenas AS JSONB)' if f == 'escenas' else ':' + f) for f in fields)}) RETURNING id"),
            params).scalar()
        chunk = []
        for row in rows_iter:
            row["conjunto_id"] = set_id
            chunk.append(row)
            if len(chunk) >= batch:
                if should_cancel():
                    raise SaveCancelled()          # la transacción se revierte: el conjunto anterior queda intacto
                conn.execute(ins, chunk)
                written += len(chunk)
                chunk = []
        if chunk:
            conn.execute(ins, chunk)
            written += len(chunk)
    return written


def list_sets(cfg: dict, project_id: int) -> list[dict]:
    """Conjuntos del proyecto en ambas bases (para la página). Ignora bases que no existen."""
    out = []
    if missing(cfg):
        return out
    for sat in SATELLITE_DB_KEY:
        try:
            with engine(cfg, sat).connect() as conn:
                rows = conn.execute(text(
                    "SELECT nombre, producto, fecha_inicio, fecha_fin, escenas, resolucion_m, "
                    + ", ".join(COUNTS) + ", puntos_malla, puntos_validos, cobertura_pct, validos_pct, creado "
                    "FROM conjunto WHERE proyecto_id = :p ORDER BY fecha_inicio DESC"), {"p": project_id}).mappings()
                for r in rows:
                    d = dict(r)
                    d["satellite"] = sat
                    for k in ("fecha_inicio", "fecha_fin"):
                        d[k] = str(d[k])
                    d["creado"] = str(d["creado"])[:16]
                    out.append(d)
        except Exception:
            continue
    return sorted(out, key=lambda d: d["fecha_inicio"], reverse=True)


def export_mean(cfg: dict, satellite: str, project_id: int, date_from: str | None, date_to: str | None) -> pd.DataFrame:
    """Promedio por punto de la malla en el periodo: x, y, band1..band7, n_datos (x/y en EPSG:3857)."""
    where = ["proyecto_id = :p"]
    params = {"p": project_id}
    if date_from:
        where.append("fecha >= :d0")
        params["d0"] = date_from
    if date_to:
        where.append("fecha <= :d1")
        params["d1"] = date_to
    sql = (f"SELECT punto_id, x_3857 AS x, y_3857 AS y, {_AVG}, count(*) AS n_datos "
           f"FROM reflectancia WHERE {' AND '.join(where)} GROUP BY punto_id, x_3857, y_3857 ORDER BY punto_id")
    with engine(cfg, satellite).connect() as conn:
        return pd.read_sql(text(sql), conn, params=params)


def _short(exc: Exception) -> str:
    msg = str(getattr(exc, "orig", None) or exc).strip().splitlines()
    return (msg[0] if msg else exc.__class__.__name__)[:300]
