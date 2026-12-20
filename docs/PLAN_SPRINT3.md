# PLAN · Sprint 3: recursos locales, KMZ con transparencia, mapa público, clasificación, clic y predicción en mapas

Autor: agente planificador (Opus). Siguen Sonnet (arquitecto, `ARQUITECTURA_SPRINT3.md`) y Haiku (programador).
Línea base del 2026-12-07: `cd app_web && python3 -m pytest -q` da **104 passed**. Insumos: `docs/DIAGNOSTICO_SPRINT3.md`, `insumos/clasifier.py` (Clasifier.ipynb), `insumos/Datasets/{landsat_model,equal,kmean,quatil,uniform}.csv`.
Entorno: scikit-learn 1.9.1. En `/tmp/cdn/node_modules` están Highcharts 13.1.1, Bootstrap 5.3.3, Font Awesome **7.3.1** (ver R10), @fontsource y Popper. Playwright y Google Chrome están instalados.

## 1. Objetivo
1. **Corregir los tres errores** reportados en la instalación del cliente:
   - recursos servidos desde CDN;
   - KMZ opaco;
   - mapa público de altura 0.
2. **Añadir la tarea de clasificación**, análoga a la de regresión: discretización del objetivo, KSVC con los kernels del notebook, métricas de clasificación y mapa de clases.
3. **Hacer los mapas interactivos:**
   - consulta por clic (lat/lon y valor aproximado);
   - predicción del modelo en puntos nuevos, uno a uno o desde CSV.
4. **Introducir grupos de columnas**: Coordenadas, Reflectancia, Térmica/Otras y Objetivo.
5. **No romper nada:** las 104 pruebas siguen en verde, los proyectos de regresión existentes funcionan sin migración manual y la escala de color del kriging (`geo/colors.py`) no cambia.

## 2. Decisiones de diseño (cerradas por el planificador)
- **D1. El tipo de tarea se elige en Fase 1 (Negocio):** `Project.task_type ∈ {regresion, clasificacion}`, por defecto `regresion`.
  - *Justificación:* en CRISP-DM el tipo de problema de minería se fija al entender el negocio, porque condiciona las métricas, el modelado y el mapa. La Preparación solo lo materializa con la discretización.
  - Se puede cambiar en cualquier momento. Cada `Preparation`, `ModelRun` y `Deployment` guarda su propio `task_type` y las vistas filtran por el tipo actual del proyecto. Así no se pierde nada y no se mezclan modelos de distinto tipo.
  - Si al cambiar el tipo hay un modelo seleccionado de otro tipo, se deselecciona (con flash y auditoría).
- **D2. Discretización.** Se calcula sobre los datos limpios completos, antes de la partición, igual que el notebook, para poder reproducir las referencias. La fuga es mínima: solo se fijan los bordes. Se documenta en la UI.
  - Estrategias:
    - `equal`: función `targeter`. Bordes con `linspace(min, max, n+1)`, intervalos [a, b) y el máximo en la última clase.
    - `kmeans`, `quantile`, `uniform`: `KBinsDiscretizer(encode="ordinal")`. Con `quantile` se pasa `quantile_method="linear"` para igualar el comportamiento antiguo (sklearn 1.9 cambió el valor por defecto). Con `kmeans` se usa `subsample=None`.
  - Se guardan los bordes `edges[n+1]`, las etiquetas legibles (`"188.5–203.2 kW/m²"`, con 1 decimal y las unidades del proyecto), los conteos y los puntos medios.
  - Si `KBinsDiscretizer` elimina bins (por anchura casi nula), se informa del número real de clases.
  - `n_clases` va de 2 a 10 (por defecto 4).
- **D3. Partición:** `train_test_split` sin estratificar por defecto (como el notebook, `test_size=0.2`, `random_state=2025`), con una casilla "Estratificar por clase" recomendada en la UI. La CV de la búsqueda usa `StratifiedKFold(5)` sin barajar, que es lo que hace `cv=5` con un clasificador.
- **D4. Probabilidades.** Durante la búsqueda: `probability=False` (Platt multiplica el coste ×5). Al ajustar el modelo final (manual, mejor de la búsqueda o reentrenamiento): `probability=True, random_state=2025`.
  - Las curvas y AUC ROC/PR usan `decision_function` (forma OvR): es determinista, consistente con `predict` y las AUC solo dependen del orden.
  - `predict_proba` se usa solo para *mostrar* probabilidades por clase (en la predicción de puntos). La etiqueta se obtiene siempre con `predict`.
  - Si el modelo no tiene `predict_proba` (p. ej., uno importado), se muestra solo la clase.
