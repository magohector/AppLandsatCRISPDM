# PLAN · Sprint 8: procesamiento distribuido y dataset R3 de entrada al pipeline (módulo 3 del TFM)

Este sprint implementa el procesamiento distribuido descrito en el TFM de Héctor Mora Paz (UNIR, 2019), §4.1.3.
Parte de la reflectancia que guarda el módulo 2 (sprint 7) en PostgreSQL. Produce **R3**, el dataset de entrada al
pipeline de modelado.

El artículo no se descargó del repositorio de UNIR. Este plan se basa en el resumen de §4.1.3 que Héctor escribió
en el chat (15/12/2026).

## 0. Alcance pedido por Héctor

**Datos en PostgreSQL**
- Landsat 7: discarded, date_landsat, reflectance, irradiance.
- MODIS: irradiance, cloud, date_MODIS, bands_7.

«Es necesario realizar una agrupación y un producto cartesiano. La agrupación corresponde a encontrar el promedio
general de cada banda por latitud y longitud, y el producto cartesiano al muestreo de estaciones meteorológicas.»

| Ecuación | Definición | Implementación |
|---|---|---|
| 25 | R1 = γ_pk, avg(x1)..avg(xn) (A), A = reflectance, pk = (latitud, longitud) | `fragment.sql_sequential`: consulta directa, se usa como **control** |
| 26 | R2 = π*(B), B = irradiance_grid_450 | tabla `irradiancia_grid_450` del proyecto. Su valor es **sintético** |
| 27 | R3 = R1 ⋈ R2 | `fragment.sql_join`: une por pk y escribe en `dataset_r3` |
| 28 | m = n/core; R(k,m) = γ_pk, Σx1..Σxn, count(*) | `fragment.partitions` y `sql_partition`: **cada partición en su propio proceso de PostgreSQL** |
| 29 | R0 = ∪ALL R(i,j), i = k·m, j = i+t | `fragment.sql_union`. t = m, o lo que reste hasta n |
| 30 | R1 = γ_pk, Σxi / Σcount (R0) | `fragment.sql_final` |

Sobre la fragmentación, el TFM dice: «se fragmentó la operación de agrupación en varias agrupaciones, consolidadas en
tablas concretas con scripts ejecutados en paralelo dentro del motor de base de datos». Además, cada consulta de una
partición corría en un proceso de PostgreSQL separado.

**Pedido adicional de Héctor.** El TFM no documentó cuántos procesos dan el mejor tiempo. Ese número se busca
midiendo, según los recursos del equipo y la configuración de PostgreSQL, y se documenta. Las mediciones están en §8
y en ARQUITECTURA_SPRINT8 §5.

**Irradiancia.** R2 usa datos **sintéticos** con la misma estructura y distribución que el objetivo `value` de
`landsat_model.csv`. Se marcan como sintéticos en la app (aviso en la página, nombre del dataset y columna
`sintetico`) y en esta documentación.

## 1. Objetivos

1. Calcular R1 (Ec. 25) de forma distribuida (Ec. 28-30), con p procesos de PostgreSQL en paralelo.
2. Verificar en cada corrida que el resultado fragmentado es igual al de la consulta directa.
3. Medir el tiempo con p = 1, 2, 3, 4, 6, 8, 12… y elegir p con datos, no a ojo.
4. Generar R2 sintética reproducible (semilla) y obtener R3 = R1 ⋈ R2.
5. Entregar R3 al pipeline: se registra como dataset activo, con el mapeo confirmado (x = latitude, y = longitude,
   objetivo = value, rasgos = x, y, band1..band7).

## 2. Alcance

**Incluido**
- Nueva página «Distribuido» con:
  - el diagrama de las Ec. 25-30;
  - el perfil del equipo y de PostgreSQL;
  - el formulario de corrida;
  - la lista de trabajos y de corridas;
  - un gráfico de tiempo y aceleración por número de procesos;
  - la descarga del CSV de R3.
- Tablas nuevas en cada base por satélite: `irradiancia_grid_450`, `corrida_distribuida`, `medicion_distribuida` y
  `dataset_r3`.
- Trabajo en segundo plano, cancelable, con registro paso a paso.

**No incluido**
- Irradiancia real de estaciones (no hay fuente en la app).
- Un clúster con varias máquinas: el paralelismo ocurre dentro de un solo servidor PostgreSQL, como en el TFM.

## 3. Decisiones de diseño

