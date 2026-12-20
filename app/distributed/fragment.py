"""Agregación fragmentada en PostgreSQL (TFM §4.1.3, Ec. 25-30).

  Ec. 25  R1 = γ_pk, avg(x1)..avg(xn) (A)                A = reflectancia, pk = (latitud, longitud)
  Ec. 26  R2 = π*(B)                                       B = irradiance_grid_450 (aquí: irradiancia_grid_450)
  Ec. 27  R3 = R1 ⋈ R2
  Ec. 28  m = n / core;  R(k,m) = γ_pk, Σx1..Σxn, count(*) (partición k de A, de tamaño m)
  Ec. 29  R0 = ∪ALL R(i,j),  i = k·m,  j = i + t  (t = m, o lo que reste hasta n)
  Ec. 30  R1 = γ_pk, Σxi / Σcount (R0)

Cada partición se materializa en una tabla concreta con su propia conexión, es decir, en un proceso (backend)
distinto de PostgreSQL, y las particiones se lanzan en paralelo. Las tablas intermedias viven en un esquema
temporal dp_<corrida> que se borra al terminar; el resultado (R3) queda en dataset_r3.

pk: (x_3857, y_3857) del centro de la celda de 450 m. En el dataset de salida se nombran `latitude` y `longitude`
igual que en landsat_model.csv, donde `latitude` guarda la x (EPSG:3857) y `longitude` la y.
"""
from __future__ import annotations

import math
import os
import statistics
import time
from concurrent.futures import ThreadPoolExecutor

from app.reflectance.pgstore import BANDS, PgError, _short, db_name, missing

PK = ("x_3857", "y_3857")
SETTINGS = ("server_version", "max_connections", "superuser_reserved_connections", "reserved_connections",
            "max_worker_processes", "max_parallel_workers", "max_parallel_workers_per_gather", "work_mem",
            "shared_buffers", "effective_cache_size", "maintenance_work_mem")

_B = ", ".join(f"{b} DOUBLE PRECISION" for b in BANDS)
DDL = [
    """CREATE TABLE IF NOT EXISTS irradiancia_grid_450 (
        id BIGSERIAL PRIMARY KEY,
        proyecto_id INTEGER NOT NULL,
        x_3857 DOUBLE PRECISION NOT NULL,
        y_3857 DOUBLE PRECISION NOT NULL,
        value DOUBLE PRECISION NOT NULL,
        sintetico BOOLEAN NOT NULL DEFAULT TRUE,
        semilla INTEGER,
        creado TIMESTAMP NOT NULL DEFAULT now(),
        CONSTRAINT uq_irradiancia_punto UNIQUE (proyecto_id, x_3857, y_3857))""",
    "COMMENT ON TABLE irradiancia_grid_450 IS 'B de la Ec. 26: irradiancia por estación sobre la malla de 450 m. "
    "sintetico = TRUE: valores generados con la distribución de value de landsat_model.csv (no son medidas).'",
    """CREATE TABLE IF NOT EXISTS corrida_distribuida (
        id SERIAL PRIMARY KEY,
        proyecto_id INTEGER NOT NULL,
        fecha_desde DATE, fecha_hasta DATE,
        estado TEXT NOT NULL DEFAULT 'en curso',
        n BIGINT, procesos INTEGER, m BIGINT, particiones INTEGER,
        t_preparacion DOUBLE PRECISION, t_particiones DOUBLE PRECISION, t_union DOUBLE PRECISION,
        t_final DOUBLE PRECISION, t_distribuido DOUBLE PRECISION, t_secuencial DOUBLE PRECISION,
        t_join DOUBLE PRECISION, filas_r1 BIGINT, filas_r2 BIGINT, filas_r3 BIGINT, dif_max DOUBLE PRECISION,
        irradiancia_sintetica BOOLEAN, perfil JSONB,
        creado TIMESTAMP NOT NULL DEFAULT now())""",
    """CREATE TABLE IF NOT EXISTS medicion_distribuida (
        id SERIAL PRIMARY KEY,
        corrida_id INTEGER NOT NULL REFERENCES corrida_distribuida(id) ON DELETE CASCADE,
        procesos INTEGER NOT NULL, repeticion INTEGER NOT NULL, n BIGINT NOT NULL,
        segundos DOUBLE PRECISION NOT NULL, procesos_pg INTEGER)""",
    f"""CREATE TABLE IF NOT EXISTS dataset_r3 (
        corrida_id INTEGER NOT NULL REFERENCES corrida_distribuida(id) ON DELETE CASCADE,
        latitude DOUBLE PRECISION NOT NULL, longitude DOUBLE PRECISION NOT NULL,
        {_B}, n_datos BIGINT NOT NULL, value DOUBLE PRECISION NOT NULL, sintetico BOOLEAN NOT NULL)""",
    "COMMENT ON TABLE dataset_r3 IS 'R3 = R1 ⋈ R2 (Ec. 27): dataset de entrada al pipeline de modelado. "
    "latitude = x EPSG:3857 y longitude = y EPSG:3857, como en landsat_model.csv.'",
]


