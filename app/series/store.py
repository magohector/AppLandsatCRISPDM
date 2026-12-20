"""Serie de escenas en PostgreSQL. Tablas propias, en las mismas bases por satélite; conjunto y reflectancia no se tocan.

  serie_malla           malla de puntos con la que se cargó cada proyecto
  punto                 coordenadas de cada punto de la malla
  escena                todas las escenas del catálogo, con su estado y lo que costó leerlas
  reflectancia_escena   una fila por escena y punto despejado, partida por año
  serie_mensual         vista: promedio por sensor, mes y punto
  serie_anual           vista: promedio por sensor, año y punto
"""
from __future__ import annotations

import hashlib
import json

from ..distributed.fragment import connect
from ..reflectance.pgstore import BANDS, PgError, _existing_databases, _short, db_name
from .catalog import BASES, SENSORS, base_of

NOT_READ = "estado IN ('catalogada', 'error')"
# Una serie no mezcla lecturas: las escenas Landsat leídas con otra resolución vuelven a quedar pendientes.
SAME = "(starts_with(sensor, 'landsat') IS FALSE OR lectura = %(lectura)s)"
READ = f"(estado IN ('cargada', 'vacia') AND {SAME})"
PENDING = f"({NOT_READ} OR NOT {SAME})"
_AVG = ", ".join(f"avg(r.{b}) AS {b}" for b in BANDS)
DDL = [
    """CREATE TABLE IF NOT EXISTS serie_malla (
        proyecto_id INTEGER PRIMARY KEY, resolucion_m REAL NOT NULL, puntos INTEGER NOT NULL, huella TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS punto (
        proyecto_id INTEGER NOT NULL REFERENCES serie_malla(proyecto_id) ON DELETE CASCADE, punto_id INTEGER NOT NULL,
        x_3857 DOUBLE PRECISION NOT NULL, y_3857 DOUBLE PRECISION NOT NULL,
        lon DOUBLE PRECISION NOT NULL, lat DOUBLE PRECISION NOT NULL, PRIMARY KEY (proyecto_id, punto_id))""",
    """CREATE TABLE IF NOT EXISTS escena (
        id SERIAL PRIMARY KEY, proyecto_id INTEGER NOT NULL, item_id TEXT NOT NULL, coleccion TEXT NOT NULL,
        sensor TEXT NOT NULL, fecha DATE NOT NULL, tesela TEXT, nivel TEXT, nubes REAL, cobertura REAL NOT NULL,
        archivos JSONB NOT NULL, estado TEXT NOT NULL DEFAULT 'catalogada', error TEXT, lectura TEXT,
        datos INTEGER, nubosos INTEGER, dudosos INTEGER, nulos INTEGER, validos INTEGER,
        bytes BIGINT, peticiones INTEGER, segundos REAL, cargado TIMESTAMP, UNIQUE (proyecto_id, item_id))""",
    f"""CREATE TABLE IF NOT EXISTS reflectancia_escena (
        fecha DATE NOT NULL, escena_id INTEGER NOT NULL REFERENCES escena(id) ON DELETE CASCADE, punto_id INTEGER NOT NULL,
        {", ".join(f"{b} REAL" for b in BANDS)}) PARTITION BY RANGE (fecha)""",
    "CREATE INDEX IF NOT EXISTS ix_reflectancia_escena ON reflectancia_escena USING brin (escena_id) WITH (pages_per_range = 16)",
    "COMMENT ON TABLE reflectancia_escena IS 'Puntos despejados de cada escena en la malla de 450 m. Landsat: band1-5 y 7 "
    "reflectancia 0-1, band6 temperatura en K (nula si la escena no la trae). MODIS: sur_refl b01-b07 sin escalar (x10000). "
    "Los sensores no están armonizados entre sí: use la columna sensor de escena.'",
]


def _view(name: str, parts: str, group: str) -> str:
    return f"""CREATE OR REPLACE VIEW {name} AS SELECT e.proyecto_id, e.sensor, r.punto_id, p.x_3857, p.y_3857, {parts},
        count(*) AS n_datos, {_AVG} FROM reflectancia_escena r JOIN escena e ON e.id = r.escena_id
        JOIN punto p ON p.proyecto_id = e.proyecto_id AND p.punto_id = r.punto_id
        GROUP BY e.proyecto_id, e.sensor, r.punto_id, p.x_3857, p.y_3857, {group}"""


