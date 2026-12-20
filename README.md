# Landsat CRISP-DM · Aplicación web

Aplicación Flask para construir modelos de regresión y de clasificación con SVM y kernels de Belanche, aplicando la metodología CRISP-DM sobre datos Landsat. Permite cargar un CSV de muestras y un shapefile del territorio, preparar los datos (con discretización del objetivo en clasificación), entrenar y comparar modelos, generar mapas por kriging, consultar y predecir en cualquier punto y publicarlos.

Interfaz en español con el estilo institucional de UNIR (texto negro, Plus Jakarta Sans, cabecera blanca con el logotipo oficial, franja azul, barra de navegación negra y pie negro).

## Requisitos

- Python 3.11 o superior.
- No necesita CDN: Bootstrap, Font Awesome, Highcharts y las tipografías se sirven desde `app/static/vendor/`. Solo Google Maps requiere internet.
- Un administrador con correo y contraseña (ver «Crear el administrador»).
- Clave de la API de Google Maps JavaScript (opcional en desarrollo; sin ella el mapa muestra un aviso).

## Instalación

### Windows (PowerShell)

```powershell
cd app_web
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

Si PowerShell bloquea la activación del entorno, ejecute una vez `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

### Linux (y macOS)

```bash
cd app_web
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Las dependencias geoespaciales (`rasterio`, `pyogrio`, `pyproj`, `shapely`) se instalan como ruedas precompiladas. No se requiere GDAL del sistema ni `osgeo`.

## Configuración del archivo .env

Edite `.env` con estos valores:

| Variable | Uso |
|---|---|
| `SECRET_KEY` | Clave larga y aleatoria de Flask. Obligatoria fuera de desarrollo. |
| `JWT_SECRET` | Clave que firma los tokens (HS256). Al menos 32 bytes; obligatoria fuera de `DEBUG`. Genérela con `python -c "import secrets; print(secrets.token_urlsafe(48))"`. |
| `JWT_EXPIRES_HOURS` | Duración de la sesión en horas (8 por defecto). |
| `JWT_ISSUER` | Emisor de los tokens (`landsat-unir` por defecto). |
| `COOKIE_SECURE` | `true` envía la cookie de sesión solo por HTTPS. Vacío equivale a `true` fuera de `DEBUG`. |
| `TRUST_PROXY` | `true` si la aplicación está detrás de un proxy inverso que reenvía la IP real del cliente. |
| `LOGIN_MAX_ATTEMPTS` y `LOGIN_WINDOW_MIN` | Intentos fallidos permitidos (5 por defecto) dentro de la ventana en minutos (15 por defecto), por correo y por IP. |
| `ADMIN_EMAIL` y `ADMIN_PASSWORD` | Administrador inicial. Se crea al arrancar solo si no existe ningún usuario con contraseña. |
| `DEBUG` | `true` activa el modo de desarrollo. En producción use `false`. |
| `GOOGLE_MAPS_API_KEY` | Clave de la API de Google Maps JavaScript. |
| `DATABASE_URL` | Vacío usa SQLite en `instance/app.db`. Acepta otra URL de SQLAlchemy. |
| `MAX_UPLOAD_MB` | Tamaño máximo de cualquier subida (por defecto 50). |
| `MAX_CSV_MB` | Tamaño máximo de un CSV (por defecto 20). |
| `JOB_EXECUTOR` | `process` (producción) o `thread`. |
| `JOB_WORKERS` | Procesos de cálculo en paralelo (por defecto 2). |
| `APP_NAME` | Nombre que aparece en la barra superior. |

### Crear el administrador

El acceso es con correo y contraseña. Hay dos formas de crear el primer administrador:

- **Orden de línea (recomendado)**, con el entorno activado:

  ```bash
  flask --app wsgi crear-admin --email admin@unir.net --nombre "Nombre Apellido"
  ```

  La contraseña se pide de forma oculta y con confirmación (mínimo 10 caracteres). Si el correo ya existe, se actualiza la contraseña y se cierran todas sus sesiones. `--nombre` es opcional.

- **Variables `ADMIN_EMAIL` y `ADMIN_PASSWORD`** en `.env`: al arrancar, si no hay ningún usuario con contraseña, se crea ese administrador. Fuera de `DEBUG` no se crea si la contraseña empieza por `cambie`.

### Acceso y sesión

- La entrada está en `/auth/login`. El token JWT se guarda en la cookie `access_token` (HttpOnly, SameSite=Lax) durante `JWT_EXPIRES_HOURS` horas.
- **Cerrar sesión** revoca el token. **Cambiar contraseña** (`/auth/password`) cierra las demás sesiones.
- Para clientes externos existe un token Bearer:

  ```bash
  curl -X POST http://127.0.0.1:5000/api/auth/token -H "Content-Type: application/json" \
       -d '{"email":"admin@unir.net","password":"su-contraseña"}'
  ```

  La respuesta trae `access_token`; úselo en la cabecera `Authorization: Bearer <token>`. Las peticiones con Bearer no necesitan token CSRF.

Las cuentas creadas antes de este cambio (inicio con Google) no tienen contraseña: cree una con `crear-admin` antes de entrar.

### Clave de Google Maps

1. En Google Cloud, habilite **Maps JavaScript API** y cree una clave de API.
2. Restrinja la clave por **referente HTTP** con, por ejemplo, `http://127.0.0.1:5000/*` y el dominio de producción.
3. Copie la clave a `GOOGLE_MAPS_API_KEY` y reinicie la aplicación: el `.env` solo se lee al arrancar.

