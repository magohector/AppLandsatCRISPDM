# ARQUITECTURA · Sprint 8: procesamiento distribuido (módulo 3)

## 1. Vista general

```
 módulo 2 (sprint 7)                     módulo 3 (sprint 8)                                      pipeline (sprints 1-5)
 ───────────────────                     ───────────────────                                      ──────────────────────
 BD landsat / BD modis                   página «Distribuido» ──POST /run──► distributed_runner (1 hilo)
   reflectancia ───────────────► A ──► Ec. 28 (p conexiones = p procesos de PostgreSQL, en paralelo)
                                         │   R(0) R(1) … R(p-1)     tablas UNLOGGED en el esquema dp_<corrida>
                                         ▼
                                      Ec. 29  R0 = ∪ALL R(k)
                                      Ec. 30  R1 = Σx / Σcount           ◄── control: Ec. 25 directa (debe coincidir)
   irradiancia_grid_450 (SINTÉTICA) ─► Ec. 26  R2 = π*(B)
                                      Ec. 27  R3 = R1 ⋈ R2 ──► dataset_r3 (PG) ──► CSV + Dataset activo ──► Preparación → Modelado
```

Todas las operaciones de datos se ejecutan **dentro de PostgreSQL**. Python solo hace dos cosas:
- coordina: abre las conexiones, lanza las particiones y mide los tiempos;
- genera los valores sintéticos de R2.

## 2. Componentes

| Archivo | Responsabilidad |
|---|---|
| `app/distributed/fragment.py` | DDL de las tablas del módulo, SQL de cada ecuación, conexión por partición (`connect`), perfil del servidor (`server_profile`), conexiones libres (`max_processes`), candidatos, `Run` (esquema temporal, `prepare`, `distributed`, `sequential`, `compare`, `join`, `benchmark`), `summarize` y `best` |
| `app/distributed/irradiance.py` | R2 sintética: elige N puntos con reflectancia, construye un campo suave y lo transforma por rangos a los cuantiles de `value` de landsat_model.csv |
| `app/distributed/job.py` | Trabajo completo: perfil → R2 → corrida → A → medición → Ec. 28-30 → control → R3 → registro del dataset. También `list_runs` y `r3_frame` |
| `app/blueprints/distributed.py` | Rutas: `GET ""`, `GET /status`, `GET /perfil`, `POST /run` y `GET /corridas/<sat>/<id>.csv` |
| `app/jobs/tasks.py · task_distributed` | Envoltura del trabajo: estados, cancelación y errores |
| `templates/distributed/distribuido.html`, `static/js/page_distribuido.js` | Interfaz con polling cada 2 s si hay trabajos activos y cada 15 s si no, y gráfico con Highcharts |

## 3. Una partición = un proceso de PostgreSQL

`Run.distributed(p)` calcula las particiones con `partitions(n, p)`: m = ⌈n/p⌉, i = k·m, j = i + t.

Luego abre **p conexiones nuevas** desde un `ThreadPoolExecutor(p)`. PostgreSQL atiende cada conexión con un proceso
backend propio, así que las p consultas corren en p procesos del servidor al mismo tiempo. Los hilos de Python solo
esperan la respuesta y no compiten por el GIL. Cada conexión:
1. anota `pg_backend_pid()`;
2. desactiva sus trabajadores paralelos (`SET max_parallel_workers_per_gather = 0`);
3. ejecuta `CREATE UNLOGGED TABLE dp_<c>.r_k AS SELECT x_3857, y_3857, Σband…, count(*) … WHERE rn > i AND rn <= j
   GROUP BY x_3857, y_3857`.

La app comprueba que hay p PIDs distintos y lo escribe en el log («4 procesos de PostgreSQL distintos»).

**Preparación de A.**
- `CREATE UNLOGGED TABLE dp_<c>.a AS SELECT row_number() OVER (ORDER BY x_3857, y_3857, id) AS rn, … ORDER BY …`
- Índice BRIN sobre `rn` y ANALYZE.