- **D5. Mapa de clases.** La malla solo tiene x, y (no hay bandas), así que, igual que en regresión, se interpola desde las muestras.
  - Se aplica kriging ordinario al **punto medio de la clase predicha** en cada muestra (fuente "predicho") o al punto medio de la clase observada (fuente "original").
  - El campo continuo resultante se **reclasifica con los bordes guardados** (`np.digitize`) para obtener la clase en cada celda.
  - *Justificación:*
    - las clases son ordinales (intervalos de irradiancia), por lo que interpolar el punto medio respeta el orden;
    - reutiliza `krige_blocks`, la máscara, el progreso y la cancelación;
    - conserva la varianza de kriging para la consulta por clic;
    - cuesta 1 kriging en lugar de K (el kriging indicador por clase sería K veces más lento);
    - el vecino más cercano produciría polígonos de Voronoi poco creíbles.
  - Se guardan `z.npy` (continuo), `cls.npy` (int8, −1 fuera) y `ss.npy`.
- **D6. Opacidad.** `Deployment.opacity` (0.1–1, por defecto 0.6) se pide al desplegar.
  - El alfa interior vale `round(255·opacity)` en el PNG, en los TIF y en el KMZ. Así todos los formatos coinciden y Google Earth la respeta.
  - El overlay en Google Maps se dibuja con `opacity: 1`, porque la transparencia ya viene en el PNG. El deslizador del panel la multiplica.
  - RGB = 0 donde alfa = 0, también después de la reproyección.
- **D7. Consulta y predicción en el mapa público.** La consulta por clic está siempre activa en los despliegues publicados.
  - La predicción se habilita **por despliegue al publicar** (`Deployment.allow_public_predict`, desmarcada por defecto).
  - Tiene límite de tasa por IP y slug (`PUBLIC_PREDICT_PER_MIN=30`, `PUBLIC_SAMPLE_PER_MIN=120`) en una tabla nueva `RateEvent`, porque los workers de gunicorn no comparten memoria. El CSV público admite como máximo 200 filas; el autenticado, 2 000.
- **D8. Muestreo de la capa:** interpolación bilineal entre las celdas válidas vecinas de `z` (y de `ss`), con vecino más próximo como respaldo si falta alguna. En clasificación, la clase sale de la celda más cercana en `cls`. Fuera del polígono la respuesta es `{"inside": false}`.

## 3. Historias de usuario y criterios de aceptación

**HU-S3-B1. Sin CDN.** Como cliente quiero que la app funcione sin depender de CDNs externos.
- CA1: `app/static/vendor/` contiene:
  - `bootstrap/` (css y `js/bootstrap.bundle.min.js`);
  - `fontawesome/` (`css/all.min.css` y `webfonts/`, con la misma estructura relativa);
  - `highcharts/` (`highcharts.js`, `highcharts-more.js` y `modules/{heatmap,exporting,offline-exporting,export-data,accessibility}.js`);
  - `fonts/` (woff2 latin de Plus Jakarta Sans 400–800 y Source Serif 4 400/600/400-italic, más `fonts.css` con `@font-face` local y `font-display: swap`);
  - un `VERSIONS.txt` con versiones y licencias, y los ficheros LICENSE.
- CA2: `base.html` y `public/map.html` no tienen `preconnect` ni enlaces a fonts.googleapis, jsdelivr, cdnjs ni code.highcharts. Todo se carga con `url_for('static', filename='vendor/...', v=APP_VERSION)` (rompe la caché del navegador del cliente).
- CA3: la prueba `test_no_external_assets` falla si alguna plantilla, la salida HTML de cualquier página (admin y pública) o algún CSS (`app.css` y `vendor/**/*.css`: `url(` o `@import` con `http`) referencia `http(s)://` en `<script src>`, `<link href>`, `<img src>`, `<iframe>` o `<source>` con un host distinto de `maps.googleapis.com`. Los `<a href>` externos (pie) están permitidos.
- CA4: `test_vendor_files_exist` comprueba que todo fichero referenciado bajo `vendor/` existe y que cada `url(../webfonts/...)` de Font Awesome resuelve a un fichero.
- CA5: la exportación de Highcharts es local (`exporting.fallbackToExportServer=false`), sin llamadas a export.highcharts.com.
- CA6: revisión gráfica por gráfica (lista en §8.3), con Playwright: ninguna página emite errores de consola ni peticiones a hosts externos salvo `maps.googleapis.com`/`maps.gstatic.com` (subrecursos que pide la API de Maps; en la prueba se permiten para Maps, nunca desde plantillas).