## Ejecución

Desarrollo:

```bash
python run.py
```

Abra `http://127.0.0.1:5000/auth/login` e ingrese con el correo y la contraseña del administrador creado.

Producción:

- Linux: `gunicorn -w 2 -b 0.0.0.0:8000 wsgi:app`
- Windows: `waitress-serve --listen=0.0.0.0:8000 wsgi:app`

Pruebas automáticas:

```bash
python -m pytest
```

## Uso paso a paso

La barra de fases de cada proyecto guía el flujo. Cada fase se completa antes de avanzar a la siguiente.

### 1. Entendimiento del negocio

1. Entre con su cuenta de administrador y pulse **Nuevo proyecto**.
2. Indique el nombre (único), la variable objetivo, las unidades y el territorio.
3. En la ficha del proyecto puede editarlo, archivarlo y revisar la bitácora.

### 2. Entendimiento de los datos

Use las pestañas de la página:

1. **CSV**: suba el archivo de muestras (separador `,` o `;`). Se muestra una vista previa de 20 filas.
2. **Mapeo**: revise las columnas X/Y detectadas automáticamente, el SRS (EPSG:3857 en metros o EPSG:4326 en grados) y la variable objetivo. En la tabla **Variables predictoras y grupo de columnas** marque las predictoras y asigne a cada una un grupo (reflectancia 0–1, térmica u otras); las coordenadas y el objetivo quedan fijos. Los grupos son una propuesta automática hasta que pulse **Confirmar mapeo**. Si una columna marcada como reflectancia tiene valores fuera de [0, 1], la tabla lo señala. Si aparece el aviso de nombres invertidos, verifique que X corresponda a la longitud o al este.
3. **Shape**: suba el shapefile del territorio como `.zip` o como los archivos `.shp`, `.shx`, `.dbf` y `.prj` sueltos. Si falta el `.prj`, indique el EPSG de las coordenadas.
4. **Malla**: puede subir un CSV de malla de predicción o generar una malla regular dentro del shape indicando la resolución en metros. Una malla de más de 250 000 puntos genera una advertencia de tiempo de cálculo.
5. **EDA**: estadística descriptiva agrupada por grupo de columnas, histogramas, un boxplot por grupo, correlación y dispersión frente al objetivo.
6. **Mapa**: muestre el polígono, las muestras y, si lo desea, una submuestra de la malla.

### 3. Preparación de los datos

1. Elija las variables predictoras. Cada grupo de columnas tiene un interruptor «seleccionar todo» para incluir o excluir el grupo entero.
2. Defina el tratamiento de nulos (eliminar, imputar media o mediana), de outliers (ninguno, IQR o z-score), el escalador por defecto, la proporción de prueba y la semilla.
3. En un proyecto de **clasificación** aparece la sección **Discretización del objetivo**: número de clases (de 2 a 10), estrategia (rangos iguales, k-means, cuantiles o uniforme) y, si lo desea, estratificar por clase. **Vista previa** muestra el histograma con los bordes, los conteos por clase y una tabla con los intervalos. Los bordes se calculan con todos los datos limpios, antes de la partición de entrenamiento y prueba.
4. Pulse **Preparar datos**. Cada ejecución crea una versión nueva. Puede activar cualquier versión anterior desde la tabla.

El escalador no se aplica en esta fase. Se ajusta solo dentro del entrenamiento para evitar fuga de datos.

**Tipo de tarea.** Cada proyecto es de regresión o de clasificación; se elige en la ficha del proyecto y se muestra como distintivo. Si cambia el tipo de un proyecto que tiene modelos seleccionados o mapas de otro tipo, esos elementos se desmarcan.

### 4. Modelado

Tres formas de crear modelos:

- **Manual**: elija escalador, kernel y parámetros (C, gamma, coef0, degree; epsilon solo en regresión). Para el caso de referencia de regresión use escalador `minmax`, kernel `triangle`, `C = 7742.64` y `gamma = 78.476`. En clasificación puede elegir pesos de clase balanceados, recomendados con clases desbalanceadas. El campo de ayuda indica qué parámetros usa cada kernel.
- **Búsqueda aleatoria**: elija escaladores, kernels, número de iteraciones y pliegues de validación cruzada. En clasificación elige además la métrica de optimización (accuracy, accuracy balanceada o F1 macro) y puede activar pesos balanceados. La búsqueda se ejecuta en segundo plano con barra de progreso y botón **Cancelar**. Los kernels que no son válidos con los datos escalados se omiten y se registran en la bitácora del trabajo.
- **Importar CSV**: cargue el `regresor_search.csv` generado por el notebook (en clasificación, `equal.csv`, `kmean.csv`, `quatil.csv` o `uniform.csv`, según la discretización). Los modelos importados no tienen archivo entrenado; puede reentrenarlos desde la tabla.