Numerar en el orden de la pk hace que las particiones contengan puntos distintos. Solo el punto de la frontera
puede quedar repartido entre dos particiones, y la Ec. 30 lo suma correctamente.

**Limpieza.** `Run` es un context manager: el esquema `dp_<corrida>` se borra al salir, incluso con error o
cancelación.

## 4. Control de correctitud

Después de la Ec. 30, `Run.sequential()` ejecuta la Ec. 25 en una sola consulta y `Run.compare()` exige tres cosas:
- el mismo número de puntos;
- los mismos `n_datos` en cada punto;
- una diferencia máxima entre promedios menor que 10⁻⁶.

Cada partición guarda, para cada banda, Σx y count(x), además de count(*). La Ec. 30 divide entonces Σx entre
Σcount(x), igual que `avg` en la Ec. 25, aunque una banda tenga nulos en algunas fechas. `n_datos` es Σcount(*).

En la medición con 1,9 millones de filas, la diferencia fue de 10⁻¹³ (redondeo de punto flotante). Si el control
falla, la corrida termina en error y no se registra el dataset.

## 5. Cuántos procesos: medición y criterio

**Factores que limitan p**
- **Conexiones libres**: `max_connections − superuser_reserved_connections − reserved_connections − activas − 2`.
  La app no supera ese valor.
- **Núcleos**: como máximo se miden 2 × núcleos lógicos del equipo de la app (con PostgreSQL local, son los mismos).
- **Memoria**: cada partición agrega con `work_mem` propio. Con p procesos, la memoria de agregación es hasta
  p × work_mem; si no alcanza, el agregado se vuelca a disco.
- **E/S**: las tablas intermedias son UNLOGGED (sin WAL). Con tablas normales, la mediana con 3 procesos era 3,19 s
  en vez de 1,94 s.
- `max_worker_processes` y `max_parallel_workers` no limitan las particiones, porque son conexiones normales. Sí
  limitan la consulta directa (Ec. 25), que usa trabajadores paralelos propios.

**Criterio.** «auto» mide los candidatos 1, 2, 3, 4, 6, 8, 12… con r repeticiones, en orden alterno. Elige el menor p
cuya mediana está a menos de 5 % de la mejor. Cada medición queda en `medicion_distribuida` y el perfil del servidor
en `corrida_distribuida.perfil`.

**Mediciones en este equipo**

Condiciones:
- Intel i3-1305U: 1 núcleo P con 2 hilos y 4 núcleos E, 6 hilos.
- 7,7 GB de RAM, con 0,2 a 0,7 GB libres.
- PostgreSQL 18.4 local.
- n = 158 976 puntos × 12 fechas = 1 907 712 filas.
- 3 repeticiones.

| Configuración | 1 | 2 | 3 | 4 | 6 | 8 | 12 | Ec. 25 directa | Elegido |
|---|---|---|---|---|---|---|---|---|---|
| A numerada por id, tablas normales, work_mem 4 MB | 3,92 | 4,97 | 6,40 | 9,75 | 16,88 | 23,95 | 33,47 | 2,85 | 1 |
| A por pk, tablas normales, work_mem 4 MB | 4,19 | 4,40 | 3,19 | 3,96 | 3,81 | 3,61 | 3,68 | 3,49 | 3 |
| **A por pk, UNLOGGED, work_mem 4 MB (por omisión)** | 3,42 | 2,68 | **1,94** | 2,23 | 2,57 | 2,47 | 2,56 | 4,36 | **3** |
| A por pk, UNLOGGED, work_mem 32 MB | 1,67 | 1,48 | **1,40** | 1,69 | 1,55 | 1,58 | 1,85 | 2,29 | **3** |

(Medianas en segundos de Ec. 28-30. La preparación de A, que se hace una vez por corrida, tardó 11 a 18 s.)

**Lectura**
1. **Con 3 procesos se obtiene el mejor tiempo en este equipo** (1,76× frente a 1 proceso y 2,2× frente a la
   consulta directa, con la configuración por omisión). Más procesos no ayudan:
   - solo hay un núcleo de rendimiento;
   - la RAM libre es muy poca;
   - cada proceso más añade una tabla, una conexión y su parte de la unión.
