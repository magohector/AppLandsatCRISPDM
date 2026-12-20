# PLAN · Sprint 4: puntos configurables en los mapas y editor gráfico del pipeline (LiteGraph.js)

Autor: agente planificador (Opus). Siguen Sonnet (arquitecto, `ARQUITECTURA_SPRINT4.md`) y Haiku (programadores).
Línea base 2026-12-08: `cd app_web && python -m pytest -q` → **185 passed, 10 deselected**.
Insumos: `app/static/vendor/litegraph/{litegraph.js,litegraph.css,LICENSE}` (LiteGraph.js 0.7.18, MIT, ya en `VERSIONS.txt`).

Hallazgos del código que condicionan el plan:
- `litegraph.js` es el bundle completo (176 nodos y 7 usos de `new Function`/`eval`): se llama a `LiteGraph.clearRegisteredTypes()` y se registran solo nodos propios; el servidor nunca ejecuta nada que venga del grafo.
- `Preparation.scaler_name` se guarda pero el modelo usa su propio escalador: el nodo Escalador fija ambos.
- `JobStore.finish` solo escribe `result_json` al terminar: se necesita `JobStore.set_result` para el estado por paso.

## 1. Objetivos
1. **Puntos visibles y configurables en todos los mapas.** Hoy `Maps.addPointCircles` pinta `google.maps.Circle` de 600 m (≈2 px a zoom 8). Se pasa a **tamaño en píxeles**, más grande por defecto, y el usuario elige **tamaño, forma de icono, opacidad y borde** por capa. Mapas: Datos (muestras y malla, `page_datos.js`), Evaluación (predicción en las muestras, `page_evaluacion.js`), Despliegue (marcadores de predicción/consulta, `map_tools.js`) y público `/p/<slug>` (`page_public.js` + `map_tools.js`).
2. **Pipeline configurable gráficamente con LiteGraph.js.** El administrador arma el flujo CRISP-DM con nodos, lo guarda por proyecto, lo valida (cliente y servidor) y lo **ejecuta como trabajo en segundo plano** que llama a los servicios existentes (`run_preparation`, `train_manual`, `run_search_job`, `select_model`, `create_deployments`, `run_kriging_job`).
3. **No romper nada.** Las 185 pruebas siguen en verde y los formularios de las fases 3, 4, 5 y 6 funcionan igual; grafo y formularios producen y leen los mismos registros (`Preparation`, `ModelRun`, `Deployment`).

## 2. Alcance
**Dentro:** capa de puntos en píxeles en `maps.js` y control "Estilo de puntos" reutilizable; persistencia del estilo en `localStorage` por usuario y en el despliegue publicado; página "Pipeline" por proyecto con editor LiteGraph (11 tipos de nodo, validación, guardado/carga, plantilla desde los formularios, ejecución en segundo plano con progreso, estado por nodo y cancelación).

**Fuera:** `AdvancedMarkerElement` (exige Map ID); muestras de entrenamiento en el mapa público; puntos dentro del KMZ/TIF; ramas paralelas (el grafo es una cadena lineal; para comparar modelos se usa Búsqueda aleatoria); publicación automática desde el grafo; nodos de subida de archivos (se usan los activos de la Fase 2); importar/exportar el grafo como archivo; edición colaborativa simultánea.