_Y, _M = "CAST(EXTRACT(YEAR FROM r.fecha) AS INTEGER)", "CAST(EXTRACT(MONTH FROM r.fecha) AS INTEGER)"
DDL += [_view("serie_mensual", f"{_Y} AS anio, {_M} AS mes", f"{_Y}, {_M}"), _view("serie_anual", f"{_Y} AS anio", _Y)]


def ensure(conn) -> None:
    for ddl in DDL:
        conn.execute(ddl)


def ensure_year(conn, year: int) -> None:
    y = int(year)
    conn.execute(f"CREATE TABLE IF NOT EXISTS reflectancia_escena_{y} PARTITION OF reflectancia_escena "
                 f"FOR VALUES FROM ('{y}-01-01') TO ('{y + 1}-01-01')")


def grid_print(points) -> str:
    g = points.grid
    return hashlib.sha1(f"{g.transform.c:.3f}|{g.transform.f:.3f}|{g.width}|{g.height}|{g.res}|".encode() + points.ids.tobytes()).hexdigest()


def ensure_points(conn, pid: int, points) -> None:
    """Guarda la malla la primera vez. Si el shape cambió después, los números de punto ya no coinciden: se rechaza."""
    mark = grid_print(points)
    row = conn.execute("SELECT huella FROM serie_malla WHERE proyecto_id = %s", (pid,)).fetchone()
    if row:
        if row[0] != mark:
            raise ValueError("El shape o la malla del proyecto cambió desde la primera carga. Vuelva al shape anterior o use otro "
                             "proyecto: mezclar dos mallas daría puntos equivocados")
        return
    from pyproj import Transformer

    lon, lat = Transformer.from_crs(3857, 4326, always_xy=True).transform(points.x, points.y)
    with conn.transaction():
        conn.execute("INSERT INTO serie_malla VALUES (%s, %s, %s, %s)", (pid, points.grid.res, len(points), mark))
        with conn.cursor().copy("COPY punto (proyecto_id, punto_id, x_3857, y_3857, lon, lat) FROM STDIN") as cp:
            for row in zip(points.ids.tolist(), points.x.tolist(), points.y.tolist(), lon.tolist(), lat.tolist()):
                cp.write_row((pid, *row))


def save_catalog(conn, pid: int, scenes: list[dict]) -> int:
    """Añade las escenas nuevas y actualiza los metadatos de las pendientes. No toca lo ya cargado."""
    cols = ["item_id", "coleccion", "sensor", "fecha", "tesela", "nivel", "nubes", "cobertura", "archivos"]
    before = conn.execute("SELECT count(*) FROM escena WHERE proyecto_id = %s", (pid,)).fetchone()[0]
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO escena (proyecto_id, {', '.join(cols)}) VALUES (%s, {', '.join(['%s'] * len(cols))}) "
            "ON CONFLICT (proyecto_id, item_id) DO UPDATE SET nubes = EXCLUDED.nubes, cobertura = EXCLUDED.cobertura, "
            f"archivos = EXCLUDED.archivos WHERE escena.{NOT_READ}",
            [(pid, *(json.dumps(s[c]) if c == "archivos" else s[c] for c in cols)) for s in scenes])
    return conn.execute("SELECT count(*) FROM escena WHERE proyecto_id = %s", (pid,)).fetchone()[0] - before


def _filters(flt: dict) -> tuple[str, dict]:
    return ("proyecto_id = %(pid)s AND sensor = ANY(%(sensors)s) AND fecha BETWEEN %(d0)s AND %(d1)s "
            "AND coalesce(nubes, 0) <= %(cloud)s AND cobertura >= %(cover)s"), flt


def pending(conn, flt: dict) -> list[dict]:
    """Escenas por cargar, las más despejadas primero: si la carga se detiene, ya está lo más útil."""
    where, par = _filters(flt)
    rows = conn.execute(f"SELECT id, item_id, sensor, fecha, coleccion, archivos FROM escena WHERE {where} AND {PENDING} "
                        "ORDER BY coalesce(nubes, 0), fecha, id", par).fetchall()
    return [dict(zip(("id", "item_id", "sensor", "fecha", "coleccion", "archivos"), r)) for r in rows]