| Decisión | Motivo |
|---|---|
| Una conexión psycopg por partición, lanzadas con un `ThreadPoolExecutor` | Cada conexión es un proceso backend de PostgreSQL. La app registra el `pg_backend_pid()` de cada partición y comprueba que hay p procesos distintos |
| `max_parallel_workers_per_gather = 0` en las conexiones de las particiones | Que el paralelismo lo dé solo la fragmentación del TFM, no los trabajadores propios de PostgreSQL |
| A se materializa numerada (`rn`) **en el orden de la pk** y con índice BRIN sobre `rn` | Así cada partición agrupa puntos distintos. Numerada por id (= por fecha), cada partición contenía casi todos los puntos y más procesos tardaban más (medido: 1 proceso 3,9 s; 12 procesos 33 s) |
| Tablas intermedias **UNLOGGED** en un esquema temporal `dp_<corrida>`, que se borra al final | Son tablas concretas, como en el TFM, pero sin escribir WAL. Bajó la mediana de 3 procesos de 3,19 s a 1,94 s |
| «auto» mide con 1, 2, 3, 4, 6, 8, 12… procesos, hasta 2 × núcleos lógicos y hasta las conexiones libres | Respeta `max_connections`, las conexiones reservadas y las activas |
| Elige el **menor p a menos de 5 % del más rápido** | No ocupa procesos sin ganancia |
| El orden de las repeticiones se alterna (1→12, 12→1, …) | Reparte el efecto de la caché caliente o fría |
| Control con la Ec. 25 en cada corrida: mismos puntos, mismos conteos y diferencia menor que 10⁻⁶ | Si algo no coincide, la corrida falla y no se registra el dataset |
| R3 conserva los nombres `latitude` y `longitude` de landsat_model.csv (latitude = x EPSG:3857) | La misma estructura que ya consume el pipeline, sin cambiar nada aguas abajo |
| Credenciales de PostgreSQL solo en memoria (ctx), nunca en `params_json` | Igual que en el sprint 7 |

## 4. Historias de usuario y criterios de aceptación

**HU-8.1 · Como investigador quiero agrupar la reflectancia por punto de forma distribuida.**
- Se ejecutan las Ec. 28-30 con p procesos.
- El log muestra m y el número de procesos de PostgreSQL distintos.
- R1 coincide con la Ec. 25.

**HU-8.2 · Como investigador quiero saber cuántos procesos convienen en mi equipo.**
- La página muestra los núcleos, la RAM, `max_connections`, `work_mem`, `max_worker_processes`,
  `max_parallel_workers` y las conexiones libres.
- «auto» mide, guarda cada medición y grafica la mediana y la aceleración.

**HU-8.3 · Como investigador quiero obtener R3 para el pipeline.**
- R3 se guarda en `dataset_r3` y como dataset activo del proyecto, con el mapeo confirmado.
- Se descarga en CSV.
- Preparación y Modelado lo usan sin pasos manuales. La prueba entrena un SVR.

**HU-8.4 · Como lector del TFM quiero distinguir los datos sintéticos.**
- Hay un aviso en la página.
- El dataset se llama `…_IRRADIANCIA_SINTETICA.csv`.
- La columna `sintetico` vale TRUE en PostgreSQL y aparece la columna `irradiancia_sintetica` en la descarga.

## 5. Requisitos no funcionales

- Las tablas intermedias no quedan en la base: el esquema `dp_*` se borra al terminar, fallar o cancelar.
- La corrida queda como `fallida` si algo sale mal.
- Un solo trabajo distribuido a la vez por proyecto.
- Ninguna prueba usa los servidores reales (5432 y 5433). Usan un PostgreSQL 18 desechable en el puerto 55432.

## 6. Modelo de datos (en cada base: landsat y modis)

- **irradiancia_grid_450**: proyecto_id, x_3857, y_3857, value, sintetico, semilla. UNIQUE (proyecto, x, y).
- **corrida_distribuida**:
  - claves y estado: proyecto_id, fecha_desde, fecha_hasta, estado;
  - tamaños: n, procesos, m, particiones;
  - tiempos: t_preparacion, t_particiones, t_union, t_final, t_distribuido, t_secuencial, t_join;
  - filas: filas_r1, filas_r2, filas_r3;
  - control y contexto: dif_max, irradiancia_sintetica, perfil (JSONB con el equipo y la configuración de PG).
- **medicion_distribuida**: corrida_id, procesos, repeticion, n, segundos, procesos_pg.
- **dataset_r3**: corrida_id, latitude, longitude, band1..band7, n_datos, value, sintetico.

## 7. Impacto en el código

- Nuevo paquete `app/distributed/`:
  - `fragment.py`: Ec. 25-30, conexión por partición, perfil y medición;
  - `irradiance.py`: R2 sintética;
  - `job.py`: el trabajo completo y el registro del dataset.
- `app/blueprints/distributed.py`: página, `/run`, `/status`, `/perfil` y `/corridas/<sat>/<id>.csv`.
- `app/templates/distributed/distribuido.html` y `app/static/js/page_distribuido.js`.
- `app/jobs/runner.py` y `app/extensions.py`: `distributed_runner`, un hilo coordinador.
- `app/jobs/tasks.py`: `task_distributed`.
- `app/blueprints/__init__.py` y `app/templates/base.html`: menú «Distribuido».
- `tests/test_distributed.py`: 16 pruebas, y `tests/test_e2e_distributed.py`: 3 de navegador.

