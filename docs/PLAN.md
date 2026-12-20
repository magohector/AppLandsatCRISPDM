# PLAN — Plataforma web Landsat + CRISP-DM para regresión espacial

Documento del agente planificador. Destinatarios: arquitecto (diseño técnico) y programador (implementación).
Fuente de verdad del dominio: `insumos/regressor.py` (export de `Regressor.ipynb`, UNIR, H. A. Mora Paz, GPL).

---

## 1. Visión y alcance

**Visión.** Convertir el notebook de Colab en una aplicación Flask que guíe a un administrador por las 6 fases
CRISP-DM para estimar una variable continua (p. ej. irradiancia, kW/m²) a partir de bandas Landsat, interpolarla
por kriging sobre un territorio y publicar el mapa resultante en Google Maps en una URL pública.

**En alcance (v1).** Proyectos, carga de CSV/shapefile/malla, EDA con Highcharts, preparación, entrenamiento KSVR
con kernels de Belanche (búsqueda aleatoria o manual) en segundo plano, evaluación, kriging ordinario, exportación
PNG/GeoTIFF 3857/GeoTIFF 4326/KMZ, publicación pública, OAuth Google para administradores.

**Fuera de alcance (v1).** Descarga directa de escenas Landsat (USGS/GEE), clasificación (KSVC/KANNC), multi-tenant,
edición de polígonos en el navegador, kriging universal/co-kriging. KANNR queda como fase 4 (opcional).

## 2. Actores

| Actor | Descripción | Acceso |
|---|---|---|
| Administrador | Investigador/analista en lista blanca `ADMIN_EMAILS`. Crea proyectos, ejecuta fases, publica. | OAuth Google (o login local DEBUG) |
| Visitante público | Cualquier persona con el enlace de un mapa publicado. | Sin autenticación, solo lectura |
| Sistema (worker) | Ejecuta entrenamientos y kriging en segundo plano y reporta progreso. | Interno |

## 3. Historias de usuario por fase CRISP-DM

Formato: **HU-x.y** — Como administrador quiero… / **CA** criterios de aceptación.

### Fase 1 — Entendimiento del negocio
- **HU-1.1** Crear un proyecto con nombre, variable objetivo, unidades, descripción y territorio.
  CA: nombre único y obligatorio; unidades libres (p. ej. `kW/m²`); se genera `slug`; queda en estado `negocio`;
  aparece en el tablero con una barra de 6 fases que muestra la fase actual.
- **HU-1.2** Editar/archivar un proyecto. CA: archivar no borra archivos; los mapas publicados siguen accesibles
  hasta que se despubliquen.

### Fase 2 — Entendimiento de los datos
- **HU-2.1** Subir el CSV preprocesado. CA: acepta `,`/`;`, decimal `.`; descarta columnas índice sin nombre
  (`Unnamed: 0`); muestra vista previa de 20 filas; rechaza archivos > `MAX_CSV_MB`.
- **HU-2.2** Mapear columnas: X/este, Y/norte, objetivo y features, y declarar el SRS (EPSG) de las coordenadas.
  CA: **autodetección** (ver §6.2) propone el mapeo y lo muestra con una advertencia si detecta nombres
  invertidos; el usuario puede corregir con selects; para `landsat_model.csv` se propone X=`latitude`,
  Y=`longitude`, EPSG 3857, objetivo=`value`, features=`band1..band7`.
- **HU-2.3** Subir shapefile como `.zip` o como archivos sueltos `.shp/.shx/.dbf/.prj`. CA: valida que estén
  los 4 componentes; si falta `.prj` exige EPSG manual; se disuelve a un único (Multi)Polygon; muestra área (km²)
  y bbox en 4326.
- **HU-2.4** Ver estadística descriptiva. CA: tabla `describe()` + nulos por columna; histograma por variable,
  boxplots, matriz de correlación (heatmap Highcharts) y dispersión feature vs objetivo; todo con Highcharts.
- **HU-2.5** Ver puntos de muestra y malla sobre el shape en Google Maps. CA: geometrías reproyectadas a 4326 en el
  servidor; polígono en azul UNIR; muestras coloreadas por valor; la malla (110k puntos) se muestra
  submuestreada (≤ 5.000 puntos) o como overlay, sin bloquear el navegador.