La tabla de modelos permite reentrenar o eliminar cada entrada.

### 5. Evaluación

1. Ordene la tabla comparativa pulsando los encabezados (R², RMSE, MAE, tiempo, etc.). En clasificación la tabla muestra accuracy, accuracy balanceada (resaltada), F1 macro, F1 ponderado, ROC-AUC y PR-AUC macro.
2. Elija un modelo en el selector para ver real frente a predicho, residuos, histograma de residuos y el mapa de predicción en las muestras. En clasificación se ven barras de métricas por modelo, curvas ROC y precisión–recall por clase, la matriz de confusión (absoluta o normalizada por fila) y el informe por clase. Las curvas usan las probabilidades calibradas del modelo (Platt); la clase se predice con el SVM.
3. Pulse **Seleccionar** en el modelo que usará el despliegue. Solo se pueden seleccionar modelos con archivo entrenado.

### 6. Despliegue

1. Marque las capas que desea generar: **Predicho** (predicción del modelo sobre la malla) y/o **Original** (kriging de los valores medidos).
2. Elija el variograma, el número de intervalos (nlags) y el tamaño de bloque. Pulse **Ejecutar kriging**. El cálculo se hace en segundo plano y puede cancelarse.
3. Cuando termine, seleccione la capa en el mapa y ajuste la opacidad adicional del deslizador. Revise el variograma ajustado y la diferencia media entre ambas capas.

**Opacidad y regenerar capas.** El deslizador **Opacidad de la capa** (de 0,1 a 1, por defecto 0,6) se hornea en el PNG, en los GeoTIFF y en el KMZ. Para cambiarla en un mapa ya generado pulse **Regenerar capas** en su fila: rehace los archivos sin repetir el kriging. Los mapas creados antes de esta versión, con capa opaca, muestran un aviso con el mismo botón.

**Clic en el mapa.** En el modo **Consultar** un clic muestra la latitud, la longitud y el valor en ese punto (en clasificación, la clase y su intervalo; y en ambos casos la desviación ±σ del kriging). Fuera del área de estudio se indica.

**Predicción en un punto.** Con el modo **Predecir punto** haga clic en el mapa o escriba la latitud y la longitud. El formulario agrupa las variables por grupo de columnas y devuelve la predicción del modelo, el valor o la clase de la capa en ese punto y la diferencia (regresión) o la concordancia (clasificación). Se muestran los avisos de extrapolación fuera del rango de entrenamiento. El historial de la sesión puede descargarse como CSV.

**Predicción por lote (CSV).** Descargue la plantilla (cabecera `lat,lon` y las variables del modelo, sin `x` ni `y`), complétela y súbala con **Procesar**. Acepta separador `,` o `;`, y alias de cabecera como `latitude` o `longitude`. Una fila incorrecta no detiene el lote: queda marcada con su error. El archivo no puede superar 1 MB ni 2000 filas en administración.
4. Descargue cada capa en **PNG**, **GeoTIFF EPSG:3857**, **GeoTIFF EPSG:4326** o **KMZ** (para Google Earth).
5. Para publicar, indique título, descripción y, si lo desea, **Permitir predicción pública**, y pulse **Publicar**. Aparece el enlace `/p/<slug>`, que cualquier persona puede abrir sin iniciar sesión. Use **Despublicar** para retirarlo. El interruptor **Permitir predicción pública** de cada mapa publicado activa o desactiva la predicción en punto y por CSV en la página pública. Por IP, la predicción admite 30 peticiones por minuto y la consulta por clic 120; el lote público admite 200 filas.

## Sprint 4: estilo de puntos y pipeline gráfico

### Estilo de puntos en los mapas

- Los mapas de Datos, Evaluación y Despliegue tienen el botón **Estilo de puntos**. Permite elegir la capa, la forma (círculo, cuadrado, triángulo, rombo, estrella, cruz o marcador), el tamaño (4 a 40 px), la opacidad, el borde blanco y el color (por valor o fijo).
- En el navegador, cada usuario guarda su propio estilo. El botón **Restablecer** devuelve los valores por defecto.
- En Despliegue, **Actualizar estilo público** aplica el estilo actual al mapa público (`/p/<enlace>`). Los visitantes ven ese estilo, no el del navegador del administrador.

### Pipeline gráfico

