# PLAN · Sprint 5: malla completa sin lag (capa canvas), editor del pipeline ergonómico, ejecución por nodo, nodo de publicación y pantalla completa

Autor: agente planificador (Opus). Siguen Sonnet (arquitecto, `ARQUITECTURA_SPRINT5.md`) y Haiku (programadores).
Línea base 2026-12-09: `cd app_web && python -m pytest -q` → **327 passed, 12 deselected** (e2e y aceptación con `-m e2e` / `-m acceptance`).
Insumos: `insumos/narino/gridNarinio.csv` (109 747 puntos, 450 × 450, dx ≈ 523 m, dy ≈ 556 m); vendor sin cambios (Font Awesome 6.5.2, Highcharts 12.6.2, Bootstrap 5.3.3, LiteGraph 0.7.18). **No se añade ninguna biblioteca.**

Hallazgos del código y mediciones que condicionan el plan (script en `/tmp/bench`, Chrome headless del entorno, render por software, lienzo 1400 × 800):
- **Hoy no se puede ver la malla completa.** `GET /api/projects/<pid>/geo/points` limita `max ≤ 5 000` y `page_datos.js` pide `source=grid&max=2000` (submuestra aleatoria). Cada punto es un `google.maps.Marker` (objeto MVC + icono + listener). Solo crear 109 747 `div` absolutos (cota inferior de lo que cuesta un Marker) tarda **1,16–1,40 s** de hilo principal; un Marker cuesta varias veces más, de modo que la malla completa con Markers se estima en **5–15 s de bloqueo y cientos de MB**, y cada zoom reposiciona todos los objetos: es el lag que describe el usuario.
- **Formato actual de la respuesta:** lista de objetos `{lat, lng, v}` → **7,3 MB** y 0,21 s de serialización para 109 747 puntos. En columnas (`lat[]`, `lng[]` con 5 decimales ≈ 1 m): **2,17 MB**, construcción 0,07 s; con gzip **16 KB** (la malla es regular), compresión 4 ms.
- **Canvas 2D (109 747 puntos, sin descarte):** proyección 1–10 ms; `fillRect` 6 px **112–135 ms**; `Path2D` por punto (estrella) **230–262 ms**; sprite pre-renderizado con `drawImage` 378–382 ms (en software; con GPU es el más rápido); índice espacial en rejilla 1–5 ms; **1 000 consultas de clic 0,7–4,5 ms**.
- **Superposición:** separación de la malla en pantalla = 0,43 px (zoom 7), 0,86 px (8), 1,7 px (9), 3,4 px (10), 6,8 px (11), 13,7 px (12). A zoom regional los puntos de 6 px se solapan entre 7 y 50 veces: descartar los puntos que caen en una celda de pantalla ya pintada reduce el coste sin cambio visible.
- `WebGLOverlayView` exige mapa vectorial con **Map ID** (descartado desde S4-D1); deck.gl añadiría ~1,5 MB y otra pila de eventos. Se elige **canvas 2D propio en `OverlayView`**.
- `maps.js` crea el mapa con `fullscreenControl:false`; el control nativo de Google solo pondría el `div` del mapa a pantalla completa (sin leyenda, control de estilo ni panel de predicción). Un elemento en `requestFullscreen()` oculta todo lo que no sea su subárbol: los modales de Bootstrap y los toasts (que cuelgan de `body`) no se verían.
- LiteGraph 0.7.18: zona de clic de los slots en `isOverNodeInput/Output` = rectángulo 40 × 10 desplazado (`x−10, y−5`); centro del arco ±4 px (en `processMouseDown` y `processMouseMove`); círculo del slot de radio 4 fijo; el cursor solo toma `crosshair`, `se-resize` o `""`; `showLinkMenu` está en inglés ("Add Node", "Delete"). Arrastrar desde una entrada conectada hasta el vacío ya desconecta (nativo).
- `sanitize_graph` reconstruye `inputs/outputs` desde `NODE_TYPES`: añadir un slot a un tipo existente actualiza los grafos guardados al cargarlos (sin migrar JSON).
- La lógica de publicar vive en el blueprint (`deploy.publish`): hay que extraerla a un servicio para que la reutilice el nodo. No existe registro de resultados por nodo (solo `job.result_json.steps` del último trabajo).
- Los 21 glifos propuestos existen en `vendor/fontawesome/webfonts/fa-solid-900.ttf` (verificado con fontTools).

## 1. Objetivos
1. **Malla completa fluida.** Mostrar los 109 747 puntos de Nariño (y cualquier capa grande de muestras, evaluación o predicciones) sin bloquear el navegador, con clic eficiente y **las mismas formas, tamaños, colores y estilo configurable del sprint 4**.
2. **Editor del pipeline más usable.** Icono por nodo, zona de conexión más grande, cursor según la zona, desconexión desde el arco o el nodo, paleta de herramientas, panel con los parámetros de **todos** los nodos y pantalla completa.
3. **Ejecución por nodo y resultados.** Botón Ejecutar en cada nodo con semántica, precondiciones y reutilización definidas; "Ver resultados" en los nodos con salidas gráficas; **nodo Publicación**.
4. **No romper nada.** Las 327 pruebas siguen en verde (las e2e que cambian de selector se actualizan, sin perder aserciones); formularios de las fases 2–6 y mapa público intactos.

## 2. Alcance
**Dentro:** capa de puntos canvas (`OverlayView`) con selección automática de renderizador; endpoint de puntos en columnas con gzip y ETag; uso en Datos (muestras y malla), Evaluación, Despliegue y mapa público (lotes de predicción); botón de pantalla completa en los cuatro mapas y en el editor; en el editor: iconos, slots ampliados, cursores, desconexión, paleta, panel de propiedades de todos los nodos, ejecución por nodo, registro de resultados por nodo con vigencia, modal "Resultados", nodo `publicacion` (también en la ejecución completa).

**Fuera:** WebGL, deck.gl, Map ID, `AdvancedMarkerElement`; clustering y mapas de calor; teselas de puntos en el servidor; deshacer/rehacer; selección múltiple; ramas paralelas; "ejecutar hasta aquí" (solo nodo individual o grafo completo); edición del grafo durante una ejecución; despublicar desde el grafo (sigue en Fase 6); publicar varias capas desde un nodo (un nodo = una capa); vista previa embebida del mapa público.