- **HU-2.6** Definir la malla de interpolación: (a) subir CSV (p. ej. `gridNarinio.csv`) con el mismo mapeo
  configurable, o (b) generarla dentro del polígono con resolución en metros. CA: (b) con 520 m sobre Nariño
  produce del orden de 10⁵ puntos en < 10 s; se informa nº de puntos y espaciado dx/dy detectado.

### Fase 3 — Preparación de los datos
- **HU-3.1** Seleccionar features y objetivo (por defecto las 9 columnas del notebook: X, Y, band1..band7).
  CA: el objetivo no puede estar entre las features; al menos 1 feature.
- **HU-3.2** Elegir tratamiento de nulos (eliminar fila / imputar media / mediana) y de outliers
  (ninguno / IQR k=1.5 / z-score > 3) sobre el objetivo y features. CA: se muestra cuántas filas se pierden.
- **HU-3.3** Elegir escalador (`StandardScaler`, `MinMaxScaler`, `Normalizer`, ninguno) y partición
  train/test (por defecto 80/20, `random_state=2025`). CA: la configuración se guarda versionada como
  "preparación" y es reproducible (misma semilla ⇒ mismas filas).

### Fase 4 — Modelado
- **HU-4.1** Lanzar búsqueda aleatoria sobre escaladores × kernels con las rejillas del notebook
  (`C∈logspace(0,5,10)`, `gamma/coef0∈logspace(-4,4,20)`, `cv=5`, `n_iter` configurable, def. 10).
  CA: corre en segundo plano; la página muestra progreso (combinaciones hechas/total, tiempo, log) por polling;
  se puede cancelar.
- **HU-4.2** Entrenar con parámetros manuales (escalador, kernel, C, gamma, coef0, degree, epsilon).
  CA: con MinMaxScaler + triangle, gamma=78.476, C=7742.64 sobre el split de Nariño se obtiene R² test ≥ 0.90.
- **HU-4.3** Importar resultados previos (`regresor_search.csv`). CA: parsea `best_param` aunque contenga
  `np.float64(...)` (parser seguro, nunca `eval`) y permite reentrenar cualquier fila.

### Fase 5 — Evaluación
- **HU-5.1** Ver tabla comparativa de modelos (escalador, kernel, params, R² CV ± sd, R², MAE, RMSE, MedAE en test,
  tiempo). CA: ordenable; se marca el "modelo seleccionado" (uno por proyecto).
- **HU-5.2** Ver gráficos real vs predicho (con recta y=x), residuos vs predicho e histograma de residuos.
- **HU-5.3** Ver mapa de predicción en los puntos de muestra (Google Maps, color por valor, infowindow con real,
  predicho y residuo).

### Fase 6 — Despliegue
- **HU-6.1** Ejecutar kriging ordinario de los valores predichos (y opcionalmente de los originales) sobre la
  malla, recortado al shape. CA: parámetros editables (variograma `spherical` por defecto, `nlags` def. 450,
  `coordinates_type='euclidean'`); en segundo plano con progreso por bloques; se muestran variograma ajustado
  (Highcharts) y mapa comparativo original vs predicho.
- **HU-6.2** Descargar PNG, GeoTIFF EPSG:3857, GeoTIFF EPSG:4326 y KMZ. CA: abren en QGIS y Google Earth
  superpuestos correctamente al límite de Nariño (error ≤ 1 píxel); fuera del polígono transparencia total.
- **HU-6.3** Publicar el mapa. CA: genera URL `/m/<token>` (token aleatorio ≥ 16 car.) accesible sin login,
  con GroundOverlay en Google Maps, leyenda (rampa de color, min/max, unidades), título y descripción del proyecto,
  control de opacidad y enlaces de descarga; se puede despublicar (404 a partir de ese momento).

## 4. Requisitos funcionales

