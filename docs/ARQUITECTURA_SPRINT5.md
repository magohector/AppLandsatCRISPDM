# ARQUITECTURA SPRINT 5 — Capa canvas, editor de pipeline por nodos, publicación

Documento del ARQUITECTO. Fuente de verdad para programadores: sigue literalmente firmas, ids, clases, mensajes y nombres de prueba. Si algo no está escrito aquí, NO lo inventes: pregunta. Plan aprobado: `docs/PLAN_SPRINT5.md` (decisiones D1–D16 cerradas). Formato heredado de `docs/ARQUITECTURA_SPRINT4.md`.

Base: `app_web` con 327 pruebas pasando (`python -m pytest -q`; acceptance y e2e se ejecutan aparte). LiteGraph 0.7.18 en `app/static/vendor/litegraph/litegraph.js`.

---

## 0. Reglas y hallazgos

### 0.1 Reglas (obligatorias)

1. Toda la interfaz y todos los mensajes en español. Errores de API: `{"ok": false, "error": "<mensaje>"}` mediante `fail()`.
2. JS en IIFE con `"use strict"`, sin módulos ES, sin `eval(`, sin literales `http://` o `https://` salvo `maps.googleapis.com` (pruebas `test_remote_urls_only...`, `test_pipeline_pages_have_no_external_urls` revisan `pipeline_nodes.js` y `page_pipeline.js`).
3. Prohibido el literal `google.maps.Circle` en JS propio (`test_no_google_maps_circle_in_js`).
4. `Maps.SHAPES` se mantiene literal, una entrada por línea, igual a `services/map_style.py::SHAPE_PATHS`.
5. No cambiar la salida de la macro `map_box` (la valida `test_map_box_macro_wraps_canvas`). La pantalla completa usa un contenedor envolvente y una macro nueva.
6. Los modales Bootstrap NUNCA van dentro de un contenedor en pantalla completa (ver H4).
7. No hay emojis en código, textos ni documentos.
8. Las migraciones de esquema son idempotentes y viven en `schema.py::MIGRATIONS`.
9. Ninguna ruta nueva rompe los contratos existentes: sin `format` el endpoint `/geo/points` devuelve exactamente el objeto heredado.

### 0.2 Hallazgos y discrepancias plan vs. código

| Id | Hallazgo | Decisión |
|----|----------|----------|
| H1 | LiteGraph 0.7.18 tiene 4 zonas de acierto de slot fijas: `isOverNodeInput/Output` (rect 40x10 desde x-10,y-5), `processMouseDown` (30x20 centrado en `link_pos`, también clic central), `LGraphNode.getSlotInPosition` (20x10), centro de enlace ±4. El plan (D7) solo cubre `isOverNode*`. | Se sobreescriben `isOverNodeInput/Output`, `getSlotInPosition` y `canvas.adjustMouseEvent` (ajusta `e.canvasX/Y` al centro del slot si el clic cae dentro de `SLOT_HIT` 28x24). Ver 5. |
| H2 | LiteGraph enlaza callbacks de ratón y teclado en el constructor (`bindEvents`); envolver `processMouseMove/Down/Up` después NO tiene efecto. | Usar solo ganchos dinámicos: `canvas.onMouse`, `adjustMouseEvent`, `isOverNode*`, `showLinkMenu`, `processContextMenu`, `getMenuOptions` y un listener propio `mousemove` sobre el elemento canvas. |
| H3 | El listener de teclado de LiteGraph (captura) hace `stopImmediatePropagation` en Esc/Espacio/Ctrl/Supr. | Atajos propios en `#pl-editor` con `{capture:true}`, exigiendo `e.target === canvasEl`; ignorar inputs y combinaciones ctrl/meta/alt. |
| H4 | Un contenedor fullscreen con `z-index:1040` crea contexto de apilamiento por debajo del backdrop de Bootstrap (1050, hijo de `body`). Un modal dentro quedaría tapado. | Los modales son hermanos de `#pl-editor` bajo `#pipeline-page`. `.litecontextmenu` (z 10) se sube a 1060 por CSS. `toast-host` (1080) no cambia. LiteGraph añade el menú a `document.fullscreenElement` si existe: con `documentElement` como elemento fullscreen no hay problema. |
| H5 | `graph.selectNodes([n])` alterna la selección. | Usar `canvas.deselectAllNodes()` y luego `canvas.selectNodes([n])`. |
| H6 | Clic en la caja del título colapsa el nodo nativamente. | `N.collapsable = false` en cada clase registrada. |
| H7 | `onDrawTitleBox` reemplaza la caja completa, incluida la de estado. | La nueva implementación debe pintar `node.boxcolor` (el e2e `test_run_colors_nodes_green` exige `"#48B283"`). |
| H8 | El plan dice que las huellas (fingerprints) se calculan en cliente. `crypto.subtle` no existe en orígenes no seguros (http). | Se calculan en SERVIDOR: `POST /api/projects/<pid>/pipeline/fingerprints`. Desviación consciente. |
| H9 | El plan define bloques B1–B7. | Se fusionan en 6 (sección 15). |
| H10 | Existen pruebas que fijan 10/11 tipos y `schema==1`: `test_routes_pipeline.py:123`, `test_pipeline_compile.py:401`, `:369`, `test_catalog_shape_regression`. | Se ajustan (sección 13). El catálogo pasa a 12 tipos (11 disponibles en regresión, 12 en clasificación) y `extra.schema` pasa a 2 (se aceptan 1 y 2). |
| H11 | `PUBLIC_BATCH_MAX_ROWS=200` < umbral canvas 1000; el lote admin es 2000. | El canvas en lotes solo se activa en Despliegue admin; el público siempre usa Marker. |
| H12 | `map_box` y el regex de `test_public_html_structure` (`<main class="public-main">\s*<div id="public-map" class="public-map"></div>`) restringen el HTML. | Macro nueva `fullscreen_button`; en público el objetivo es `.public-main` y el botón va DESPUÉS del div del mapa. |
| H13 | El CSV de malla `insumos/narino/gridNarinio.csv` tiene columnas `lat`, `lon` con valores EPSG:3857 (metros), 109 747 filas. | Helper de pruebas `upload_grid_csv` sube y mapea con `epsg=3857`. |
| H14 | `/prep/discretize-preview` necesita `feature_cols` y estrategias nulos/atípicos que el plan no menciona (no son props del nodo discretizador). | El cliente arma el cuerpo con las props de los nodos aguas arriba (ver 11.3). `/eda/*` devuelve todas las columnas: filtrado en cliente por `columns` del nodo Variables. |
| H15 | Las pruebas de especificación exacta de S4 no admiten claves nuevas. | `spec["publish"]` solo existe si hay nodo Publicación. |
| H16 | `Preparation` no tiene `dataset_id`; el n efectivo de clases difiere del solicitado. | Reutilización de preparación por huella del registro + comparación de parámetros (ver 9.6). |
| H17 | `fontTools` no está en `requirements.txt`; Playwright tampoco (comentado). | `pytest.importorskip("fontTools")`; e2e se salta si no hay Chrome. |
| H18 | Flask `jsonify` emite `NaN` (JSON inválido) para valores no finitos. | En formato columnas: `NaN` -> `null`. |
| H19 | `/geo/points` heredado no tiene pruebas. | Se crea una prueba de regresión del formato heredado (`test_geo_points_legacy_unchanged`). |
| H20 | `PHASE_OF`/runner usa fases `prep/model/evaluation/kriging` (el plan escribe "modelo"). | Se añade la fase `publish`. Claves de código en inglés; etiquetas UI en español. |
| H21 | El plan pide medir `draw()` ≤ 2 ms. Es ruidoso. | Criterio: mediana ≤ 2 ms y máximo ≤ 10 ms sobre 30 repeticiones. |

