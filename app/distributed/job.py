"""Trabajo del módulo 3: R2 (sintética o del CSV del usuario) → A → (medición de procesos) → Ec. 28-30 → Ec. 25 de control → R3 → dataset.

El dataset R3 se guarda en PostgreSQL (dataset_r3) y como CSV del proyecto (misma estructura que
landsat_model.csv: latitude, longitude, band1..band7, value), y se registra como dataset activo con su mapeo
confirmado para que Preparación, Modelado y Pipeline lo usen directamente.
"""
from __future__ import annotations

import json
from pathlib import Path

from app.reflectance.pgstore import BANDS, PgError

from . import csv_input, irradiance
from . import fragment as fr

OUT_COLS = ["latitude", "longitude", *BANDS, "value"]


class DistributedCancelled(Exception):
    pass


def csv_name(satellite: str, run_id: int, synthetic: bool = True, sensor: str | None = None) -> str:
    return f"r3_{'serie_' + sensor if sensor else satellite}_corrida{int(run_id)}{'_IRRADIANCIA_SINTETICA' if synthetic else '_IRRADIANCIA_CSV'}.csv"


def _mark_failed(cfg: dict, sat: str, run_id: int) -> None:
    try:
        with fr.connect(cfg, sat) as conn:
            conn.execute("UPDATE corrida_distribuida SET estado = 'fallida' WHERE id = %s", (run_id,))
    except Exception:
        pass


# ------------------------------------------------------------------ R2
def _grid_points(conn, sat: str, pid: int, sensor: str | None = None) -> list:
    if sensor:
        has = conn.execute("SELECT to_regclass('public.punto') IS NOT NULL").fetchone()[0]
        pts = conn.execute("SELECT x_3857, y_3857 FROM punto WHERE proyecto_id = %s ORDER BY 1, 2", (pid,)).fetchall() if has else []
        if not pts:
            raise ValueError("Este proyecto no tiene escenas cargadas en esa base: use el módulo Serie de escenas")
        return pts
    pts = conn.execute("SELECT DISTINCT x_3857, y_3857 FROM reflectancia WHERE proyecto_id = %s "
                       "ORDER BY x_3857, y_3857", (pid,)).fetchall()
    if not pts:
        raise ValueError("No hay reflectancia de este proyecto en la base de "
                         f"{sat}: procese escenas en el módulo Reflectancia")
    return pts


def _replace_irradiance(conn, pid: int, rows, synthetic: bool, seed: int) -> None:
    with conn.transaction():
        conn.execute("DELETE FROM irradiancia_grid_450 WHERE proyecto_id = %s", (pid,))
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO irradiancia_grid_450 (proyecto_id, x_3857, y_3857, value, sintetico, "
                            "semilla) VALUES (%s, %s, %s, %s, %s, %s)",
                            [(pid, float(x), float(y), float(v), synthetic, int(seed)) for x, y, v in rows])


def load_csv_irradiance(cfg: dict, sat: str, pid: int, path: str, cell_m: float, log, sensor: str | None = None) -> dict:
    """R2 a partir del CSV del usuario: cada estación en el centro de su celda de la malla."""
    import pandas as pd

    stations = pd.read_csv(path)
    with fr.connect(cfg, sat) as conn:
        pts = _grid_points(conn, sat, pid, sensor)
        r2, outside, merged = csv_input.snap(stations, [p[0] for p in pts], [p[1] for p in pts], cell_m)
        if r2.empty:
            raise ValueError("Ninguna estación del CSV cae en la malla de reflectancia del proyecto: revise las "
                             "coordenadas y el sistema de referencia del archivo")
        _replace_irradiance(conn, pid, r2.itertuples(index=False), False, csv_input.CSV_SEED)
    log(f"R2: {len(r2)} celdas con irradiancia del CSV ({len(stations)} estaciones; {outside} fuera de la malla con "
        f"reflectancia, {merged} promediadas con otra de la misma celda)")
    return {"estaciones": len(r2), "sintetico": False, "generada": False, "fuente": "csv", "fuera": outside,
            "promediadas": merged}