- La fase **Pipeline** (enlace en la barra superior) dibuja la cadena de trabajo como nodos conectados: fuente, variables, nulos, atípicos, escalador, discretizador (solo clasificación), partición, estimador (KSVR o KSVC) o búsqueda aleatoria, evaluación y kriging.
- **Generar desde formularios** crea el grafo a partir de la preparación activa, el modelo seleccionado y el último despliegue. **Validar** muestra los errores con el nodo afectado. **Guardar** conserva el grafo con control de versión: si otra sesión guardó antes, aparece un aviso para recargar o sobrescribir.
- **Ejecutar** crea una preparación nueva y activa, entrena los modelos y, si el grafo incluye kriging, genera los mapas. Los nodos cambian de color según el avance: azul en ejecución, verde al terminar, rojo con error y ámbar si se cancela. **Cancelar** detiene el trabajo en el siguiente paso seguro.
- Límites: 30 nodos y 256 KB por grafo, un nodo de cada tipo y una sola conexión por salida.
- Las fases 3, 4 y 6 muestran un aviso cuando el proyecto tiene un grafo guardado. La fase 3 se abre con los valores de la preparación activa.

### Pruebas y capturas

- `pytest -m e2e` ejecuta las pruebas de navegador del editor y del estilo de puntos con Google Chrome. Simulan Google Maps, así que no necesitan clave.
- `pytest -m acceptance` incluye la aceptación del pipeline: reproduce con `insumos/` los valores del notebook de regresión (score 0,9214) y de clasificación (accuracy 0,8276).
- Las capturas están en `docs/capturas_sprint4/`: el editor con el grafo ejecutado, el control de estilo en Datos y el mapa público con estilo.

## Sprint 5: editor por nodos y resultados

### Editor del pipeline

- Cada nodo muestra su icono y su estado. La paleta de la izquierda añade nodos (clic o arrastre) y tiene las herramientas **Seleccionar**, **Mano** (desplazar el lienzo) y **Cortar** (quitar arcos). Atajos: V, H, X y Supr.
- Las conexiones son más fáciles de acertar: la zona de cada slot es mayor y el cursor cambia según lo que hay debajo (conectar, mover, desplazar o no permitido).
- Un arco se desconecta con el menú contextual o con la herramienta Cortar. Un nodo se desconecta en bloque con **Desconectar todo**.
- El panel de propiedades es un acordeón: cada nodo se despliega con sus parámetros y su estado.
- El editor y los mapas tienen **pantalla completa** (botón de la esquina superior derecha; Esc para salir).

### Ejecución por nodo

- **Ejecutar este nodo** (menú del nodo o botón del acordeón) ejecuta el nodo y sus antecedentes. Las vistas previas responden en el momento; el entrenamiento y el kriging se lanzan como tarea con progreso.
- Si un cambio afecta a un nodo ya ejecutado, aparece la marca **Desactualizado** en ese nodo y en los que dependen de él.
- El nodo **Publicación** publica el despliegue indicado y muestra el enlace público `/p/<enlace>`.

### Ver resultados

- Los nodos con resultados (fuente, variables, discretizador, búsqueda, estimador, evaluación, kriging y publicación) tienen **Ver resultados**. Abre un modal con los gráficos del tipo de nodo: estadísticos, correlación y cajas, histograma de clases, comparación de modelos, real frente a predicho, residuos, matriz de confusión, ROC, precisión-exhaustividad o variograma.
- Los resultados pertenecen al grafo guardado: un nodo que aún no está en el grafo guardado responde con un aviso.

### Mapas de puntos

- La malla completa (109 747 puntos de Nariño) se dibuja en un canvas sobre el mapa, sin marcadores de Google Maps. Las muestras pequeñas siguen usando marcadores.
- La respuesta de `/api/projects/<id>/geo/points` es columnar y se comprime con gzip.

### Pruebas y capturas

- `python -m pytest -q` ejecuta las pruebas normales (420).
- `python -m pytest -q -m e2e` ejecuta las pruebas de navegador con Google Chrome (66). Simulan Google Maps con `tests/gmaps_stub.py` y abortan cualquier host externo.
- `python -m pytest -q -m acceptance tests/test_acceptance_pipeline_nodes.py` ejecuta el pipeline nodo a nodo con el dataset real de Nariño y la malla completa, hasta la publicación, y genera las capturas. Las capturas dependen de que se ejecute el módulo completo.
- Las capturas están en `docs/capturas_sprint5/`: el editor con iconos y paleta, el modal de resultados de un estimador, el menú de desconexión sobre un arco, la malla completa de Nariño en el mapa de Datos y el mapa en pantalla completa.

## Sprint 6: descarga de imágenes satelitales (módulo 1)

Plan y arquitectura: `docs/PLAN_SPRINT6.md` y `docs/ARQUITECTURA_SPRINT6.md`.

### Descargar imágenes de un periodo

Menú **Módulos → Satélite** de cada proyecto. Elija proveedor, producto y satélite, periodo, nubosidad máxima, escenas máximas y bandas. El área se toma del shape activo del proyecto (o escriba el bbox).

- **Buscar (vista previa)** lista las escenas y los archivos que se descargarían, sin descargar nada.
- **Descargar en segundo plano** crea un trabajo; puede lanzar varios y cerrar la página.

### Segundo plano y recursos del servidor