**HU-S3-B2. KMZ transparente.** Como usuario de Google Earth quiero ver el mapa base a través de la capa.
- CA1: el formulario de despliegue tiene "Opacidad de la capa" (0.1–1, paso 0.05, por defecto 0.6), que se guarda en `Deployment.opacity`.
- CA2: en `overlay.png` del KMZ, alfa = `round(255·op)` en todo píxel interior (±1 en el borde por la reproyección "nearest") y 0 fuera. RGB = (0,0,0) donde alfa = 0.
- CA3: `layer.png`, `layer_3857.tif` y `layer_4326.tif` tienen el mismo alfa. El KML incluye `<color>` (`ffffffff`, porque la transparencia va en el PNG) y `<drawOrder>1</drawOrder>`.
- CA4: la prueba `test_kmz_alpha` abre el KMZ generado con op = 0.6 y op = 1.0 y verifica CA2, además de que el borde de la reproyección no deja RGB azul con alfa 0.
- CA5: los despliegues anteriores quedan con `opacity=NULL`. La UI ofrece "Regenerar capas" (solo exportación, sin repetir el kriging, desde `z.npy`) para aplicar la nueva opacidad.

**HU-S3-B3. Mapa publicado visible.** Como visitante quiero ver el mapa al abrir `/p/<slug>`.
- CA1: layout de página completa: `body.public-body` en flex column de 100vh, cabecera y pie fijos en el flujo y `#public-map` con `flex:1 1 auto; min-height:360px`, sin depender de `position:fixed` y con el panel superpuesto.
- CA2: todos los mapas (`.map-box` de Datos, Evaluación y Despliegue) tienen altura explícita: la macro con `height` por defecto de 480 px y CSS `min-height:360px`.
- CA3: la prueba e2e de Playwright (marca `e2e`; se omite si no hay Chrome) abre `/p/<slug>` a 1536×864 y a 390×844 y comprueba que el `boundingBox` de `#public-map` tiene altura ≥ 360 px y ≥ 50 % del viewport en escritorio. Repite en Despliegue y Datos.
- CA4: la prueba sin navegador `test_public_layout_css` verifica que existen las reglas CSS clave y que el HTML público contiene `#public-map` dentro de `body.public-body`.

**HU-S3-F1. Pipelines de clasificación.** Como analista quiero discretizar la irradiancia y entrenar clasificadores KSVC con métricas de clasificación.
- CA1 (Negocio): selector "Tipo de tarea" (Regresión | Clasificación) en Fase 1. Aparece como insignia en la cabecera del proyecto y en el listado.
- CA2 (Preparación con clasificación): bloque "Discretización del objetivo" con `n_clases` (2–10), estrategia (Rangos iguales/targeter, K-means, Cuantiles, Uniforme) y "Vista previa", que muestra:
  - un histograma del objetivo continuo con `plotLines` en los bordes;
  - columnas con el conteo por clase;
  - una tabla Clase | Límite inferior | Límite superior | Etiqueta | Conteo | %.
  - Un aviso si alguna clase tiene < 5 muestras (menos que los pliegues de CV) o si se perdieron bins.
- CA3: guardar la preparación persiste los bordes, las etiquetas y los conteos, y `data.npz` incluye `y_train`/`y_test` enteros (0..K-1) y `ycont_train`/`ycont_test`.
  - Con 4 clases "equal" sobre `landsat_model.csv`, los bordes son `[188.5, 203.2, 217.9, 232.6, 247.3]` y los conteos `[251, 37, 67, 79]`.
- CA4 (Modelado): `KSVC` (`app/ml/estimators.py`) con los mismos kernels que KSVR: linear, poly, rbf, mrbf, hyperbolic, triangle, radial_basic, rquadratic, can, tru, chisq, chi2, laplacian, sigmoid, cosine.
  - Pipeline `scaler → [clip ≥0 si el kernel es chisq/chi2] → svc`.
  - Las rejillas son las del notebook (C ∈ logspace(0,5,10), γ ∈ logspace(-4,4,20), coef0 ∈ logspace(-4,4,20) en rquadratic).
  - Hay entrenamiento manual y búsqueda aleatoria en segundo plano (Job, progreso y cancelación) con `n_iter` y métrica de CV (accuracy por defecto, balanced_accuracy o f1_macro).
  - Se puede importar el CSV del notebook (`equal.csv`, …): `score` se interpreta como accuracy en test y `hpscore` como cv_mean.
- CA5 (Evaluación):
  - tabla comparativa con Accuracy, Balanced accuracy, F1 macro, F1 ponderado, ROC-AUC OvR macro, PR-AUC macro, CV y accuracy en train;
  - el detalle del modelo muestra el classification report (precisión, recall, F1 y soporte por clase con su etiqueta de intervalo, más macro/weighted avg);
  - curvas ROC por clase (con AUC en la leyenda y diagonal de referencia);
  - curvas PR por clase (AP en la leyenda y línea base = prevalencia);
  - matriz de confusión en un heatmap de Highcharts con selector Absoluta | Normalizada por fila, con valores en celdas y ejes con etiquetas de intervalo.