def ensure_irradiance(cfg: dict, sat: str, pid: int, n: int, seed: int, regenerate: bool, log,
                      sensor: str | None = None) -> dict:
    with fr.connect(cfg, sat) as conn:
        have = conn.execute("SELECT count(*), bool_and(sintetico), bool_or(semilla = %s) FROM irradiancia_grid_450 "
                            "WHERE proyecto_id = %s", (csv_input.CSV_SEED, pid)).fetchone()
        if have[0] and not regenerate and not have[2]:      # las del CSV se reemplazan: se pidió la sintética
            log(f"R2: se usan las {have[0]} estaciones ya guardadas"
                + (" (irradiancia SINTÉTICA)" if have[1] else ""))
            return {"estaciones": int(have[0]), "sintetico": bool(have[1]), "generada": False}
        pts = _grid_points(conn, sat, pid, sensor)
        g = irradiance.generate([p[0] for p in pts], [p[1] for p in pts], n=n, seed=seed)
        _replace_irradiance(conn, pid, zip(g["x"], g["y"], g["value"]), True, seed)
    log(f"R2: {len(g['x'])} estaciones con irradiancia SINTÉTICA (semilla {seed}) sobre {len(pts)} puntos de la malla")
    return {"estaciones": len(g["x"]), "sintetico": True, "generada": True}