- El número de descargas simultáneas se calcula según CPU, RAM libre y el tope `SAT_MAX_WORKERS` (`SAT_DOWNLOAD_WORKERS=auto`) o se fija con un número. Las demás esperan **en cola**. Las descargas tienen su propio grupo de hilos y no bloquean el kriging ni las búsquedas.
- **Cancelar** detiene la descarga en segundos y conserva lo completo; **Relanzar** la reanuda sin repetir archivos (también tras reiniciar el servidor).
- No se inicia ni continúa una descarga si el disco queda por debajo de `SAT_MIN_FREE_GB`.

### Proveedores y credenciales

- **Microsoft Planetary Computer**: sin cuenta (por defecto). `PC_SUBSCRIPTION_KEY` es opcional.
- **NASA Earthdata** (`EARTHDATA_TOKEN`) y **Copernicus** (`CDSE_USER`, `CDSE_PASSWORD`): opcionales; sin credenciales aparecen deshabilitados. Las credenciales no se guardan en la base de datos.

### Datos para el módulo 2

Archivos en `instance/projects/<id>/satellite/<satélite>/<producto>/<escena>/` y registro en la tabla `satellite_scene` (escena, fecha, nubosidad, bbox y archivos por banda).

### Pruebas y capturas

- `python -m pytest -q tests/test_satellite.py`: 24 pruebas sin red (servidor STAC falso).
- `python -m pytest -q -m e2e tests/test_e2e_satellite.py`: 3 pruebas de navegador. `SAT_E2E_REAL=1` usa Planetary Computer; `CAPTURAS=1` regenera las capturas.
- Las capturas están en `docs/capturas_sprint6/`: el formulario, la vista previa y una descarga real de MODIS terminada con su escena.
- En este equipo las pruebas con datos necesitan `LANDSAT_TEST_DATA` apuntando a `..\Conferencia UDENAR`.

## Sprint 7: composición, preprocesamiento y reflectancia en PostgreSQL (módulo 2)

El plan y la arquitectura están en `docs/PLAN_SPRINT7.md` y `docs/ARQUITECTURA_SPRINT7.md`. El módulo sigue la Figura 1
del artículo (Cabrera et al., STSIVA 2016), solo la parte **Processing and Data Cleaning** y solo con datos
satelitales:

conjunto de imágenes → Reproject to EPSG:3857 → Clipper (Nariño) → Convert to DN → Apply filter (ACCA / MODIS Cloud
Mask) → Remove data null → PostgreSQL (una base por satélite).

### Configurar PostgreSQL

1. Instale el driver: `pip install -r requirements.txt` (incluye `psycopg[binary]`).
2. En `.env`, complete `PG_HOST`, `PG_PORT`, `PG_USER` y `PG_PASSWORD`.
   - Bases: `PG_DB_LANDSAT` (por defecto `landsat`) y `PG_DB_MODIS` (por defecto `modis`).
   - Resolución de la malla: `RF_GRID_M` (por defecto 450 m, la del artículo).
   - El usuario necesita permiso `CREATEDB`.
3. Reinicie la aplicación. En el menú **Reflectancia**, pulse **Crear bases y tablas**. En cada base se crean:
   - la tabla `conjunto`, con los conteos de la Tabla 1;
   - la tabla `reflectancia`;
   - las vistas mensual y anual.

### Componer y procesar

El proyecto necesita un **shape activo** (fase Datos), que se usa para recortar el área. Los pasos son:

1. Elija el **periodo del conjunto**. En automático, Landsat se agrupa por mes y MODIS por fecha.
2. Marque las escenas descargadas en el módulo 1.
3. Pulse **Ver conjuntos** para ver cómo se agrupan y en qué orden se aplican: primero las de menos nubes.
4. Pulse **Procesar**.

Por cada conjunto, el trabajo hace lo siguiente en segundo plano:

- **Reproyecta y recorta** cada escena a la malla de 450 m en EPSG:3857, con el shape.
- **Convierte:**
  - Landsat C2 L2: band1–5 y band7 a reflectancia; band6 a temperatura en kelvin.
  - MODIS: DN sin escalar (× 10 000).
- **Filtra nubes:**
  - Landsat: **ACCA**, 8 filtros. Clasifica en nubes calientes, nubes frías y datos ambiguos.
  - MODIS: banderas **MODIS Cloud Mask** de MOD09.
- **Quita nulos.**
- **Compone el mosaico:** cada punto toma el primer dato válido.
- **Guarda** en PostgreSQL la reflectancia de los puntos válidos, con su fecha y su escena de origen.

### Ver resultados

- **Tabla 1** por fuente: imágenes procesadas, datos totales, nubes calientes, nubes frías, datos ambiguos, nulos y
  datos válidos.
- Por **conjunto**:
  - (a) las escenas que cubren el área, un color por escena;
  - (b) la imagen recortada y filtrada, con las nubes y los datos ambiguos coloreados;
  - los conteos, los puntos válidos y la cobertura;
  - un GeoTIFF con las 7 bandas y la clase.