---

## 1. Capa canvas de puntos (`app/static/js/point_canvas.js`, NUEVO)

Se carga en `base.html` después de `maps.js` y antes de `map_tools.js`. Exporta `window.PointCanvas`.

### 1.1 API pública

```js
PointCanvas.create(map, opts) -> layer
// opts: { name:String, getColor:function(i)->String, style:{shape,size,opacity,stroke}|null,
//         infoFn:function(i)->String|null }
PointCanvas.THRESHOLD = 1000;   // n >= THRESHOLD -> canvas; n < THRESHOLD -> Marker
Maps.registry(map) -> { layers:[layer,...], hit:function(latLng, pixel)->Boolean }
```

La capa es compatible con la API de `PointLayer` existente (`Maps.addPoints`):

| Método | Contrato |
|--------|----------|
| `setData(cols)` | `cols = {lat:Float64Array|Array, lng:..., v:Array|null, ...}` en grados. Convierte a coordenadas mundo Web Mercator 0–256 en `Float64Array` (`wx`, `wy`) y reconstruye el índice espacial. Dispara redibujo. |
| `setStyle(style)` / `getStyle()` | Igual que `PointLayer`. Redibuja. |
| `setVisible(bool)` | Oculta/muestra el canvas. |
| `clear()` | Vacía datos y canvas. |
| `count()` | Número de puntos. |
| `name` | String de `opts.name`. |
| `renderer()` | `"canvas"` o `"marker"`. |
| `destroy()` | `setMap(null)`, retira listeners. |

Umbral Marker<->canvas: `Maps.addPoints(map, rows, opts)` (existente) se mantiene para n < 1000. Nueva función `Maps.addPointLayer(map, cols, opts)` decide: si `n >= PointCanvas.THRESHOLD` usa canvas, si no crea una capa `PointLayer` de Markers con la misma API. Las páginas llaman SIEMPRE a `Maps.addPointLayer`.

### 1.2 OverlayView

- Clase interna `CanvasOverlay extends google.maps.OverlayView`. `onAdd()` crea un `<canvas class="pt-canvas">` y lo añade a `getPanes().overlayLayer`. `onRemove()` lo retira.
- El canvas cubre viewport + 25 % por lado: tamaño CSS `1.5W x 1.5H`, centrado en el centro del mapa.
- `draw()` SOLO reposiciona si (centro en píxeles globales cambió ≤ 0.25W en x y ≤ 0.25H en y) Y el zoom es el mismo: ajusta `style.left/top` con `getProjection().fromLatLngToDivPixel`. En otro caso programa UN redibujo completo con `requestAnimationFrame` (coalescido: una bandera `pending`).
- DPR: `dpr = min(devicePixelRatio, 2)`; si `(1.5W*dpr)*(1.5H*dpr) > 16e6`, reducir `dpr` hasta cumplirlo.
- Se redibuja también en `ResizeObserver` del `getDiv()` del mapa y en el evento `appfullscreenchange` de `window`.
- Tras cada redibujo completo emite `window.dispatchEvent(new CustomEvent("pointlayer:ready", {detail:{layer:name, renderer:"canvas", n:count, ms:duracion}}))`.

### 1.3 Dibujo

- Sprite por color (canvas offscreen) y `drawImage` por punto. Vía rápida: forma cuadrada sin trazo y tamaño ≥ 1 -> `fillRect` agrupado por color.
- Decimación por celda de pantalla de lado `max(1, floor(size/2))` px, en dos pasadas: pasada 1 recorre puntos visibles y guarda en un `Int32Array owner` el último índice por celda; pasada 2 recorre en orden de datos y dibuja solo los puntos que son dueños de su celda.
- Pin: anclado en la punta (punto (0,1) del path).
- Filtrado de visibles por el rect del canvas en coordenadas mundo (con margen del tamaño del símbolo).

### 1.4 Índice espacial y aciertos

- Rejilla de celdas de 32 px de pantalla, construida con ordenación por conteo (counting sort) sobre las coordenadas mundo en el zoom actual; se reconstruye al cambiar el zoom, no en cada pan.
- `layer.hitTest(px, py)` -> índice o -1. Tolerancia `max(size/2, 6)` px. Devuelve el punto más cercano; empate -> el último en orden de datos.
- Clic en el mapa: `Maps.registry(map).hit(latLng, pixel)` recorre capas visibles de arriba abajo; si una acierta, abre el InfoWindow con `infoFn(i)` y devuelve `true`.

### 1.5 Prioridad de clic

`Maps.enableClickInfo` registra su listener de clic de mapa ANTES que las capas. Por ello debe llamar de forma síncrona a `Maps.registry(map).hit(...)` primero; si devuelve `true` no hace nada más. Los Markers conservan su clic propio.

### 1.6 Cursor

Con ratón sobre un punto: `map.setOptions({draggableCursor:"pointer"})`; fuera: `map.setOptions({draggableCursor:null})`. Escuchar `mousemove` del mapa con `registry.hit` en modo solo-consulta (`peek`), limitado a un cálculo por frame.

### 1.7 Páginas que cambian

| Página | Cambio |
|--------|--------|
| `page_datos.js::loadSamples/loadGridPoints/drawPoints/initMap` | Muestras y malla: pedir `/geo/points?source=...&format=columns&max=0` y `Maps.addPointLayer`. Malla completa (109 747). Etiqueta "Malla" y contador `#map-grid-count` ("109 747 puntos"). |
| `page_evaluacion.js::drawPredMap` | `source=pred&model_id=..&format=columns&max=0`; `infoFn` a partir de columnas. |
| `page_despliegue.js`, `map_tools.js::runBatch/placeMarker` | Lote > 1000 filas (solo admin, tope 2000) usa `Maps.addPointLayer`; marcador provisional naranja `#EE6946` sigue siendo Marker. |
| `page_public.js` | Sin cambios de renderizado (≤ 200). Añade botón de pantalla completa. |

---

## 2. Endpoint columnar `GET /api/projects/<pid>/geo/points`

### 2.1 Parámetros nuevos

| Parámetro | Valores | Notas |
|-----------|---------|-------|
| `format` | `columns` | Ausente -> formato heredado EXACTO (tope 5000, objeto de puntos). |
| `max` | entero ≥ 0; `0` = "todos" con tope `POINTS_MAX_ALL = 250000` | Inválido (no entero, negativo) -> 400 `"Parámetro max inválido"`. |

Si n > tope: submuestreo determinista con `SEED = 2025` (el mismo de `_subsample`), conservando orden original.

### 2.2 Estructura de respuesta (format=columns)

```json
{"ok":true,"format":"columns","source":"grid","n":109747,"total":109747,"sampled":false,
 "lat":[...],"lng":[...],"v":null,
 "bounds":{"min_lat":..,"max_lat":..,"min_lng":..,"max_lng":..}}
```