## 3. Decisiones de diseño
- **D1. Marcadores en píxeles** con `google.maps.Marker` e icono `Symbol` vectorial: tamaño fijo en pantalla; formas como trazados SVG en (−1..1) con `anchor (0,0)` (`SymbolPath.CIRCLE` para el círculo); `scale = size/2`. Se descartan `AdvancedMarkerElement` (Map ID) y un canvas propio (reimplementar clics). El aviso de deprecación de `Marker` es `console.warn`, compatible con "0 console.error". Todo encapsulado en `Maps.addPoints()`.
- **D2. API de la capa de puntos (`maps.js`).** `Maps.addPoints(map, points, {legend, style, infoFn, layer}) -> PointLayer {setStyle, setVisible, clear, count}`; `points = [{lat, lng, v?, color?}]`; color por leyenda (`colorFor`) salvo `style.color`. `addPointCircles` queda como envoltorio deprecado. `Maps.SHAPES = {circle, square, triangle, diamond, star, cross, pin}`, `Maps.iconFor(style, color)`. Un `InfoWindow` por capa. `MapTools.placeMarker` usa `iconFor` con el estilo de `predictions`.
- **D3. Estilos por capa (más grandes por defecto).**

  | Capa | Mapa | Forma | Tamaño (px) | Opacidad | Borde |
  |---|---|---|---|---|---|
  | `samples` | Datos | circle | 12 | 0.9 | blanco 1 px |
  | `grid` | Datos | square | 6 | 0.6 | no |
  | `eval` | Evaluación | circle | 12 | 0.9 | blanco 1 px |
  | `predictions` | Despliegue y público | pin | 22 | 1.0 | blanco 2 px |

  Límites: `size` entero 4–40; `opacity` 0.2–1; `stroke` booleano; `color` `#RRGGBB` o `null` (= por valor). Fuente única: `app/services/map_style.py` (`POINT_SHAPES`, `DEFAULT_POINT_STYLES`, `validate_point_style`, `merge_style`); `base.html` y `public/map.html` exponen `window.APP.mapStyle = {defaults, shapes, limits}` y `window.PUBLIC.pointStyle`.
- **D4. Persistencia.** Administrador: `localStorage["landsat.mapStyle.v1.u<user_id>"]` (JSON inválido → valores por defecto; `window.APP.userId` en `base.html`). Despliegue publicado: columna `Deployment.point_style_json` (TEXT NULL); el cliente envía `point_style` al publicar; `POST …/<did>/point-style` lo cambia sin republicar; `/p/<slug>` y `meta.json` lo devuelven y el mapa público lo hereda (NULL → valores por defecto).
- **D5. Control de estilo.** Macro `point_style_control(layers, map_id)` en `_macros.html`: botón "Estilo de puntos" (`fa-sliders`) con dropdown (capa, forma con vista previa SVG, tamaño 4–40, opacidad, borde, color por valor/fijo, Restablecer). Cambio en vivo con `setStyle()`. Lógica en `static/js/point_style.js` (`PointStyle.get/set/bind`). Submuestra de malla en el cliente: `max=2000`.
- **D6. Página del editor** `GET /projects/<pid>/pipeline`: blueprint `pipeline`, plantilla `pipeline/editor.html`, `static/js/page_pipeline.js` + `pipeline_nodes.js`; enlace en la navegación tras "Despliegue" (`fa-diagram-project`), fuera de `PHASES`. Canvas (alto `calc(100vh - 220px)`, mín. 480 px); barra: Validar, Guardar, Ejecutar, Cancelar, Generar desde formularios, Ordenar, Ajustar vista; panel lateral de propiedades, errores y progreso. LiteGraph solo se carga en esta página.
- **D7. Seguridad.** `LiteGraph.clearRegisteredTypes()` al iniciar; solo tipos `landsat/*`; el servidor interpreta el grafo contra una lista blanca de tipos y propiedades; textos escapados.
- **D8. Catálogo de nodos.**

  | Tipo `landsat/…` | Título | Entradas → Salidas | Propiedades | Se compila a |
  |---|---|---|---|---|
  | `fuente` | Fuente de datos | — → `datos` | dataset activo (solo lectura) | `active_dataset` |
  | `variables` | Selección de variables | `datos` → `datos` | `feature_cols[]` | `payload.feature_cols` |
  | `nulos` | Valores nulos | `datos` → `datos` | `null_strategy` drop/mean/median | `payload.null_strategy` |
  | `atipicos` | Atípicos | `datos` → `datos` | `outlier_strategy` none/iqr/zscore | `payload.outlier_strategy` |
  | `escalador` | Escalador | `datos` → `datos` | `scaler_name` none/standard/minmax/normalizer | `payload.scaler_name` + escalador del modelo |
  | `discretizador` | Discretizador (clasificación) | `datos` → `datos` | `n_classes` 2–10, `discretize_strategy` | `payload.n_classes/discretize_strategy` |
  | `particion` | Partición | `datos` → `particion` | `test_size` 0.05–0.5, `random_state`, `stratify` | fin de `run_preparation` |
  | `estimador` | KSVR / KSVC | `particion` → `modelo` | `kernel`, `C`, `gamma`, `coef0`, `degree`, `epsilon`, `class_weight` (según `PARAM_USAGE`) | `train_manual` |
  | `busqueda` | Búsqueda aleatoria | `particion` → `modelos` | `kernels[]`, `scalers[]`, `n_iter` 1–100, `cv` 2–10, `scoring`, `class_weight` | `run_search_job` |
  | `evaluacion` | Evaluación y selección | `modelo,modelos` → `seleccionado` | `criterion` (r2/rmse/cv_mean; accuracy/balanced_accuracy/f1_macro/cv_mean), `select` | `select_model` del mejor |
  | `kriging` | Kriging y despliegue | `seleccionado` → — | `sources[]`, `variogram_model`, `nlags` 5–1000, `block_size` 500–50 000, `opacity` 0.1–1 | `create_deployments` + `run_kriging_job` |

  Valores admitidos desde `GET /projects/<pid>/pipeline/catalog`, construidos con las mismas constantes que los blueprints `prep`, `model` y `deploy` (movidas a un módulo compartido).