class Cancelled(Exception):
    pass


# ------------------------------------------------------------------ conexión (un proceso de PG por conexión)
def connect(cfg: dict, satellite: str, autocommit: bool = True):
    import psycopg

    if missing(cfg):
        raise PgError("Configure la conexión a PostgreSQL en .env: " + ", ".join(missing(cfg)))
    try:
        return psycopg.connect(host=cfg["PG_HOST"], port=int(cfg.get("PG_PORT") or 5432), user=cfg["PG_USER"],
                               password=cfg.get("PG_PASSWORD") or None, dbname=db_name(cfg, satellite),
                               connect_timeout=10, autocommit=autocommit, application_name="crispdm_distribuido")
    except PgError:
        raise
    except Exception as exc:
        raise PgError(f"No se pudo conectar a la base de {satellite}: {_short(exc)}")


def ensure_tables(cfg: dict, satellite: str) -> None:
    with connect(cfg, satellite) as conn:
        has = conn.execute("SELECT to_regclass('public.reflectancia') IS NOT NULL").fetchone()[0]
        if not has:
            raise PgError(f"La base de {satellite} no tiene la tabla reflectancia: créela y procese escenas en el "
                          "módulo Reflectancia (sprint 7)")
        for ddl in DDL:
            conn.execute(ddl)


def cleanup_orphans(cfg: dict, satellite: str) -> int:
    """Esquemas dp_* y corridas «en curso» que dejó un proceso interrumpido (app reiniciada a mitad de corrida).
    Seguro porque distributed_runner ejecuta un solo trabajo a la vez."""
    with connect(cfg, satellite) as conn:
        names = [r[0] for r in conn.execute("SELECT nspname FROM pg_namespace WHERE nspname ~ '^dp_[0-9]+$'")]
        for name in names:
            conn.execute(f"DROP SCHEMA IF EXISTS {name} CASCADE")
        conn.execute("UPDATE corrida_distribuida SET estado = 'fallida' WHERE estado = 'en curso'")
    return len(names)


# ------------------------------------------------------------------ recursos del equipo y del servidor
def machine_ram_gb() -> float | None:
    try:
        if os.name == "nt":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            ms = MS()
            ms.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
            return round(ms.ullTotalPhys / 2 ** 30, 1)
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30, 1)
    except Exception:
        return None


def server_profile(cfg: dict, satellite: str) -> dict:
    """Parámetros de PostgreSQL que limitan el paralelismo y recursos del equipo de la app."""
    with connect(cfg, satellite) as conn:
        rows = conn.execute("SELECT name, current_setting(name) FROM pg_settings WHERE name = ANY(%s)",
                            (list(SETTINGS),)).fetchall()       # current_setting: 128MB, no «16384 × 8kB»
        active = conn.execute("SELECT count(*) FROM pg_stat_activity WHERE backend_type = 'client backend'").fetchone()[0]
    s = {name: value for name, value in rows}
    return {"pg": s, "conexiones_activas": int(active), "nucleos_logicos": os.cpu_count(),
            "ram_gb": machine_ram_gb(), "host": f"{cfg.get('PG_HOST')}:{cfg.get('PG_PORT')}",
            "max_procesos": max_processes(s, int(active))}


def max_processes(settings: dict, active: int) -> int:
    """Conexiones libres: max_connections - reservadas - activas - 2 de margen (la principal y la del monitor)."""
    def num(k):
        try:
            return int(str(settings.get(k, "0")).rstrip("kMGB"))
        except ValueError:
            return 0
    free = num("max_connections") - num("superuser_reserved_connections") - num("reserved_connections") - active - 2
    return max(1, free)


def candidates(profile: dict, limit: int | None = None) -> list[int]:
    """Procesos a medir: 1, 2, 3, 4, 6, 8, 12, 16 hasta 2 × núcleos y hasta las conexiones libres."""
    top = min(2 * (profile.get("nucleos_logicos") or 2), profile["max_procesos"], limit or 64)
    return [p for p in (1, 2, 3, 4, 6, 8, 12, 16, 24, 32) if p <= top] or [1]