- **Exportar** descarga un CSV `x, y, band1…band7, n_datos` con el promedio por punto en un periodo.

### Pruebas y capturas

- `python -m pytest -q tests/test_reflectance.py`: 20 pruebas.
  - Las de PostgreSQL necesitan un servidor de pruebas: `PG_TEST_HOST`, `PG_TEST_PORT`, `PG_TEST_USER` y
    `PG_TEST_PASSWORD`.
  - Crean y borran bases propias, así que no tocan `landsat` ni `modis`.
- `python -m pytest -q -m e2e tests/test_e2e_reflectance.py`: 3 pruebas de navegador.
  - `RF_E2E_DATA` usa escenas reales.
  - `CAPTURAS=1` regenera `docs/capturas_sprint7/`.

## Sprint 8: procesamiento distribuido y dataset R3 (módulo 3)

El menú **Distribuido** implementa el §4.1.3 del TFM (Ec. 25-30):
1. Agrupa por punto de la malla la reflectancia que guardó el módulo 2. Fragmenta la agrupación en particiones y
   ejecuta cada una en un proceso de PostgreSQL distinto, en paralelo.
2. Comprueba que el resultado es igual al de la consulta directa.
3. Lo une con las estaciones de irradiancia (R3 = R1 ⋈ R2).

R3 queda registrado como **dataset activo con el mapeo confirmado**, listo para Preparación y Modelado. Detalle en
`docs/PLAN_SPRINT8.md` y `docs/ARQUITECTURA_SPRINT8.md`.

> **La irradiancia (R2) es SINTÉTICA.** Se genera con la estructura y la distribución de `value` de
> `landsat_model.csv`. La página, el nombre del dataset (`…_IRRADIANCIA_SINTETICA.csv`) y PostgreSQL (`sintetico`)
> lo indican.

### Uso

1. Configure `PG_*` en `.env`, como en el sprint 7, y procese escenas en **Reflectancia**.
2. En **Distribuido**, elija el satélite y, si quiere, el periodo.
3. En **Procesos**, elija «auto (medir)» (recomendado la primera vez) o un número fijo, y pulse **Ejecutar**.
   - «auto» mide 1, 2, 3, 4, 6, 8… procesos y elige el menor que esté a menos de 5 % del más rápido.
   - El perfil del equipo y de PostgreSQL (núcleos, RAM, max_connections, work_mem…) y el gráfico de tiempos quedan
     en la página.
4. Descargue R3 en CSV desde la tabla de corridas, o pase directamente a **Preparación**.

En este equipo (i3-1305U, PostgreSQL 18 con la configuración por omisión, 1,9 millones de filas) el óptimo fue
**3 procesos**: 1,76× frente a 1 proceso y 2,2× frente a la consulta directa.

### Pruebas y capturas

- `python -m pytest -q tests/test_distributed.py`: 16 pruebas. Las de PostgreSQL usan `PG_TEST_*`, como en el
  sprint 7, y llegan a entrenar un SVR con R3.
- `python -m pytest -q -m e2e tests/test_e2e_distributed.py`: 3 pruebas de navegador.
  - `RF_E2E_DATA` usa escenas reales procesadas por el módulo 2.
  - `CAPTURAS=1` regenera `docs/capturas_sprint8/`.

## Sprint 9: validación del modelado (Landsat vs. MODIS)

El menú **Validación** responde qué fuente satelital estima mejor la irradiancia. Compara las fuentes con el mismo
SVR, las mismas estaciones y los mismos pliegues, usando dos tipos de validación cruzada:
- **aleatoria**, como la partición del pipeline;
- **espacial por bloques**, cuyo lado incluye el rango del variograma de la irradiancia.

Además aplica una prueba pareada de Wilcoxon por estación. Detalle en `docs/PLAN_SPRINT9.md` y
`docs/ARQUITECTURA_SPRINT9.md`.

### Uso

1. Suba en **Datos** los datasets que quiere comparar y confirme su mapeo. Por ejemplo, `landsat_model.csv` y
   `modis_model.csv` del TFM, o los R3 del sprint 8.
2. En **Validación**, marque las fuentes, ajuste k, la semilla y los lados de bloque (km) si quiere, y pulse
   **Ejecutar**.
3. Revise:
   - el veredicto;
   - la tabla de métricas, con el optimismo de la aleatoria;
   - la curva de RMSE;
   - el variograma;
   - la prueba de Wilcoxon;
   - observado vs. predicho y el mapa de pliegues.

   Las predicciones fuera de pliegue se descargan en CSV.

Resultado con los datos reales del TFM (424 estaciones comunes):
- **Landsat tiene menor error que MODIS** en todos los esquemas: Wilcoxon p ≤ 0,0013 por estación y p ≤ 0,034 por
  bloques de 20 km.
- Con bloques del rango del variograma (179 km), el RMSE es 9,35 para Landsat y 11,51 para MODIS.
- La partición aleatoria subestima el RMSE de Landsat en 41 %.

### Pruebas y capturas