- CA6 (Despliegue): genera el mapa de clases (D5) con paleta categórica ordinal (K colores de la secuencia de `colors.py` tomados en los puntos medios, para conservar la lectura "frío → cálido") y leyenda discreta de intervalos. Mantiene los formatos PNG, TIF y KMZ, la publicación y el `/p/<slug>`.
- CA7 (aceptación numérica, §8.2): con la configuración del notebook se reproducen las accuracies de referencia dentro de la tolerancia.
- CA8: los proyectos de regresión no cambian (pantallas, métricas ni pruebas).

**HU-S3-F2. Clic en el mapa.** Como usuario quiero conocer la ubicación y el valor aproximado en el punto donde hago clic.
- CA1: en Despliegue y en `/p/<slug>`, un clic sobre el mapa o el overlay abre un InfoWindow con:
  - Latitud y Longitud (EPSG:4326, 5 decimales);
  - `<target_name>` ≈ valor con unidades (p. ej. "Irradiancia ≈ 214.3 kW/m²") o, en clasificación, "Clase 2: 203.2–217.9 kW/m²" junto con el valor continuo interpolado;
  - la desviación de kriging (√ss, en las unidades) si existe.
- CA2: fuera del polígono se muestra "Fuera del territorio" con las coordenadas.
- CA3: el endpoint `GET /api/deployments/<did>/sample?lat=&lon=` (admin) y `GET /p/<slug>/sample?lat=&lon=` (solo publicados, con límite de tasa) devuelve `{ok, lat, lon, x, y, inside, value, std, class_index, class_label, units, target_name}`. Responde 400 si lat/lon no son válidos y 404 si el despliegue no está publicado o no está terminado.
- CA4: la prueba compara el muestreo en el centro de una celda con `z[celda]` (error < 1e-6) y comprueba un punto exterior.

**HU-S3-F3. Grupo Reflectancia.** Como analista quiero ver las bandas agrupadas como reflectancia.
- CA1: al mapear columnas se proponen grupos:
  - `coordenadas` (x/y);
  - `reflectancia` (`^b(and)?\d+$` con ≥ 99 % de valores en [−0.01, 1.01]);
  - `termica` (bandas fuera de ese rango o con nombres térmicos: band6, b10, b11, tir, thermal, `lst`);
  - `otras` (resto de numéricas);
  - `objetivo`.
  - El usuario confirma o cambia cada columna con un desplegable, y se guarda en `ColumnMapping.column_groups_json`.
- CA2: aviso visible: "band6: valores 286.1–302.2 fuera de [0, 1]; parece térmica (temperatura de brillo, K)". La propuesta por defecto para band6 es `termica`.
- CA3 (EDA):
  - estadísticas descriptivas agrupadas por grupo con encabezados de grupo;
  - selector de variables con `<optgroup>`;
  - un boxplot conjunto "Reflectancia (0–1)" de todas las bandas del grupo en un mismo eje;
  - correlaciones con las variables ordenadas por grupo.
- CA4 (Preparación): las variables predictoras se muestran agrupadas, con casillas "seleccionar todo el grupo".
- CA5: los mapeos existentes sin grupos se autodetectan al leerlos (sin migración manual) y se marcan "sin confirmar".

**HU-S3-F4. Predicción en otro punto.** Como usuario quiero predecir con el modelo en un punto nuevo a partir de su reflectancia.
- CA1: en Despliegue (y en público si `allow_public_predict`), el botón "Predecir punto" abre un panel que:
  - toma lat/lon con un clic en el mapa o escritas a mano;
  - genera un formulario con las características del modelo del despliegue que no son coordenadas (agrupadas: reflectancia band1–5 y 7, térmica band6), con el rango de entrenamiento como ayuda;
  - convierte x, y si el modelo las usa (EPSG:3857 desde lat/lon, en el servidor).
- CA2: `POST /api/deployments/<did>/predict` (y `POST /p/<slug>/predict`) con `{lat, lon, features:{...}}` devuelve:
  - en regresión, `value`;
  - en clasificación, `class_index`, `class_label` y `probabilities` (si existen);
  - siempre, `layer` (el resultado del muestreo de F2), `diff = pred − capa` (en regresión) o `agree` (en clasificación) y `warnings` (características fuera de [min, max] de entrenamiento o punto fuera del territorio).
  - Falta una característica → 400 con la lista.