## 3. Decisiones de diseño

### Mapas
- **D1. Capa canvas propia (`maps.js`).** `CanvasPointLayer` = subclase de `google.maps.OverlayView` creada perezosamente tras `Maps.load()`. Un `<canvas>` en el pane `overlayLayer` que cubre el viewport **más un margen del 25 % por lado**, escalado por `devicePixelRatio` (máx. 2).
  - **Coordenadas:** al crear la capa se precalculan coordenadas de mundo Web Mercator (0–256) en `Float64Array`; píxel = (mundo − esquina) × 2^zoom. Sin llamadas a `fromLatLngToDivPixel` por punto.
  - **Cuándo se redibuja:** `draw()` (lo llama Google en cada cambio de centro o zoom) solo **reposiciona** el canvas si el zoom no cambió y el viewport sigue dentro del margen (≤ 2 ms). En otro caso programa **un** redibujado completo con `requestAnimationFrame`, coalescido. Durante el arrastre no hay redibujado completo.
  - **Dibujo:** culling al rectángulo del canvas. **Descarte por celda de pantalla** de lado `max(1, floor(size/2))` px: se pinta el último punto de cada celda, en el orden de los datos (opción `decimate:true` por defecto). Por cada color distinto se pre-renderiza un sprite (forma, tamaño, borde, opacidad) y se pinta con `drawImage`; la ruta rápida `fillRect` agrupada por color se usa para `square` sin borde.
  - **Formas:** las mismas que `Maps.SHAPES` (`Path2D` de las mismas cadenas; círculo con `arc`); `pin` anclado en la punta. Regla de borde idéntica a `iconFor`: blanco, 1 px, o 2 px si `size ≥ 20`.
- **D2. Renderizador y API (`Maps.addPoints`).** `addPoints(map, points, {legend, style, infoFn, layer, renderer, decimate})` con `renderer = "auto" | "canvas" | "markers"`. Con `"auto"` se usa canvas si `n ≥ Maps.CANVAS_MIN_POINTS = 1000`; la malla se fuerza a `canvas`.
  - **Datos de entrada:** `points` acepta la lista de objetos (compatibilidad) o columnas `{lat:[], lng:[], v:[]|null, …extras}`.
  - **`PointLayer`** conserva `setStyle`, `getStyle`, `setVisible`, `clear` y `count`, y añade: `add(points)` (si cruza el umbral migra de markers a canvas), `redraw()`, `hitTest(lat, lng) → {index, point}|null` y `stats() → {renderer, n, drawn, draws, lastDrawMs}`. Emite el evento DOM `pointlayer:ready` `{layer, renderer, n, ms}` tras el primer dibujo.
  - **Interacción:** `Maps.registry(map)` guarda las capas de cada mapa.
    - Clic: listener del mapa → `hitTest` con tolerancia `max(size/2, 6)` px sobre un índice en rejilla de 32 px (se reconstruye en cada dibujo completo, solo con los puntos dibujados) → InfoWindow única por capa con `infoFn(p)`. `p` se arma bajo demanda desde las columnas.
    - Cursor: `mousemove` con `requestAnimationFrame` → `map.setOptions({draggableCursor: hit ? "pointer" : null})`, solo en capas con `infoFn`.
    - **Prioridad del clic:** `Maps.enableClickInfo` no consulta `/sample` si una capa del registro acierta. El modo "predecir" de `MapTools` ignora el registro.
- **D3. Endpoint en columnas.** `GET /api/projects/<pid>/geo/points?source=dataset|grid|pred[&model_id]&format=columns&max=0`.
  - `max=0` = todos hasta `POINTS_MAX_ALL = 250 000`; si hay más, submuestra determinista (`SEED`) con `n_shown < n_total`.
  - Respuesta: `{source, n_total, n_shown, vmin, vmax, units, legend, discrete?, columns:{lat, lng, v, …}}`. lat/lng van redondeadas a 5 decimales. En `pred` se añaden las columnas `real`, `pred`, `res` (regresión) o `real`, `pred`, `correct` (0/1) más `labels[]` (clasificación).
  - **gzip** (`Content-Encoding: gzip`, `Vary: Accept-Encoding`) si el cliente lo acepta y el cuerpo supera 64 KB.
  - **ETag** = hash de (fuente, id y `mtime` del archivo, parámetros) + `Cache-Control: private, no-cache` → 304.
  - Sin `format`, la respuesta actual no cambia (tope 5 000).
  - Las páginas piden `format=columns&max=0`: Datos (muestras y malla), Evaluación. La casilla "Malla" muestra el contador "109 747 puntos".
- **D4. Predicciones.** `MapTools` mantiene una sola `PointLayer` (`layer:"predictions"`, `renderer:"auto"`). Los clics individuales y los lotes CSV se agregan con `add()`, de modo que los lotes grandes (hasta `ADMIN_BATCH_MAX_ROWS = 2000`) pasan a canvas automáticamente. `setPointStyle` y `layerAdapter` se conservan; el marcador provisional del clic en modo predecir sigue siendo un `Marker` naranja.
- **D5. Pantalla completa (mapas y editor).**
  - **Cómo:** `AppFullscreen.toggle(wrapper)` en `common.js` llama a `document.documentElement.requestFullscreen()` y añade `.is-fullscreen` al contenedor (`position:fixed; inset:0; z-index:1040; background`). Así modales (1055), toasts, dropdowns e InfoWindows siguen visibles. Si la API no está o se rechaza, se aplica solo la clase (modo "ventana completa"). Esc o el botón salen; con `fullscreenchange` se quita la clase y se llama a `resize` (LiteGraph `canvas.resize()`; Google Maps se ajusta solo; la capa canvas se redibuja).
  - **Interfaz:** macro `fullscreen_button(target_id)`: botón con `fa-expand`/`fa-compress`, `aria-pressed` y títulos "Pantalla completa" / "Salir de pantalla completa".
  - **Contenedores:** cada mapa (`map-data`, `map-eval`, `map-deploy`, `public-map`) con su leyenda, control de estilo y panel de predicción, y el editor completo (`#pl-editor`: barra, paleta, lienzo y panel lateral).