- `python -m pytest -q tests/test_validation.py`: 11 pruebas, con los datos reales del TFM.
- `python -m pytest -q -m e2e tests/test_e2e_validation.py`: 3 pruebas de navegador. `CAPTURAS=1` regenera
  `docs/capturas_sprint9/`.

## Sprint 10: armonización de dos satélites

El menú **Armonización** reúne en un dataset nuevo las características (bandas) de las **imágenes** de dos satélites. No
necesita ningún dataset previo. Adapta dos pasos de HLS de NASA (Claverie et al., 2018):
1. **Malla común**: el satélite más fino se promedia en el píxel del más grueso.
2. **Ajuste por banda**: ganancia y desplazamiento en las celdas que ven ambos satélites.

El error y el sesgo se comparan antes y después en celdas no usadas para ajustar. No incluye la corrección BRDF por
ángulos. Detalle en `docs/PLAN_SPRINT10.md` y `docs/ARQUITECTURA_SPRINT10.md`.

### Uso

1. Suba el shape del área en **Datos**.
2. Descargue en **Satélite** escenas de Landsat 7 (C2 L2) y de MODIS (MOD09A1), con todas sus bandas y la de calidad, de
   fechas cercanas.
3. En **Armonización**, elija el satélite de referencia, el que se ajusta y, si quiere, el periodo.
4. Para modelar, elija también una **variable objetivo** de un dataset del proyecto (por ejemplo, la irradiancia de las
   estaciones). Sin ella, el dataset solo lleva características.
5. Pulse **Armonizar** y revise la columna **Lectura** de cada banda: «ajustada», «ya concuerda» o «revisar».

El resultado tiene una fila por celda de 500 m y una columna por banda de cada satélite (`landsat7_band1`…,
`modis_band1`…). También puede fundir las bandas comunes en una sola serie, o partir de dos datasets del proyecto.

Con imágenes reales de septiembre y octubre de 2002 resultan 32 035 celdas con 14 bandas. Los satélites concuerdan en las
seis bandas comunes (r de 0,83 a 0,92); el ajuste solo hace falta en NIR y SWIR 1, donde baja el RMSE un 31 % y un 21 %.

### Pruebas y capturas

- `python -m pytest -q tests/test_harmonize.py`: 23 pruebas.
- `python -m pytest -q -m e2e tests/test_e2e_harmonize.py`: 4 pruebas de navegador. `CAPTURAS=1` regenera
  `docs/capturas_sprint10/`; con `HZ_E2E_LANDSAT` y `HZ_E2E_MODIS` se usan imágenes reales.

## Sprint 11: menú de módulos, catálogo gestionable y validación en el pipeline

Plan y arquitectura: `docs/PLAN_SPRINT11.md` y `docs/ARQUITECTURA_SPRINT11.md`.

- **Módulos** reúne Satélite, Reflectancia, Distribuido y Armonización. El icono «?» de cada campo explica para qué sirve.
- **Satélite**: si el proyecto no tiene área, la página pide el shapefile. Elija proveedor, producto y satélite en ese
  orden; cada lista depende de la anterior. **Gestionar listas** permite agregar, editar, eliminar y restaurar la base por
  defecto; los cambios valen para todos los proyectos.
- **Reflectancia**: escenas por satélite y por páginas. El preprocesamiento solo admite Landsat 7 (C2 L2) y MODIS
  (MOD09A1 y MOD09Q1), aunque se descarguen otros productos.
- **Distribuido**: en «Desde un CSV», cargue un archivo con las dos coordenadas y la irradiancia de cada estación (mínimo
  10). Elija una corrida de la tabla para ver su gráfica.
- **Pipeline**: el nodo **Validación** recibe el modelo y el dataset. Agréguelo desde la paleta y queda conectado.

### Pruebas

- `python -m pytest -q tests/test_sprint11.py tests/test_help.py tests/test_pipeline_validation.py`
- `CAPTURAS=1` en las pruebas de navegador regenera `docs/capturas_sprint11/`.

## Sprint 12: serie de escenas, kernels, SVM o MLP y búsqueda de hiperparámetros

Plan y arquitectura: `docs/PLAN_SPRINT12.md` y `docs/ARQUITECTURA_SPRINT12.md`.

- **Módulos → Serie de escenas**: lee las escenas Landsat 7, 8 y 9 y MODIS de un periodo y guarda en PostgreSQL los puntos sin
  nubes. Cargue primero el piloto: con él se estiman el tráfico, el tiempo y el disco de la carga completa.
- **Módulos → Kernels**: componga un kernel con los tradicionales y los propuestos, compruebe si es válido y vea las condiciones
  KKT con sus valores. Los que guarde aparecen en Modelado y en el pipeline.
- **Modelado**: elija **SVM** o **MLP**. La pestaña **Búsqueda** compara las búsquedas aleatoria, genética y bayesiana;
  **Rejillas del TFM** conserva la anterior.
- **Distribuido**: en «Reflectancia» puede partir de los conjuntos o de la serie de escenas de un sensor.

