# PLAN · Sprint 6: descarga de imágenes satelitales por periodo (módulo 1 del TFM)

Autor: Claude (Opus 5.5), sesión de Claude Code del 14/12/2026. Arquitectura en `ARQUITECTURA_SPRINT6.md`.
Origen: evento "Proyecto maestria" (14/12/2026), punto 1: *"Crear un nuevo módulo para la descarga de imágenes
satelitales en un periodo dado para un satélite (Landsat 7, Modis, Sentinel), permitir varios procesos de descarga
de acuerdo a los recursos del servidor disponibles y dejarlos en background."*
Respaldo previo: `../AppLandsatCRISPDM_respaldo_sprint5` (código + `instance`, sin `app_web`).

Hallazgos que condicionan el plan (verificados en vivo el 14/12/2026 sobre el bbox de Nariño):
- **Microsoft Planetary Computer** publica por STAC, **sin cuenta**, las tres familias pedidas: `landsat-c2-l2`
  (Landsat 4–9; Landsat 7 se filtra con `platform = landsat-7`), MODIS 6.1 (`modis-09A1-061`, `modis-09Q1-061`,
  `modis-11A2-061`, `modis-43A4-061`, entre otras) y `sentinel-2-l2a`. Las 5 colecciones responden y paginan con
  un enlace `next` de método POST.
- Las URL de los archivos están en Azure Blob y se firman con un token SAS anónimo **por cuenta y contenedor**
  (`/api/sas/v1/token/{cuenta}/{contenedor}`). Firmar por colección falla con HTTP 403 en MODIS, porque los COG
  (`modis-061-cogs`) viven en otro contenedor que el HDF (`modis-061`).
- MOD09A1 no trae `datetime` (usa `start_datetime`) ni `eo:cloud_cover`; un filtro de nubes en el servidor lo
  excluiría por completo.
- Algunas claves de banda ya traen extensión (`mtl.json`).
- `requests` ya está en `app_web` (dependencia transitiva); no hay `psutil` ni clientes STAC. **No se añade
  ninguna biblioteca** (solo se declara `requests` en `requirements.txt`).
- `JobRunner`, `Job` y `JobStore` ya resuelven progreso, log, cancelación y trabajos huérfanos tras reinicio;
  `ensure_schema()` llama a `create_all()`, así que una tabla nueva se crea sola en bases existentes.

## 1. Objetivos
1. **Descargar por periodo**: para un satélite y producto, todas las escenas de un rango de fechas sobre el área del
   proyecto, con filtro de nubosidad, tope de escenas y bandas elegidas.
2. **Varias descargas en segundo plano** según los recursos del servidor (CPU, RAM, disco), con cola, progreso,
   cancelación y reanudación.
3. **Sin credenciales inventadas**: funcionar sin cuenta (Planetary Computer) y dejar configurables los
   proveedores que sí la exigen.
4. **Dejar el insumo del módulo 2**: inventario de escenas y archivos en la base de datos.
5. **No romper nada**: las pruebas existentes siguen en verde.

## 2. Alcance
**Dentro:** catálogo de satélites/productos/bandas; búsqueda STAC paginada; vista previa; descarga de bandas
(GeoTIFF/COG, HDF, metadatos); grupo de hilos propio para descargas, con tamaño según recursos; control de espacio
en disco; cancelar y reanudar; tabla `satellite_scene`; página **Satélite** por proyecto; proveedores Planetary
Computer (probado), NASA Earthdata y Copernicus (configurables).

**Fuera:** recorte, mosaico, reproyección, corrección o cálculo de reflectancia/irradiancia (módulo 2);
PostgreSQL por satélite (módulo 2); descarga por polígono exacto (se usa el bbox); descargas programadas;
borrar escenas desde la interfaz; USGS M2M (exige aprobación de acceso).

## 3. Decisiones de diseño
- **D1. STAC como interfaz única.** Los tres proveedores hablan STAC; un solo cliente (`Provider`) con
  autenticación por proveedor. Sin `pystac-client` ni `planetary-computer`: unas 200 líneas con `requests`.