- CA3: el resultado aparece como marcador con InfoWindow (predicción del modelo frente a valor interpolado de la capa y avisos). Cada predicción se acumula en una tabla con opción de "Limpiar".
- CA4 (lote): "Cargar CSV" con columnas `lat, lon` (o `latitude, longitude`) más las características. El servidor valida cabeceras y filas (máximo 2 000 autenticado o 200 público), devuelve la tabla, el cliente pinta los marcadores y "Descargar CSV" genera el fichero con las predicciones, capa, diferencia y avisos (`GET .../predict.csv` tras el POST, o un blob en el cliente; decide el arquitecto).
- CA5: en público, si `allow_public_predict` es falso, el botón no aparece y el POST responde 403. Si se supera el límite, responde 429 con `Retry-After`.
- CA6: la prueba con la fila 0 de `landsat_model.csv` comprueba que la predicción por endpoint es igual a `pipe.predict` de esa fila.

## 4. Requisitos funcionales (RF) y no funcionales (RNF)
- RF1: los activos de terceros se sirven solo desde `/static/vendor/`. La única carga externa es la API de Google Maps.
- RF2: opacidad configurable, aplicada al alfa de todos los formatos, con RGB nulo en los píxeles transparentes.
- RF3: todos los mapas tienen altura visible en escritorio y móvil.
- RF4: `task_type` en el proyecto, la preparación, el modelo y el despliegue.
- RF5: discretización con 4 estrategias, vista previa y persistencia de bordes y etiquetas.
- RF6: KSVC (15 kernels) con clip en chi, búsqueda aleatoria en segundo plano, entrenamiento manual e importación del CSV del notebook.
- RF7: métricas de clasificación: accuracy, balanced accuracy, F1 macro/ponderado, report por clase, ROC-AUC OvR (macro y por clase) con curvas, AP por clase con curvas y matriz de confusión absoluta/normalizada.
- RF8: mapa de clases por kriging del punto medio y reclasificación, con leyenda discreta.
- RF9: muestreo por punto (admin y público).
- RF10: grupos de columnas autodetectados y confirmables, usados en EDA y en la Preparación.
- RF11: predicción puntual y por lote, con validación de rangos y comparación con la capa.
- RF12: publicación con la casilla "Permitir predicción pública".
- RNF1: muestreo en < 200 ms y predicción puntual en < 500 ms (los z/ss/cls se cachean con `lru_cache` por ruta y mtime).
- RNF2: búsqueda de clasificación con los 15 kernels × 3 escaladores × n_iter = 10 en < 15 min en el equipo del cliente; la búsqueda no usa `probability=True`.
- RNF3: seguridad:
  - los endpoints públicos solo para despliegues `published` y `done`;
  - entrada validada (lat ∈ [−90, 90], lon ∈ [−180, 180], números finitos, CSV ≤ 1 MB);
  - CSRF en los POST autenticados; los POST públicos sin cookie y sin CSRF, pero con límite de tasa;
  - el modelo nunca se expone ni se descarga en público.
- RNF4: compatibilidad: `ensure_schema` añade columnas con `ALTER TABLE ... ADD COLUMN` (SQLite y Postgres) y valores por defecto. Los proyectos existentes quedan como `regresion`.
- RNF5: sin errores de consola de JS ni avisos de Highcharts (se incluye `accessibility.js`).
- RNF6: textos de la UI en español, con formato numérico es-CO.

## 5. Modelo de datos (migración en `ensure_schema`, idempotente)
| Tabla | Columnas nuevas (tipo, defecto) |
|---|---|
| project | `task_type` VARCHAR(14) 'regresion' |
| column_mapping | `column_groups_json` TEXT NULL, `groups_confirmed` BOOLEAN false |
| preparation | `task_type` VARCHAR(14) 'regresion', `n_classes` INT NULL, `discretize_strategy` VARCHAR(10) NULL, `class_edges_json` TEXT NULL, `class_labels_json` TEXT NULL, `class_counts_json` TEXT NULL, `stratify` BOOLEAN false, `feature_ranges_json` TEXT NULL (min/max por característica en train; también se calcula al vuelo para preparaciones antiguas) |
| model_run | `task_type` VARCHAR(14) 'regresion', `cv_scoring` VARCHAR(20) NULL, `accuracy`, `balanced_accuracy`, `f1_macro`, `f1_weighted`, `roc_auc_macro`, `pr_auc_macro`, `accuracy_train` FLOAT NULL, `metrics_path` VARCHAR(500) NULL (JSON con report, AUC por clase, matriz de confusión y curvas submuestreadas ≤ 200 puntos por clase) |
| deployment | `task_type` VARCHAR(14) 'regresion', `opacity` FLOAT NULL (NULL = despliegue antiguo, se trata como 1.0 hasta regenerar), `cls_path` VARCHAR(500) NULL, `allow_public_predict` BOOLEAN false |
| rate_event (nueva) | `id` PK, `key` VARCHAR(120) indexado (p. ej. `predict:<slug>:<ip>`), `created_at` DATETIME indexado; se purga > 1 h |