- `lat`, `lng` redondeados a 5 decimales; `v`, `real`, `pred`, `res` a 6 decimales. `NaN` -> `null`.
- `source=grid`: `"v": null` (columna completa nula).
- `source=dataset`: `v` con el valor de la variable objetivo; `ids` opcional.
- `source=pred` regresión: columnas `real`, `pred`, `res`.
- `source=pred` clasificación: columnas `real`, `pred`, `correct` (0/1) y `labels` de primer nivel (`"labels":["A","B",...]`; `real`/`pred` son índices enteros hacia `labels`).
- JSON compacto: `json.dumps(payload, separators=(",", ":"))` y `Response(mimetype="application/json")`.

### 2.3 Gzip y ETag

- Si `Accept-Encoding` contiene `gzip` y el cuerpo > 64 KB: `gzip.compress(body, compresslevel=5)`, cabeceras `Content-Encoding: gzip`, `Vary: Accept-Encoding`.
- ETag calculado ANTES de armar el payload: sha1 de (source, ids/modelo, mtime del archivo de datos, `max`, `format`, SEED). Cabecera `ETag: "<hex>"` y `Cache-Control: private, no-cache`.
- Si `If-None-Match` coincide -> `304` temprano sin construir el payload.

### 2.4 Compatibilidad

Sin `format`: comportamiento anterior sin cambios. `test_geo_points_legacy_unchanged` fija las claves actuales.

---

## 3. Pantalla completa

### 3.1 JS (`common.js`, módulo `AppFullscreen`)

```js
AppFullscreen.toggle(wrapperEl)  // entra o sale
AppFullscreen.isActive(wrapperEl) -> Boolean
AppFullscreen.exit()
```

- Entrar: `document.documentElement.requestFullscreen()` (si falla o no existe, solo CSS) + clase `is-fullscreen` en el wrapper + `document.body.classList.add("has-fullscreen")`.
- Salir: `document.exitFullscreen()` si aplica + quitar clases.
- Escucha `fullscreenchange`: si el documento salió de fullscreen (Esc del navegador), quitar clases. Escucha `keydown` Esc para el modo solo-CSS.
- Siempre emite `window.dispatchEvent(new Event("appfullscreenchange"))` y `window.dispatchEvent(new Event("resize"))` tras entrar/salir (el mapa y el canvas LiteGraph se redimensionan).
- Actualiza `aria-pressed` e icono (`fa-expand` <-> `fa-compress`) de todos los botones `[data-fullscreen-target]` correspondientes.

### 3.2 Macro (`_macros.html`)

```jinja
{% macro fullscreen_button(target_id) -%}
<button type="button" class="btn btn-sm btn-outline-secondary fs-btn"
        data-fullscreen-target="{{ target_id }}" aria-pressed="false"
        title="Pantalla completa" aria-label="Pantalla completa">
  <i class="fa-solid fa-expand" aria-hidden="true"></i>
</button>
{%- endmacro %}
```

Delegación de eventos en `common.js`: clic en `[data-fullscreen-target]` -> `AppFullscreen.toggle(document.getElementById(target))`.

### 3.3 CSS (`app.css`)

```css
.is-fullscreen{position:fixed;inset:0;z-index:1040;background:#fff;margin:0;padding:0;width:100vw;height:100vh}
.is-fullscreen .map-canvas,.is-fullscreen .pl-canvas-wrap{height:100% !important}
.has-fullscreen{overflow:hidden}
.litecontextmenu{z-index:1060 !important}
```

### 3.4 Dónde se usa

| Página | Wrapper (id) | Notas |
|--------|--------------|-------|
| Datos | `#map-data-fs` (div que envuelve `map_box('map-data',520)`) | Botón junto a los chips de capa. |
| Evaluación | `#map-eval-fs` | idem |
| Despliegue | `#map-deploy-fs` | idem |
| Público | `.public-main` (se le añade `id="public-main"`) | Botón tras el div del mapa (H12). |
| Editor de pipeline | `#pl-editor` | Modales hermanos fuera del wrapper (H4). |

---

## 4. Iconos por tipo de nodo

Fuente de iconos: Font Awesome 6.5.2 Free Solid, familia `"Font Awesome 6 Free"`, peso 900. Antes de dibujar: `document.fonts.load('900 14px "Font Awesome 6 Free"')`. El glifo se pinta en canvas con `ctx.font = '900 14px "Font Awesome 6 Free"'` y `String.fromCodePoint(0x....)`.

| Tipo (clave) | Clase FA | Glifo (hex) | Fase |
|--------------|----------|-------------|------|
| fuente | fa-database | f1c0 | prep |
| variables | fa-list-check | f0ae | prep |
| nulos | fa-eraser | f12d | prep |
| atipicos | fa-filter | f0b0 | prep |
| escalador | fa-scale-balanced | f24e | prep |
| discretizador | fa-layer-group | f5fd | prep |
| particion | fa-scissors | f0c4 | model |
| estimador | fa-brain | f5dc | model |
| busqueda | fa-magnifying-glass-chart | e522 | model |
| evaluacion | fa-ranking-star | e561 | evaluation |
| kriging | fa-map-location-dot | f5a0 | kriging |
| publicacion | fa-globe | f0ac | publish |

Auxiliares: arrow-pointer f245, hand f256, link f0c1, link-slash f127, play f04b, expand f065, compress f066, plus 2b, minus f068, border-all f84c, xmark f00d.

Colores de fase (`PHASE_COLORS` en `pipeline_nodes.js`): prep `#0098CD`, model `#48B283`, evaluation `#EE6946`, kriging `#B6A760`, publish `#7C5CBF`.

El catálogo (`services/pipeline_graph.py::catalog`) añade por tipo: `icon` (clase FA), `glyph` (hex sin prefijo), `phase`, `runnable` (bool), `has_results` (bool). Prueba: `test_catalog_has_icon_glyph_phase`.

Pintado en nodo: `onDrawTitleBox(ctx, title_height, size, scale)` dibuja el círculo de color de fase, el glifo en blanco y, si `node.boxcolor` está definido (estado), un anillo de 2 px con ese color (H7). Se verifica `node.boxcolor === "#48B283"` tras ejecución en el e2e existente.

Prueba de glifos: `test_icon_glyphs_exist_in_font` (con `importorskip("fontTools")`) abre `app/static/vendor/fontawesome/webfonts/fa-solid-900.ttf` y comprueba cada codepoint en `cmap`.

---

## 5. Zona de conexión y cursor (parches de LiteGraph)

Constantes en `pipeline_nodes.js`: `SLOT_HIT = {w:28, h:24}`, `LINK_TOL = 8`, `LINK_SEGMENTS = 16`.

### 5.1 Zona de slot

Posición de slot: entrada x = `node.pos[0] + 10`, salida x = `node.pos[0] + node.size[0] + 1 - 10`, y = `node.pos[1] + (i + 0.7) * 20`.

| Parche | Dónde | Contrato |
|--------|-------|----------|
| `canvas.isOverNodeInput(node, x, y, slot_pos)` | instancia del canvas | Acierta si `|x-sx| ≤ 14` y `|y-sy| ≤ 12`. Rellena `slot_pos` como el original y devuelve el índice o -1. |
| `canvas.isOverNodeOutput(...)` | idem | idem |
| `NodeClass.prototype.getSlotInPosition(x, y)` | cada clase | Mismo criterio; devuelve `{input|output, slot, link_pos}` como el original. |
| `canvas.adjustMouseEvent(e)` | idem | Llama al original; si `e.type === "mousedown"`, busca `getNodeOnPos(e.canvasX, e.canvasY, this.visible_nodes, 5)`; si un slot de ese nodo queda dentro de `SLOT_HIT` centrado en su posición, reescribe `e.canvasX/e.canvasY` al centro del slot. Así el rect 30x20 interno de `processMouseDown` siempre acierta. |