# ------------------------------------------------------------------ trabajo
def run_distributed_job(session, store, job_id: int, ctx: dict) -> dict:
    from app.models import Project
    from app.services.datasets import ingest_csv, save_dataset_mapping
    from app.storage import ProjectStorage

    cfg, sat, pid = ctx["config"], ctx["satellite"], int(ctx["project_id"])
    d0, d1 = ctx.get("date_from") or None, ctx.get("date_to") or None
    sensor = ctx.get("sensor") or None                       # None: conjuntos del módulo Reflectancia
    procs_opt = ctx.get("processes", "auto")
    repeats = max(1, min(int(ctx.get("repeats") or 3), 10))

    def log(msg):
        store.append_log(job_id, msg)

    def cancelled():
        return store.is_cancel_requested(job_id)

    def check():
        if cancelled():
            raise DistributedCancelled()

    store.progress(job_id, 0, 100, "Preparando")
    fr.ensure_tables(cfg, sat)
    if fr.cleanup_orphans(cfg, sat):
        log("Se borraron tablas temporales de una corrida interrumpida")
    prof = fr.server_profile(cfg, sat)
    s = prof["pg"]
    log(f"Equipo: {prof['nucleos_logicos']} núcleos lógicos, RAM {prof['ram_gb']} GB · PostgreSQL "
        f"{s.get('server_version')} en {prof['host']}: max_connections={s.get('max_connections')}, "
        f"max_worker_processes={s.get('max_worker_processes')}, max_parallel_workers={s.get('max_parallel_workers')}, "
        f"work_mem={s.get('work_mem')}, shared_buffers={s.get('shared_buffers')}, conexiones activas="
        f"{prof['conexiones_activas']} → hasta {prof['max_procesos']} procesos")
    if ctx.get("source") == "csv":
        irr = load_csv_irradiance(cfg, sat, pid, ctx["irradiance_csv"], float(ctx.get("res_m") or 450), log, sensor)
    else:
        irr = ensure_irradiance(cfg, sat, pid, int(ctx.get("stations") or irradiance.TARGET_N),
                                int(ctx.get("seed", 2019)), bool(ctx.get("regenerate")), log, sensor)
    check()

    with fr.connect(cfg, sat) as conn:
        run_id = conn.execute(
            "INSERT INTO corrida_distribuida (proyecto_id, fecha_desde, fecha_hasta, irradiancia_sintetica, perfil) "
            "VALUES (%s, %s, %s, %s, %s) RETURNING id", (pid, d0, d1, irr["sintetico"], json.dumps(prof))).fetchone()[0]
    store.set_result(job_id, {"corrida": run_id, "satellite": sat})
    result = {"corrida": run_id, "satellite": sat, "perfil": prof, "irradiancia": irr}
    try:
        with fr.Run(cfg, sat, run_id, pid, cancelled, sensor) as run:
            n, t_prep = run.prepare(d0, d1)
            log(f"A: {n} filas de {'la serie de escenas, sensor ' + sensor if sensor else 'reflectancia'} ({d0 or 'inicio'} → {d1 or 'fin'}) numeradas en {t_prep:.2f} s")
            if n == 0:
                raise ValueError("No hay reflectancia en ese periodo para este proyecto")
            store.progress(job_id, 10, 100, "Datos preparados")

            measures, summary = [], []
            if procs_opt == "auto":
                cands = fr.candidates(prof, ctx.get("max_processes"))
                total = len(cands) * repeats
                log(f"Medición: procesos {cands}, {repeats} repeticiones")

                def on_measure(m):
                    measures.append(m)
                    store.progress(job_id, 10 + int(60 * len(measures) / total), 100,
                                   f"Midiendo {m['procesos']} procesos")
                    log(f"  {m['procesos']:>2} procesos (rep. {m['repeticion']}): {m['segundos']:.3f} s · "
                        f"{m['procesos_pg']} procesos de PostgreSQL distintos")
                    check()

                try:
                    run.benchmark(cands, repeats, on_measure)
                except fr.Cancelled:
                    raise DistributedCancelled()
                summary = fr.summarize(measures)
                procs = fr.best(summary)
                log("Resumen (mediana): " + " · ".join(
                    f"{r['procesos']}p {r['mediana']:.3f} s (×{r['aceleracion']:.2f})" for r in summary))
                log(f"Procesos elegidos: {procs} (el menor a menos de 5 % del más rápido)")
            else:
                procs = max(1, min(int(procs_opt), prof["max_procesos"]))
            check()

            d = run.distributed(procs)
            log(f"Ec. 28-30 con {d['procesos']} procesos (m = {d['m']} filas por partición, "
                f"{d['procesos_pg']} procesos de PostgreSQL): particiones {d['t_particiones']:.3f} s, "
                f"unión {d['t_union']:.3f} s, agregado final {d['t_final']:.3f} s")
            store.progress(job_id, 80, 100, "Control Ec. 25")
            seq = run.sequential()
            cmp_ = run.compare()
            ok = (cmp_["filas_r1"] == cmp_["filas_sec"] == cmp_["coinciden"] and cmp_["conteos_distintos"] == 0
                  and cmp_["dif_max"] < 1e-6)
            log(f"Ec. 25 directa: {seq['t_secuencial']:.3f} s · R1 = {cmp_['filas_r1']} puntos · diferencia máxima "
                f"{cmp_['dif_max']:.2e} → {'coinciden' if ok else 'NO COINCIDEN'}")
            if not ok:
                raise ValueError(f"La agregación fragmentada no coincide con la directa: {cmp_}")
            j = run.join(run_id)
            log(f"Ec. 27: R3 = R1 ⋈ R2 → {j['filas_r3']} filas ({j['filas_r2']} estaciones) en {j['t_join']:.3f} s")
            if j["filas_r3"] == 0:
                raise ValueError("R3 quedó vacío: ninguna estación coincide con puntos de reflectancia")
            check()
            rows = run.main.execute(f"SELECT {', '.join(OUT_COLS)} FROM {run.schema}.r3 "
                                    "ORDER BY latitude, longitude").fetchall()

        # ---- dataset para el pipeline
        store.progress(job_id, 92, 100, "Registrando el dataset")
        project = session.get(Project, pid)
        storage = ProjectStorage.for_project(ctx["projects_dir"], pid)
        storage.ensure()
        tmp = storage.path("raw", f"_r3_tmp_{run_id}.csv")
        import pandas as pd

        pd.DataFrame(rows, columns=OUT_COLS).to_csv(tmp, index=False)
        name = csv_name(sat, run_id, irr["sintetico"], sensor)
        try:
            ds, _ = ingest_csv(session, storage, project, Path(tmp), name, int(ctx.get("max_csv_mb") or 200),
                               ctx.get("user_email"))
            save_dataset_mapping(session, storage, project, ds, {
                "dataset_id": ds.id, "x_col": "latitude", "y_col": "longitude", "epsg": 3857, "target_col": "value",
                "feature_cols": ["x", "y", *BANDS]}, ctx.get("user_email"))
            session.commit()
        except Exception:
            session.rollback()
            storage.path("raw", name).unlink(missing_ok=True)      # copia que dejó ingest_csv
            raise
        finally:
            Path(tmp).unlink(missing_ok=True)
        with fr.connect(cfg, sat) as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE corrida_distribuida SET estado = 'terminada', n = %s, procesos = %s, m = %s, "
                    "particiones = %s, t_preparacion = %s, t_particiones = %s, t_union = %s, t_final = %s, "
                    "t_distribuido = %s, t_secuencial = %s, t_join = %s, filas_r1 = %s, filas_r2 = %s, filas_r3 = %s, "
                    "dif_max = %s WHERE id = %s",
                    (n, d["procesos"], d["m"], d["procesos"], t_prep, d["t_particiones"], d["t_union"], d["t_final"],
                     d["t_distribuido"], seq["t_secuencial"], j["t_join"], cmp_["filas_r1"], j["filas_r2"],
                     j["filas_r3"], cmp_["dif_max"], run_id))
                with conn.cursor() as cur:
                    cur.executemany("INSERT INTO medicion_distribuida (corrida_id, procesos, repeticion, n, segundos, "
                                    "procesos_pg) VALUES (%s, %s, %s, %s, %s, %s)",
                                    [(run_id, m["procesos"], m["repeticion"], m["n"], m["segundos"],
                                      m["procesos_pg"]) for m in measures])
    except fr.Cancelled:
        _mark_failed(cfg, sat, run_id)
        raise DistributedCancelled()
    except BaseException:
        _mark_failed(cfg, sat, run_id)
        raise

    log(f"Dataset «{name}» registrado y activo ({len(rows)} filas, irradiancia "
        f"{'SINTÉTICA' if irr['sintetico'] else 'medida'}): listo para el pipeline")
    result.update(n=n, procesos=d["procesos"], m=d["m"], tiempos={
        "preparacion": t_prep, "particiones": d["t_particiones"], "union": d["t_union"], "final": d["t_final"],
        "distribuido": d["t_distribuido"], "secuencial": seq["t_secuencial"], "join": j["t_join"]},
        control=cmp_, r3=j["filas_r3"], dataset_id=ds.id, dataset=name, medicion=summary)
    return result