### Editor del pipeline
- **D6. Iconos.** Fuente única en `NODE_TYPES` (`icon`, `glyph`, `phase`); el catálogo los expone. El glifo se dibuja en la caja del título (`onDrawTitleBox`, 14 px, color de fase) tras `document.fonts.load('900 14px "Font Awesome 6 Free"')`; si no carga, queda la caja por defecto. Los mismos iconos aparecen en la paleta, el panel y el modal.

  | Nodo | Icono FA | Nodo | Icono FA |
  |---|---|---|---|
  | fuente | `database` f1c0 | particion | `scissors` f0c4 |
  | variables | `list-check` f0ae | estimador | `brain` f5dc |
  | nulos | `eraser` f12d | busqueda | `magnifying-glass-chart` e522 |
  | atipicos | `filter` f0b0 | evaluacion | `ranking-star` e561 |
  | escalador | `scale-balanced` f24e | kriging | `map-location-dot` f5a0 |
  | discretizador | `layer-group` f5fd | publicacion | `globe` f0ac |

  Colores de fase: prep `#0098CD`, modelo `#48B283`, evaluación `#EE6946`, kriging `#B6A760`, publicación `#7C5CBF`. El tamaño por defecto del nodo pasa de 240 × 84 a 260 × 96 para alojar los botones.
- **D7. Zona de conexión más grande.** Sobrescritura en la instancia de `LGraphCanvas` (`isOverNodeInput/Output`): rectángulo **centrado** en el slot de **28 × 24** unidades (antes 40 × 10 desplazado), constante `PipelineNodes.SLOT_HIT`. En `onDrawForeground` se dibuja un aro de radio 8 alrededor de cada slot (relleno al 25 %, resaltado al pasar el ratón o al arrastrar un arco compatible). Centro del arco: ±10 px; además el arco acepta clics a ≤ 8 px de la curva (muestreo de 16 segmentos de la Bézier).
- **D8. Cursor dentro del grafo** (envoltorio de `processMouseMove/Down/Up`; `canvas.style.cursor`):

  | Zona o estado | Cursor |
  |---|---|
  | Lienzo vacío / herramienta Mano | `grab` (`grabbing` al arrastrar) |
  | Cuerpo o título del nodo | `move` |
  | **Zona de conexión (slot ampliado)** | `crosshair` |
  | Arrastrando un arco | `crosshair`; sobre slot compatible `copy`, incompatible `not-allowed` |
  | Arco o su centro; botones ▶ y gráfico del nodo | `pointer` |
  | Esquina de redimensionado | `se-resize` |
  | Herramienta Conectar / Desconectar | `crosshair` / `pointer` sobre arco o slot conectado, si no `not-allowed` |
  | Ejecutando (`read_only`) | `default` |
- **D9. Desconectar** (todas las vías marcan el grafo como "Sin guardar" y se desactivan durante la ejecución):
  1. Clic en el arco: menú en español `Desconectar` (sustituye "Add Node"/"Delete" de `showLinkMenu`).
  2. Menú contextual del nodo: `Desconectar entrada`, `Desconectar salida`, `Desconectar todo`.
  3. Clic derecho en un slot conectado: `Desconectar`.
  4. Arrastre desde una entrada conectada hasta el vacío (nativo, se conserva).
  5. Herramienta **Desconectar** de la paleta: un clic en un arco o slot desconecta sin menú.
  6. En el panel lateral, chips "← «Nodo»" / "→ «Nodo»" con botón ✕.
- **D10. Paleta de herramientas.** Barra vertical flotante a la izquierda del lienzo (`.pipeline-palette`, `role="toolbar"`, botones con `aria-label` y `title`) con tres grupos:
  - **Herramientas** (exclusivas, `aria-pressed`): Seleccionar/mover `V` (`arrow-pointer`), Mano `H` (`hand`), Conectar `C` (`link`), Desconectar `X` (`link-slash`). Conectar funciona con un clic en el nodo origen (se resalta) y otro en el destino: une la primera salida con la primera entrada compatible usando las mismas reglas de `onConnectInput/onConnectOutput`; Esc cancela.
  - **Nodos:** un botón por tipo disponible con su icono. Se arrastra al lienzo (HTML5 drag-and-drop; posición con `convertEventToCanvasOffset`) o se hace clic (aparece en el centro visible). Queda deshabilitado si el tipo ya está en el grafo (regla "uno por tipo").
  - **Vista:** acercar `+`, alejar `−`, ajustar `F`, ordenar, pantalla completa.

  Los atajos solo funcionan con el foco en el lienzo. La paleta **sustituye** al par `#pl-add-type` + `#pl-add` de la barra superior (se retiran; las e2e pasan a `[data-palette-node]`).
- **D11. Panel de propiedades de todos los nodos.** `#pl-props` pasa a ser un acordeón con un elemento `[data-node]` por nodo: primero la cadena desde la fuente y después los sueltos. Sustituye a la lista `#pl-node-list`.
  - **Cabecera:** icono, título, insignia de estado (pendiente, ejecutando, hecho, error, desactualizado), resumen y botones ▶ Ejecutar, Resultados (si aplica) y Centrar.
  - **Cuerpo:** los campos de siempre (`propField`) y los chips de conexión de D9.
  - **Selección:** el nodo seleccionado se expande, se resalta (`.is-selected`, borde de 2 px del color de fase) y se desplaza a la vista. Los demás se pliegan pero muestran el resumen. Hay botones "Expandir todo" / "Contraer todo".
  - **Comportamiento:** clic en una cabecera = seleccionar y centrar el nodo; "Propiedades" del menú del nodo hace lo mismo. Al editar no se reconstruye el acordeón (no se pierde el foco); se reconstruye solo si cambia la estructura (alta, baja o conexión).
