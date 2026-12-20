# ARQUITECTURA SPRINT 6 — Descarga de imágenes satelitales en segundo plano (módulo 1)

Plan y criterios en `PLAN_SPRINT6.md`. Respaldo previo: `../AppLandsatCRISPDM_respaldo_sprint5`.

## 0. Reglas y hallazgos

### 0.1 Reglas
- Sin bibliotecas nuevas: `requests` (ya instalado) y la librería estándar.
- Reutilizar `Job`, `JobStore`, `JobRunner`, `job_dict`, `admin_required`, CSRF, `log_action` y el estilo de las páginas.
- Credenciales solo en memoria (`ctx`), nunca en `job.params_json`.
- Ningún archivo a medias con nombre final (`.part` + renombrado).

### 0.2 Hallazgos verificados en vivo (14/12/2026)
| Tema | Hallazgo | Consecuencia |
|---|---|---|
| Firma SAS | El token es por cuenta y contenedor de Azure; MODIS guarda COG (`modis-061-cogs`) y HDF (`modis-061`) en contenedores distintos | `/api/sas/v1/token/{cuenta}/{contenedor}` con caché por contenedor (firmar por colección daba HTTP 403) |
| Paginación | `next` con `method: POST` y `body` | `_next_link` soporta GET, POST y `merge` |
| Fechas | MOD09A1 trae `start_datetime`, no `datetime` | `acquired = datetime or start_datetime` |
| Nubosidad | MOD09A1 no trae `eo:cloud_cover` | Filtro en el servidor solo si `cloud_filter=True`; en el cliente cuando el dato existe |
| Bandas | `mtl.json` ya trae extensión | `file_name()` no la duplica |

## 1. Catálogo (`app/satellite/catalog.py`)
`SATELLITES = {satélite: {label, products: [{key, label, bands, default_bands, cloud_filter, providers: {proveedor: {collection, query?}}}]}}`.

| Satélite | Producto | Planetary Computer | Earthdata | Copernicus |
|---|---|---|---|---|
| landsat7 | `landsat-c2-l2` (`query: platform in [landsat-7]`) | sí | — | — |
| modis | `modis-09A1-061`, `modis-09Q1-061`, `modis-11A2-061`, `modis-43A4-061` | sí | `MOD09A1_061`, `MOD09Q1_061`, `MOD11A2_061`, `MCD43A4_061` | — |
| sentinel2 | `sentinel-2-l2a` | sí | — | `sentinel-2-l2a` |

`PROVIDERS = {proveedor: {label, requires: [variables .env]}}`. `client_catalog()` entrega a la página solo lo
necesario. Agregar un producto = una entrada en el diccionario.

## 2. Proveedores (`app/satellite/providers.py`)
- `http_session()`: `requests.Session` con `Retry(total=3, backoff_factor=2, 429/5xx, GET y POST)`. Es el
  punto que las pruebas reemplazan.
- `Provider(name, config, session=None)`: lanza `ProviderError` si faltan credenciales (`missing_credentials`).
- `search(satellite, product, bbox, date_from, date_to, max_cloud, bands, limit) → [Scene]`:
  - Cuerpo STAC: `collections`, `bbox`, `datetime` (`AAAA-MM-DDT00:00:00Z/AAAA-MM-DDT23:59:59Z`), `limit ≤ 100`,
    `query` (plataforma; `eo:cloud_cover ≤ max` si el producto lo permite) y `sortby` por fecha ascendente
    (Planetary Computer).
  - Pagina hasta `limit` escenas (como máximo 1000 páginas). Descarta las escenas sin ninguna banda pedida.
  - En Copernicus, las URL `s3://` se cambian por `alternate.https` si existe.
- `signed_request(href, collection) → (url, cabeceras)`:
  - **planetary**: añade el token SAS de `{cuenta}/{contenedor}` (caché hasta 5 min antes de `msft:expiry`).
    Las URL que no son de Azure Blob se devuelven igual.
  - **earthdata**: `Authorization: Bearer EARTHDATA_TOKEN`.
  - **copernicus**: token OAuth (`grant_type=password`, `client_id=cdse-public`), en caché hasta `expires_in`.