- `ensure_schema` se generaliza: se pasa de recorrer solo las columnas de `user` a usar un diccionario `{tabla: [(columna, DDL)]}` y ejecutar `db.create_all()` para la tabla nueva.
- Prueba: base de datos SQLite creada con el esquema del sprint 2 → `ensure_schema` → columnas presentes y datos intactos.

## 6. Impacto en el código
**Nuevos:**
- `app/static/vendor/**` y `app/static/vendor/fonts/fonts.css`.
- `app/ml/discretize.py`: `discretize(y, n, strategy) -> {labels_idx, edges, counts, mids, labels_txt}`, `apply_edges` y `format_interval`.
- `app/ml/classification.py`: `make_clf_pipeline`, `DEFAULT_CLF_GRIDS`, `run_random_search_clf` (o `run_random_search(task=...)` reutilizando el bucle) y `classification_metrics(y, y_pred, scores, classes) -> dict`.
- `app/geo/sample.py`: `sample_layer(dep, lat, lon)`, con bilineal, máscara y clase.
- `app/services/predict_point.py`: construcción del vector de características, rangos, `predict_one` y `predict_batch(csv)`.
- `app/services/column_groups.py`: `detect_groups(df, mapping)` y avisos de rango.
- `app/services/ratelimit.py`.
- `app/static/js/map_tools.js`: clic → InfoWindow, modo "Predecir punto", lote CSV y marcadores, compartido por despliegue y público.
- `app/static/js/charts_clf.js`: ROC, PR, matriz de confusión, conteo de clases e histograma con bordes.
- Plantillas parciales: `deploy/_predict_panel.html`, `evaluation/_clf_detail.html` y `prep/_discretize.html`.
- Pruebas: §8.

**Modificados:**
- `templates/base.html` y `public/map.html`: vendor local, layout, panel de predicción y leyenda discreta.
- `_macros.html`: altura del mapa.
- `static/css/app.css`: layout público, `.map-box`, leyenda de clases y panel.
- `models.py` y `auth_jwt.ensure_schema`: o mover la migración a `app/schema.py`, que es preferible.
- `ml/estimators.py`: `KSVC(ClassifierMixin)` comparte la resolución de kernel con KSVR. Expone `classes_`, `predict_proba` y `decision_function` delegando en el SVC interno.
- `ml/prepare.py`: `PrepConfig` con `task_type`, `n_classes`, `strategy` y `stratify`, y `make_pipeline(task=...)` con el paso `clip`.
- `ml/search.py`: scoring parametrizable, `NEEDS_NONNEG` → inserta clip en lugar de omitir el par (en clasificación, como el notebook) e importa el CSV de clasificación.
- `ml/metrics.py`: añade la clasificación.
- `services/prep_service.py`, `training.py` (ajuste con proba, métricas y `metrics_path`), `deployment.py` (opacidad, D5, `cls.npy`, regenerar capas) y `eda.py` (agrupado).
- `geo/export.py`: `apply_opacity(rgba, op)`, RGB=0 con alfa 0 tras reproyectar y `<color>`/`<drawOrder>` en el KML.
- `geo/raster.py`: `matrix_to_rgba(..., opacity)` y `classes_to_rgba(cls, palette, opacity)`.
- `geo/mapping.py`: grupos en `MappingResult`.
- Blueprints:
  - `projects` (task_type);
  - `data` (grupos);
  - `prep` (vista previa de la discretización: `POST /api/projects/<pid>/prep/discretize-preview`);
  - `model` y `evaluation` (vistas según tarea);
  - `deploy` (opacidad, publicar con permiso, regenerar);
  - `public` (`/sample`, `/predict`);
  - `api` (sample, predict, métricas y curvas de clasificación: `GET /api/models/<mid>/clf-metrics`).
- JS: `page_preparacion.js`, `page_modelado.js`, `page_evaluacion.js`, `page_despliegue.js`, `page_public.js`, `page_datos.js` y `maps.js` (`addOverlay` con opacidad 1 y leyenda discreta).