2. Con **work_mem = 32 MB**, todo es más rápido, porque la agregación de 159 000 grupos ya no se vuelca a disco. La
   ganancia de fragmentar baja a 1,19×, pero 3 procesos siguen siendo los mejores. Subir `work_mem` es la mejora más
   barata. La condición es que p × work_mem quepa en la RAM libre.
3. Sin el orden por pk, la fragmentación **empeora** el tiempo: cada partición repite casi todos los grupos. Este
   detalle no está en el resumen del TFM y conviene mencionarlo.
4. Con pocos datos, fragmentar no compensa. En la prueba de navegador se usó la reflectancia real del módulo 2 (2
   escenas Landsat 7 de oct-2002, n = 41 195 filas). La consulta directa tardó 0,25 s y la fragmentada 0,41 s con 3
   procesos, porque abrir conexiones y crear tablas cuesta más que el ahorro. La fragmentación rinde con millones de
   filas, cuando se acumulan muchas fechas, como en el TFM.

**En el servidor real (5432).**
1. Configure `PG_*` en `.env`.
2. En «Distribuido», ejecute con «auto (medir)» y 3 repeticiones.
3. La página muestra el perfil (núcleos, RAM, max_connections, work_mem, etc.), el gráfico de mediana y aceleración,
   y el p elegido. Todo queda guardado en `corrida_distribuida` y `medicion_distribuida`.

## 6. Irradiancia sintética (R2)

Los datos de estaciones no están disponibles en la app. R2 se genera así:
1. Se toman N puntos al azar (semilla fija, 434 por omisión) entre los puntos distintos de reflectancia del proyecto.
2. Se construye un campo suave sobre (x, y): una tendencia lineal con el signo de las correlaciones de la referencia
   (corr(value, x) = 0,72 y corr(value, y) = −0,50) más 6 bultos gaussianos y un ruido pequeño.
3. Se transforma por rangos a los 41 cuantiles de `value` de landsat_model.csv (188,5–247,3).

Así, la distribución marginal coincide con la de la referencia, incluida su forma bimodal; los vecinos tienen valores
parecidos; y la variable crece hacia el oriente.

R2 se guarda en `irradiancia_grid_450` con `sintetico = TRUE` y la semilla. Se reutiliza hasta que se pida
«Regenerar».

**Marcas visibles**
- Aviso amarillo en la página.
- «sintética» en cada corrida.
- Nombre del dataset `r3_<sat>_corrida<N>_IRRADIANCIA_SINTETICA.csv`.
- Columna `irradiancia_sintetica` en la descarga.

## 7. Integración con el pipeline

R3 sale con las columnas de landsat_model.csv: `latitude, longitude, band1..band7, value` (latitude = x EPSG:3857).
`job.py` lo registra con los servicios existentes:
1. `ingest_csv`;
2. `save_dataset_mapping` con x_col = latitude, y_col = longitude, epsg = 3857, target_col = value y rasgos x, y,
   band1..band7;
3. commit.

El dataset queda **activo y con el mapeo confirmado**. Preparación, Modelado, Pipeline y Kriging lo usan sin pasos
manuales; la prueba `test_distributed_job_builds_r3_dataset_for_pipeline` llega a entrenar un SVR.

## 8. Seguridad y operación

- Las credenciales de PostgreSQL viajan solo en `ctx`, en memoria. `params_json` no las contiene, y una prueba lo
  verifica.
- Los identificadores SQL (esquema y tablas) se validan como alfanuméricos. Los valores van como parámetros.
- Un trabajo distribuido a la vez por proyecto. Se puede cancelar entre pasos y entre mediciones.
- Las pruebas usan bases desechables `t_*` y `e2e_*` en un PostgreSQL 18 de pruebas (puerto 55432), que se borran al
  final. Nunca tocan 5432 ni 5433.