- **RF-01** CRUD de proyectos con estado de fase y bitácora de acciones (quién, cuándo, qué).
- **RF-02** Carga de CSV con vista previa, detección de separador y descarte de índice anónimo.
- **RF-03** Mapeo de columnas X/Y/objetivo/features + EPSG, con autodetección e inversión sugerida (§6.2).
- **RF-04** Carga de shapefile (zip o 4 archivos), lectura con `pyogrio`/`geopandas`, disolución y reproyección.
- **RF-05** EDA: describe, nulos, histogramas, boxplots, correlaciones, dispersión (JSON → Highcharts).
- **RF-06** Visor Google Maps de shape + muestras + malla submuestreada (GeoJSON en 4326).
- **RF-07** Malla: carga CSV o generación regular dentro del polígono (`shapely.contains_xy` vectorizado).
- **RF-08** Preparación: nulos, outliers, escalador, split; persistida y versionada.
- **RF-09** Catálogo de kernels (§5) con nombres canónicos y alias del notebook (`can`, `tru`, `chisq`).
- **RF-10** Búsqueda aleatoria y entrenamiento manual en segundo plano con progreso, cancelación y log.
- **RF-11** Persistencia de modelos con `joblib` + metadatos (params, métricas, versión de sklearn).
- **RF-12** Métricas R², MAE, RMSE, MedAE (+ R² CV); gráficos real-predicho y residuos.
- **RF-13** Kriging ordinario por bloques sobre la malla; recorte al polígono; varianza opcional.
- **RF-14** Rasterización de la malla a matriz (ny, nx) con no-data; rampa de color configurable.
- **RF-15** Exportación PNG (RGBA), GeoTIFF 3857 (4 bandas uint8 + opcional 1 banda float32 de valores),
  GeoTIFF 4326 (`rasterio.warp.reproject`), KMZ (KML GroundOverlay manual + PNG 4326).
- **RF-16** Publicación/despublicación de mapas con URL pública por token.
- **RF-17** Autenticación OAuth Google (Authlib) restringida a `ADMIN_EMAILS`; login local solo con DEBUG.
- **RF-18** Descarga de artefactos por el administrador y, si el mapa está publicado, por el público.

## 5. Reutilización explícita del notebook