### 5.2 Cursor

Listener `mousemove` propio sobre el elemento canvas (registrado DESPUÉS de LiteGraph, por tanto sobrescribe `style.cursor`):

| Situación | Cursor |
|-----------|--------|
| Sobre slot (entrada o salida) | `crosshair` |
| Sobre enlace (≤ `LINK_TOL`) | `pointer` |
| Sobre nodo (título o cuerpo) | `move` |
| Esquina inferior derecha del nodo (redimensionar) | `se-resize` |
| Arrastrando enlace | `crosshair` |
| Herramienta Mano activa o Espacio pulsado | `grab`/`grabbing` |
| Vacío | `default` |

### 5.3 Proximidad a enlace

Curva de LiteGraph: P0 = a, P1 = a + (0.25*d, 0), P2 = b - (0.25*d, 0), P3 = b, d = |a-b|. Se muestrea en `LINK_SEGMENTS` = 16 tramos sobre `canvas.visible_links` (enlace con `origin_id/origin_slot/target_id/target_slot`); acierta si la distancia al segmento ≤ `LINK_TOL`. Función `PipelineNodes.linkAt(canvas, x, y) -> link|null`.

---

## 6. Desconexión (todas las rutas)

Todas terminan en `graph.removeLink(link_id)` (o `node.disconnectInput(slot)` equivalente) y disparan `graph.onConnectionChange`, que marca el grafo sucio.

| Ruta | Gesto | Implementación |
|------|-------|----------------|
| R1 | Arrastrar desde una entrada conectada y soltar en vacío | Nativo (`allow_reconnect_links:true`); verificar que soltar en vacío deja la entrada libre (test). |
| R2 | Clic derecho sobre un enlace | `canvas.showLinkMenu` sobrescrito: `new LiteGraph.ContextMenu([{content:"Desconectar", callback:fn}], {event:e, title:"Conexión"})`. |
| R3 | Clic derecho sobre un slot | `NodeClass.prototype.getSlotMenuOptions(slot)` devuelve `[{content:"Desconectar", callback}]` solo si el slot tiene enlaces. Sin opciones en inglés. |
| R4 | Clic derecho sobre nodo | `processContextMenu` original; tras él se reescribe el texto de `.litemenu-title` (el original muestra `node.type`) por el título del nodo. Opciones: "Propiedades", "Desconectar todo", "Eliminar". |
| R5 | Herramienta "Desconectar" de la paleta (modo `cut`) | Clic sobre enlace (`linkAt`) lo elimina. |
| R6 | Atajo `Supr`/`Delete` con un enlace seleccionado | Se mantiene `selectedLink` en el módulo; `Supr` lo elimina. Con nodo seleccionado elimina el nodo (comportamiento existente). |

Mensajes: toast `"Conexión eliminada"` tras R2/R5/R6. "Desconectar todo" -> `"Conexiones del nodo eliminadas"`.

---

## 7. Paleta de herramientas y atajos

### 7.1 DOM (`editor.html`)

```html
<div id="pipeline-page" data-pid="...">
  <div id="pl-editor" class="pl-editor">
    <div id="pl-toolbar" class="pl-toolbar"> ... botones existentes ... </div>
    <div id="pl-palette" class="pl-palette" role="toolbar" aria-label="Paleta de nodos">
      <div class="pl-tools">
        <button class="pl-tool is-active" data-tool="select" title="Seleccionar (V)"><i class="fa-solid fa-arrow-pointer"></i></button>
        <button class="pl-tool" data-tool="hand" title="Mano (H)"><i class="fa-solid fa-hand"></i></button>
        <button class="pl-tool" data-tool="cut" title="Desconectar (X)"><i class="fa-solid fa-link-slash"></i></button>
      </div>
      <div class="pl-palette-groups">  <!-- una sección por fase -->
        <div class="pl-palette-group" data-phase="prep">
          <div class="pl-palette-title">Preparación</div>
          <button class="pl-palette-node" data-palette-node="fuente" draggable="true">...</button>
        </div>
        ... (model, evaluation, kriging, publish)
      </div>
    </div>
    <div id="pl-canvas-wrap" class="pl-canvas-wrap"><canvas id="pl-canvas"></canvas></div>
    <div id="pl-props" class="pl-props"> ... </div>
  </div>
  <!-- modales: hermanos de #pl-editor -->
  <div class="modal" id="pl-conflict-modal">...</div>
  <div class="modal" id="pl-run-modal">...</div>
  <div class="modal" id="pl-results-modal">...</div>
</div>
```

Se ELIMINAN `#pl-add-type`, `#pl-add` y `#pl-node-list`. Botón de pantalla completa: `fullscreen_button('pl-editor')` en `#pl-toolbar`.

### 7.2 Comportamiento

- Clic en `[data-palette-node]`: añade nodo en el centro visible del canvas (`canvas.convertEventToCanvasOffset` del centro del wrapper).
- Arrastrar: `dragstart` con `dataTransfer.setData("application/x-landsat-node", tipo)` (MIME propio; `processDrop` de LiteGraph ignora MIME desconocidos). `drop` sobre `#pl-canvas-wrap`: posición con `convertEventToCanvasOffset`.
- Tipo único (fuente, publicacion, etc. según regla de S4): si ya existe, toast `"Solo se permite un nodo «X»"` y no se añade (reutiliza el chequeo de `graph.onNodeAdded`).
- Herramienta activa en `state.tool` (`select|hand|cut`). Mano: arrastre del fondo desplaza (`canvas.dragging_canvas`); `cut`: clic sobre enlace lo elimina (R5).
- Botones de zoom `#pl-zoom-in`, `#pl-zoom-out`, `#pl-fit` (existente), `#pl-grid` (alterna rejilla `border-all`). Zoom con `canvas.ds.changeScale(valor, centro)`; límites 0.3–2.5.

### 7.3 Atajos (listener en `#pl-editor`, `capture:true`, `e.target === canvasEl`)

| Tecla | Acción |
|-------|--------|
| V | Herramienta Seleccionar |
| H | Herramienta Mano |
| X | Herramienta Desconectar |
| Espacio (mantener) | Mano temporal |
| Supr / Retroceso | Eliminar nodo o enlace seleccionado |
| + / - | Zoom |
| 0 | Ajustar a vista (`#pl-fit`) |
| F | Pantalla completa |
| Esc | Salir de pantalla completa o volver a Seleccionar |

Se ignoran con foco en `input/textarea/select`, y con `ctrlKey/metaKey/altKey`.

---

## 8. Panel de propiedades para todos los nodos (`#pl-props`)

Reemplaza la lista `#pl-node-list`. Acordeón con UN elemento por nodo del grafo:

```html
<div class="pl-prop-item is-selected" data-node="12" data-type="estimador">
  <button class="pl-prop-head" aria-expanded="true">
    <span class="pl-prop-icon"><i class="fa-solid fa-brain"></i></span>
    <span class="pl-prop-title">Estimador</span>
    <span class="pl-prop-status" data-status="done"></span>
  </button>
  <div class="pl-prop-body"> ... campos ... </div>
</div>
```