## 7. Riesgos y mitigaciones
| # | Riesgo | Mitigación |
|---|---|---|
| R1 | `probability=True` en SVC es lento (Platt con CV interna de 5 pliegues) y no es determinista sin semilla | Solo en el ajuste final, con `random_state=2025`; las AUC salen de `decision_function` (D4); la búsqueda sin proba. |
| R2 | Clases desbalanceadas: "equal" da [251, 37, 67, 79] y la accuracy engaña | Mostrar balanced accuracy y F1 macro de forma destacada; opción `class_weight="balanced"` en manual y búsqueda; métrica de CV elegible; casilla de estratificar. |
| R3 | chi2/chisq con valores negativos (StandardScaler) | Paso `clip` (FunctionTransformer `np.clip(≥0)`) tras el escalador, como el notebook; prueba con StandardScaler + chi2 que no lance error. Además, el notebook reasignaba `pipe=pipes_c[index]` y dejaba el clip en los kernels posteriores: no se replica (clip solo en chi), y la tolerancia de §8.2 lo contempla. |
| R4 | AUC con una clase ausente en test (o con una sola clase) | `label_binarize(classes=all)`; AUC por clase = `null` con aviso "clase sin muestras en test"; macro sobre las clases presentes; si solo hay una clase en test, se omiten AUC y curvas. `classification_report(labels=all, zero_division=0)`. |
| R5 | Bins vacíos o duplicados (kmeans o cuantiles con empates) | Detectar `n_bins_` real, reetiquetar 0..K'-1 y avisar; error si K' < 2. |
| R6 | Diferencias de versión de sklearn (KBins quantile y kmeans; SVC) frente a los CSV de referencia | `quantile_method="linear"`, `subsample=None`; tolerancias en las pruebas de aceptación; se fijan exactamente los pares MMScaler (el clip no influye). |
| R7 | El modelo usa x, y (EPSG:3857) como características: predecir en otro punto exige reproyectar | Conversión lat/lon → 3857 en el servidor con `geo/crs.py`; prueba de ida y vuelta. Si el punto está fuera del rango x/y de entrenamiento se avisa de extrapolación espacial. |
| R8 | Font Awesome 7 renombra o cambia iconos respecto a 6.5.2 | Instalar `@fortawesome/fontawesome-free@6.5.2` (`npm i`) para igualar lo que se usaba por CDN; si no es posible, usar 7.x y revisar todos los `fa-*` con una prueba que liste las clases usadas y verifique que existen en `all.min.css`. |
| R9 | Licencia de Highcharts | Uso académico/no comercial de UNIR, que ya figura en el pie; se guarda la LICENSE en vendor. |
| R10 | Abuso de los endpoints públicos (CPU de predicción) | Opt-in por despliegue, límite de tasa, máximo de filas, tamaño máximo del CSV y sin descarga del modelo. |
| R11 | Caché del navegador del cliente con el `app.css` antiguo (posible causa de que el bug 3 persista) | Parámetro `?v=APP_VERSION` en todos los estáticos propios y de vendor. |
| R12 | Coste del muestreo por clic (cargar z.npy en cada petición) | `lru_cache` por (ruta, mtime) del array y de la especificación de la malla. |
| R13 | Muestras con predicción de clase constante hacen fallar el variograma | Si todos los valores coinciden, la capa es constante con varianza 0 (la regresión ya lo cubre o lo cubrirá con la misma guarda). |

## 8. Plan de pruebas
### 8.1 Unitarias y de integración (pytest, sin red)
- `test_assets.py`: `test_no_external_assets`, `test_vendor_files_exist`, iconos FA existentes y `test_public_layout_css`.
- `test_kmz_alpha.py`: alfa interior = 153 (op 0.6) y 255 (op 1), exterior = 0, RGB nulo con alfa 0 en el KMZ, el PNG y los TIF, más `<color>` en el KML.
- `test_discretize.py`:
  - "equal" con n=4 sobre `landsat_model.csv`: bordes `[188.5, 203.2, 217.9, 232.6, 247.3]` (±1e-9) y conteos `[251, 37, 67, 79]`; el máximo cae en la clase 3;
  - "uniform" coincide con "equal" (las referencias `equal.csv` y `uniform.csv` son idénticas);
  - kmeans y quantile dan 4 clases, conteos que suman 434 y bordes crecientes;
  - etiquetas `"188.5–203.2 kW/m²"`;
  - bins vacíos → aviso.
- `test_ksvc.py`: KSVC con los 15 kernels ajusta y predice sobre datos sintéticos de 3 clases; `clone`/`get_params` funcionan; `predict_proba` suma 1; `decision_function` tiene forma (n, K); StandardScaler + chi2 con clip no falla.
- `test_clf_metrics.py`: report, matriz de confusión (la normalizada suma 1 por fila), AUC por clase con una clase ausente en test = None sin excepción, curvas ≤ 200 puntos.
- `test_schema_migration.py`: base de datos del sprint 2 → `ensure_schema` → columnas nuevas, `task_type='regresion'` y `rate_event` creada.
- `test_column_groups.py`: band1–5 y band7 → reflectancia, band6 → térmica con aviso, x/y → coordenadas, value → objetivo.
- `test_sample_predict.py`:
  - muestreo en el centro de una celda = `z` y punto exterior → `inside:false`;
  - predicción de la fila 0 = `pipe.predict`;
  - aviso de fuera de rango (band1 = 0.9);
  - CSV de 3 filas → 3 resultados; cabecera inválida → 400;
  - público: 403 sin `allow_public_predict` y 429 al superar el límite (con el límite reducido en la configuración de prueba);
  - 404 en despliegues no publicados.