def run_index(cfg: dict, sat: str, pid: int) -> list[tuple]:
    """(creado, satélite, id) de todas las corridas del proyecto, para paginar sin traer el detalle."""
    try:
        with fr.connect(cfg, sat) as conn:
            if not conn.execute("SELECT to_regclass('public.corrida_distribuida') IS NOT NULL").fetchone()[0]:
                return []
            return [(r[1], sat, r[0]) for r in conn.execute(
                "SELECT id, creado FROM corrida_distribuida WHERE proyecto_id = %s", (pid,)).fetchall()]
    except Exception:          # base sin crear o sin conexión: la página ya muestra ese estado
        return []


def list_runs(cfg: dict, sat: str, pid: int, ids: list[int]) -> list[dict]:
    """Detalle de las corridas indicadas con su resumen de medición. Ignora bases o tablas que no existen."""
    if not ids:
        return []
    try:
        with fr.connect(cfg, sat) as conn:
            if not conn.execute("SELECT to_regclass('public.corrida_distribuida') IS NOT NULL").fetchone()[0]:
                return []
            cur = conn.execute(
                "SELECT id, estado, fecha_desde, fecha_hasta, n, procesos, m, t_preparacion, t_particiones, t_union, "
                "t_final, t_distribuido, t_secuencial, t_join, filas_r1, filas_r2, filas_r3, dif_max, "
                "irradiancia_sintetica, perfil, creado FROM corrida_distribuida WHERE proyecto_id = %s "
                "AND id = ANY(%s)", (pid, list(ids)))
            cols = [c.name for c in cur.description]
            runs = [dict(zip(cols, r)) for r in cur.fetchall()]
            for r in runs:
                ms = conn.execute("SELECT procesos, repeticion, n, segundos, procesos_pg FROM medicion_distribuida "
                                  "WHERE corrida_id = %s ORDER BY procesos, repeticion", (r["id"],)).fetchall()
                r["medicion"] = fr.summarize([{"procesos": m[0], "segundos": m[3]} for m in ms])
                for k in ("fecha_desde", "fecha_hasta"):
                    r[k] = str(r[k]) if r[k] else ""
                r["creado"] = str(r["creado"])[:16]
                r["satellite"] = sat
            return runs
    except PgError:
        return []
    except Exception:
        return []


def r3_frame(cfg: dict, sat: str, pid: int, run_id: int):
    import pandas as pd

    with fr.connect(cfg, sat) as conn:
        ok = conn.execute("SELECT 1 FROM corrida_distribuida WHERE id = %s AND proyecto_id = %s",
                          (run_id, pid)).fetchone()
        if not ok:
            raise ValueError("Corrida no encontrada")
        rows = conn.execute(f"SELECT {', '.join(OUT_COLS)}, sintetico FROM dataset_r3 WHERE corrida_id = %s "
                            "ORDER BY latitude, longitude", (run_id,)).fetchall()
    return pd.DataFrame(rows, columns=[*OUT_COLS, "irradiancia_sintetica"])
