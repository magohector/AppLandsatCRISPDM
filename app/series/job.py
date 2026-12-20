"""Trabajo en segundo plano de la serie de escenas: catálogo, piloto y carga completa. Un solo hilo.

Se puede cancelar en cualquier momento y volver a lanzar: cada escena se guarda en su propia transacción y la siguiente
corrida sigue con las pendientes. Entre escenas suelta el turno de trabajos pesados para no bloquear las búsquedas."""
from __future__ import annotations

import shutil
import time

from ..distributed.fragment import connect
from ..reflectance.job import load_polygon
from ..reflectance.pgstore import ensure_databases
from ..reflectance.preprocess import make_grid
from ..jobs.turn import WAITING, heavy_turn
from . import catalog, store as pg
from .cog import Meter
from .scene import Points, read_scene

MIN_FREE_GB = 15
MAX_ERRORS = 5                  # errores seguidos: lo más probable es que no haya conexión
PILOT = {"landsat7": 4, "landsat8": 4, "landsat9": 4, "terra": 6, "aqua": 6}


class SeriesCancelled(Exception):
    pass


def free_gb(path) -> float:
    return shutil.disk_usage(path).free / 1e9


def pick(conn, flt: dict, action: str) -> list[dict]:
    todo = pg.pending(conn, flt)
    if action == "completa":
        return todo
    out = []
    for s in flt["sensors"]:
        mine = sorted((x for x in todo if x["sensor"] == s), key=lambda x: (x["fecha"], x["id"]))
        out += catalog.spread(mine, max(0, PILOT[s] - pg.loaded_count(conn, flt, s)))
    return out


def run_series_job(session, store, job_id: int, ctx: dict, provider=None, http=None) -> dict:
    from ..satellite.providers import Provider, http_session

    cfg, pid, flt, action = ctx["config"], ctx["project_id"], ctx["filtro"], ctx["accion"]
    provider = provider or Provider("planetary", {"PC_SUBSCRIPTION_KEY": ctx.get("pc_key")})
    http = http or http_session(retries=0)                       # los reintentos los hace RangeFile, que cuenta el tráfico

    def log(msg):
        store.append_log(job_id, msg)

    def cancelled():
        return store.is_cancel_requested(job_id)

    points = Points(make_grid(load_polygon(session, ctx["projects_dir"], pid), float(ctx.get("res_m") or 450)))
    log(f"Malla de {points.grid.res:g} m: {len(points)} puntos dentro del área")
    bases = list(dict.fromkeys(catalog.base_of(s) for s in flt["sensors"]))
    ensure_databases(cfg, bases)
    result = {"accion": action, "escenas": 0, "vacias": 0, "errores": 0, "filas": 0, "bytes": 0, "segundos": 0.0, "nuevas": 0}
    conns = {}
    try:
        for base in bases:
            conns[base] = connect(cfg, base)
            pg.ensure(conns[base])
            pg.ensure_points(conns[base], pid, points)
        store.progress(job_id, 0, 1, "Consultando el catálogo")
        found = catalog.find(provider, load_polygon(session, ctx["projects_dir"], pid), flt["sensors"], flt["d0"], flt["d1"],
                             lambda n: store.progress(job_id, 0, 1, f"Catálogo: {n} escenas"))
        for base in bases:
            mine = [s for s in found if catalog.base_of(s["sensor"]) == base]
            new = pg.save_catalog(conns[base], pid, mine)
            result["nuevas"] += new
            log(f"Catálogo {catalog.BASES[base]}: {len(mine)} escenas, {new} nuevas")
        if action == "catalogo":
            return result
        todo = [(b, s) for b in bases for s in pick(conns[b], {**flt, "sensors": [s for s in flt["sensors"] if catalog.base_of(s) == b]}, action)]
        log(f"Escenas por leer: {len(todo)}")
        streak = 0
        for k, (base, sc) in enumerate(todo):
            if cancelled():
                raise SeriesCancelled()
            free = free_gb(ctx["projects_dir"])
            if free < MIN_FREE_GB:
                raise ValueError(f"Quedan {free:.1f} GB libres en el disco y el mínimo es {MIN_FREE_GB}. La carga se detuvo; "
                                 "lo ya cargado se conserva")
            store.progress(job_id, k, len(todo), f"{k + 1} de {len(todo)}: {sc['item_id']}")
            with heavy_turn(ctx["projects_dir"], cancelled, lambda: store.update(job_id, message=WAITING)) as go:
                if not go:
                    raise SeriesCancelled()
                meter, t0 = Meter(), time.perf_counter()
                try:
                    data = read_scene(sc, points, http, lambda href: provider.signed_request(href, sc["coleccion"])[0], meter,
                                      flt["lectura"], cancelled)
                    cost = {"lectura": flt["lectura"], "bytes": meter.bytes, "peticiones": meter.requests,
                            "segundos": time.perf_counter() - t0}
                    n = pg.save_scene(conns[base], sc, data, cost)
                except InterruptedError:
                    raise SeriesCancelled()
                except Exception as exc:                          # una escena mala no detiene la carga
                    streak += 1
                    result["errores"] += 1
                    if conns[base].closed:
                        raise
                    pg.mark_error(conns[base], sc["id"], str(exc))
                    log(f"  ERROR {sc['item_id']}: {exc}")
                    if streak >= MAX_ERRORS:
                        raise ValueError(f"{streak} escenas seguidas con error ({exc}). Revise la conexión y vuelva a lanzar la "
                                         "carga: seguirá con las pendientes")
                    continue
            streak = 0
            secs = time.perf_counter() - t0
            result["escenas" if n else "vacias"] += 1
            result["filas"] += n
            result["bytes"] += meter.bytes
            result["segundos"] += secs
            log(f"  {sc['item_id']} ({sc['fecha']}): {n} puntos despejados de {data['datos']} · {meter.bytes / 1e6:.1f} MB · "
                f"{meter.requests} peticiones · {secs:.0f} s")
        store.progress(job_id, 1, 1, "Terminado")
        return result
    finally:
        for c in conns.values():
            c.close()