- **D12. Ejecutar un nodo.** Botón ▶ dibujado en el título del nodo (clic con `onMouseDown` en el área local), entrada "Ejecutar este nodo" en el menú y botón en el acordeón.
  - **Endpoint:** `POST /projects/<pid>/pipeline/nodes/<int:node_id>/run` con `{graph, version, force?}`. Guarda el grafo con el mismo control de versión que `run` (409 `version_conflict`).
  - **Validación:** `compile_upto(graph, task, ctx, node_id)` valida solo la cadena fuente → nodo (los nodos posteriores y los sueltos se ignoran, con aviso) con las mismas reglas por nodo de `compile_graph` → 400 `{errors}`.
  - **Respuestas:** 200 `{mode:"sync"|"reused", node_id, summary, refs, fingerprint}` o 202 `{mode:"job", job_id, steps:[paso único]}`.
  - **Bloqueos:** precondición no cumplida → 409 `{code:"precondition", error, needs:[node_id]}`. Trabajo `pipeline`/`kriging` activo → 409 `job_running`.
  - **Trabajo:** los trabajos usan `kind="pipeline"` con `payload.mode="node"` (así la regla 409 de S4 sigue valiendo) y `task_pipeline_node`, que reutiliza los métodos de `_PipelineRun` parametrizados. AuditLog `ejecutar_nodo`.

  | Nodo | Qué hace "ejecutar solo este nodo" | Precondición | Modo | Reutiliza (si no `force`) |
  |---|---|---|---|---|
  | fuente | Comprueba el dataset activo y resume filas, columnas y objetivo | Dataset activo con mapeo confirmado y objetivo | sync | — |
  | variables | Comprueba `feature_cols` ⊆ mapeo y resume | Fuente válida | sync | — |
  | nulos / atipicos | Vista previa con `clean_frame` sobre el dataset activo y la configuración aguas arriba: filas antes/después, eliminadas | Cadena aguas arriba válida | sync | — (no persiste) |
  | escalador | Vista previa: filas y rango (mín./máx.) de las variables tras escalar | Ídem | sync | — (no persiste) |
  | discretizador | Vista previa de clases (misma lógica que `discretize-preview`: bordes y conteos) | Ídem, clasificación | sync | — (no persiste) |
  | particion | `run_preparation` con la cadena aguas arriba → **nueva Preparación activa** | Ídem | job | Preparación **activa** con parámetros idénticos → `reused` |
  | estimador | `train_manual` con la Preparación activa | Preparación activa **coincidente** con la cadena (huella de prep); si no, 409 `needs:[particion]` | job | `ModelRun` ok con la misma prep, kernel, escalador y parámetros (tol. 1e-12) |
  | busqueda | `run_search_job` | Ídem | job | Resultado del nodo con la misma huella y modelos existentes |
  | evaluacion | `pick_best` (+ `select_model` si `select`) | Candidatos = `model_ids` del último resultado **vigente** del nodo anterior; si no, `ModelRun` ok de la Preparación activa y la tarea; ≥ 1 | sync | Se recalcula siempre (barato) |
  | kriging | `create_deployments` + `run_kriging_job` | Modelo = `best_model_id` del resultado vigente de Evaluación, o el modelo seleccionado del proyecto; shape y malla activos | job | `Deployment` done con el mismo modelo, fuente, variograma, nlags, bloque y opacidad |
  | publicacion | Publica (D14) | `Deployment` done de la fuente elegida: del último resultado vigente de Kriging o, si no hay, el más reciente done del modelo seleccionado | sync | Idempotente (republica) |

  Cuando hay reutilización, el toast dice "Se reutilizó el resultado vigente (modelo #12)" con la acción **Forzar** (`force:true`). Las vistas previas no crean registros.
- **D13. Registro de resultados y vigencia.**
  - **Dónde:** nueva columna `pipeline_graph.node_results_json` (TEXT NULL, en `MIGRATIONS`) con `{"<node_id>": {kind, status, finished_at, summary, fingerprint, job_id, refs:{prep_id?, model_ids?, model_id?, best_model_id?, deployment_ids?, slug?}}}`. La escriben la ejecución completa (todos los nodos de cada fase) y la ejecución por nodo. La devuelven `GET …/graph` (`node_results`) y `GET …/pipeline/nodes/<nid>/results`.
  - **Huella:** `sha256` del JSON canónico de (tarea, `dataset_id`, propiedades del nodo y de todos los nodos aguas arriba).
  - **Vigencia:** si la huella actual difiere de la guardada, el nodo es **desactualizado**: borde ámbar discontinuo e insignia en el acordeón. La huella se calcula en el cliente para pintar y en el servidor para decidir.
- **D14. Nodo Publicación.** Tipo `publicacion`, rank 10. Kriging gana la salida `mapa` (tipo `mapa`) y Publicación tiene entrada `mapa` y ninguna salida; los grafos de S4 se actualizan al cargarse porque `sanitize_graph` rehace los slots.
  - **Propiedades:**
    - `source`: enum predicted/original, por defecto `predicted`; debe estar en `kriging.sources`.
    - `title`: kind `text`, 1–150 caracteres tras `strip`; por defecto, el nombre del proyecto.
    - `description`: kind `textarea`, ≤ 2 000 caracteres.
    - `allow_public_predict`: bool, `false`.
    - `keep_url`: bool, `true`. Si una publicación anterior de este mismo nodo tiene slug, el slug **pasa** al nuevo despliegue y el anterior se despublica: la URL pública se mantiene estable.
    - Estilo de puntos: `shape` (7 formas), `size` 4–40 (22), `opacity` 0,2–1 (1,0), `stroke` (true), `color` (`""` = por valor, o `#RRGGBB`, kind `color`). Se validan con `map_style.validate_point_style`.
  - **Implementación:** servicio nuevo `deployment.publish_deployment(session, project, dep, *, title, description, allow_public_predict, point_style, user_email, take_slug_from=None)`, extraído de `deploy.publish` (el endpoint lo llama y su comportamiento no cambia). En la ejecución completa es la fase `publish` (peso 2) tras `kriging`. Resumen del paso: "Publicado: /p/<slug>". La plantilla `graph_from_state` incluye Publicación si el último despliegue del modelo seleccionado está publicado (con sus valores). El texto de confirmación de "Ejecutar" advierte "se publicará (o actualizará) el mapa público".