- **D2. Planetary Computer por defecto.** Cubre Landsat 7, MODIS y Sentinel-2 sin cuenta. Earthdata (token
  *bearer*) y Copernicus (OAuth con usuario y contraseña) quedan como opción en `.env`.
- **D3. Grupo de hilos propio (`download_runner`).** Las descargas son E/S de red: hilos, no procesos, y separados
  de `job_runner` para no bloquear kriging ni búsquedas.
- **D4. Descargas simultáneas según recursos.** `SAT_DOWNLOAD_WORKERS=auto` →
  `min(CPU, RAM libre / 0,5 GB, SAT_MAX_WORKERS)`, calculado al iniciar la app; un entero lo fija. Lo que exceda
  espera en cola (estado *pendiente*).
- **D5. Reanudable por diseño.** Ruta determinista por escena y banda; un archivo completo (tamaño esperado) se
  salta. "Relanzar" = reanudar, también tras un reinicio.
- **D6. Escritura atómica.** `.part` y renombrado al terminar, con verificación de tamaño; cancelar borra el
  `.part` en curso.
- **D7. Credenciales fuera de la base de datos.** Viajan solo en el `ctx` en memoria del trabajo, nunca en
  `job.params_json`.
- **D8. Área = bbox del shape activo** (EPSG:4326, ya guardado en `shape.bbox_4326_json`), editable.
- **D9. Nubosidad.** En el servidor solo para productos que siempre la informan (Landsat, Sentinel); en el
  cliente, cuando el dato existe, para el resto (MODIS).
- **D10. Navegación.** Entrada "Satélite" junto a "Pipeline": no es una fase CRISP-DM, sino una fuente de datos.

## 4. Historias de usuario y criterios de aceptación
| # | Historia | Criterios de aceptación |
|---|---|---|
| H1 | Como investigador quiero elegir satélite, producto, periodo, nubosidad, número de escenas y bandas | El producto cambia con el satélite y las bandas con el producto; hay bandas predeterminadas; el área se precarga desde el shape activo; errores de validación claros (fechas, bbox, bandas, nubosidad, tope) |
| H2 | Quiero ver qué se descargaría antes de descargar | "Buscar" lista fecha, escena, plataforma, nubosidad y bandas, sin crear trabajos ni descargar archivos |
| H3 | Quiero lanzar varias descargas y que sigan en segundo plano | Respuesta 202 inmediata; varias a la vez hasta el límite; el resto en cola; progreso por archivos y log en la página; se puede cerrar la página |
| H4 | Quiero cancelar y reanudar | Cancelar detiene en ≤ 2 s sin dejar `.part`; "Relanzar" salta lo ya descargado (0 descargas repetidas) |
| H5 | Quiero que el servidor no se quede sin disco | No se lanza ni continúa una descarga si el espacio libre baja de `SAT_MIN_FREE_GB` |
| H6 | Quiero usar mis cuentas de NASA o Copernicus si las tengo | Proveedor deshabilitado y mensaje con la variable que falta si no hay credenciales; las credenciales no se guardan en la base de datos |
| H7 | Como módulo 2 necesito saber qué hay descargado | `satellite_scene` con escena, fecha, nubosidad, bbox, carpeta, archivos por banda (ruta y bytes) y estado (completa, parcial o error) |

## 5. Requisitos no funcionales
- Sin bibliotecas nuevas; compatible con SQLite y PostgreSQL.
- Memoria acotada: lectura en bloques de 1 MiB (no se carga un archivo completo en memoria).
- Reintentos HTTP (429/5xx) con espera exponencial; tiempos límite configurables (`SAT_HTTP_TIMEOUT`).
- Todo el texto de la página en español; datos del servidor insertados con `textContent` (sin `innerHTML`).
- Rutas protegidas con `admin_required` y CSRF, como el resto de la app.

## 6. Modelo de datos
Tabla nueva `satellite_scene` (única por proyecto + proveedor + colección + escena): `job_id`, `satellite`,
`product`, `provider`, `collection`, `item_id`, `platform`, `acquired_at`, `cloud_cover`, `bbox_json`, `folder`,
`assets_json` (`{banda: {path, bytes}}`), `status` y `created_at`. Los trabajos usan la tabla `job` existente con
`kind = "sat_download"`. Sin cambios en tablas existentes.