- `#pl-props [data-node]` sustituye a `#pl-node-list li` en las pruebas.
- Seleccionar un nodo en el canvas expande su item (`.is-selected`, `aria-expanded="true"`) y contrae los demás; clic en la cabecera enfoca el nodo (`focusNode`: `deselectAllNodes()` + `selectNodes([n])`, H5).
- Campos generados desde el catálogo (`props` del tipo) con `propField/listField/commitProp` existentes; nuevos tipos de campo: `text` (input, máx 500), `textarea` (máx 5000), `color` (`<input type="color">` + botón "Sin color" que guarda `""`).
- Los nodos con `runnable` muestran en el cuerpo los botones "Ejecutar nodo" (`.pl-node-run`) y, si `has_results`, "Ver resultados" (`.pl-node-results`); ver secciones 9 y 11.
- Errores de compilación por nodo se marcan con `.has-error` en el item y se listan en `#pl-error-list` (existente).

---

## 9. Ejecución por nodo

### 9.1 Endpoints

| Método y ruta | Cuerpo | Respuesta |
|---------------|--------|-----------|
| `POST /api/projects/<pid>/pipeline/nodes/<nid>/run` | `{"graph": {...}, "version": N, "force": false}` | Inmediato: `{"ok":true,"mode":"sync","node_id":nid,"summary":"...","result":{...},"stale":{...}}`. Con job: `202 {"ok":true,"mode":"job","job_id":J,"node_id":nid}`. |
| `POST /api/projects/<pid>/pipeline/fingerprints` | `{"graph": {...}}` | `{"ok":true,"fingerprints":{"<nid>":"<hash>"}}` (H8). |
| `GET /api/projects/<pid>/pipeline/nodes/<nid>/results` | — | Ver 11.1. |
| `GET /api/projects/<pid>/pipeline/graph` | — | Añade `node_results` y `active_job_id` (job de pipeline o nodo en curso, o null). |

`force` en el cuerpo de nodo significa "ignorar reutilización" (distinto del `force` de grafo de S4).

### 9.2 Orden de validaciones (determinista)

1. `compile_upto(graph, nid)` -> errores de compilación (400 con la lista, formato de `/validate`).
2. Ocupado (`RUNNING_KINDS = ("pipeline","kriging")`) -> `409 {"error":"Hay una tarea en curso para este proyecto","code":"job_running"}`.
3. Sanitizar (`sanitize_graph`).
4. Versión obsoleta -> `409` con `code:"version_conflict"` (mismo contrato que S4).
5. Precondición del nodo (9.4) -> `409 {"code":"precondition","error":"<mensaje>"}`.
6. `_store` (guarda grafo y versión).
7. Ejecutar (sync o job).

### 9.3 Nodos síncronos y de job

- Síncronos (previsualizaciones, NO crean registros de dominio): fuente, variables, nulos, atipicos, escalador, discretizador, evaluacion, publicacion.
- Job (`kind="pipeline"`, `payload.mode="node"`, tarea `jobs/tasks.py::task_pipeline_node`): particion, estimador, busqueda, kriging.
- El job de nodo NO sobrescribe `PipelineGraph.last_job_id`.

### 9.4 Tabla por tipo

| Tipo | Modo | Precondición (mensaje exacto si falla) | Efecto / respuesta |
|------|------|----------------------------------------|--------------------|
| fuente | sync | Debe haber dataset mapeado: "Falta cargar y mapear el dataset" | `summary`: "N filas, M columnas"; `result:{rows,cols}` |
| variables | sync | Fuente conectada: "Conecte una Fuente de datos" | Valida columnas existentes; `summary`: "K variables" |
| nulos | sync | Cadena hasta Variables | Conteo de nulos y filas afectadas; no persiste |
| atipicos | sync | idem | Conteo de atípicos por regla; no persiste |
| escalador | sync | idem | Estadísticos del escalador; no persiste |
| discretizador | sync | Solo clasificación: "El discretizador solo aplica a clasificación" | Bordes, conteos y etiquetas (`ml/discretize.py::to_dict`); no persiste |
| particion | job | Cadena de preparación completa: "Falta la preparación aguas arriba" | Ejecuta preparación (reutiliza si coincide, 9.6) y partición |
| estimador | job | Partición ejecutada: "Ejecute primero la Partición" | Entrena modelo manual (`train_manual`) |
| busqueda | job | idem | Búsqueda de hiperparámetros (`run_search_job`) y selección |
| evaluacion | sync | Modelo entrenado: "Ejecute primero un Estimador o Búsqueda" | Métricas del modelo; `summary` con R²/RMSE o exactitud/F1 |
| kriging | job | Modelo seleccionado: "Falta un modelo seleccionado" | Residuos, variograma, malla kriging y despliegue |
| publicacion | sync | Kriging ejecutado: "Ejecute primero el nodo «Kriging y despliegue»" | Llama `publish_deployment` (sección 10) |

### 9.5 Huellas y estado obsoleto (stale)

- Huella de un nodo = hash estable (sha1 truncado a 16 hex) de: tipo, props saneadas, versión de esquema y huellas de los nodos aguas arriba (por enlaces). Calculada en servidor (`pipeline_graph.fingerprints(graph)`).
- Cliente: tras editar, llama (debounce 800 ms) a `/pipeline/fingerprints` y compara con `node_results[nid].fingerprint`. Distinto -> el nodo y los dependientes aguas abajo se marcan `stale` (clase `.is-stale`, ícono de reloj discreto, texto "Desactualizado").

### 9.6 Reutilización de la preparación

`prep_matches(session, project, fingerprint, spec) -> Preparation|None`: coincide si el registro guarda la huella igual o, si no, si los parámetros comparables (columnas, nulos, atípicos, escalador, discretizador) son iguales. El número efectivo de clases (`n_effective`) puede diferir del solicitado: si cambia respecto del registro, se fuerza la repetición. `force:true` ignora la reutilización.

### 9.7 Persistencia: `node_results_json`

- Columna nueva `PipelineGraph.node_results_json` (TEXT, nulo por defecto). Migración: `schema.py::MIGRATIONS["pipeline_graph"]` añade `("node_results_json", "TEXT")`.
- Forma:

```json
{"<nid>": {"status":"done|error|cancelled|skipped","finished_at":"ISO-8601",
           "fingerprint":"<hash>","summary":"texto","refs":{"model_id":3,"deployment_id":5,"prep_id":2},
           "error":null}}
```

- El run completo escribe por fase y al salir. `_store` poda ids de nodos que ya no existen en el grafo.

### 9.8 `compile_upto(graph, nid)`

Compila solo la cadena necesaria para `nid`: trunca la cadena en el nodo; nodos aguas abajo o sueltos -> advertencias (`warnings`), no errores; exige nodos requeridos por rango; construye una especificación parcial (`_build_spec` en modo parcial). Devuelve `(spec, errors, warnings)`.

### 9.9 Mensajes

| Situación | Mensaje |
|-----------|---------|
| Nodo no existe | "El nodo no existe en el grafo" |
| Nodo no ejecutable | "Este nodo no se puede ejecutar de forma individual" |
| Ocupado | "Hay una tarea en curso para este proyecto" |
| Versión obsoleta | "El grafo cambió en el servidor; recargue" |

---

## 10. Nodo Publicación