- **D15. Ver resultados.** Modal `#pl-results-modal` (`modal-xl`, título con icono y nodo). Los datos se piden a los **endpoints existentes** y se dibujan con `Charts`/`ChartsClf`/`Maps`. Los gráficos se crean en `shown.bs.modal` y se destruyen al cerrarlo. Botón "Ver resultados" (glifo `chart-column` en el título, menú y acordeón) solo en los nodos de la tabla, habilitado cuando hay datos.
  - **Endpoint nuevo:** `GET …/pipeline/nodes/<nid>/results` → `{kind, available, stale, summary, finished_at, refs}`. Resuelve las referencias con el registro de D13 o, si falta, con el estado del proyecto.

  | Nodo | Contenido (endpoint existente → gráfico) |
  |---|---|
  | fuente | `/eda/stats` (tabla), `/eda/box-groups` (`Charts.boxplot`), `/eda/corr` (`Charts.heatmap`) |
  | variables | Igual que fuente, filtrado a `feature_cols`, más `/eda/scatter?col=` con selector (`Charts.scatter`) |
  | discretizador | `POST /prep/discretize-preview` con las propiedades del nodo → `ChartsClf.histEdges` + `ChartsClf.counts` |
  | busqueda | `/models/compare` filtrado a `refs.model_ids` → `Charts.bars` + tabla |
  | estimador, evaluacion | Métricas (fila de `/models/compare`); regresión: `/models/<mid>/real-vs-pred` (`scatterLine`) + `/residuals`; clasificación: `/models/<mid>/clf-metrics` (`confusion`, `roc`, `pr`). Evaluación añade la comparación de candidatos con el mejor resaltado |
  | kriging | Por cada despliegue (pestañas): `/deployments/<did>/variogram` (`Charts.variogram`) + minimapa con `meta` y `overlay.png`, leyenda y enlace "Abrir en Despliegue" |
  | publicacion | URL absoluta `/p/<slug>`, Abrir (`target=_blank rel=noopener`), Copiar, título, fecha, predicción pública y vista previa SVG del estilo |

  Nulos, atípicos, escalador y partición no tienen salida gráfica: su resultado es el resumen de texto.
- **D16. Catálogo y compatibilidad.** El catálogo añade por tipo `icon`, `glyph`, `phase`, `runnable:true` y `has_results`, además de las propiedades de tipo `text`, `textarea` y `color`. `extra.schema = 2`; `sanitize_graph` acepta 1 y 2. Las reglas de S4 (uno por tipo, cadena lineal, orden por rank, ≤ 30 nodos, 256 KB) se mantienen.

## 4. Historias de usuario y criterios de aceptación
**HU-S5-M1 Ver la malla completa sin lag (rendimiento medible).** Proyecto con `gridNarinio.csv` como malla, Datos → Mapa → casilla "Malla":
- CA1: se dibujan **109 747 puntos** (`n_shown = n_total = 109 747`), `stats().renderer = "canvas"` y **0 `google.maps.Marker`** creados por la capa (contador del stub e2e).
- CA2: desde el clic en la casilla hasta `pointlayer:ready` **≤ 2 000 ms** en el Chrome headless del entorno (mediana de 3). Endpoint ≤ 500 ms en el servidor de pruebas; cuerpo ≤ 2,5 MB sin comprimir y ≤ 300 KB con gzip.
- CA3: redibujado completo (`stats().lastDrawMs`, mediana de 5) **≤ 250 ms** en headless (render por software) a zoom 8, 10 y 12, para `square` 6 px sin borde y `star` 12 px con borde. Referencia manual en Windows con GPU: ≤ 50 ms.
- CA4: al panear (eventos `drag`/`center_changed` del stub, 30 pasos) `stats().draws` **no aumenta** mientras el viewport siga dentro del margen; cada `draw()` ≤ 2 ms. Al cambiar el zoom, exactamente 1 redibujado.
- CA5: 1 000 `hitTest` aleatorios ≤ 50 ms. Clic sobre un punto → InfoWindow con sus coordenadas; clic a más de la tolerancia → sin InfoWindow de capa (pasa a la consulta por clic si aplica).
- CA6: `setStyle` sobre la malla (forma, tamaño, opacidad, borde, color) ≤ 300 ms y sin peticiones de red.
- CA7: el aumento de `performance.memory.usedJSHeapSize` tras cargar la malla es ≤ 60 MB.
- CA8: no queda la submuestra de 2 000: la petición usa `format=columns&max=0` (prueba estática).

**HU-S5-M2 Mismo estilo en canvas.**
- CA1: las 7 formas, tamaños 4–40, opacidad, borde y color fijo o por valor se ven igual que en S4. En un punto aislado, el píxel central tiene el color esperado (±3 por canal) y, con `stroke`, hay píxeles blancos en el contorno; `pin` apoya la punta en la coordenada.
- CA2: el control "Estilo de puntos" y su persistencia (`localStorage`) funcionan igual con canvas y con markers.
- CA3: las leyendas continua y discreta colorean igual (`colorFor`).

**HU-S5-M3 Muestras, evaluación y predicciones grandes.**
- CA1: `renderer:"auto"` usa canvas con ≥ 1 000 puntos y markers con menos (umbral probado con 999 y 1 000).
- CA2: Evaluación pide `format=columns&max=0` y la InfoWindow muestra real, predicha y concordancia (o residuo) igual que hoy.
- CA3: un lote CSV de 2 000 filas en Despliegue se pinta en canvas; los clics individuales siguen agregándose a la misma capa y `setPointStyle` afecta a ambos.
- CA4: el mapa público con lote hereda `window.PUBLIC.pointStyle`.
- CA5: el formato de objetos (sin `format`) responde igual que en S4 (prueba de regresión).

**HU-S5-M4 Pantalla completa en mapas.**
- CA1: botón en Datos, Evaluación, Despliegue y público; al activarlo el contenedor ocupa el 100 % del viewport (±2 px) e incluye leyenda, control de estilo y panel de predicción.
- CA2: los modales, toasts e InfoWindows se ven en pantalla completa.
- CA3: Esc o el botón restauran el tamaño; la capa canvas se redibuja con el nuevo tamaño.
- CA4: sin API de pantalla completa (simulada) funciona el modo CSS.
- CA5: `aria-pressed` y los textos cambian.