# ------------------------------------------------------------------ SQL de las ecuaciones
def partitions(n: int, procs: int) -> list[tuple[int, int, int]]:
    """Ec. 28-29: m = ceil(n / core); partición k = filas (i, j] con i = k·m y j = i + t."""
    procs = max(1, int(procs))
    m = max(1, math.ceil(n / procs))
    out = []
    for k in range(procs):
        i = k * m
        t = min(m, n - i)
        if t <= 0:
            break
        out.append((k, i, i + t))
    return out


def _q(schema: str, table: str) -> str:
    if not (schema.replace("_", "").isalnum() and table.replace("_", "").isalnum()):
        raise ValueError("identificador no válido")
    return f"{schema}.{table}"


def relation(sensor: str | None = None) -> str:
    """Origen de A: los conjuntos del módulo Reflectancia o, con sensor, la serie de escenas (sprint 12)."""
    if not sensor:
        return "public.reflectancia"
    from ..series.catalog import SENSORS

    if sensor not in SENSORS:
        raise ValueError("Sensor no válido")
    # La serie guarda real (4 bytes): se suma en doble precisión para que sumar por partes no acumule redondeo
    return (f"(SELECT e.proyecto_id, r.fecha, r.escena_id AS id, p.x_3857, p.y_3857, {', '.join(f'r.{b}::double precision AS {b}' for b in BANDS)} "
            "FROM public.reflectancia_escena r JOIN public.escena e ON e.id = r.escena_id JOIN public.punto p "
            f"ON p.proyecto_id = e.proyecto_id AND p.punto_id = r.punto_id WHERE e.sensor = '{sensor}') serie")


def sql_prepare(schema: str, with_dates: tuple[bool, bool], sensor: str | None = None) -> str:
    """A: reflectancia del proyecto (y periodo) numerada 1..n en una tabla concreta.

    Se numera en el orden de la pk (y luego id): así cada partición (i, j] contiene puntos distintos y solo los
    puntos de la frontera aparecen en dos particiones. Numerada por id (orden de carga = por fecha), cada partición
    contendría casi todos los puntos y la fragmentación no reduciría el trabajo (medido en el sprint 8)."""
    where = ["proyecto_id = %(p)s"] + (["fecha >= %(d0)s"] if with_dates[0] else []) + \
            (["fecha <= %(d1)s"] if with_dates[1] else [])
    order = "x_3857, y_3857, id"
    return (f"CREATE UNLOGGED TABLE {_q(schema, 'a')} AS SELECT row_number() OVER (ORDER BY {order}) AS rn, x_3857, y_3857, "
            f"{', '.join(BANDS)} FROM {relation(sensor)} WHERE {' AND '.join(where)} ORDER BY {order}")


def sql_partition(schema: str, k: int, i: int, j: int) -> str:
    """Ec. 28: R(k,m) = γ_pk, Σx1..Σxn, count(*) sobre las filas i < rn <= j."""
    sums = ", ".join(f"sum({b}) AS s_{b}, count({b}) AS c_{b}" for b in BANDS)   # count(b): nulos por banda
    return (f"CREATE UNLOGGED TABLE {_q(schema, f'r_{k}')} AS SELECT x_3857, y_3857, {sums}, count(*) AS c "
            f"FROM {_q(schema, 'a')} WHERE rn > {int(i)} AND rn <= {int(j)} GROUP BY x_3857, y_3857")


def sql_union(schema: str, ks: list[int]) -> str:
    """Ec. 29: R0 = R(0) ∪ALL R(1) ∪ALL ..."""
    return f"CREATE UNLOGGED TABLE {_q(schema, 'r0')} AS " + " UNION ALL ".join(
        f"SELECT * FROM {_q(schema, f'r_{k}')}" for k in ks)


def sql_final(schema: str) -> str:
    """Ec. 30: R1 = γ_pk, Σxi / Σcount (R0). Si una banda tiene nulos, se divide por su propio conteo (= avg)."""
    avgs = ", ".join(f"sum(s_{b}) / NULLIF(sum(c_{b}), 0) AS {b}" for b in BANDS)
    return (f"CREATE UNLOGGED TABLE {_q(schema, 'r1')} AS SELECT x_3857, y_3857, {avgs}, sum(c) AS n_datos "
            f"FROM {_q(schema, 'r0')} GROUP BY x_3857, y_3857")