| Celda(s) / función | Destino | Acción y correcciones |
|---|---|---|
| C4 kernels puntuales `polynomial…cosine` | `app/ml/kernels.py` | Reescribir **vectorizados** sobre matrices (X,Y) con `scipy.spatial.distance.cdist`/numpy, conservando la fórmula de Belanche; mantener versión escalar solo en tests para comparar (tolerancia 1e-9). |
| `proxy_kernel` (doble bucle Python) | eliminado | Es O(n·m) en Python: causa la lentitud. Sustituido por las versiones vectorizadas. |
| `chi2` | `kernels.py` | **Bug:** imprime y `return 0` siempre. Debe retornar `exp(-gamma·Σ(x-y)²/(x+y))` con 0/0→0 y sin `print`. |
| `chi_squared`, `canberra` | `kernels.py` | Manejar división por cero con `np.divide(..., where=den!=0)` en vez de `np.seterr` global. `chisq` exige datos ≥0: validar y avisar si el escalador es StandardScaler. |
| `*_kernel(...)` closures y `c_*_kernel` | `kernels.py` | Sustituir por clases invocables de nivel módulo (`TriangleKernel(gamma)`), **pickleables** (closures rompen joblib/procesos en Windows). |
| `KSVR` (C4) | `app/ml/estimators.py` | **Bug:** `fit` sobrescribe `self.kernel` (str→callable): rompe `get_params`/`clone`/reentrenos y devuelve `None` con kernel desconocido. Corregir: kernel sigue siendo str; el callable va en atributo ajustado `kernel_fn_` y se resuelve vía registro; error explícito si no existe. Eliminar `set_params` propio (usar el de sklearn). `gamma='auto'` en kernels propios ⇒ `1/n_features`. |
| `KANNR` (C8) | `estimators.py` (fase 4) | Bugs: `chi2` usa `chi_squared`; `rquadratic` ignora `coef0`; `fit` devuelve `None` si kernel no válido. |
| KSVC/KANNC | no se migran en v1 | — |
| C11–C15 lectura shape, `points_from_polygons` | `app/geo/shapes.py` | Rutas de Drive → almacenamiento del proyecto. `points_from_polygons` solo se usa para dibujar: sustituir por GeoJSON. |
| C17–C25 carga y `X=dff.iloc[:,0:9]` | `app/ml/prepare.py` | Indexación posicional → nombres de columnas del mapeo. |
| C29 pipelines, C31 rejillas | `app/ml/search.py` | Rejillas como datos (dict/JSON) editables; nombres de paso estables (`scaler`, `svr`). |
| C33 `random_searchFit` | `search.py` | Usa globales `pipes`, `params`, `path0`, `display`: pasar todo por argumentos; callback de progreso por combinación; `n_jobs` configurable (def. `-1` en Linux, `1–2` en Windows si hay problemas); guardar `cv_results_` completo. |
| C36–C45 recuperación y mejor modelo | `search.py` / tests | Parser seguro de `best_param` (regex `np.float64\((.*?)\)` → float + `ast.literal_eval`). Caso de referencia para pruebas. |
| C48 `draw_map`, C72 `getcolormap` | `app/geo/colors.py` | `getcolormap` usa globales `irradiance_min/max`: recibir `vmin, vmax` y lista de colores; rampa por defecto la del notebook (azul→verde→amarillo→naranja→rojo). Sin matplotlib en la UI (Highcharts/Maps). |
| C49 `get_images`/`get_dataframe` (1ª versión) | descartado | Paso fijo 4950, columna inexistente `irradiance`, filas/columnas cruzadas. |
| C61–C66 `OrdinaryKriging` | `app/geo/kriging.py` | Igual configuración; `enable_plotting=False`; `execute('points')` **por bloques** (p. ej. 5.000 pts) con progreso; devolver z y ss. |
| C77–C81 `get_images` (2ª versión) | `app/geo/raster.py` | **Bug:** matriz `(cols, rows)` con `cols` derivado de X e índices `[lon_index, lat_index]` validados contra el límite equivocado (filas/columnas cruzados; funciona solo porque la malla es 450×450). Corregir: matriz `(ny, nx)`, `col=round((x-xmin)/dx)`, `row=round((ymax-y)/dy)`, vectorizado sin `iterrows`; alfa=0 en celdas sin dato (el notebook pone 0.6 en todas, pintando negro fuera del polígono). |
| C87 `io.imsave` PNG | `app/geo/export.py` | Usar Pillow (sin scikit-image). |
| C89 `saveGeotiffImage` | `export.py` | **Bugs:** usa globales `xmin,xmax,ymin,ymax,path_image`; nombres nx/ny invertidos; resolución `(xmax-xmin)/n` y origen en el centro del píxel ⇒ desplazamiento de medio píxel. Corregir con `rasterio`: `transform=from_origin(xmin-dx/2, ymax+dy/2, dx, dy)`, `crs=EPSG:3857`, nodata/alfa. |
| `reproyectar_tif_a_wgs84` | `export.py` | `gdal.Warp` → `rasterio.warp.calculate_default_transform` + `reproject` (bilineal en RGB, nearest en alfa). Propagar errores (no `print`). |
| `convertir_tif_a_kmz` (KMLSUPERSWITCH) | descartado | Depende de drivers GDAL no garantizados. |
| `reproyectar_y_crear_kmz_manual` | `export.py` | Mantener el KML manual (GroundOverlay + LatLonBox), pero sin `subprocess gdal_translate` ni archivos temporales en CWD: PNG desde el array 4326 con Pillow, KMZ con `zipfile` en memoria/carpeta del proyecto (`doc.kml` + `overlay.png`). |
| C0, C1, C99, C101 (Colab, `!pip`, `apt-get`, `files.download`) | eliminados | Reemplazados por `requirements.txt` y rutas de descarga Flask. |

## 6. Estrategia de datos y SRS

### 6.1 Sistemas de referencia
- Datos de Nariño: **EPSG:3857** (metros). Shape: `.prj` WGS_84_Pseudo_Mercator.
- Cálculo (kriging euclidiano, rasterización, GeoTIFF base): en el SRS proyectado declarado (3857). Si el usuario
  sube datos en 4326, se reproyectan a 3857 antes de kriging (no krigear grados como euclidianos).