**HU-S5-P1 Icono por nodo.**
- CA1: el catálogo trae `icon` y `glyph` para los 12 tipos; todos los glifos existen en `fa-solid-900.ttf` (prueba con fontTools).
- CA2: cada nodo dibuja su glifo (instrumentación `node.__iconDrawn === glyph`) y el mismo icono aparece en la paleta y el panel.
- CA3: si la fuente no carga, el nodo se dibuja sin error.

**HU-S5-P2 Zona de conexión más grande.**
- CA1: soltar un arco a 10 px en vertical del centro de un slot conecta (en S4 fallaba a más de 5 px).
- CA2: `isOverNodeInput` acierta en todo el rectángulo 28 × 24 centrado y falla fuera.
- CA3: el aro del slot se resalta al pasar el ratón y, al arrastrar, en los slots compatibles.

**HU-S5-P3 Cursor.**
- CA1: `getComputedStyle(canvas).cursor` vale `crosshair` sobre un slot (en su zona ampliada), `move` sobre el cuerpo de un nodo, `grab` en vacío, `pointer` sobre un arco y sobre los botones ▶/gráfico, y `not-allowed` al arrastrar un arco sobre un slot incompatible.

**HU-S5-P4 Desconectar.**
- CA1: clic en el arco → menú con "Desconectar" (sin textos en inglés) → el enlace desaparece y aparece "Sin guardar".
- CA2: las opciones "Desconectar entrada/salida/todo" del menú del nodo funcionan.
- CA3: la herramienta Desconectar elimina con un clic sobre el arco o el slot.
- CA4: el chip ✕ del panel desconecta.
- CA5: todas se desactivan durante la ejecución.

**HU-S5-P5 Paleta de herramientas.**
- CA1: la paleta muestra 4 herramientas, un botón por tipo disponible (11 en regresión, 12 en clasificación) y los controles de vista.
- CA2: arrastrar un nodo al lienzo lo crea en la posición del drop (±10 unidades); el clic lo crea en el centro; deshabilitado si ya existe.
- CA3: la herramienta Conectar une origen y destino respetando las reglas (rechaza ciclos y salidas ocupadas con el mismo toast que S4).
- CA4: atajos V/H/C/X/F/+/− y Esc con el foco en el lienzo; botones accesibles por teclado.

**HU-S5-P6 Parámetros de todos los nodos.**
- CA1: el panel lista **todos** los nodos (cadena y sueltos) con resumen.
- CA2: al hacer clic en un nodo su elemento se expande, se resalta y queda visible; los demás siguen listados.
- CA3: "Expandir todo" muestra los campos de todos; editar cualquiera actualiza su nodo, el resumen en el lienzo y "Sin guardar", sin perder el foco.
- CA4: los ids de los campos son únicos.

**HU-S5-P7 Ejecutar un nodo.**
- CA1: cada fila de la tabla D12 tiene una prueba de API: modo, registros creados (vistas previas: 0) y resumen.
- CA2: `estimador` sin Preparación coincidente → 409 `precondition` con `needs` = id de Partición y mensaje en español; tras ejecutar Partición, el estimador entrena y el R² es igual al de `train_one` con la misma configuración (tol. 1e-9).
- CA3: ejecutar dos veces `particion` o `estimador` sin cambios → `reused`, sin registros nuevos; con `force` se crean.
- CA4: cambiar una propiedad aguas arriba marca como desactualizados el nodo y los posteriores.
- CA5: con un trabajo activo → 409; Cancelar funciona en los nodos que son trabajos.
- CA6: estado y resumen del nodo en el lienzo y el panel; `node_results` persiste tras recargar.

**HU-S5-P8 Nodo Publicación.**
- CA1: validación con ≥ 6 casos: requiere Kriging aguas arriba; `source` ∈ `kriging.sources`; título vacío o > 150; descripción > 2 000; estilo inválido; color mal formado.
- CA2: la ejecución completa con Kriging + Publicación deja el `Deployment` publicado; `/p/<slug>` responde 200 con título, descripción, `allow_public_predict` y `point_style` del nodo (`meta.json`).
- CA3: re-ejecutar con `keep_url` conserva el slug en el despliegue nuevo y despublica el anterior.
- CA4: `POST …/deploy/<did>/publish` mantiene su comportamiento (pruebas de S4 en verde).
- CA5: AuditLog `publicar_mapa`.

**HU-S5-P9 Ver resultados.**
- CA1: el botón aparece solo en fuente, variables, discretizador, búsqueda, estimador, evaluación, kriging y publicación.
- CA2: para cada uno, el modal renderiza al menos un gráfico de Highcharts (o el enlace, en publicación) con datos del endpoint existente correspondiente.
- CA3: un nodo sin resultados muestra "Aún no hay resultados: ejecute el nodo"; uno desactualizado avisa.
- CA4: 0 `console.error`; el modal funciona en pantalla completa.

**HU-S5-P10 Editor en pantalla completa.**
- CA1: el editor (barra, paleta, lienzo y panel) ocupa el viewport y `#pl-canvas.height` crece.
- CA2: los modales de ejecución, conflicto y resultados son visibles.
- CA3: al salir se restaura y el grafo no cambia (ni posición ni zoom).

**HU-S5-X Regresión.** CA1: 327 pruebas de base en verde (solo cambian los selectores de las e2e del editor). CA2: formularios de las fases 3, 4 y 6 sin cambios de comportamiento.

## 5. Requisitos no funcionales
- **RNF1 Rendimiento:** HU-S5-M1 (CA2–CA7); endpoint columnar ≤ 500 ms para 109 747 puntos; ninguna tarea larga > 300 ms en el hilo principal al activar o desactivar la malla, salvo el primer dibujo.
- **RNF2 Sin dependencias nuevas** ni CDN; LiteGraph solo en la página Pipeline; los envoltorios de LiteGraph se aíslan en `pipeline_nodes.js` y se prueban contra 0.7.18.
- **RNF3 Seguridad:**
  - todo con `@admin_required` + CSRF;
  - lista blanca de tipos y propiedades;
  - textos del nodo Publicación saneados (`strip`, sin caracteres de control) y mostrados con `textContent`;
  - URL de Abrir solo relativa `/p/<slug>`;
  - sin `eval`.