def sql_sequential(schema: str) -> str:
    """Ec. 25 sin fragmentar (referencia): R1 = γ_pk, avg(x1)..avg(xn) (A)."""
    avgs = ", ".join(f"avg({b}) AS {b}" for b in BANDS)
    return (f"CREATE UNLOGGED TABLE {_q(schema, 'r1_sec')} AS SELECT x_3857, y_3857, {avgs}, count(*) AS n_datos "
            f"FROM {_q(schema, 'a')} GROUP BY x_3857, y_3857")


def sql_join(schema: str) -> str:
    """Ec. 26-27: R2 = π*(irradiancia_grid_450) del proyecto; R3 = R1 ⋈ R2 por pk."""
    bands = ", ".join(f"r1.{b}" for b in BANDS)
    return (f"CREATE UNLOGGED TABLE {_q(schema, 'r3')} AS SELECT r1.x_3857 AS latitude, r1.y_3857 AS longitude, {bands}, "
            f"r1.n_datos, r2.value, r2.sintetico FROM {_q(schema, 'r1')} r1 "
            f"JOIN (SELECT x_3857, y_3857, value, sintetico FROM public.irradiancia_grid_450 "
            f"WHERE proyecto_id = %(p)s) r2 ON r1.x_3857 = r2.x_3857 AND r1.y_3857 = r2.y_3857")