**Revisión independiente del código.** Un agente revisor encontró varios defectos y se corrigieron:
- La cancelación al final de la corrida aparecía como error.
- R3 se registraba antes de que la corrida quedara «terminada».
- El archivo temporal tenía un nombre fijo.
- Los nulos parciales de una banda se manejaban mal. Ahora se cuenta cada banda: Σx/Σcount(x).
- Quedaban esquemas `dp_*` huérfanos.
- La semilla 0 no se respetaba.
- Se aceptaban fechas imposibles.
- Las unidades de memoria del perfil se mostraban mal.

Pendiente menor: cancelar no interrumpe una consulta SQL que ya está en curso. La cancelación se aplica entre pasos.

## 8. Mediciones (servidor de pruebas en este equipo)

**Equipo**
- Intel Core i3-1305U: 5 núcleos (1 de rendimiento con 2 hilos y 4 de eficiencia), 6 hilos.
- 7,7 GB de RAM, con solo 0,4 a 0,7 GB libres durante las pruebas.
- PostgreSQL 18.4, con la configuración por omisión:
  - max_connections 100 (3 reservadas);
  - shared_buffers 128 MB;
  - work_mem 4 MB;
  - max_worker_processes 8;
  - max_parallel_workers 8;
  - max_parallel_workers_per_gather 2.

**Datos**
- Malla de Nariño a 450 m (158 976 puntos) × 12 fechas = **n = 1 907 712 filas**.
- 3 repeticiones por cada p.

Resultados (mediana de 3 repeticiones, en segundos):

| p (procesos) | 1 | 2 | **3** | 4 | 6 | 8 | 12 |
|---|---|---|---|---|---|---|---|
| Ec. 28-30 | 3,42 | 2,68 | **1,94** | 2,23 | 2,57 | 2,47 | 2,56 |
| Aceleración vs. 1 proceso | 1,00 | 1,28 | **1,76** | 1,53 | 1,33 | 1,39 | 1,34 |
| Ec. 28-30 con work_mem = 32 MB | 1,67 | 1,48 | **1,40** | 1,69 | 1,55 | 1,58 | 1,85 |
| Aceleración (work_mem = 32 MB) | 1,00 | 1,13 | **1,19** | 0,99 | 1,08 | 1,06 | 0,91 |

- La consulta directa (Ec. 25), con el paralelismo propio de PostgreSQL (2 trabajadores por gather), tardó
  **4,36 s**. La fragmentada con 3 procesos es 2,2 veces más rápida.
- Datos crudos de cada medición y script para repetirla en `docs/mediciones_sprint8/`.
- Con work_mem = 32 MB la directa tarda 2,29 s y la fragmentada con 3 procesos 1,40 s, 1,6 veces más rápida.
- Recomendación para este equipo: **3 procesos**. Pasar de 3 no mejora: el procesador tiene un solo núcleo de
  rendimiento y poca RAM libre. Ver ARQUITECTURA_SPRINT8 §5 para el efecto de `work_mem` y cómo repetir la medición
  en el servidor real.

## 9. Plan de pruebas

**Sin servidor**
- Particiones: cubren 1..n una sola vez, con t = m o el resto.
- SQL de cada ecuación.
- Mediana, aceleración y elección de p.
- Conexiones libres y candidatos.
- Irradiancia sintética: mínimo y máximo iguales a los de la referencia; media, desviación y cuartiles cercanos;
  crece hacia el oriente; reproducible con la semilla.
- Página sin PostgreSQL, validación de parámetros y acceso solo para administradores.

**Con PostgreSQL (55432)**
- Corrida «auto» completa:
  - 4 procesos distintos;
  - control Ec. 25;
  - R3 de 434 filas con los promedios exactos;
  - el otro proyecto no se mezcla;
  - el esquema temporal se borra;
  - el dataset queda activo;
  - **Preparación + entrenamiento SVR sobre R3**.
- Procesos fijos con periodo, R2 reutilizada.
- Error claro si no hay reflectancia.

**Navegador**: `tests/test_e2e_distributed.py`, con capturas en `docs/capturas_sprint8/`.

## 10. Tareas ordenadas

1. Respaldo `AppLandsatCRISPDM_respaldo_sprint7`. **Hecho.**
2. `fragment.py` (Ec. 25-30) e `irradiance.py`. **Hecho.**
3. Trabajo, ruta, plantilla y JS. **Hecho.**
4. Pruebas (16). **Hecho.**
5. Medición del número de procesos y ajustes (orden por pk, UNLOGGED). **Hecho.**
6. e2e, capturas y zip.
7. Con el servidor real: Héctor configura `PG_*` en `.env` y ejecuta «auto» en la página para medir su equipo.

## 11. Definición de terminado

- Pruebas en verde.
- R3 registrado y usable por el pipeline.
- Medición documentada.
- Los datos sintéticos están marcados en la app y en la documentación.
- Capturas y zip generados.