- Visualización web: GeoJSON y bounds en **EPSG:4326** (`pyproj.Transformer(..., always_xy=True)`).
- Google Maps dibuja en Web Mercator: el overlay publicado usa el **PNG 3857** con sus bounds convertidos a 4326
  (encaja exacto). El PNG reprojectado a 4326 se usa solo para KMZ/Google Earth.

### 6.2 Nombres invertidos y autodetección (obligatorio)
En `landsat_model.csv` la columna `latitude` (~-8.7e6) es realmente **X/este** y `longitude` (~1.7e5) es **Y/norte**;
en `gridNarinio.csv` `lat`=X y `lon`=Y. Regla de autodetección:
1. Candidatas: columnas numéricas con nombres tipo `x, este, easting, lon*, lng, y, norte, northing, lat*`.
2. Si |valores| ≤ 180/90 ⇒ grados (EPSG 4326): la columna con rango ⊂ [-90,90] y otra fuera ⇒ lat/lon por rango.
3. Si son metros: probar ambas asignaciones (A, B) contra el bbox del shapefile (o del límite válido de 3857 si no hay
   shape) y elegir la que deja más puntos dentro; si los nombres contradicen la elección, mostrar aviso
   "Nombres invertidos detectados".
4. El mapeo final siempre lo confirma el usuario y se guarda por archivo. Internamente se renombra a `x`, `y`.

### 6.3 Almacenamiento
- Metadatos en SQLite vía SQLAlchemy (tablas: `user`, `project`, `dataset`, `shape`, `grid`, `preparation`,
  `job`, `model`, `kriging_run`, `artifact`, `publication`).
- Archivos en `instance/projects/<id>/{raw,grid,models,outputs}/` con `pathlib` (portabilidad Windows/Linux).
  Malla y predicciones en Parquet (`pyarrow`) o `.npz` para no releer 5 MB de CSV.
- Límite de subida `MAX_CONTENT_LENGTH` (def. 50 MB); nombres con `secure_filename`; zip validado contra
  path traversal.

### 6.4 Malla generada
`np.arange` desde `bbox` con resolución r (def. la detectada en `gridNarinio`: dx≈523 m, dy≈556 m), filtrar con
`shapely.contains_xy(polígono, xx, yy)`; advertir si > 250.000 puntos.

## 7. Requisitos no funcionales

- **RNF-01** Python 3.10–3.12, Flask (app factory + blueprints: `auth`, `projects`, `data`, `prep`, `model`,
  `eval`, `deploy`, `public`, `api`).
- **RNF-02** Multiplataforma Windows/Linux: solo dependencias con wheels (`rasterio`, `pyproj`, `shapely>=2`,
  `geopandas`+`pyogrio`, `pykrige`, `scikit-learn`, `pandas`, `pyarrow`, `Pillow`, `Authlib`, `python-dotenv`,
  `Flask-SQLAlchemy`, `Flask-WTF`). **Prohibido `osgeo`/GDAL de sistema, `subprocess` a binarios GDAL y `apt-get`.**
- **RNF-03** Segundo plano sin Redis en MVP: `concurrent.futures.ProcessPoolExecutor` (o hilo + subproceso) con
  estado en tabla `job` (pendiente, ejecutando, %/mensaje, ok, error, cancelado); `if __name__ == "__main__"` /
  `spawn` compatible con Windows. Interfaz `JobRunner` para cambiar luego a RQ/Celery.
- **RNF-04** UI: Bootstrap 5, Font Awesome 6, Highcharts, Google Maps JS API (carga con `key` desde config).
  Colores UNIR: negro `#000000` (texto, barra superior), azul institucional `#0098CD` (acciones, polígono),
  fondo blanco; contraste AA. Logo/nombre configurables.