# ------------------------------------------------------------------ ejecución
class Run:
    """Una corrida sobre un esquema temporal. Usar con `with`: el esquema se borra al salir."""

    def __init__(self, cfg: dict, satellite: str, run_id: int, project_id: int, should_cancel=lambda: False, sensor: str | None = None):
        self.cfg, self.sat, self.pid, self.sensor = cfg, satellite, project_id, sensor
        self.schema = f"dp_{int(run_id)}"
        self.should_cancel = should_cancel
        self.n = 0
        self.main = None

    def __enter__(self):
        self.main = connect(self.cfg, self.sat)
        try:
            self.main.execute(f"DROP SCHEMA IF EXISTS {self.schema} CASCADE")
            self.main.execute(f"CREATE SCHEMA {self.schema}")
        except Exception:
            self.main.close()
            raise
        return self

    def __exit__(self, *exc):
        try:
            self.main.execute(f"DROP SCHEMA IF EXISTS {self.schema} CASCADE")
        except Exception:
            pass                       # no tapa el error original; cleanup_orphans lo borra en la próxima corrida
        finally:
            self.main.close()
        return False

    def _check(self):
        if self.should_cancel():
            raise Cancelled()

    def prepare(self, d0: str | None, d1: str | None) -> tuple[int, float]:
        t = time.perf_counter()
        self.main.execute(sql_prepare(self.schema, (bool(d0), bool(d1)), self.sensor), {"p": self.pid, "d0": d0, "d1": d1})
        self.main.execute(f"CREATE INDEX ON {self.schema}.a USING brin (rn)")
        self.main.execute(f"ANALYZE {self.schema}.a")
        self.n = int(self.main.execute(f"SELECT count(*) FROM {self.schema}.a").fetchone()[0])
        return self.n, time.perf_counter() - t

    def _drop_intermediate(self):
        tabs = self.main.execute("SELECT tablename FROM pg_tables WHERE schemaname = %s AND "
                                 "(tablename LIKE 'r\\_%%' OR tablename IN ('r0', 'r1'))", (self.schema,)).fetchall()
        for (tab,) in tabs:
            self.main.execute(f"DROP TABLE IF EXISTS {_q(self.schema, tab)}")

    def _one_partition(self, k: int, i: int, j: int) -> dict:
        """Una partición en su propia conexión = un proceso de PostgreSQL (sin trabajadores paralelos propios)."""
        if self.should_cancel():
            return {"k": k, "cancelado": True}
        t = time.perf_counter()
        with connect(self.cfg, self.sat) as conn:
            pid = conn.execute("SELECT pg_backend_pid()").fetchone()[0]
            conn.execute("SET max_parallel_workers_per_gather = 0")
            conn.execute(sql_partition(self.schema, k, i, j))
        return {"k": k, "i": i, "j": j, "pid": pid, "segundos": time.perf_counter() - t}

    def distributed(self, procs: int) -> dict:
        """Ec. 28-30 con `procs` procesos en paralelo. Deja R1 en el esquema."""
        self._check()
        self._drop_intermediate()
        parts = partitions(self.n, procs)
        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=len(parts)) as ex:
            res = list(ex.map(lambda p: self._one_partition(*p), parts))
        t1 = time.perf_counter()
        if any(r.get("cancelado") for r in res):
            raise Cancelled()
        self.main.execute(sql_union(self.schema, [p[0] for p in parts]))
        t2 = time.perf_counter()
        self.main.execute(sql_final(self.schema))
        t3 = time.perf_counter()
        return {"procesos": len(parts), "m": parts[0][2] - parts[0][1] if parts else 0, "particiones": res,
                "procesos_pg": len({r["pid"] for r in res}), "t_particiones": t1 - t0, "t_union": t2 - t1,
                "t_final": t3 - t2, "t_distribuido": t3 - t0}

    def sequential(self) -> dict:
        """Ec. 25 en una sola consulta (con el paralelismo propio de PostgreSQL según su configuración)."""
        self._check()
        self.main.execute(f"DROP TABLE IF EXISTS {self.schema}.r1_sec")
        t = time.perf_counter()
        self.main.execute(sql_sequential(self.schema))
        return {"t_secuencial": time.perf_counter() - t}

    def compare(self) -> dict:
        """Verifica que la agregación fragmentada (Ec. 30) da lo mismo que la directa (Ec. 25)."""
        diffs = ", ".join(f"max(abs(a.{b} - s.{b}))" for b in BANDS)
        row = self.main.execute(
            f"SELECT (SELECT count(*) FROM {self.schema}.r1), (SELECT count(*) FROM {self.schema}.r1_sec), "
            f"count(*), greatest({diffs}), sum(CASE WHEN a.n_datos <> s.n_datos THEN 1 ELSE 0 END) "
            f"FROM {self.schema}.r1 a JOIN {self.schema}.r1_sec s USING (x_3857, y_3857)").fetchone()
        return {"filas_r1": int(row[0]), "filas_sec": int(row[1]), "coinciden": int(row[2]),
                "dif_max": float(row[3] or 0.0), "conteos_distintos": int(row[4] or 0)}

    def join(self, run_id: int) -> dict:
        self._check()
        t = time.perf_counter()
        self.main.execute(sql_join(self.schema), {"p": self.pid})
        r2 = int(self.main.execute("SELECT count(*) FROM public.irradiancia_grid_450 WHERE proyecto_id = %s",
                                   (self.pid,)).fetchone()[0])
        cols = ["latitude", "longitude", *BANDS, "n_datos", "value", "sintetico"]
        self.main.execute(f"INSERT INTO public.dataset_r3 (corrida_id, {', '.join(cols)}) "
                          f"SELECT %s, {', '.join(cols)} FROM {self.schema}.r3", (int(run_id),))
        r3 = int(self.main.execute(f"SELECT count(*) FROM {self.schema}.r3").fetchone()[0])
        return {"t_join": time.perf_counter() - t, "filas_r2": r2, "filas_r3": r3}

    def benchmark(self, procs_list: list[int], repeats: int, on_measure=lambda d: None) -> list[dict]:
        """Mide Ec. 28-30 con cada número de procesos; el orden se alterna en cada repetición."""
        out = []
        for r in range(1, repeats + 1):
            order = procs_list if r % 2 else list(reversed(procs_list))
            for p in order:
                d = self.distributed(p)
                m = {"procesos": p, "repeticion": r, "n": self.n, "segundos": d["t_distribuido"],
                     "procesos_pg": d["procesos_pg"]}
                out.append(m)
                on_measure(m)
        return out


def summarize(measures: list[dict]) -> list[dict]:
    """Mediana, mínimo y aceleración (respecto a 1 proceso) por número de procesos."""
    by = {}
    for m in measures:
        by.setdefault(m["procesos"], []).append(m["segundos"])
    base = statistics.median(by[min(by)]) if by else None
    rows = []
    for p in sorted(by):
        med = statistics.median(by[p])
        rows.append({"procesos": p, "mediana": med, "minimo": min(by[p]), "repeticiones": len(by[p]),
                     "aceleracion": (base / med) if base and med else None,
                     "eficiencia": (base / med / p) if base and med else None})
    return rows


def best(summary: list[dict]) -> int:
    """Menor número de procesos cuya mediana está a menos de 5 % de la mejor (evita ocupar procesos sin ganancia)."""
    if not summary:
        return 1
    fastest = min(r["mediana"] for r in summary)
    return min(r["procesos"] for r in summary if r["mediana"] <= fastest * 1.05)