def loaded_count(conn, flt: dict, sensor: str) -> int:
    where, par = _filters(flt)
    return conn.execute(f"SELECT count(*) FROM escena WHERE {where} AND {READ} AND sensor = %(one)s",
                        {**par, "one": sensor}).fetchone()[0]


def save_scene(conn, scene: dict, data: dict, cost: dict) -> int:
    """Reemplaza las filas de la escena en una sola transacción: o queda completa o no queda."""
    ensure_year(conn, scene["fecha"].year)
    n = len(data["ids"])
    with conn.transaction():
        conn.execute("DELETE FROM reflectancia_escena WHERE fecha = %s AND escena_id = %s", (scene["fecha"], scene["id"]))
        if n:
            day, ids = scene["fecha"].isoformat(), data["ids"].tolist()
            with conn.cursor().copy(f"COPY reflectancia_escena (fecha, escena_id, punto_id, {', '.join(BANDS)}) FROM STDIN") as cp:
                for a in range(0, n, 5000):
                    lines = [f"{day}\t{scene['id']}\t{i}\t" + "\t".join("\\N" if v != v else f"{v:.7g}" for v in vals)
                             for i, vals in zip(ids[a:a + 5000], data["bands"][a:a + 5000].tolist())]
                    cp.write("\n".join(lines) + "\n")
        conn.execute(
            "UPDATE escena SET estado = %(estado)s, error = NULL, lectura = %(lectura)s, datos = %(datos)s, nubosos = %(nubosos)s, "
            "dudosos = %(dudosos)s, nulos = %(nulos)s, validos = %(validos)s, bytes = %(bytes)s, peticiones = %(peticiones)s, "
            "segundos = %(segundos)s, cargado = now() WHERE id = %(id)s",
            {"id": scene["id"], "estado": "cargada" if n else "vacia", **cost,
             **{k: data[k] for k in ("datos", "nubosos", "dudosos", "nulos", "validos")}})
    return n


def mark_error(conn, scene_id: int, msg: str) -> None:
    conn.execute("UPDATE escena SET estado = 'error', error = %s WHERE id = %s", (msg[:300], scene_id))


def _ready(conn) -> bool:
    return conn.execute("SELECT to_regclass('public.escena') IS NOT NULL AND to_regclass('public.reflectancia_escena') "
                        "IS NOT NULL").fetchone()[0]


def _size(conn) -> int:
    return int(conn.execute("SELECT coalesce(sum(pg_total_relation_size(inhrelid)), 0) FROM pg_inherits "
                            "WHERE inhparent = 'public.reflectancia_escena'::regclass").fetchone()[0])