- **RNF-05** Seguridad: `.env` con `SECRET_KEY`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_MAPS_API_KEY`,
  `ADMIN_EMAILS` (coma), `DATABASE_URL`, `DEBUG`. `.env.example` versionado, `.env` en `.gitignore`. CSRF en
  formularios; cookies `HttpOnly`/`SameSite=Lax`; correo verificado (`email_verified`) y en lista blanca.
- **RNF-06** Login local de desarrollo: ruta `/auth/dev-login` disponible **solo si** `DEBUG=True` **y** no hay
  credenciales OAuth; permite elegir un correo de `ADMIN_EMAILS`; banner rojo "Modo desarrollo". En producción
  devuelve 404.
- **RNF-07** Rutas públicas (`/m/<token>`, sus descargas y tiles/png) sin sesión; el resto exige admin.
- **RNF-08** Rendimiento: EDA < 2 s para 434 filas; entrenamiento manual triangle < 5 s; kriging 110k puntos
  < 60 s en portátil de 4 núcleos; página pública < 3 s (PNG ≤ 2 MB).
- **RNF-09** Reproducibilidad: semillas, versión de librerías y parámetros guardados con cada modelo/kriging.
- **RNF-10** Calidad: `pytest` con cobertura ≥ 70 % en `app/ml` y `app/geo`; `ruff`; logging a archivo rotativo.
- **RNF-11** Licencias: Highcharts requiere licencia para uso comercial (uso académico UNIR: no comercial);
  conservar cabecera GPL del autor en `kernels.py`/`estimators.py`.

## 8. Fases de entrega

| Fase | Contenido | Criterio de salida |
|---|---|---|
| **F0 Base** (MVP) | Estructura, config/.env, SQLite, auth OAuth + dev-login, layout UNIR, CRUD proyectos. | Admin entra y crea proyecto; no-admin rechazado. |
| **F1 Núcleo ML/geo** (MVP) | `kernels.py` vectorizado, `KSVR` corregido, `prepare.py`, `kriging.py`, `raster.py`, `export.py` como librería pura con tests, sin UI. | PA-04, PA-07, PA-08 pasan por `pytest`. |
| **F2 Flujo MVP** | Carga CSV + mapeo + shape + malla subida, EDA, preparación, entrenamiento manual, evaluación, kriging, descargas, publicación. | PA-01…PA-10 en Nariño con modelo manual. |
| **F3 Búsqueda y jobs** | RandomizedSearchCV con progreso/cancelación, importación `regresor_search.csv`, tabla comparativa, malla generada, comparación original vs predicho, variograma. | PA-05, PA-06, PA-11. |
| **F4 Extras** | KANNR (Nystroem), varianza de kriging como capa, otros variogramas, RQ/Celery opcional, despliegue (waitress en Windows / gunicorn en Linux). | Opcional. |

## 9. Riesgos y mitigaciones

| Riesgo | Impacto | Mitigación |
|---|---|---|
| Kriging 110k puntos: `pykrige` vectorizado crea matriz 110k×435 (~380 MB float64) | Memoria/tiempo | Ejecutar por bloques de 5–10k puntos; ajustar variograma una sola vez; opción `n_closest_points` con backend `loop` si n de muestras crece; progreso por bloque. |
| `nlags=450` con solo 434 muestras | Variograma ruidoso, ajuste inestable | Mantener 450 por fidelidad al notebook, pero permitir editarlo; mostrar variograma; documentar recomendación 20–50. |
| Kernels Python (`proxy_kernel` doble bucle) en SVR | Búsquedas de horas | Vectorización numpy/cdist (gram 347×347 en ms); limitar `n_iter`; `n_jobs`; caché de Gram por kernel. |
| Closures no pickleables / `spawn` en Windows | Fallo de jobs y de `joblib.dump` | Kernels como clases de módulo; prueba explícita de pickle; arranque de pool protegido. |
| Coordenadas con nombres invertidos o SRS equivocado | Mapas desplazados ~miles de km | Autodetección + confirmación + validación "% puntos dentro del shape" (alerta si < 90 %). |
| Archivos grandes (CSV malla 5 MB, shp, TIFF) | Subidas lentas, disco | Límites configurables, Parquet interno, PNG optimizado, limpieza de artefactos de corridas no seleccionadas. |
| Desalineación de raster (medio píxel, filas/cols) | Overlay corrido | Transform por centros de píxel (§5) y prueba de alineación PA-08. |
| `chisq` con datos negativos | Excepción sklearn | Validar en preparación; deshabilitar kernel con StandardScaler. |
| Cuotas/clave de Google Maps expuesta | Coste/abuso | Restringir la clave por referer HTTP; no usarla en servidor. |
| GroundOverlay sobre Web Mercator vs 4326 | Distorsión en latitud | Overlay web con PNG 3857 + bounds 4326 (§6.1); KMZ con PNG 4326. |
| Fuga de datos en la búsqueda | Métricas infladas | Escalador dentro del Pipeline; test solo para evaluación final. |

## 10. Plan de pruebas de aceptación (datos de Nariño)

Datos: `insumos/Datasets/landsat_model.csv`, `insumos/narino/narino_3857.*`, `insumos/narino/gridNarinio.csv`,
`insumos/Datasets/regresor_search.csv`. Automatizar PA-03…PA-09 con `pytest`; el resto manual con checklist.

| ID | Prueba | Resultado esperado |
|---|---|---|
| PA-01 | Login con correo fuera de `ADMIN_EMAILS`; con DEBUG=False acceder a `/auth/dev-login`. | Acceso denegado (403); dev-login 404. |
| PA-02 | Crear proyecto "Irradiancia Nariño", objetivo `value`, unidades `kW/m²`. | Proyecto en fase 1, slug generado. |
| PA-03 | Subir `landsat_model.csv`. | 434 filas, 10 columnas; mapeo propuesto X=`latitude`, Y=`longitude`, EPSG 3857, aviso de nombres invertidos; ≥ 95 % de puntos dentro del shape. |
| PA-04 | Subir `narino_3857.zip` y los 4 archivos sueltos. | Mismo polígono; bbox 4326 ≈ lon −79.0…−76.8, lat 0.4…2.7 (sur de Colombia); falta `.shx` ⇒ error claro. |
| PA-05 | EDA. | `describe` coincide con pandas; 0 nulos; `value` en [min,max] del CSV (188.5–247.3); histogramas, boxplots y correlación renderizados. |
| PA-06 | Subir `gridNarinio.csv`; generar malla a 523 m. | Subida: 109.747 puntos, 450 X únicos, 450 Y únicos, dx≈523.16, dy≈556.24. Generada: mismo orden de magnitud, todos dentro del polígono. |
| PA-07 | Preparación por defecto + modelo manual MinMax + triangle (γ=78.476, C=7742.64), split 80/20 seed 2025, features X,Y,band1..7. | R² test ≥ 0.90 (referencia: fila MMScaler/triangle de `regresor_search.csv`, score 0.9154); MAE/RMSE/MedAE reportados; modelo pickleable y recargable con mismas predicciones. |
| PA-08 | Kernels vectorizados vs escalares del notebook en 50 vectores aleatorios; `chi2` corregido. | Diferencia ≤ 1e-9; `chi2` ≠ 0 y sin salida por consola; `clone(KSVR(kernel='triangle'))` conserva `kernel=='triangle'`. |
| PA-09 | Búsqueda aleatoria reducida (2 escaladores × 2 kernels, n_iter=3). | Job con progreso 0→100 %, cancelable; tabla con 4 filas; importar `regresor_search.csv` parsea las 21 filas (incl. `np.float64`). |
| PA-10 | Kriging de predichos sobre la malla (spherical, nlags 450). | Termina < 60 s sin superar 1,5 GB RAM; 109.747 valores; mapa sin celdas negras fuera del polígono. |
| PA-11 | Kriging de originales y comparación. | Dos mapas con la misma escala de color; diferencia media absoluta reportada. |
| PA-12 | Exportar PNG, TIFF 3857, TIFF 4326, KMZ. | TIFF 3857: 450×450, 4 bandas, `crs=EPSG:3857`, origen = (xmin−dx/2, ymax+dy/2); TIFF 4326 con `crs=EPSG:4326`; KMZ contiene `doc.kml` + PNG y abre en Google Earth sobre Nariño; borde alineado con el shape en QGIS (≤ 1 píxel). |
| PA-13 | Publicar y abrir `/m/<token>` en ventana privada. | Mapa visible sin login con overlay, leyenda y descargas; tras despublicar ⇒ 404. |
| PA-14 | Ejecutar `pip install -r requirements.txt` + `flask run` en Windows 11 y Ubuntu 22.04 limpios. | Instala sin GDAL del sistema; PA-03…PA-12 pasan en ambos. |