- **RNF4:** migración idempotente (SQLite y PostgreSQL).
- **RNF5:** 0 `console.error` (el aviso de deprecación de `Marker` es `console.warn`).
- **RNF6:** textos en español y números es-CO.
- **RNF7 Accesibilidad:** paleta y botones de pantalla completa con `aria-label`/`aria-pressed` y teclado; panel con `aria-expanded`; modal con título y foco gestionado.

## 6. Modelo de datos
- `pipeline_graph.node_results_json` TEXT NULL (MIGRATIONS).
- Sin tablas nuevas. `job.kind="pipeline"` con `payload.mode="node"`. `deployment` sin cambios (el nodo usa `title`, `description`, `allow_public_predict`, `point_style_json`, `slug`).

## 7. Impacto en el código
**Nuevos:**
- `templates/pipeline/_palette.html` y `_results_modal.html` (o bloques en `editor.html`); `static/js/pipeline_palette.js` y `pipeline_results.js`.
- Macro `fullscreen_button`; CSS `.is-fullscreen`, `.pipeline-palette`, `.pl-prop-item`.
- Pruebas: `test_geo_points_columns.py`, `test_pipeline_node_run.py`, `test_pipeline_publish.py`, `test_e2e_grid_canvas.py`, `test_e2e_pipeline_s5.py`, `test_e2e_fullscreen.py`, `test_acceptance_pipeline_nodes.py`.

**Modificados:**
- **Mapas:** `maps.js` (`CanvasPointLayer`, `addPoints` con renderizador, registro, `hitTest`); `map_tools.js` (una `PointLayer`, prioridad de clic); `page_datos.js`, `page_evaluacion.js`, `page_despliegue.js`, `page_public.js`; `common.js` (`AppFullscreen`); `_macros.html` (`map_box` con botón); `public/map.html`; `blueprints/api.py` (`geo_points` en columnas, gzip, ETag).
- **Pipeline cliente:** `pipeline_nodes.js` (iconos, slots, cursor, menús, botones del nodo, vigencia); `page_pipeline.js` (acordeón, ejecución por nodo, `node_results`, pantalla completa); `pipeline/editor.html`.
- **Pipeline servidor:**
  - `services/pipeline_graph.py`: `publicacion`, `icon`/`glyph`/`phase`, kinds `text`/`textarea`/`color`, `compile_upto`, `fingerprint`, schema 2, plantilla;
  - `services/pipeline_runner.py`: fase `publish`, `run_node`, `node_results`;
  - `services/deployment.py`: `publish_deployment`;
  - `blueprints/deploy.py` (usa el servicio); `blueprints/pipeline.py` (`nodes/<nid>/run`, `nodes/<nid>/results`; `graph` devuelve `node_results`);
  - `jobs/tasks.py` (`task_pipeline_node`); `models.py`; `schema.py`.
- **Pruebas:** e2e del editor (selectores `#pl-add-type`/`#pl-node-list` → paleta y acordeón) y el stub de Google Maps (añadir `OverlayView`, `getPanes`, `getProjection().fromLatLngToDivPixel`, `getBounds`, `getZoom`, `setOptions` y los eventos `idle`/`zoom_changed`/`drag`/`mousemove`, y contar Markers).

## 8. Riesgos
| # | Riesgo | Mitigación |
|---|---|---|
| R1 | `OverlayView.draw` se llama en cada cambio de centro y podría redibujar en el paneo | `draw()` solo reposiciona dentro del margen; redibujado coalescido con rAF; CA4 lo verifica |
| R2 | Variación de tiempos en headless (render por software) | Mediana de N, umbrales con holgura (medido 112–262 ms sin descarte frente a ≤ 250 ms con descarte); marca `e2e` |
| R3 | El descarte por celda cambia el aspecto con opacidad < 1 | Celda = `size/2` (cobertura total); opción `decimate:false`; documentado |
| R4 | Precisión de `Float32` a zoom alto | Coordenadas de mundo en `Float64Array` |
| R5 | Prioridad de clic entre capa, consulta y predicción | Registro por mapa y orden definido en D2/D4; e2e de los tres modos |
| R6 | La fuente FA no está lista al dibujar el lienzo | `document.fonts.load` + `setDirty`; sin fuente se usa la caja por defecto |
| R7 | Sobrescribir internos de LiteGraph 0.7.18 (hit-test, menú del arco, eventos del ratón) | Envoltorios en un solo módulo; pruebas e2e fijadas a la versión; sin tocar `vendor/` |
| R8 | La API de pantalla completa se rechaza o los modales quedan ocultos | Pantalla completa del documento + clase CSS; modo CSS de respaldo; CA2 de M4 y P10 |
| R9 | Estado inconsistente al ejecutar nodos sueltos (la preparación activa cambia por formularios) | Huellas, precondiciones explícitas (409 con `needs`) y vigencia visible |
| R10 | `keep_url` mueve el slug y despublica la publicación anterior | Solo afecta a publicaciones del mismo nodo; aviso en la confirmación; AuditLog; prueba |
| R11 | Grafos de S4 sin la salida `mapa` en Kriging | `sanitize_graph` rehace los slots; schema 2; prueba de carga de un grafo S4 |
| R12 | Gráficos de Highcharts mal dimensionados en el modal o en pantalla completa | Crear en `shown.bs.modal`, `reflow()` en `fullscreenchange`, destruir al cerrar |
| R13 | Respuesta grande para los muestreos `pred` con columnas extra | Columnas tipadas y gzip; tope de 250 000 |

## 9. Plan de pruebas
**Unitarias y API** (`JOB_EXECUTOR=thread`):
- `test_geo_points_columns.py`:
  - malla real: `n_total = n_shown = 109 747`, tiempo ≤ 0,5 s, tamaño ≤ 2,5 MB;
  - gzip con `Accept-Encoding` y ETag/304;
  - `max=0` con tope y submuestra determinista;
  - `pred` en regresión y en clasificación (columnas extra);
  - formato de objetos sin cambios.