def state(cfg: dict, flt: dict) -> dict:
    """Resumen por sensor y estimación de lo que falta, calculada con lo que costaron las escenas ya leídas. Nunca lanza."""
    out = {"sensores": [], "meses": [], "bases": {}}
    where, par = _filters(flt)
    try:
        existing = _existing_databases(cfg)
    except Exception as exc:
        return {**out, "bases": {b: {"lista": False, "error": _short(exc)} for b in BASES}}
    for base in BASES:
        mine = [s for s in SENSORS if base_of(s) == base]
        try:
            if db_name(cfg, base) not in existing:               # la crea el primer trabajo
                out["bases"][base] = {"lista": False}
                continue
            with connect(cfg, base) as conn:
                if not _ready(conn):
                    out["bases"][base] = {"lista": False}
                    continue
                total_rows = conn.execute("SELECT coalesce(sum(validos), 0) FROM escena WHERE estado = 'cargada'").fetchone()[0]
                size = _size(conn)
                out["bases"][base] = {"lista": True, "filas": int(total_rows), "bytes": size}
                got = {r[0]: r[1:] for r in conn.execute(
                    f"""SELECT sensor, count(*), count(*) FILTER (WHERE {where}), count(*) FILTER (WHERE estado = 'cargada' AND {SAME}),
                        count(*) FILTER (WHERE estado = 'vacia' AND {SAME}), count(*) FILTER (WHERE estado = 'error'),
                        count(*) FILTER (WHERE {where} AND {PENDING}), coalesce(sum(validos), 0),
                        avg(bytes) FILTER (WHERE {READ}), avg(segundos) FILTER (WHERE {READ}), avg(validos) FILTER (WHERE {READ}), min(fecha), max(fecha)
                        FROM escena WHERE proyecto_id = %(pid)s GROUP BY sensor""", par)}
                per_row = size / total_rows if total_rows else None
                for s in mine:
                    g = got.get(s)
                    if g is None:
                        continue
                    row = dict(zip(("catalogo", "elegidas", "cargadas", "vacias", "errores", "pendientes", "filas"), map(int, g[:7])))
                    row.update(sensor=s, nombre=SENSORS[s][0], desde=str(g[10]), hasta=str(g[11]))
                    if g[7] is not None:
                        row.update(bytes_escena=float(g[7]), segundos_escena=float(g[8]), filas_escena=float(g[9]),
                                   falta_bytes=float(g[7]) * row["pendientes"], falta_segundos=float(g[8]) * row["pendientes"],
                                   falta_disco=float(g[9]) * row["pendientes"] * per_row if per_row else None)
                    out["sensores"].append(row)
                out["meses"] += [{"sensor": r[0], "mes": r[1], "puntos": int(r[2])} for r in conn.execute(
                    "SELECT sensor, to_char(fecha, 'YYYY-MM'), sum(validos) FROM escena WHERE proyecto_id = %s AND estado = 'cargada' "
                    "GROUP BY 1, 2 ORDER BY 2", (flt["pid"],))]
        except (PgError, Exception) as exc:
            out["bases"][base] = {"lista": False, "error": _short(exc)}
    return out


def scenes_page(cfg: dict, base: str, pid: int, sensor: str | None, status: str | None, page: int, per: int) -> tuple[list[dict], int]:
    where, par = ["proyecto_id = %(pid)s"], {"pid": pid, "lim": per, "off": (page - 1) * per}
    if sensor:
        where.append("sensor = %(sensor)s")
        par["sensor"] = sensor
    if status:
        where.append("estado = %(status)s")
        par["status"] = status
    w = " AND ".join(where)
    if db_name(cfg, base) not in _existing_databases(cfg):
        return [], 0
    with connect(cfg, base) as conn:
        if not _ready(conn):
            return [], 0
        total = conn.execute(f"SELECT count(*) FROM escena WHERE {w}", par).fetchone()[0]
        cols = ["item_id", "sensor", "fecha", "tesela", "nivel", "nubes", "cobertura", "estado", "error", "validos", "bytes", "segundos"]
        rows = conn.execute(f"SELECT {', '.join(cols)} FROM escena WHERE {w} ORDER BY fecha DESC, id DESC "
                            "LIMIT %(lim)s OFFSET %(off)s", par).fetchall()
    return [{**dict(zip(cols, r)), "fecha": str(r[2])} for r in rows], int(total)


def export_csv(cfg: dict, pid: int, sensor: str, date_from: str, date_to: str):
    """Promedio por punto del sensor en el periodo, en CSV y por partes (no se arma en memoria)."""
    import psycopg

    avgs = ", ".join(f"avg(r.{b})::real AS {b}" for b in BANDS)
    # COPY no admite parámetros del servidor: ClientCursor los sustituye y los entrecomilla en el cliente
    sql = (f"COPY (SELECT p.x_3857 AS x, p.y_3857 AS y, {avgs}, count(*) AS n_datos FROM reflectancia_escena r "
           "JOIN escena e ON e.id = r.escena_id JOIN punto p ON p.proyecto_id = e.proyecto_id AND p.punto_id = r.punto_id "
           "WHERE e.proyecto_id = %s AND e.sensor = %s AND r.fecha BETWEEN %s AND %s "
           "GROUP BY r.punto_id, p.x_3857, p.y_3857 ORDER BY r.punto_id) TO STDOUT WITH (FORMAT csv, HEADER)")
    with connect(cfg, base_of(sensor)) as conn:
        with psycopg.ClientCursor(conn).copy(sql, (pid, sensor, date_from, date_to)) as cp:
            for part in cp:
                yield bytes(part)