## 3. Recursos (`app/satellite/resources.py`)
- `snapshot(path)`: CPU (`os.cpu_count`), RAM total y libre (`psutil` si existe; si no,
  `GlobalMemoryStatusEx` en Windows o `/proc/meminfo` en Linux) y disco libre (`shutil.disk_usage` del primer
  ancestro existente).
- `recommended_workers(setting, max_workers, path) → (n, info)`:
  - `auto`: `n = max(1, min(CPU, floor(RAM libre / 0,5 GB), SAT_MAX_WORKERS))`.
  - Un entero fija el valor.
  - `info` se muestra en la página.

## 4. Ejecución en segundo plano
- `app/jobs/runner.py`: `download_runner = JobRunner()`.
- `app/extensions.py`: al iniciar la app,
  `download_runner.configure(executor="thread", workers=recommended_workers(...))` y
  `app.config["SAT_WORKERS_INFO"] = info`.
- `ThreadPoolExecutor(max_workers=n)`: los trabajos que exceden `n` quedan en la cola del ejecutor
  (`job.status = pending`, mensaje "En cola").
- `task_satellite_download(job_id, ctx)` (`app/jobs/tasks.py`):
  1. Si se canceló mientras esperaba → `cancelled` sin empezar.
  2. `running` → `run_download_job` → `done` con resumen, `cancelled` (conserva lo completo) o `error`
     (`ProviderError` con mensaje claro; otra excepción, con traza en el log).
  - Los trabajos huérfanos tras un reinicio los marca `mark_orphans()` (sin cambios).

## 5. Trabajo de descarga (`app/satellite/download.py`)
- `run_download_job(session, store, job_id, ctx)`: busca → por escena y banda llama a `Downloader.fetch` →
  `store.progress(archivos hechos, total, "Escena i de N · X MB")` → `_save_scene` (upsert) y `commit` por escena.
- `Downloader.fetch(href, collection, dest, expected)`:
  - Si `dest` existe con tamaño > 0 (y igual a `expected` si se conoce) → `skip`.
  - Disco libre < `min_free_gb` → `ProviderError` (detiene el trabajo).
  - `GET` en streaming, bloques de 1 MiB a `dest.part`; `check_cancel()` cada 2 s; verificación contra
    `Content-Length`; `part.replace(dest)`. `finally` borra el `.part`.
  - Un error en una banda se registra y el trabajo sigue (la escena queda *parcial*); la falta de disco lo detiene.
- Rutas: `<raíz>/<satélite>/<producto>/<escena saneada>/<file_name(banda, href)>`, donde la raíz es
  `SAT_DOWNLOAD_DIR/<pid>` o `instance/projects/<pid>/satellite`.
- Resumen (`job.result_json`): `scenes`, `files_ok`, `files_skipped`, `files_error`, `bytes`, `dir` y
  `errors[≤50]`.

## 6. Modelo (`app/models.py`)
`SatelliteScene` (`satellite_scene`), con `UniqueConstraint(project_id, provider, collection, item_id)`. `job_id`
va sin FK (mismo criterio H12 que `pipeline_graph.last_job_id`). La propiedad `assets` lee `assets_json`. La
tabla la crea `ensure_schema()` → `create_all()`.

## 7. API (`app/blueprints/satellite.py`, prefijo `/projects/<pid>/satelital`, todas con `admin_required`)
| Método y ruta | Entrada | Salida |
|---|---|---|
| `GET ""` | — | Página `satellite/descarga.html` |
| `POST /search` | formulario (JSON) | `{total, files, scenes[≤50], params}`; no crea trabajos |
| `POST /download` | formulario (JSON) | **202** `{job_id, workers}`; 400 con mensaje si la validación falla, faltan credenciales o falta disco |
| `POST /jobs/<jid>/retry` | — | **202** `{job_id}` con los mismos parámetros; 400 si sigue en curso; 404 si no es del proyecto |
| `GET /status` | — | `{jobs[20] (job_dict + params), scenes[300], workers, running, queued, resources}` |

La cancelación usa la ruta existente `POST /api/jobs/<jid>/cancel`.
Validación (`_params`): satélite y producto del catálogo; proveedor disponible para el producto; bandas ⊂ las del
producto (si no se envían, las predeterminadas); bbox de 4 números con oeste < este y sur < norte en grados (por
defecto el del shape activo); nubosidad entre 0 y 100 o vacía; `1 ≤ max_scenes ≤ SAT_MAX_SCENES`; fechas
presentes y ordenadas.