- **D9. Validación del servidor** (`compile_graph` → `[{node_id, field?, message}]`): JSON válido ≤ 256 KB y ≤ 30 nodos, tipos en lista blanca, propiedades desconocidas descartadas; exactamente una `fuente`, `variables`, `particion` y un estimador (`estimador` xor `busqueda`); máx. uno por tipo; camino único conexo sin ciclos ni nodos sueltos; orden canónico fuente → variables → nulos? → atípicos? → escalador? → discretizador? → partición (opcionales ausentes con valores por defecto); discretizador obligatorio en clasificación y prohibido en regresión; dataset activo con mapeo confirmado; `feature_cols` ⊆ mapeo y no vacío; rangos/enumerados iguales a los blueprints, `kernel` en `_grids(task)`; `kriging` exige `evaluacion` con `select=true`, shape y malla; `busqueda` con Escalador toma `scalers=[scaler_name]`. Salida `PipelineSpec = {task, prep, model:{mode:"manual"|"search", …}, evaluation|null, deploy|null, order}`.
- **D10. Ejecución.** `POST /projects/<pid>/pipeline/run`: valida (400), 409 si hay `pipeline`/`kriging` activo, guarda el grafo y lanza `submit_job(project, "pipeline", …, task_pipeline, {"spec": spec})` → 202 `{job_id}`. `task_pipeline` ejecuta preparación → modelo (manual o búsqueda) → evaluación (`pick_best` + `select_model`) → kriging, **confirmando tras cada paso**. Estado por nodo en `job.result_json.steps = [{node_id, kind, status: pending|running|done|error|skipped|cancelled, seconds, summary}]` vía `JobStore.set_result`. Progreso ponderado (prep 5 %, modelo 60 %, evaluación 5 %, kriging 30 %). Cancelación → `cancelled` y siguientes `skipped`; error → paso `error` y siguientes `skipped`. Resultado final `{steps, prep_id, prep_version, model_ids, selected_model_id, deployment_ids}`. El cliente consulta `/api/jobs/<jid>` cada 1,5 s y colorea los nodos (gris, azul, verde, rojo, ámbar) con un resumen bajo el título. `AuditLog`: `ejecutar_pipeline`.
- **D11. Persistencia del grafo.** Tabla `pipeline_graph` (`id`, `project_id` FK indexado, `task_type`, `graph_json`, `version`, `updated_at`, `updated_by`, `last_job_id`, `UNIQUE(project_id, task_type)`). `GET/PUT/DELETE /projects/<pid>/pipeline/graph`; `PUT {graph, version}` con concurrencia optimista (409), admite borradores incompletos pero siempre sanea. `create_all` desde `ensure_schema`; `deployment.point_style_json` en `MIGRATIONS`.
- **D12. Sincronía con los formularios.** `GET …/pipeline/template?from=current` (`graph_from_state`) genera el grafo desde la preparación activa, el modelo seleccionado (o último ok) y el último despliegue, o valores por defecto. La ejecución crea los mismos registros que los formularios. Las fases 3, 4 y 6 muestran un aviso si existe un grafo guardado; la Fase 3 precarga la preparación activa.
- **D13. Endpoints** `pipeline.page`, `catalog`, `graph` (GET/PUT/DELETE), `template`, `validate`, `run`: todos `@admin_required` y CSRF de doble envío.