## 7. Impacto en el código
Nuevos: `app/satellite/{__init__,catalog,providers,resources,download}.py`, `app/blueprints/satellite.py`,
`app/templates/satellite/descarga.html`, `app/static/js/page_satelital.js`, `tests/test_satellite.py`,
`tests/test_e2e_satellite.py`.
Modificados: `app/config.py` (variables `SAT_*` y credenciales), `app/extensions.py` (configura
`download_runner`), `app/jobs/runner.py` (`download_runner`), `app/jobs/tasks.py` (`task_satellite_download`),
`app/models.py` (`SatelliteScene`), `app/blueprints/__init__.py`, `app/templates/base.html` (menú),
`requirements.txt`, `.env.example` y `README.md`.

## 8. Riesgos
| Riesgo | Mitigación |
|---|---|
| Volumen: una banda Landsat pesa decenas de MB y una escena completa cientos | Bandas elegibles, tope de escenas, vista previa, control de disco |
| Cambios en la API o en las colecciones de Planetary Computer | Catálogo en un solo archivo; pruebas sin red que fijan el contrato |
| Token SAS que caduca en descargas largas | Caché por contenedor que se renueva 5 min antes de caducar |
| Reinicio del servidor con descargas en curso | `mark_orphans` las marca en error; "Relanzar" continúa |
| RAM libre baja → 1 descarga simultánea | `SAT_DOWNLOAD_WORKERS` permite fijar el valor |
| Earthdata y Copernicus sin probar en vivo | Indicado en la documentación y en este plan; probar al tener cuentas |

## 9. Plan de pruebas
- **Unidad y rutas, sin red** (`tests/test_satellite.py`, 24): paginación STAC, filtros de nubes y bandas, tope,
  MODIS sin nubosidad, fechas inválidas, firma por cuenta/contenedor y caché, credenciales faltantes y *bearer*,
  nombres de archivo, descargas simultáneas según recursos, límite real del grupo de hilos, página y menú, vista
  previa sin descargas, 7 casos de validación, proveedor sin credenciales, disco insuficiente, descarga completa
  con reanudación (0 repetidas), escena parcial y cancelación en curso sin `.part`.
- **Navegador** (`tests/test_e2e_satellite.py`, 3, Playwright + Chrome): formulario y catálogo, vista previa sin
  trabajos, descarga en segundo plano hasta *terminado* y reanudación. Sin red por defecto; `SAT_E2E_REAL=1` usa
  Planetary Computer; `CAPTURAS=1` genera `docs/capturas_sprint6/`.
- **En vivo**: búsqueda de las 5 colecciones y descarga real de `mtl.json` (Landsat 7) y `sur_refl_state_500m`
  (MOD09A1, GeoTIFF 2400 × 2400 legible con rasterio).
- **Regresión**: suite completa (`-m "not acceptance and not e2e"`).

## 10. Tareas ordenadas
1. [x] Respaldo `AppLandsatCRISPDM_respaldo_sprint5`.
2. [x] Verificar en vivo las colecciones, las bandas y la firma.
3. [x] Catálogo, proveedores y recursos.
4. [x] Trabajo de descarga, tabla `satellite_scene`, `download_runner` y tarea.
5. [x] Blueprint, plantilla, JS y menú.
6. [x] Pruebas sin red; corrección de los 2 defectos que encontró la descarga real (firma MODIS y extensión duplicada).
7. [x] Pruebas e2e y capturas.
8. [x] Documentación (plan, arquitectura, README, `.env.example`) y zip `AppLandsatCRISPDM_sprint6.zip`.

## 11. Definición de terminado
- Pruebas nuevas y existentes en verde; e2e en verde con Chrome.
- Descarga real verificada con Planetary Computer.
- Credenciales fuera de la base de datos; ningún `.part` tras cancelar.
- Documentación y capturas del sprint en `docs/`; zip del sprint junto a los anteriores.