## 8. Interfaz
- Menú: `base.html` añade "Satélite" (`fa-satellite`) junto a "Pipeline"; miga "Descarga satelital".
- `descarga.html`: franja de recursos, formulario, tabla de descargas y tabla de escenas.
  `window.SAT = {catalog, providers, jobs, scenes}`.
- `page_satelital.js`: rellena productos, proveedores (deshabilitados si faltan credenciales) y bandas; vista
  previa; lanzar, cancelar y relanzar. Consulta `/status` cada 2 s si hay trabajos activos y cada 15 s si no.
  Todo el texto con `textContent`.

## 9. Configuración (`.env`)
| Variable | Por defecto | Uso |
|---|---|---|
| `SAT_DOWNLOAD_WORKERS` | `auto` | Descargas simultáneas (`auto` o un entero) |
| `SAT_MAX_WORKERS` | 4 | Tope del modo automático |
| `SAT_MIN_FREE_GB` | 2 | Espacio libre mínimo para lanzar o continuar una descarga |
| `SAT_MAX_SCENES` | 200 | Escenas máximas por descarga |
| `SAT_HTTP_TIMEOUT` | 120 | Tiempo límite de lectura (s) |
| `SAT_DOWNLOAD_DIR` | vacío | Raíz de descargas (vacío = `instance/projects/<id>/satellite`) |
| `PC_SUBSCRIPTION_KEY` | vacío | Opcional, más cuota en Planetary Computer |
| `EARTHDATA_TOKEN` | vacío | NASA Earthdata (urs.earthdata.nasa.gov → *Generate Token*) |
| `CDSE_USER`, `CDSE_PASSWORD` | vacío | Copernicus Data Space |

`TestConfig`: `SAT_DOWNLOAD_WORKERS="2"`, `SAT_MIN_FREE_GB=0` y credenciales vacías.

## 10. Pruebas
| Archivo | Pruebas | Notas |
|---|---|---|
| `tests/test_satellite.py` | 24 | Sin red: `FakeHTTP` reemplaza `providers.http_session` (STAC de 2 páginas, token SAS, archivos, errores 404, latencia) |
| `tests/test_e2e_satellite.py` | 3 (`-m e2e`) | Playwright + Chrome (`CHROME_PATH`); navegador limitado a 127.0.0.1; `SAT_E2E_REAL=1` usa Planetary Computer; `CAPTURAS=1` genera `docs/capturas_sprint6/` |

Las pruebas que dependen de datos (de sprints anteriores) necesitan `LANDSAT_TEST_DATA` apuntando a
`../Conferencia UDENAR` (la carpeta `insumos` que buscan por defecto no existe en este equipo).

## 11. Diagramas

### 11.1 Flujo de una descarga
```
Navegador                 Flask (satellite.py)            download_runner (hilo)            Proveedor STAC / Blob
   | POST /download  ───────▶ _params() · disco ≥ mínimo
   |                         Job(pending) · commit
   |                         submit(task, ctx+credenciales) ─▶ [cola si hay n activos]
   | ◀─── 202 {job_id}                                          task_satellite_download
   |                                                             running ── search() ───────────▶ POST /search (+ next)
   |                                                             por banda: signed_request() ───▶ GET token SAS (caché)
   |                                                                        fetch() .part ──────▶ GET archivo (1 MiB)
   |                                                                        cancelado? (2 s)
   |                                                             upsert satellite_scene · commit
   | GET /status (2 s) ─────▶ job_dict + escenas                 finish(done | cancelled | error)
```

### 11.2 Componentes
```
app/blueprints/satellite.py ──▶ app/satellite/catalog.py
          │                     app/satellite/providers.py ──▶ requests (reintentos)
          │                     app/satellite/resources.py
          ▼
app/jobs/runner.py (download_runner) ──▶ app/jobs/tasks.py::task_satellite_download
                                                   ▼
                                     app/satellite/download.py ──▶ JobStore (progreso, log, cancelación)
                                                   ▼
                                     models.SatelliteScene  ──▶  módulo 2 (preprocesamiento)
```