## 4. Historias de usuario y criterios de aceptación
**HU-S4-M1 Puntos visibles por defecto.** CA1 ningún `google.maps.Circle` en `app/static/js/` (prueba estática). CA2 Marker con `icon.scale = size/2` y tamaños de D3. CA3 colores por valor/clase sin cambios. CA4 InfoWindow se mantiene.

**HU-S4-M2 Configurar tamaño y tipo de icono.** CA1 control en Datos (Muestras, Malla), Evaluación y Despliegue con 7 formas, tamaño 4–40, opacidad, borde y color. CA2 cambios en vivo (< 300 ms con 500 puntos) sin red. CA3 se conserva tras recargar; Restablecer vuelve a D3; JSON corrupto no rompe. CA4 estilo por usuario.

**HU-S4-M3 El mapa público hereda el estilo.** CA1 publish guarda `point_style` validado (inválido → 400). CA2 `POST …/point-style` sin republicar. CA3 `/p/<slug>` (`window.PUBLIC.pointStyle`) y `meta.json` (`point_style`); NULL → por defecto. CA4 migración idempotente; despliegues antiguos se ven igual.

**HU-S4-P1 Editor gráfico.** CA1 LiteGraph desde `vendor/`, solo 11 tipos `landsat/*` registrados. CA2 menú solo con esos tipos; sin discretizador en regresión; título KSVR/KSVC. CA3 panel de propiedades con valores del catálogo; hiperparámetros según `PARAM_USAGE`. CA4 conexiones incompatibles rechazadas.

**HU-S4-P2 Validación.** CA1 "Validar" muestra errores en lista y resalta nodos (clic centra el nodo). CA2 todas las reglas de D9 con mensajes en español (≥ 14 casos probados). CA3 grafo válido devuelve `spec` y pasos.

**HU-S4-P3 Guardar y cargar.** CA1 guarda (también incompleto) y recarga idéntico. CA2 un grafo por proyecto y tarea. CA3 409 con Recargar/Sobrescribir. CA4 aviso `beforeunload`.

**HU-S4-P4 Ejecutar.** CA1 valida, guarda y lanza `pipeline` (202); concurrente → 409. CA2 estado y resumen por nodo; progreso; Cancelar. CA3 plantilla de regresión manual → 1 `Preparation` activa y 1 `ModelRun` seleccionado con R² igual al del formulario (tol. 1e-9). CA4 búsqueda → modelos con `job_id` y selección del mejor. CA5 kriging → `Deployment` `done` publicables. CA6 fallo del estimador conserva la preparación; paso `error` y siguientes `skipped`.

**HU-S4-P5 Sincronía.** CA1 la plantilla coincide con la preparación activa y el modelo seleccionado. CA2 tras ejecutar, las fases muestran los registros; la Fase 3 precarga. CA3 las 185 pruebas pasan sin cambios.

## 5. Requisitos no funcionales
RNF1 2 000 marcadores < 2 s; `setStyle` sobre 500 < 300 ms. RNF2 editor < 1,5 s; LiteGraph solo en la página Pipeline. RNF3 lista blanca, sin `eval`, límites, `@admin_required` + CSRF, estilo público validado. RNF4 migración idempotente en SQLite y PostgreSQL. RNF5 0 `console.error`; textos en español; números es-CO. RNF6 accesibilidad mínima en el editor (aria-label, errores en lista HTML, propiedades editables con teclado).

## 6. Modelo de datos
- `deployment.point_style_json` TEXT NULL (MIGRATIONS).
- `pipeline_graph` (nueva) como en D11.
- `job.kind = "pipeline"` (sin cambio de esquema).

## 7. Impacto en el código
**Nuevos:** `services/map_style.py`, `services/pipeline_graph.py` (`NODE_TYPES`, `sanitize_graph`, `compile_graph`, `graph_from_state`, `catalog`, `pick_best`), `services/pipeline_runner.py`, `blueprints/pipeline.py`, `templates/pipeline/editor.html`, `static/js/{point_style.js, pipeline_nodes.js, page_pipeline.js}`, CSS `.pipeline-*` y `.point-style-*`, pruebas.
**Modificados:** `maps.js`, `map_tools.js`, `page_datos.js`, `page_evaluacion.js`, `page_despliegue.js`, `page_public.js`, `_macros.html`, `base.html`, `public/map.html`, `deploy.py`, `public.py`, `api._meta`, `models.py`, `schema.py`, `jobs/store.py`, `jobs/tasks.py`, `blueprints/__init__.py`, constantes de `model.py`/`deploy.py` → módulo compartido, Fase 3 (precarga y aviso), fases 4 y 6 (aviso).