### 10.1 Tipo de nodo

- Clave `publicacion`, rango 10, fase `publish`, color `#7C5CBF`. Entrada `("mapa","mapa")`; SIN salidas. El nodo `kriging` gana una salida `("mapa","mapa")`.
- Propiedades:

| Prop | Tipo | Regla |
|------|------|-------|
| `titulo` | text | 1–150 |
| `descripcion` | textarea | ≤ 2000 |
| `permitir_prediccion_publica` | bool | requiere clave pública en el despliegue |
| `mantener_url` | bool | transferir slug desde otro despliegue |
| `color_*`, `forma`, `tamano`, ... | estilo de puntos por campo | validado con `validate_point_style` por campo |

### 10.2 Errores de compilación

- "La publicación requiere un nodo «Kriging y despliegue» conectado a su entrada"
- "El título de la publicación debe tener entre 1 y 150 caracteres"
- "La descripción no puede superar 2000 caracteres"
- "La fuente de la publicación no está entre las fuentes del kriging"
- Errores de estilo: mensaje de `validate_point_style` prefijado con el nombre del campo.

`_coerce` nuevos tipos: `text` (strip, quita caracteres de control, ≤ 500), `textarea` (≤ 5000, conserva `\n`), `color` (`""` o `#RRGGBB`). `build_context` añade `project_name` (título por defecto).

### 10.3 Servicio extraído (`app/services/publication.py`, NUEVO)

```python
UNCHANGED = object()

def publish_deployment(session, project, dep, *, title=UNCHANGED, description=UNCHANGED,
                       allow_public_predict=UNCHANGED, point_style=UNCHANGED,
                       user_email, take_slug_from=None) -> dict:
    """Publica el despliegue. No hace commit. Devuelve {"slug": str, "url": "/p/<slug>"}."""
```

Reglas (idénticas a `blueprints/deploy.py::publish`, que pasa a delegar en este servicio sin cambiar su contrato):
1. `title`: `(title or dep.title or project.name)[:150]`.
2. `description` actualizada si no es `UNCHANGED`.
3. `allow_public_predict` solo se activa si el despliegue tiene clave; si no, `ValueError("El despliegue no tiene clave pública")`.
4. `point_style` se valida ANTES de mutar: `dump_style(merge_style("predictions", point_style))`.
5. Slug: si `take_slug_from` (otro despliegue): anular su slug (`None`), `published=False`, `session.flush()`, y solo entonces asignar el slug al nuevo; log `despublicar_mapa` del antiguo. Si no hay slug: `new_slug()`.
6. `published=True`, `published_at=now`, log `publicar_mapa`.

`blueprints/deploy.py::publish` solo traduce HTTP: valida, llama al servicio, hace commit y responde `ok(url=f"/p/{slug}", slug=slug)`. Las pruebas de la Fase 6 siguen intactas (`test_routes_deploy*`).

### 10.4 Especificación y runner

- `spec["publish"] = {"node_id":..., "title":..., "description":..., "allow_public_predict":bool, "keep_url":bool, "point_style":{...}}` SOLO si hay nodo publicación (H15).
- `pipeline_runner.py`: fase `"publish"` con peso 2 (`WEIGHTS`), `PHASE_ORDER` la añade al final; método `_PipelineRun.publish()` llama a `publish_deployment` y deja `summary = "Publicado: /p/<slug>"`. Si no hay nodo publicación, la fase se omite (sin cambios de comportamiento).

---

## 11. "Ver resultados"

### 11.1 Endpoint

`GET /api/projects/<pid>/pipeline/nodes/<nid>/results`

```json
{"ok":true,"node_id":"12","kind":"estimador","available":true,"stale":false,
 "summary":"R2 0.81","status":"done","finished_at":"2026-12-01T10:00:00",
 "fingerprint":"ab12...","refs":{"model_id":3}}
```

- Solo tipos con `has_results` (fuente, variables, discretizador, busqueda, estimador, evaluacion, kriging, publicacion). Otros -> 400 "Este nodo no tiene resultados".
- Sin registro en `node_results_json`: referencia de reserva desde el estado (modelo seleccionado, despliegue activo, preparación activa); `available:false` si tampoco hay.

### 11.2 Modal

`#pl-results-modal` (hermano de `#pl-editor`, H4). Cabecera `#pl-results-title`, cuerpo `#pl-results-body` con contenedores `.pl-chart` por gráfico. Los gráficos se crean en `shown.bs.modal` y se destruyen en `hidden.bs.modal`. Botón "Cerrar".

### 11.3 Tabla de gráficos por tipo

| Tipo | Fuente de datos | Gráfico |
|------|-----------------|---------|
| fuente | `/eda/stats` | Tabla de estadísticos |
| variables | `/eda/box-groups`, `/eda/corr`, `/eda/scatter?col=` | `Charts.boxplot(el, chart)`, `Charts.heatmap` (etiquetas y datos reindexados a `columns` del nodo), `Charts.scatter(el,title,xTitle,yTitle,points)` |
| discretizador | `POST /prep/discretize-preview` con `feature_cols` y estrategias de nulos/atípicos tomadas de los nodos aguas arriba | `ChartsClf.histEdges(el,d.hist,d.edges)` y `ChartsClf.counts(el,{labels,counts,colors})` |
| busqueda | `/models/compare` filtrado por `model_ids` | `Charts.bars` (regresión) / `ChartsClf.bars` (clasificación) |
| estimador | `/models/<mid>/real-vs-pred`, `/residuals` (reg.) o `/clf-metrics` (clf) | `Charts.scatterLine`, `Charts.residuals`/`Charts.hist`; `ChartsClf.confusion/roc/pr` |
| evaluacion | `/models/compare`, métricas del modelo | barras comparativas y tabla de métricas |
| kriging | `/deployments/<did>/variogram`, `/meta` | `Charts.variogram` + minimapa con overlay |
| publicacion | `/deployments/<did>/meta` | Enlace público `/p/<slug>` y vista previa (iframe prohibido: solo texto y enlace) |

---

## 12. Sitios del código a modificar

