"""Medición del número de procesos (Ec. 28-30) en el servidor de pruebas, con reflectancia sintética de tamaño real:
malla de Nariño a 450 m (158 976 puntos) × F fechas. Uso: python medir_procesos.py <app> <puerto> <fechas> <reps>"""
import json
import sys
import time
from pathlib import Path

APP = Path(sys.argv[1])
sys.path.insert(0, str(APP))
from app.distributed import fragment as fr  # noqa: E402
from app.reflectance import pgstore  # noqa: E402

PORT, FECHAS, REPS = int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
cfg = {"PG_HOST": "localhost", "PG_PORT": PORT, "PG_USER": "prueba", "PG_PASSWORD": "", "PG_ADMIN_DB": "postgres",
       "PG_DB_LANDSAT": "bench_landsat", "PG_DB_MODIS": "bench_modis"}
pgstore.ensure_databases(cfg, satellites=("landsat7",))
PID = 1
with fr.connect(cfg, "landsat7") as c:
    have = c.execute("SELECT count(*) FROM reflectancia WHERE proyecto_id = %s", (PID,)).fetchone()[0]
    want = 158976 * FECHAS
    if have != want:
        t = time.time()
        c.execute("TRUNCATE conjunto CASCADE")
        for f in range(FECHAS):
            cid = c.execute("INSERT INTO conjunto (proyecto_id, nombre, producto, fecha_inicio, fecha_fin, escenas, "
                            "resolucion_m) VALUES (%s, %s, 'landsat-c2-l2', %s, %s, '[]', 450) RETURNING id",
                            (PID, f"bench_{f}", f"2002-{f % 12 + 1:02d}-01", f"2002-{f % 12 + 1:02d}-28")).fetchone()[0]
            c.execute(
                "INSERT INTO reflectancia (conjunto_id, proyecto_id, punto_id, x_3857, y_3857, fecha, escena, band1, "
                "band2, band3, band4, band5, band6, band7) SELECT %s, %s, g, -8800000 + (g %% 544) * 450 + 225, "
                "300000 - (g / 544) * 450 - 225, %s, 'sintetica', random()*0.1, random()*0.1, random()*0.1, "
                "0.2+random()*0.2, random()*0.2, 290+random()*10, random()*0.1 FROM generate_series(0, 158975) g",
                (cid, PID, f"2002-{f % 12 + 1:02d}-15"))
        c.execute("VACUUM ANALYZE reflectancia")
        print(f"sembradas {want} filas en {time.time() - t:.0f} s", flush=True)

prof = fr.server_profile(cfg, "landsat7")
print(json.dumps(prof, ensure_ascii=False), flush=True)
cands = fr.candidates(prof)
with fr.Run(cfg, "landsat7", 999999, PID) as run:
    n, tp = run.prepare(None, None)
    print(f"n = {n}, preparación {tp:.2f} s, candidatos {cands}", flush=True)
    seqs = []
    for _ in range(REPS):
        seqs.append(run.sequential()["t_secuencial"])
    ms = run.benchmark(cands, REPS, lambda m: print(f"  {m['procesos']:>2}p rep{m['repeticion']}: "
                                                      f"{m['segundos']:.3f} s ({m['procesos_pg']} backends)",
                                                      flush=True))
    run.distributed(fr.best(fr.summarize(ms)))
    run.sequential()
    print("control:", run.compare())
summary = fr.summarize(ms)
print("directa Ec.25 (mediana):", sorted(seqs)[len(seqs) // 2])
for r in summary:
    print(f"{r['procesos']:>3} procesos: mediana {r['mediana']:.3f} s · mín {r['minimo']:.3f} · ×{r['aceleracion']:.2f}"
          f" · eficiencia {r['eficiencia']:.2f}")
print("elegido:", fr.best(summary))
out = Path(__file__).resolve().parent.parent / f"medicion_sprint8_{FECHAS}f.json"
out.write_text(json.dumps({"perfil": prof, "n": n, "secuencial": seqs, "medidas": ms, "resumen": summary},
                          ensure_ascii=False, indent=1), encoding="utf-8")