- `test_pipeline_compile.py` ampliado (Publicación ≥ 6 casos, schema 1 → 2, iconos en el catálogo, `compile_upto`).
- `test_pipeline_node_run.py`:
  - los 12 tipos de la tabla D12: modo, precondiciones 409 con `needs`, reutilización, `force`;
  - vigencia por huella, `node_results` persistido, 409 por trabajo activo, cancelación de un nodo que es trabajo, CSRF 403.
- `test_pipeline_publish.py` (servicio, `keep_url`, `meta.json` con estilo, AuditLog).
- `test_schema_migration.py` ampliado.
- `test_assets.py` ampliado:
  - glifos en `fa-solid-900.ttf`;
  - `maps.js` define `OverlayView` y `CANVAS_MIN_POINTS`;
  - `page_datos.js` sin `max=2000`;
  - sin URL externas;
  - el editor no carga librerías nuevas.

**E2E** (Playwright con `/usr/bin/google-chrome`, stub de Maps ampliado):
- `test_e2e_grid_canvas.py`: CA1–CA8 de M1 y CA1 de M2 (muestreo de píxeles), umbral auto de M3, lote de 2 000 en Despliegue.
- `test_e2e_fullscreen.py`: los cuatro mapas y el editor, modo CSS de respaldo, modales visibles.
- `test_e2e_pipeline_s5.py`: P1–P10 (iconos, hit-test ampliado con `page.mouse`, cursores, desconexiones, paleta con drag-and-drop, acordeón, ejecutar nodo con verde/reutilizado, modal de resultados con `.highcharts-container`).
- 0 `console.error` en todas las páginas.
- Capturas en `docs/capturas_sprint5/`: `malla_completa_canvas.png`, `editor_paleta_iconos.png`, `panel_todos_los_nodos.png`, `resultados_estimador.png`, `editor_pantalla_completa.png`, `mapa_pantalla_completa.png`.

**Aceptación** (`-m acceptance`):
- regresión: Partición → Estimador ejecutados por nodo dan el mismo R² que la ejecución completa y que el formulario (1e-9); una segunda ejecución → `reused`;
- clasificación: equal/4/MMScaler/rbf por nodos reproduce accuracy 0,8276 ± 0,012;
- Kriging (malla de 8 000 m) + Publicación → `/p/<slug>` 200 con el estilo del nodo.

**Manual en Windows** (Chrome con GPU y Google Maps real):
- malla completa a zoom 7–13, paneo fluido (sin saltos perceptibles; `lastDrawMs` ≤ 50 ms en el panel), clic en puntos;
- formas y estilos;
- pantalla completa en mapas y editor;
- arrastrar nodos desde la paleta, conectar y desconectar;
- ejecutar nodos y ver resultados;
- publicar desde el grafo y abrir el mapa público.

## 10. Tareas ordenadas
**Arquitecto (Sonnet)**, `ARQUITECTURA_SPRINT5.md`, contratos de:
- `CanvasPointLayer`/`PointLayer` (estados, ciclo `draw`, descarte, sprites, índice, eventos, `stats`), registro y prioridad de clic;
- respuesta en columnas, gzip y ETag;
- `AppFullscreen` y la macro;
- envoltorios de LiteGraph (hit-test, cursor, menús, botones del nodo);
- DOM de la paleta y del acordeón;
- API de ejecución por nodo, `compile_upto`, huella, `node_results`, `task_pipeline_node`;
- nodo Publicación y `publish_deployment`;
- endpoint de resultados y mapa nodo → gráficos;
- ampliación del stub e2e;
- bocetos de la interfaz.

**Programadores (Haiku), por bloques** (dependencias: B1 → B2; B4 → B6; B3 y B5 en paralelo):
1. **B1 Servidor de puntos:** `geo_points` en columnas, gzip, ETag, tope; pruebas.
2. **B2 Capa canvas (cliente):**
   - `maps.js` (capa, renderizador auto, `hitTest`, cursor, registro);
   - `map_tools.js`; páginas Datos, Evaluación, Despliegue y público;
   - stub e2e ampliado; `test_e2e_grid_canvas.py`.
3. **B3 Pantalla completa:** `AppFullscreen`, macro, CSS; mapas y editor; `test_e2e_fullscreen.py`.
4. **B4 Pipeline (servidor):**
   - catálogo con iconos, nodo `publicacion`, schema 2, `compile_upto`, huella;
   - `publish_deployment` y refactor de `deploy.publish`; fase `publish`; `run_node` + `task_pipeline_node`;
   - `node_results` + migración; endpoints `nodes/<nid>/run` y `/results`; plantilla;
   - pruebas.
5. **B5 Editor I (lienzo):** iconos, slots ampliados y aros, cursores, menús en español, desconexiones, botones ▶/gráfico, estilo "desactualizado".
6. **B6 Editor II (interfaz):** paleta (herramientas, drag-and-drop, atajos), acordeón de todos los nodos, flujo "Ejecutar nodo" (reutilizado, Forzar, 409 con `needs` → enfoca el nodo), modal de resultados.
7. **B7 Cierre:** actualizar las e2e de S4 (selectores), `test_e2e_pipeline_s5.py`, aceptación, capturas, README, `ARQUITECTURA_SPRINT5.md` validada.

## 11. Definición de terminado
- Pruebas en verde: 327 de base + nuevas, e2e y aceptación.
- La malla de Nariño completa (109 747) se muestra en canvas cumpliendo HU-S5-M1, con estilo configurable idéntico y clic en puntos; muestras, evaluación y lotes grandes usan canvas automáticamente.
- Pantalla completa en los cuatro mapas y el editor.
- Editor con iconos, zona de conexión ampliada, cursores, desconexión por arco, nodo y paleta, paleta de herramientas y panel con todos los nodos.
- Ejecución por nodo con precondiciones, reutilización y vigencia; "Ver resultados" en 8 tipos de nodo; nodo Publicación operativo (también en la ejecución completa).
- Sin dependencias nuevas.
- Entregables: `ARQUITECTURA_SPRINT5.md`, README y capturas en `docs/capturas_sprint5/`.