| Archivo : función | Cambio |
|-------------------|--------|
| `app/static/js/point_canvas.js` (nuevo) | Capa canvas (sección 1) |
| `app/static/js/maps.js : addPoints, enableClickInfo, init` | `Maps.addPointLayer`, `Maps.registry`, comprobación síncrona de `hit` |
| `app/static/js/map_tools.js : runBatch, placeMarker, init` | Lote > 1000 con canvas |
| `app/static/js/page_datos.js : drawPoints, initMap, loadSamples, loadGridPoints, bindMap` | Formato columnas, malla completa, contador |
| `app/static/js/page_evaluacion.js : drawPredMap` | Formato columnas |
| `app/static/js/page_despliegue.js`, `page_public.js` | Botón pantalla completa; lote admin |
| `app/static/js/common.js` | `AppFullscreen`, delegación `[data-fullscreen-target]` |
| `app/static/js/pipeline_nodes.js : makeClass, register, setStatus` | Iconos, `collapsable=false`, zonas de slot, cursor, `linkAt`, `getSlotMenuOptions`, `showLinkMenu` |
| `app/static/js/page_pipeline.js : serialize, setBusy, refreshNodeList (eliminar), focusNode, addNode, showProps/propField/commitProp, init, run` | Paleta, acordeón, atajos, huellas, ejecución por nodo, resultados, `schema:2` |
| `app/static/css/app.css` | `.is-fullscreen`, `.pt-canvas`, `.pl-palette*`, `.pl-prop-*`, `.is-stale`, `.litecontextmenu` |
| `app/templates/_macros.html` | Macro `fullscreen_button` |
| `app/templates/base.html` | Carga de `point_canvas.js` |
| `app/templates/fase2_datos.html`, evaluación, despliegue, `public/map.html` | Wrappers y botones; etiqueta "Malla" |
| `app/templates/pipeline/editor.html` | DOM de 7.1 |
| `app/blueprints/api.py : geo_points` | `format=columns`, `max`, gzip, ETag |
| `app/blueprints/pipeline.py` | Rutas `nodes/<nid>/run`, `fingerprints`, `nodes/<nid>/results`; `graph GET` con `node_results`, `active_job_id`; `_store` poda |
| `app/blueprints/deploy.py : publish` | Delega en `publication.publish_deployment` |
| `app/services/publication.py` (nuevo) | Sección 10.3 |
| `app/services/pipeline_graph.py : NODE_TYPES, _coerce, _validate_node, _build_spec, compile_graph, catalog, build_context, sanitize_graph` + `compile_upto`, `fingerprints` | Tipo publicacion, salida de kriging, `schema` 2 |
| `app/services/pipeline_runner.py : PHASE_ORDER, WEIGHTS, run_pipeline` | Fase `publish` |
| `app/jobs/tasks.py` | `task_pipeline_node` |
| `app/models.py : PipelineGraph` | Columna `node_results_json` |
| `app/schema.py : MIGRATIONS` | `"pipeline_graph": [("node_results_json","TEXT")]` |
| `tests/helpers.py` | `upload_grid_csv` |
| `tests/gmaps_stub.py` (nuevo) | Stub compartido (extraído de `test_e2e_points.py`) |

---

## 13. Pruebas existentes que requieren ajuste

| Prueba | Ajuste | Justificación |
|--------|--------|---------------|
| `test_e2e_pipeline.py::test_editor_registers_only_landsat_types` | 10 -> 12 tipos (incluye `publicacion`) | Catálogo crece |
| `test_e2e_pipeline.py::test_add_menu_lists_only_landsat_category` | selector `#pl-add-type option` -> `[data-palette-node]` | Se elimina el selector |
| `test_e2e_pipeline.py::test_conflict_modal_on_stale_version` | sustituir uso de `#pl-add` por mover un nodo vía `evaluate` | `#pl-add` ya no existe |
| `test_e2e_pipeline.py::test_canvas_height_and_template_nodes` | `#pl-node-list li` -> `#pl-props [data-node]` | Panel acordeón |
| `test_e2e_pipeline.py::test_run_colors_nodes_green` | Sin cambio de aserción (`boxcolor "#48B283"`) | Se conserva por H7 |
| `test_e2e_points.py::test_default_marker_sizes_and_shapes` | La malla ya no usa Markers: comprobar renderer `canvas` y estilo | Malla pasa a canvas |
| `test_e2e_points.py` | Importar `GMAPS_STUB` de `tests/gmaps_stub.py` | Reutilización |
| `test_routes_pipeline.py:123`, `test_pipeline_compile.py:401` | `len(types)==11` -> 12 | Nuevo tipo |
| `test_pipeline_compile.py:369` | `extra == {"schema":1}` -> `{"schema":2}` | Esquema 2 |
| `test_pipeline_compile.py::test_catalog_shape_regression` | Recuentos 12/11 | Nuevo tipo |
| `test_assets` | Añadir `point_canvas.js` y glifos | Nuevo activo |
| `test_schema_migration` | Añadir `node_results_json` | Migración nueva |

---

## 14. Plan de pruebas por fichero

### 14.1 Pruebas del servidor

| Fichero | Pruebas |
|---------|---------|
| `tests/test_geo_points_columns.py` | `test_geo_points_legacy_unchanged`, `test_columns_grid_v_null`, `test_columns_dataset_has_v`, `test_columns_pred_regression_columns`, `test_columns_pred_classification_labels_correct`, `test_columns_max_zero_cap_and_seed_determinism`, `test_columns_invalid_max_400`, `test_columns_nan_to_null`, `test_columns_gzip_when_accepted_and_large`, `test_columns_no_gzip_small_or_not_accepted`, `test_columns_etag_304`, `test_columns_etag_changes_with_params`, `test_columns_compact_json_separators` |
| `tests/test_pipeline_node_run.py` | `test_run_node_sync_fuente_ok`, `test_run_node_precondition_messages`, `test_run_node_busy_409`, `test_run_node_version_conflict_409`, `test_run_node_job_estimador_creates_job`, `test_run_node_does_not_overwrite_last_job_id`, `test_run_node_force_ignores_reuse`, `test_prep_reuse_by_fingerprint`, `test_n_effective_change_forces_rerun`, `test_node_results_persisted_and_pruned`, `test_fingerprints_endpoint_stable`, `test_fingerprint_changes_upstream`, `test_compile_upto_downstream_warnings`, `test_results_endpoint_has_results_only`, `test_results_endpoint_state_fallback` |
| `tests/test_pipeline_publish.py` | `test_publicacion_compile_requires_kriging`, `test_publicacion_title_bounds`, `test_publicacion_source_in_kriging`, `test_spec_publish_key_only_with_node`, `test_publish_service_matches_endpoint`, `test_publish_service_keep_url_transfers_slug`, `test_publish_style_validated_before_mutation`, `test_runner_publish_phase_summary`, `test_deploy_publish_endpoint_contract_unchanged` |
| `tests/test_pipeline_compile.py` (ampliación) | `test_catalog_has_icon_glyph_phase`, `test_kriging_has_map_output`, `test_text_textarea_color_coerce`, `test_schema_2_accepted_and_1_accepted` |
| `tests/test_schema_migration.py` (ampliación) | `test_node_results_json_column_added_idempotent` |
| `tests/test_assets.py` (ampliación) | `test_point_canvas_js_loaded_in_base`, `test_icon_glyphs_exist_in_font` (importorskip fontTools), `test_no_http_literals_in_point_canvas` |

### 14.2 Pruebas e2e (Playwright, Chrome del sistema; se saltan si falta)

`tests/gmaps_stub.py`: extraído de `test_e2e_points.py` y ampliado: proyección Mercator, `getDiv`, `getZoom/setZoom`, `getCenter` (`lat()`/`lng()`), `setCenter`, `panBy`, `setOptions`, `getBounds`, `getProjection`, `OverlayView` (`setMap` -> `onAdd` + `draw`, `getPanes().overlayLayer`, `getProjection().fromLatLngToDivPixel`), `LatLng`, contador de Markers, ayudantes `__panBy`, `__setZoom`, `__emit`, eventos `idle/zoom_changed/drag/center_changed/mousemove`.

