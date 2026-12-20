# Diagnóstico previo al sprint 3 (orquestador, 7 dic 2026)

Lo verificó el orquestador con los datos y la instalación real del cliente: su Windows, su Chrome, su clave de Google Maps y sus archivos generados.

## Bug 1. Gráficas y recursos desde CDN
- Las plantillas cargan desde CDN Bootstrap 5.3.3 (jsdelivr), Font Awesome 6.5.2 (cdnjs), Highcharts (code.highcharts.com: highcharts.js, highcharts-more.js, modules/exporting.js, modules/heatmap.js) y Google Fonts (Plus Jakarta Sans, Source Serif 4).
- El cliente pide que nada venga de CDN. Hay que descargar todo a `app/static/vendor/` y servirlo localmente, con las fuentes como woff2 locales y un @font-face propio.
- Paquetes npm ya descargados en el contenedor, en `/tmp/cdn/node_modules/`:
  - `highcharts`: highcharts.js y los módulos en `modules/`.
  - `bootstrap`: `dist/`.
  - `@fortawesome/fontawesome-free`: `css/all.min.css` y `webfonts/`.
  - `@fontsource/plus-jakarta-sans` y `@fontsource/source-serif-4`: `files/*-latin-*-normal.woff2`.
  - Los módulos de Highcharts que hagan falta para clasificación (por ejemplo `modules/accessibility.js`, `modules/heatmap.js`) están en el mismo paquete.
  - Si falta algún paquete, `npm i` funciona en el contenedor.
- La API de Google Maps JS NO se puede servir localmente (licencia y carga dinámica). Sigue cargándose desde maps.googleapis.com y es la única excepción permitida.
- Además, todas las gráficas Highcharts deben verificarse una por una (EDA, preparación, modelado, evaluación, despliegue) sin errores en consola.

## Bug 2. El KMZ no genera transparencia
- El KMZ real del cliente (`kriging/2/layer.kmz`) contiene doc.kml y overlay.png en RGBA. El canal alfa solo vale 0 fuera del polígono y 255 dentro.
- El overlay queda 100 % opaco y tapa el mapa base de Google Earth. El notebook original usaba opacidad 0.6 (`matrix_b4 = 0.6`, es decir alfa ≈ 153), y eso se perdió.
- Los píxeles con alfa 0 conservan RGB azul (0,0,255). Los visores que no premultiplican el alfa, o que remuestrean, muestran halos azules.
- Corrección:
  - Opacidad configurable al desplegar (por defecto 0.6, como el notebook), aplicada al alfa interior del PNG del KMZ. Conviene aplicarla también al PNG y a los TIF descargables, o como mínimo documentarlo.
  - RGB a 0 donde el alfa es 0.
  - Mantener el remuestreo "nearest" del alfa en la reproyección.
  - Prueba automática que abra el KMZ y compruebe que el alfa interior es igual a round(opacidad·255) y el exterior es 0.

## Bug 3. La publicación no muestra el mapa
- En Chrome del cliente, `/p/<slug>` carga bien la API de Google Maps (todas las peticiones con estado 200 y sin errores en consola), pero el contenedor `#public-map` (body.public-body) mide 1536×0 px: `height: 0`.
- El rediseño del sprint 2 perdió la regla CSS que daba altura al mapa público. Google Maps se dibuja en una caja invisible, por eso nunca se piden teselas ni el overlay.
- Corrección: layout de página completa (por ejemplo body en flex column con 100vh, y el mapa con flex:1 y una altura mínima) con prueba visual.
- Revisar también el resto de mapas (datos, evaluación, despliegue) y comprobar que tienen altura.

## Insumos para clasificación
- Notebook exportado: `/home/claude/landsat/insumos/clasifier.py` (original Clasifier.ipynb).
- **Discretización de `value` en n clases (n_clases=4 en el notebook) con cuatro estrategias:**
  - "equal": la función `targeter`, que reparte linspace(min, max, n+1) en intervalos iguales; el máximo cae en la última clase.
  - KBinsDiscretizer con strategy "kmeans", "quantile" y "uniform" (encode="ordinal").
- **Modelos y búsqueda:**
  - KSVC: SVC con los mismos kernels de Belanche más chisq, chi2, laplacian, sigmoid y cosine, y KANNC.
  - Pipelines StandardScaler/MinMaxScaler/Normalizer. Para los kernels chi2 y chisq se añade un `clip_transformer` (np.clip a ≥ 0) después del escalador.
  - RandomizedSearchCV con cv=5 y random_state=2025.
- **Resultados previos de referencia:** `insumos/Datasets/{equal,kmean,quatil,uniform}.csv`, con columnas Scaler, kernel, mean_test_score, …, best_param, hpscore y score (accuracy en test).
- El notebook calcula solo accuracy. El cliente pide además classification report, ROC-AUC (one-vs-rest, macro y por clase, con curvas), PR-AUC (average precision por clase, con curvas) y matriz de confusión.

## Observación sobre "reflectancia"
- En landsat_model.csv, band1–band5 y band7 están en [0, 1] y son reflectancia de superficie.
- band6 vale ≈ 296. Es la banda térmica (temperatura de brillo en K), no reflectancia.
- El grupo "Reflectancia" debe autodetectar las columnas band\d+, pero dejar que el usuario confirme qué columnas lo componen. Hay que avisar cuando una banda queda fuera de [0, 1] y proponer clasificarla como "térmica" o "otra".

## Bug 3: causa raíz confirmada (anexo del orquestador)
- `app.css` dice `.public-map { position:fixed; top:59px; bottom:30px; left:0; right:0; }`, sin altura explícita.
- Al inicializarse, Google Maps JS añade al div contenedor un estilo inline `position: relative; overflow: hidden;`. Eso anula `position:fixed`, `top` y `bottom` dejan de estirar la caja y la altura queda en 0. NO es caché.
- Corrección obligatoria: el div que se le pasa a `new google.maps.Map()` debe estar DENTRO de un contenedor posicionado, por ejemplo `.public-map-wrap { position:fixed; top; bottom; left; right }` con `#public-map { width:100%; height:100% }`, o tener una altura explícita (`height: calc(100vh - 89px)`). Nunca debe depender de `position:fixed`/`absolute` en el propio div del mapa.
- Hay que aplicar la misma regla a todos los mapas de la app.
- La prueba debe simular lo que hace Google: poner `style="position:relative"` en el div y comprobar que `offsetHeight` sigue siendo > 300.

## Versiones locales para bundling (fijadas por el orquestador)
- Están en `/tmp/vendor_src/node_modules/`: Font Awesome 6.5.2 (la misma que antes, para no perder iconos), Bootstrap 5.3.3, Highcharts 12.6.2 (highcharts.js, highcharts-more.js, modules/heatmap.js, exporting.js, offline-exporting.js, accessibility.js) y @fontsource/plus-jakarta-sans y source-serif-4.
- No usar `/tmp/cdn`, que tiene Font Awesome 7.