- `test_routes.py` (ampliado): flujo completo de clasificación con datos pequeños: Negocio (clasificación) → preparación con discretización → modelo manual → páginas de evaluación y despliegue con estado 200 y JSON de clf-metrics con claves completas.

### 8.2 Aceptación con los datos de Nariño (marca `acceptance`; se ejecuta en CI local, ≈ 1–3 min)
Configuración: características = las 9 columnas del notebook (x, y, band1…band7), nulos `drop`, sin outliers, `test_size=0.2`, `random_state=2025`, sin estratificar, n=4.

| Discretización | Modelo (del CSV de referencia, parámetros con `parse_best_param`) | Accuracy en test esperada |
|---|---|---|
| equal | MMScaler + rbf | 0.8276 ± 0.012 (= 72/87, tolera ±1 muestra) |
| equal | MMScaler + radial_basic | 0.8276 ± 0.012 |
| kmeans | MMScaler + cosine | 0.8161 ± 0.023 (±2 muestras: kmeans depende de la versión) |
| quantile | MMScaler + radial_basic | 0.7011 ± 0.023 |
| uniform | igual que equal | igual que equal |

- Además, importar `equal.csv` crea 36 modelos y su mejor `score` es 0.8276.
- La búsqueda aleatoria reducida (MMScaler, kernels rbf y cosine, n_iter = 10, cv = 5, rs = 2025) da un cv_mean ≥ 0.78 en equal.
- En el mejor modelo de equal: ROC-AUC macro ≥ 0.85, matriz de confusión 4×4 que suma 87 y report con 4 clases.
- El despliegue de clasificación sobre la malla de Nariño (con `block_size` reducido o una malla submuestreada en la prueba) produce `cls.npy` con valores en {−1, 0..3}, un KMZ con alfa 153 y una leyenda de 4 intervalos.

### 8.3 E2E con Playwright (marca `e2e`; se omite si no hay Chrome; con una clave de Maps ficticia)
- Recorre login, proyecto, Datos (EDA: histograma, boxplot, boxplot de reflectancia, correlación, dispersión), Preparación (vista previa de la discretización), Modelado (comparativa), Evaluación de regresión (real/predicho, residuos) y de clasificación (ROC, PR, matriz), Despliegue (variograma, comparación) y `/p/<slug>`.
- En cada página: 0 `console.error`, 0 avisos "Highcharts error", cada contenedor `.chart` con un `svg.highcharts-root` y ninguna petición a hosts distintos de localhost y `maps.googleapis.com`/`maps.gstatic.com`.
- Altura de los mapas ≥ 360 px (HU-S3-B3).
- Capturas en `docs/capturas_sprint3/`.

### 8.4 Manual en la instalación del cliente (Windows y Chrome, con su clave)
- KMZ en Google Earth Pro: el mapa base se ve a través de la capa y no hay halo azul.
- `/p/<slug>`: el mapa se ve.
- Clic: InfoWindow con lat/lon/irradiancia.
- "Predecir punto" en público con la opción activada.
- Pestaña Red de DevTools sin CDNs.

## 9. Definición de terminado
1. `python3 -m pytest -q` en verde: las 104 previas más las nuevas. `-m acceptance` y `-m e2e` también en verde en el contenedor.
2. Cero referencias externas en plantillas y CSS salvo Maps (prueba automática) y vendor completo con VERSIONS y LICENSE.
3. KMZ con alfa 0.6 verificado por prueba y en Google Earth. Mapa público visible (prueba e2e y captura).
4. Flujo de clasificación completo de Negocio a publicación, con las métricas de RF7 y las referencias de §8.2 dentro de la tolerancia.
5. Clic y predicción funcionando en Despliegue y en público (con opt-in y límite de tasa), con descarga de CSV.
6. Grupos de columnas visibles en el mapeo, en el EDA y en la Preparación, con el aviso de band6.
7. Migración `ensure_schema` probada sobre una base de datos del sprint 2. Proyectos de regresión intactos.
8. Documentación: `ARQUITECTURA_SPRINT3.md` (arquitecto), sección "Clasificación" y "Predicción en mapas" del README y nota en el despliegue sobre "Regenerar capas" para los KMZ antiguos.
9. Capturas del sprint en `docs/capturas_sprint3/` y lista de cambios para el cliente.

## 10. Fuera de alcance
KANNC/KANNR (Nystroem + MLP) del notebook, kriging indicador por clase, refresco de JWT, mosaicos o teselas propios y servir Google Maps localmente (no es posible).