| Fichero | Pruebas |
|---------|---------|
| `tests/test_e2e_grid_canvas.py` | `test_grid_109747_uses_canvas_renderer`, `test_below_threshold_uses_markers`, `test_click_on_point_opens_info`, `test_click_priority_canvas_over_map`, `test_cursor_pointer_over_point`, `test_pan_reposition_only_no_full_redraw`, `test_zoom_full_redraw`, `test_resize_redraw`, `test_perf_ca1_first_paint`, `test_perf_ca2_draw_reposition`, `test_perf_ca3_pan_frame`, `test_perf_ca4_hit_test`, `test_perf_ca5_payload_gzip_size`, `test_perf_ca6_memory` |
| `tests/test_e2e_pipeline_s5.py` | `test_palette_click_adds_node`, `test_palette_drag_drop_adds_node`, `test_palette_unique_node_blocked`, `test_tool_hand_pans`, `test_tool_cut_removes_link`, `test_shortcuts_v_h_x_del`, `test_slot_hit_zone_wide`, `test_cursor_over_slot_link_node`, `test_link_context_menu_desconectar`, `test_slot_context_menu_spanish`, `test_node_context_menu_title`, `test_drag_from_connected_input_detaches`, `test_props_accordion_all_nodes`, `test_node_run_sync_shows_summary`, `test_node_run_job_progress`, `test_stale_marker_after_edit`, `test_results_modal_charts_per_type`, `test_publicacion_node_publishes`, `test_icons_drawn_and_boxcolor_status` |
| `tests/test_e2e_fullscreen.py` | `test_fullscreen_toggle_map_datos`, `test_fullscreen_esc_exits`, `test_fullscreen_pipeline_editor_modal_visible`, `test_fullscreen_context_menu_above`, `test_fullscreen_public_page`, `test_fullscreen_aria_pressed_and_icon`, `test_fullscreen_redraws_canvas_layer` |
| `tests/test_acceptance_pipeline_nodes.py` (marcador `acceptance`) | `test_acceptance_end_to_end_nodes_with_real_data`: usa `upload_grid_csv` con `insumos/narino/gridNarinio.csv` y el dataset real; ejecuta nodo a nodo hasta publicación. |

### 14.3 Criterios de rendimiento con la malla completa (109 747 puntos)

Medición con `performance.now()` dentro de la página, simulando Google Maps con `gmaps_stub.py`, Chrome sin cabeza con `--enable-precise-memory-info --js-flags=--expose-gc`.

| Id | Criterio | Umbral |
|----|----------|--------|
| CA1 | Del `fetch` al evento `pointlayer:ready` (primer dibujo) | ≤ 1500 ms |
| CA2 | `draw()` solo-reposición (mediana de 30; máximo) | mediana ≤ 2 ms, máx ≤ 10 ms |
| CA3 | Redibujo completo tras pan largo | ≤ 400 ms |
| CA4 | `hitTest` (mediana de 200) | ≤ 1 ms |
| CA5 | Tamaño de carga con gzip | ≤ 2.5 MB |
| CA6 | Memoria JS tras carga (con `performance.memory`) | ≤ 150 MB |
| CA7 | Sin Markers creados para la malla | 0 |
| CA8 | Zoom redibuja una sola vez por gesto | 1 redibujo (contador) |

---

## 15. Orden de implementación (6 bloques)

| Bloque | Contenido | Verificación |
|--------|-----------|--------------|
| B1 | Servidor de datos: `/geo/points` columnar (gzip, ETag), migración `node_results_json`, `publication.py` con delegación en `deploy.publish`, tipo `publicacion`, catálogo con iconos, `schema` 2 y ajustes de pruebas de la sección 13 | `cd app_web && python -m pytest -q tests/test_geo_points_columns.py tests/test_pipeline_publish.py tests/test_pipeline_compile.py tests/test_schema_migration.py tests/test_routes_pipeline.py tests/test_routes_deploy*.py` |
| B2 | Capa canvas (`point_canvas.js`), `Maps.addPointLayer/registry`, `tests/gmaps_stub.py`, páginas Datos/Evaluación/Despliegue, malla completa | `cd app_web && python -m pytest -q tests/test_e2e_points.py tests/test_e2e_grid_canvas.py tests/test_assets.py` |
| B3 | Pantalla completa (`AppFullscreen`, macro, CSS) en mapas y editor, `.litecontextmenu` | `cd app_web && python -m pytest -q tests/test_e2e_fullscreen.py tests/test_e2e_maps.py` |
| B4 | Editor I: iconos, zonas de slot, cursor, desconexión (R1–R6), paleta y atajos, acordeón de propiedades | `cd app_web && python -m pytest -q tests/test_e2e_pipeline.py tests/test_e2e_pipeline_s5.py -k "palette or tool or slot or cursor or menu or props or icons or shortcuts"` |
| B5 | Ejecución por nodo: endpoints `nodes/<nid>/run`, `fingerprints`, `compile_upto`, `task_pipeline_node`, fase `publish` del runner, marcas `stale` | `cd app_web && python -m pytest -q tests/test_pipeline_node_run.py tests/test_pipeline_publish.py tests/test_e2e_pipeline_s5.py -k "run or stale or publicacion"` |
| B6 | "Ver resultados" (endpoint y modal), pruebas de rendimiento CA1–CA8, aceptación y cierre (suite completa, capturas en `docs/capturas_sprint5/`) | `cd app_web && python -m pytest -q && python -m pytest -q tests/test_e2e_grid_canvas.py tests/test_e2e_pipeline_s5.py tests/test_e2e_fullscreen.py -m "not acceptance"` y aparte `python -m pytest -q -m acceptance tests/test_acceptance_pipeline_nodes.py` |

Cada bloque termina con TODA la suite previa en verde (`python -m pytest -q` sin regresiones) antes de pasar al siguiente.

---

## 16. Diagramas

### 16.1 Ejecución de un nodo

```mermaid
sequenceDiagram
  participant UI as page_pipeline.js
  participant API as blueprints/pipeline.py
  participant G as pipeline_graph.py
  participant J as jobs (task_pipeline_node)
  UI->>API: POST nodes/nid/run {graph, version, force}
  API->>G: compile_upto(graph, nid)
  G-->>API: spec, errors, warnings
  API->>API: ocupado? version? precondicion?
  API->>API: _store(graph, version)
  alt nodo sincrono
    API-->>UI: 200 {mode:sync, summary, result}
  else nodo con job
    API->>J: submit_job(kind=pipeline, mode=node)
    API-->>UI: 202 {mode:job, job_id}
    UI->>API: GET job (pollJob)
    J-->>API: node_results_json actualizado
  end
  UI->>API: POST fingerprints (debounce 800 ms)
  API-->>UI: fingerprints -> marcar stale
```

### 16.2 Componentes

```mermaid
flowchart LR
  A[page_datos / evaluacion / despliegue] --> B[Maps.addPointLayer]
  B -->|n >= 1000| C[PointCanvas OverlayView]
  B -->|n < 1000| D[PointLayer Markers]
  E[GET /geo/points format=columns] --> B
  F[AppFullscreen] --> A
  F --> G[#pl-editor]
  G --> H[LiteGraph + parches]
  H --> I[Paleta / Acordeon / Atajos]
  I --> J[nodes/nid/run]
  J --> K[publication.publish_deployment]
  K --> L[/p/slug]
```

### 16.3 Ciclo de dibujo de la capa canvas

```mermaid
flowchart TD
  S[draw llamado por Maps] --> Q{mismo zoom y delta centro menor 0.25W/0.25H}
  Q -->|si| R[reposicionar left/top]
  Q -->|no| P[rAF coalescido]
  P --> V[filtrar visibles]
  V --> D1[pasada 1 duenos por celda]
  D1 --> D2[pasada 2 dibujar en orden de datos]
  D2 --> E[evento pointlayer:ready]
```