## 8. Riesgos
| # | Riesgo | Mitigación |
|---|---|---|
| R1 | Muchos `Marker` ralentizan la malla | Submuestra 2 000, `optimized:true`, una InfoWindow; plan B canvas `OverlayView` encapsulado |
| R2 | `Marker` deprecado | Aislado en `addPoints`/`iconFor`; migración futura documentada |
| R3 | Bundle de LiteGraph con `eval` y 1 MB | `clearRegisteredTypes()`; carga solo en Pipeline; prueba |
| R4 | Divergencia editor/formularios | Catálogo único del servidor y validaciones compartidas |
| R5 | Pipeline largo ocupa un worker | Un trabajo con progreso, cancelación y 409; pasos confirmados |
| R6 | Estado parcial ante fallos | Se conserva lo hecho; `error`/`skipped` explicados en la UI |
| R7 | Grafos de otras versiones | `sanitize_graph`; tipos desconocidos → error de validación; `extra.schema=1` |
| R8 | Canvas y CSS de Bootstrap | Contenedor con altura explícita; `resize()`; prueba e2e |
| R9 | `select_model` cambia el modelo seleccionado | Propiedad `select` visible; confirmación al ejecutar |
| R10 | `spec` picklable en modo process | Dict de tipos simples; prueba con thread y process |

## 9. Plan de pruebas
**Unitarias:** `test_map_style.py`; `test_pipeline_compile.py` (plantillas válidas, ≥ 14 reglas de D9 con `node_id`, opcionales, escalador en búsqueda, propiedades desconocidas, límites); `test_pipeline_best.py`; `test_pipeline_template.py`; migración ampliada; `test_assets.py` ampliado (sin `google.maps.Circle`; editor con `asset('vendor/litegraph/…')`; `clearRegisteredTypes`; `base.html` sin litegraph).
**API e integración** (`JOB_EXECUTOR=thread`): `test_routes_pipeline.py` (acceso, catálogo, PUT/GET/409/400, CSRF 403, validate, run de regresión manual con R² igual a `train_one`, clasificación con búsqueda reducida, concurrencia 409, cancelación, fallo forzado, kriging con malla de 8 000 m); `test_routes_point_style.py`.
**E2E** (Playwright, Google Maps simulado con `add_init_script`): marcadores y escalas por defecto, cambio en vivo y persistencia, mapa público con el estilo publicado, editor con solo tipos `landsat/*`, conexión inválida rechazada, validar/guardar/recargar/ejecutar con nodos en verde, 0 `console.error`; capturas en `docs/capturas_sprint4/`.
**Aceptación:** grafo de regresión reproduce el R² del formulario; grafo de clasificación equal/4/MMScaler/rbf reproduce accuracy 0,8276 ± 0,012.
**Manual en Windows:** puntos legibles a zoom 7–10; formas y tamaños; mapa público; arrastrar y conectar nodos; ejecución con búsqueda y kriging.

## 10. Tareas ordenadas
**Diseñador (Sonnet):** contratos de `map_style`, `PointLayer` y `point_style_control`; esquema del grafo, `PipelineSpec` y `steps`; endpoints y `task_pipeline`; refactor de constantes; bocetos de UI.
**Programadores (Haiku):** (1) base: `map_style.py`, migración, constantes compartidas; (2) mapas cliente; (3) mapas servidor y público; (4) pipeline servidor; (5) pipeline cliente; (6) sincronía con formularios; (7) E2E, aceptación, capturas y README.

## 11. Definición de terminado
Pruebas en verde (185 + nuevas, e2e y aceptación); sin `google.maps.Circle`, tamaños de D3, estilo configurable y persistente, mapa público con el estilo publicado; editor LiteGraph solo con nodos `landsat/*`, validación, guardado por proyecto y tarea, plantilla y ejecución con estado por nodo y cancelación; formularios intactos; `ARQUITECTURA_SPRINT4.md`, README y capturas.