Dependencia nueva: `optuna`. Instálela con `pip install -r requirements.txt` y reinicie la app.

### Pruebas

- `python -m pytest -q tests/test_s12_kernels.py tests/test_s12_tuning.py tests/test_s12_routes.py tests/test_s12_series.py`
- `CAPTURAS=1` en `tests/test_e2e_s12.py` regenera `docs/capturas_sprint12/`.

## Seguridad

- **Contraseñas**: se guardan con hash (scrypt, o PBKDF2 si el sistema no lo soporta). Mínimo 10 caracteres.
- **Tokens JWT** (HS256) con `iss`, `exp`, `jti`, `csrf` y `ver`. Se aceptan desde la cookie o desde `Authorization: Bearer`. Los tokens firmados con otra clave, alterados, caducados o sin claims obligatorios se rechazan.
- **Revocación**: al cerrar sesión se registra el `jti` del token. Al cambiar la contraseña se incrementa `token_version` y todos los tokens anteriores dejan de valer. Un usuario desactivado (`is_active` falso) no puede usar ningún token.
- **Cookie**: HttpOnly y SameSite=Lax. Con `COOKIE_SECURE=true` (por defecto fuera de `DEBUG`) solo viaja por HTTPS. **En producción use HTTPS obligatoriamente.**
- **CSRF**: cada formulario y cada petición que modifica datos envía un token (cabecera `X-CSRF-Token` o campo `csrf_token`). Las peticiones con Bearer quedan exentas.
- **Límite de intentos**: tras `LOGIN_MAX_ATTEMPTS` fallos por correo e IP dentro de `LOGIN_WINDOW_MIN` minutos, la respuesta es 429. El error de credenciales es genérico y no revela si el correo existe.
- **Secretos**: fuera de `DEBUG` la aplicación no arranca si `JWT_SECRET` tiene menos de 32 bytes o es el valor de ejemplo.
- **Cabeceras**: `X-Frame-Options: DENY` salvo en el mapa público (`SAMEORIGIN`), `Referrer-Policy: same-origin` y `Cache-Control: no-store` en las páginas de administración.
- **Proxy inverso**: con `TRUST_PROXY=true` se usa la IP reenviada para el límite de intentos. Actívelo solo detrás de un proxy de confianza.
- **Actualización desde la versión con Google**: haga una copia de `instance/app.db` antes de arrancar. La aplicación añade automáticamente las columnas nuevas; después cree el administrador con `crear-admin`.

## Estructura del proyecto

- `app/`: paquete de la aplicación (blueprints, servicios, modelos, trabajos en segundo plano, plantillas y estáticos).
- `app/ml/`: kernels de Belanche, estimadores `KSVR` y `KSVC`, discretización del objetivo, preparación, métricas de regresión y clasificación y búsqueda.
- `app/geo/`: CRS, shapes, autodetección de mapeo, malla, kriging, colores, raster y exportación.
- `app/satellite/`: catálogo de satélites, búsqueda STAC por proveedor, recursos del servidor y descarga de imágenes (sprint 6).
- `app/reflectance/`: composición del conjunto de imágenes, preprocesamiento (Figura 1 del artículo: reproyección, recorte, ACCA / MODIS Cloud Mask) y reflectancia en PostgreSQL, una base por satélite (sprint 7).
- `app/distributed/`: agregación fragmentada en procesos paralelos de PostgreSQL (Ec. 25-30 del TFM), medición del número de procesos, irradiancia sintética y dataset R3 (sprint 8).
- `app/validation/`: validación cruzada aleatoria vs. espacial por bloques, variograma, prueba pareada de Wilcoxon y comparación de fuentes (sprint 9).
- `app/harmonize/`: armonización de dos satélites (malla común y ajuste lineal por banda) y dataset unido (sprint 10).
- `instance/projects/<id>/`: archivos de cada proyecto (crudos, datos preparados, modelos, mapas e imágenes satelitales en `satellite/`).
- `app/static/vendor/`: Bootstrap, Font Awesome, Highcharts y las tipografías servidas en local (sin CDN). `VERSIONS.txt` indica versiones y licencias.
- `tests/`: pruebas automáticas.

## Notas

- Los datos y modelos se guardan en `instance/`. Haga copias de seguridad de esa carpeta y de la base de datos.
- Los gráficos usan Highcharts, que tiene licencia no comercial y académica. El uso comercial requiere una licencia de Highsoft.
- La aplicación no carga recursos desde CDN. La única carga externa es la API de Google Maps JavaScript (`maps.googleapis.com`).
- Pruebas: `pytest` ejecuta la suite por defecto y omite las de aceptación. `pytest -m acceptance` reproduce con `insumos/` los valores del notebook de clasificación (accuracy 0,8276, 0,8161 y 0,7011 según discretización y kernel). Las pruebas `e2e` usan Playwright con Google Chrome; la ruta se toma de `CHROME_PATH` (por defecto `/usr/bin/google-chrome`) y se omiten si no está disponible.
