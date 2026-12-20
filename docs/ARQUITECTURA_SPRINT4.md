# ARQUITECTURA · Sprint 4

Autor: agente arquitecto (Sonnet). Lo ejecuta Haiku **al pie de la letra**. Insumos: `PLAN_SPRINT4.md` (D1–D13 cerradas, no se reabren), código de `app_web/` y `app/static/vendor/litegraph/litegraph.js`.
Raíz de trabajo: `/home/claude/landsat/app_web` (`app/` = paquete Flask). Línea base: `python -m pytest -q` → 185 passed, 10 deselected. **Tras cada bloque de la sección 8 ejecute su comando de verificación y no avance con pruebas en rojo.**

## 0. Reglas y hallazgos

### 0.1 Reglas
1. Textos de UI, mensajes y avisos en español. Errores JSON: `{"ok": false, "error": "<mensaje>"}` (helper `fail()` de `blueprints/_common.py`); los 409 del pipeline añaden `code` (ver 6).
2. No cambiar el comportamiento de los formularios de las fases 3, 4, 5, 6 ni de las 185 pruebas. Solo se editan aserciones si la sección 8 lo dice.
3. Ningún JS propio contiene la cadena literal `google.maps.Circle` (ni en comentarios) ni URLs `http(s)://` salvo `maps.googleapis.com` (prueba `test_own_js_no_external_hosts`). No usar `createElementNS("http://www.w3.org/2000/svg")`: los SVG se escriben en la plantilla.
4. Estilo de código: el existente (`from __future__ import annotations`, docstrings cortos en español, sin comentarios superfluos). JS: IIFE `"use strict"`, `function` clásicas, sin módulos ES.
5. El servidor nunca ejecuta nada que venga del grafo: solo lista blanca de tipos y propiedades (D7).

### 0.2 Hallazgos que precisan el plan (obligatorios)
| # | Hallazgo (verificado en el código) | Decisión |
|---|---|---|
| H1 | `litegraph.js` declara `LiteGraph.VERSION: 0.4`; "0.7.18" es la versión del paquete. `graph.serialize().version` vale `0.4`. | Se ignora `version` del grafo. El esquema propio va en `extra.schema = 1`. |
| H2 | `LGraphNode.configure` copia `inputs`/`outputs` (con `link` y `links`) del JSON; `graph.links` por sí solo no reconstruye las conexiones. | `sanitize_graph` **regenera** `inputs`/`outputs` desde `NODE_TYPES` y los enlaces. El cliente puede enviar nodos sin ellos. |
| H3 | `LGraphNode.serialize` solo guarda `title` si difiere del título de la clase. | El servidor ignora `title`. El título KSVR/KSVC se fija al registrar la clase según la tarea. |
| H4 | `blueprints/model.py::manual` no valida rangos de `C`, `gamma`, `coef0`, `degree`, `epsilon` (solo `float()`/`int()`). | El plan dice "validaciones reales"; para estos 5 parámetros no existen. El arquitecto fija los rangos de la tabla 4.3 (más estrictos que el formulario). |
| H5 | `SCALERS` de `model.py` (búsqueda) excluye `none`; `SCALER_NAMES` de `ml/prepare.py` lo incluye. | `escalador=none` + `busqueda` → error de validación (tabla 5.5). |
| H6 | `deploy.kriging` recorta (`max/min`) `nlags` y `block_size` sin rechazar; `model.search` recorta `n_iter` y `cv`. | El grafo **rechaza** fuera de rango (mensajes en 5.5). Los blueprints no cambian. |
| H7 | `run_preparation` solo exige `0 < test_size < 1`; el rango 0,05–0,5 sale del HTML de la Fase 3. | El grafo usa 0,05–0,5. |
| H8 | `train_manual` marca `status="error"` y relanza; tras `rollback` el `ModelRun` desaparece. | El runner hace `rollback`, marca el paso `error` y conserva lo ya confirmado (CA6). |
| H9 | `common.js::apiFetch` lanza `Error(msg)` sin estado ni cuerpo; `pollJob` no ofrece callback por tick. | Cambios compatibles en `common.js` (sección 7.7): `err.status`, `err.data` y `pollJob(..., onTick)`. |
| H10 | `LGraphCanvas.DEFAULT_BACKGROUND_IMAGE` es un `data:` URI. | Sin peticiones extra ni `console.error` por fondo. |
| H11 | `isValidConnection` divide tipos con coma y acepta si hay intersección. | El tipo de entrada `"modelo,modelos"` acepta las salidas `modelo` y `modelos`. |
| H12 | `Project` no tiene borrado físico (solo archivar). | `PipelineGraph.last_job_id` es entero **sin FK**; `project_id` sí lleva FK y relación `cascade`. |

---

## 1. Contratos de la capa de puntos

### 1.1 `app/services/map_style.py` (NUEVO)
```python
"""Estilo de puntos de los mapas: fuente única de formas, límites, valores por defecto y validación."""
from __future__ import annotations
import json, math, re
from typing import Any

POINT_SHAPES = ("circle", "square", "triangle", "diamond", "star", "cross", "pin")
SHAPE_LABELS = {"circle": "Círculo", "square": "Cuadrado", "triangle": "Triángulo", "diamond": "Rombo",
                "star": "Estrella", "cross": "Cruz", "pin": "Chincheta"}
POINT_LAYERS = ("samples", "grid", "eval", "predictions")
STYLE_KEYS = ("shape", "size", "opacity", "stroke", "color")
SIZE_MIN, SIZE_MAX = 4, 40
OPACITY_MIN, OPACITY_MAX = 0.2, 1.0
HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
LIMITS = {"size": {"min": SIZE_MIN, "max": SIZE_MAX}, "opacity": {"min": OPACITY_MIN, "max": OPACITY_MAX}}
DEFAULT_POINT_STYLES = {
    "samples":     {"shape": "circle", "size": 12, "opacity": 0.9, "stroke": True,  "color": None},
    "grid":        {"shape": "square", "size": 6,  "opacity": 0.6, "stroke": False, "color": None},
    "eval":        {"shape": "circle", "size": 12, "opacity": 0.9, "stroke": True,  "color": None},
    "predictions": {"shape": "pin",    "size": 22, "opacity": 1.0, "stroke": True,  "color": None},
}
SHAPE_PATHS = {  # coordenadas -1..1; y crece hacia abajo; ver 1.2 para el ancla
    "circle":   "M 0,-1 C 0.5523,-1 1,-0.5523 1,0 C 1,0.5523 0.5523,1 0,1 C -0.5523,1 -1,0.5523 -1,0 C -1,-0.5523 -0.5523,-1 0,-1 Z",
    "square":   "M -1,-1 L 1,-1 L 1,1 L -1,1 Z",
    "triangle": "M 0,-1 L 1,0.8 L -1,0.8 Z",
    "diamond":  "M 0,-1 L 1,0 L 0,1 L -1,0 Z",
    "star":     "M 0,-1 L 0.2351,-0.3236 L 0.9511,-0.309 L 0.3804,0.1236 L 0.5878,0.809 L 0,0.4 L -0.5878,0.809 L -0.3804,0.1236 L -0.9511,-0.309 L -0.2351,-0.3236 Z",
    "cross":    "M -0.3,-1 L 0.3,-1 L 0.3,-0.3 L 1,-0.3 L 1,0.3 L 0.3,0.3 L 0.3,1 L -0.3,1 L -0.3,0.3 L -1,0.3 L -1,-0.3 L -0.3,-0.3 Z",
    "pin":      "M 0,1 C -0.35,0.45 -0.9,0.1 -0.9,-0.4 C -0.9,-0.8 -0.5,-1 0,-1 C 0.5,-1 0.9,-0.8 0.9,-0.4 C 0.9,0.1 0.35,0.45 0,1 Z",
}
```
Funciones (firmas y reglas exactas):
* `default_style(layer: str) -> dict`: copia de `DEFAULT_POINT_STYLES[layer]`; capa desconocida → `ValueError("Capa de puntos desconocida: {layer}")`.
* `validate_point_style(value: Any) -> dict`: valida un estilo **parcial** y devuelve solo las claves recibidas, normalizadas. Reglas, en este orden:
  1. no es `dict` → `ValueError("El estilo de puntos debe ser un objeto")`.
  2. clave fuera de `STYLE_KEYS` → `ValueError("Propiedad de estilo desconocida: {clave}")`.
  3. `shape` no está en `POINT_SHAPES` → `ValueError("Forma no válida: {valor}. Use: circle, square, triangle, diamond, star, cross, pin")`.
  4. `size`: número (no `bool`) finito, entero (`12.0` vale), 4–40; devuelve `int`. Si no → `ValueError("El tamaño debe ser un entero entre 4 y 40")`.
  5. `opacity`: número (no `bool`) finito; `round(v, 2)` entre 0,2 y 1,0 → `float`. Si no → `ValueError("La opacidad debe estar entre 0,2 y 1")`.
  6. `stroke`: debe ser `bool` → si no `ValueError("El borde debe ser verdadero o falso")`.
  7. `color`: `None` o `str` que cumple `HEX_RE`; se devuelve en MAYÚSCULAS. Si no → `ValueError("El color debe ser #RRGGBB o nulo")`.
* `merge_style(layer: str, partial: Any = None) -> dict`: `default_style(layer)` actualizado con `validate_point_style(partial)`; `partial is None` → solo el defecto. Devuelve SIEMPRE las 5 claves.
* `dump_style(style: dict) -> str`: `json.dumps(style, ensure_ascii=False, sort_keys=True)`.
* `style_from_json(layer: str, text: str | None) -> dict`: tolerante. `None`, vacío, JSON inválido o `ValueError` → `default_style(layer)`; si no, `merge_style(layer, json.loads(text))`.
* `client_config() -> dict`: `{"defaults": DEFAULT_POINT_STYLES (copia), "shapes": list(POINT_SHAPES), "limits": LIMITS (copia), "labels": SHAPE_LABELS, "paths": SHAPE_PATHS}`. `labels` y `paths` son adiciones a D3 (las usa la macro).

`app/__init__.py::inject_globals` añade `"MAP_STYLE": client_config()`.

### 1.2 `maps.js`: `Maps.SHAPES`, `Maps.iconFor`, `Maps.addPoints`, `PointLayer`
`Maps.SHAPES` es un literal **una entrada por línea** con exactamente las 7 cadenas de `SHAPE_PATHS` (la prueba `test_maps_js_shapes_match_server` las extrae con la regex `^\s+(\w+): "(M[^"]+)",?$` y las compara):
```js
  const SHAPES = {
    circle: "M 0,-1 C 0.5523,-1 1,-0.5523 1,0 C 1,0.5523 0.5523,1 0,1 C -0.5523,1 -1,0.5523 -1,0 C -1,-0.5523 -0.5523,-1 0,-1 Z",
    square: "M -1,-1 L 1,-1 L 1,1 L -1,1 Z",
    triangle: "M 0,-1 L 1,0.8 L -1,0.8 Z",
    diamond: "M 0,-1 L 1,0 L 0,1 L -1,0 Z",
    star: "M 0,-1 L 0.2351,-0.3236 L 0.9511,-0.309 L 0.3804,0.1236 L 0.5878,0.809 L 0,0.4 L -0.5878,0.809 L -0.3804,0.1236 L -0.9511,-0.309 L -0.2351,-0.3236 Z",
    cross: "M -0.3,-1 L 0.3,-1 L 0.3,-0.3 L 1,-0.3 L 1,0.3 L 0.3,0.3 L 0.3,1 L -0.3,1 L -0.3,0.3 L -1,0.3 L -1,-0.3 L -0.3,-0.3 Z",
    pin: "M 0,1 C -0.35,0.45 -0.9,0.1 -0.9,-0.4 C -0.9,-0.8 -0.5,-1 0,-1 C 0.5,-1 0.9,-0.8 0.9,-0.4 C 0.9,0.1 0.35,0.45 0,1 Z",
  };
```
Formas: círculo (Béziers, kappa 0,5523); cuadrado de lado 2; triángulo con vértice arriba; rombo; estrella de 5 puntas (radio exterior 1, interior 0,4); cruz con brazos de ancho 0,6; chincheta tipo gota con **la punta en (0, 1)**.

`Maps.iconFor(style, color) -> google.maps.Symbol` (literal):
```js
{ path: (shape === "circle" && google.maps.SymbolPath) ? google.maps.SymbolPath.CIRCLE : SHAPES[shape],
  anchor: new google.maps.Point(0, shape === "pin" ? 1 : 0),   // unidades del trazado; la punta de la chincheta queda sobre la coordenada
  scale: size / 2,                                              // el trazado mide 2 => diámetro = size px
  fillColor: style.color || color || "#0098CD", fillOpacity: opacity,
  strokeColor: "#FFFFFF", strokeOpacity: stroke ? 1 : 0, strokeWeight: stroke ? (size >= 20 ? 2 : 1) : 0 }
```
Normalización interna: forma desconocida → `circle`; `size` redondeado y acotado 4–40; `opacity` acotada 0,2–1. (Con esto D3 se cumple: `samples` 1 px, `predictions` 2 px.) Nota: D1 dice anchor (0,0) para todas; se refina solo para `pin`.

`Maps.addPoints(map, points, opts) -> PointLayer`
* `points`: `[{lat, lng, v?, color?}]`. `opts`: `{legend: Array|null, style: object (completo; si falta, `{shape:"circle",size:12,opacity:0.9,stroke:true,color:null}`), infoFn: (p) => html|null, layer: string (se guarda en `layer.name`), max: number (por defecto 5000; recorta `points.slice(0, max)`)}`.
* Color de cada punto: `p.color || Maps.colorFor(opts.legend, p.v)`; el color fijo `style.color` manda en `iconFor`.
* Cada marcador: `new google.maps.Marker({map, position:{lat,lng}, icon: iconFor(style, color), optimized: true, clickable: !!infoFn})`. Un único `InfoWindow` por capa; al clic: `info.setContent(infoFn(p)); info.setPosition({lat,lng}); info.open(map)`.
* Devuelve `PointLayer` con:
  * `setStyle(partial)`: `style = Object.assign({}, style, partial)`; recorre los marcadores con `marker.setIcon(...)` reutilizando un objeto icono por color (caché por cadena de color). Devuelve la capa. Meta: < 300 ms con 500 puntos.
  * `getStyle()`: copia del estilo vigente.
  * `setVisible(bool)`: `marker.setMap(bool ? map : null)` en todos; si `false`, cierra el InfoWindow.
  * `clear()`: `setMap(null)` a todos, vacía listas, cierra el InfoWindow; después `count()` es 0 y los demás métodos no hacen nada.
  * `count()`: número de marcadores.
  * `name`: nombre de la capa.
* Compatibilidad: `Maps.addPointCircles(map, points, legend, radius, infoFn)` queda como envoltorio **deprecado**: `return addPoints(map, points, {legend, infoFn, style: {shape:"circle", size:12, opacity:0.9, stroke:true, color:null}})` (ignora `radius`). `Maps.clearCircles(x)`: si `x.clear` es función la llama; si es array hace `setMap(null)` a cada elemento.
* Exportar además: `Maps.SHAPES`, `Maps.iconFor`, `Maps.addPoints`.

### 1.3 `app/static/js/point_style.js` (NUEVO, `window.PointStyle`)
Se carga en `base.html` justo después de `map_tools.js`. NO se carga en la página pública.
* Clave de almacenamiento: `"landsat.mapStyle.v1.u" + userId` con `userId = window.APP.userId` (si es `null`, `"anon"`). Valor: JSON `{ "<capa>": {estilo parcial saneado} }`.
* `PointStyle.defaults(layer)`: copia de `window.APP.mapStyle.defaults[layer]`; si no existe, el estilo genérico de 1.2.
* `PointStyle.sanitize(layer, raw)`: aplica las mismas reglas que el servidor (1.1) descartando en silencio claves inválidas; devuelve un estilo **completo** (defecto + válidas).
* `PointStyle.get(layer)`: lee `localStorage` dentro de `try/catch`; JSON corrupto, no-objeto o error de acceso → `defaults(layer)`. Devuelve estilo completo.
* `PointStyle.set(layer, partial)`: `merged = sanitize(layer, Object.assign({}, get(layer), partial))`; guarda (con `try/catch`); dispara `document.dispatchEvent(new CustomEvent("pointstyle:change", {detail:{layer, style: merged}}))`; devuelve `merged`.
* `PointStyle.reset(layer)`: borra la entrada de la capa; dispara el mismo evento con el defecto; devuelve el defecto.
* `PointStyle.bind(mapId, getLayer)`: `getLayer(name)` devuelve un objeto con `setStyle(partial)` y `getStyle()` o `null`. Busca `[data-point-style][data-map="<mapId>"]` y:
  1. al abrir y al cambiar `[data-ps=layer]` rellena los controles con `get(capa)`;
  2. `input`/`change` de `[data-ps=size]`, `[data-ps=opacity]`, `[data-ps=stroke]`, `[data-ps=colormode]`, `[data-ps=color]` y clic en `[data-ps-shape]` → `partial` → `PointStyle.set(capa, partial)` y `getLayer(capa)?.setStyle(partial)`;
  3. `colormode=value` ⇒ `color: null`; `colormode=fixed` ⇒ `color` = valor del `<input type=color>`;
  4. `[data-ps=reset]` → `PointStyle.reset(capa)` + `setStyle(estilo completo)` + refresca controles;
  5. actualiza `<output data-ps-out=size|opacity>` (opacidad con coma decimal, 2 decimales);
  6. el botón de la forma activa lleva `aria-checked="true"` y clase `active`.
* `PointStyle.apply(layer, pointLayer)`: `pointLayer.setStyle(get(layer))`. Las páginas la llaman tras crear cada capa.

### 1.4 Macro `point_style_control(layers, map_id)` en `_macros.html`
`layers`: lista de pares `(clave, etiqueta)`; ejemplo `[("samples","Muestras"),("grid","Malla")]`. Usa el global Jinja `MAP_STYLE`. HTML esperado (los `id` llevan `map_id`):
```html
<div class="dropdown point-style-control d-inline-block" data-point-style data-map="{{ map_id }}">
  <button class="btn btn-sm btn-outline-dark dropdown-toggle" type="button" id="ps-btn-{{ map_id }}"
          data-bs-toggle="dropdown" data-bs-auto-close="outside" aria-expanded="false" aria-label="Estilo de puntos">
    <i class="fa-solid fa-sliders me-1"></i>Estilo de puntos</button>
  <div class="dropdown-menu dropdown-menu-end p-3 point-style-menu" aria-labelledby="ps-btn-{{ map_id }}">
    <div class="mb-2"><label class="form-label small mb-0" for="ps-layer-{{ map_id }}">Capa</label>
      <select class="form-select form-select-sm" id="ps-layer-{{ map_id }}" data-ps="layer">
        {% for key, label in layers %}<option value="{{ key }}">{{ label }}</option>{% endfor %}</select></div>
    <div class="mb-2"><span class="form-label small d-block">Forma</span>
      <div class="point-style-shapes" role="radiogroup" aria-label="Forma del icono">
        {% for s in MAP_STYLE.shapes %}
        <button type="button" class="point-style-shape" role="radio" aria-checked="false" data-ps-shape="{{ s }}"
                title="{{ MAP_STYLE.labels[s] }}" aria-label="{{ MAP_STYLE.labels[s] }}">
          <svg viewBox="-1.2 -1.2 2.4 2.4" width="22" height="22" aria-hidden="true"><path d="{{ MAP_STYLE.paths[s] }}" fill="currentColor"/></svg>
        </button>{% endfor %}
      </div></div>
    <div class="mb-2"><label class="form-label small mb-0" for="ps-size-{{ map_id }}">Tamaño: <output data-ps-out="size">12</output> px</label>
      <input type="range" class="form-range" id="ps-size-{{ map_id }}" data-ps="size" min="{{ MAP_STYLE.limits.size.min }}" max="{{ MAP_STYLE.limits.size.max }}" step="1"></div>
    <div class="mb-2"><label class="form-label small mb-0" for="ps-opacity-{{ map_id }}">Opacidad: <output data-ps-out="opacity">0,90</output></label>
      <input type="range" class="form-range" id="ps-opacity-{{ map_id }}" data-ps="opacity" min="0.2" max="1" step="0.05"></div>
    <div class="form-check form-switch mb-2"><input class="form-check-input" type="checkbox" role="switch" id="ps-stroke-{{ map_id }}" data-ps="stroke">
      <label class="form-check-label small" for="ps-stroke-{{ map_id }}">Borde blanco</label></div>
    <div class="mb-2"><span class="form-label small d-block">Color</span>
      <div class="form-check form-check-inline"><input class="form-check-input" type="radio" name="ps-colormode-{{ map_id }}" id="ps-cv-{{ map_id }}" value="value" data-ps="colormode"><label class="form-check-label small" for="ps-cv-{{ map_id }}">Por valor</label></div>
      <div class="form-check form-check-inline"><input class="form-check-input" type="radio" name="ps-colormode-{{ map_id }}" id="ps-cf-{{ map_id }}" value="fixed" data-ps="colormode"><label class="form-check-label small" for="ps-cf-{{ map_id }}">Fijo</label></div>
      <input type="color" class="form-control form-control-color d-inline-block align-middle" data-ps="color" value="#0098CD" aria-label="Color fijo"></div>
    <button type="button" class="btn btn-sm btn-outline-secondary w-100" data-ps="reset"><i class="fa-solid fa-rotate-left me-1"></i>Restablecer</button>
  </div>
</div>
```
CSS (`app.css`, bloque `.point-style-*`): `.point-style-menu{min-width:300px}`, `.point-style-shapes{display:flex;gap:.25rem;flex-wrap:wrap}`, `.point-style-shape{width:34px;height:34px;display:inline-flex;align-items:center;justify-content:center;border:1px solid var(--line);border-radius:6px;background:#fff;color:#121212}`, `.point-style-shape.active{background:#0098CD;color:#fff;border-color:#0098CD}`. Iconos FA usados: `fa-sliders`, `fa-rotate-left` (existen en 6.5.2).

---

## 2. Sitios que pintan puntos y migración

| # | Sitio | Hoy | Migración |
|---|---|---|---|
| 1 | `maps.js` `addPointCircles` (L72–93), `clearCircles` (L95–97), export L170+ | `google.maps.Circle` de 600 m | Añadir `SHAPES`, `iconFor`, `addPoints`; `addPointCircles`/`clearCircles` pasan a envoltorios (1.2). Exportar `SHAPES`, `iconFor`, `addPoints`. |
| 2 | `page_datos.js` L8–9 `sampleCircles`, `gridCircles` | listas de círculos | Renombrar a `sampleLayer`, `gridLayer` (`null` o `PointLayer`). |
| 3 | `page_datos.js` `clearLayer` (L230–233) | `list.forEach(setMap(null))` | `function clearLayer(layer){ if (layer) layer.clear(); return null; }`. |
| 4 | `page_datos.js` `drawPoints(data, target)` (L235–240) | `Maps.addPointCircles(map, data.points, data.legend, 600, infoFn)` | `drawPoints(data, layerName)`: `const l = Maps.addPoints(map, data.points, {legend: data.legend, infoFn, style: PointStyle.get(layerName), layer: layerName}); return l;` |
| 5 | `page_datos.js` `loadSamples` (L256–268) | `sampleCircles = drawPoints(d)` | `sampleLayer = drawPoints(d, "samples")`; vaciar con `clearLayer`. |
| 6 | `page_datos.js` `loadGridPoints` (L270–277) | `max=5000` | `max=2000` (submuestra de malla, D5) y `gridLayer = drawPoints(d, "grid")`. |
| 7 | `page_datos.js` `initMap` (L242) | — | Tras `Maps.init`, `PointStyle.bind("map-data", function(n){ return n === "samples" ? sampleLayer : gridLayer; })`. |
| 8 | `templates/data/fase2_datos.html` L2 y L154–159 | filas de casillas | Importar `point_style_control`; dentro del `div.d-flex` de las casillas (L154) añadir `{{ point_style_control([("samples","Muestras"),("grid","Malla")], "map-data") }}`. |
| 9 | `page_evaluacion.js` L6 `let circles = []`; L136 `circles.forEach(...)`; L144 `Maps.addPointCircles(...)` (`drawPredMap`, L122) | círculos | `let evalLayer = null;` limpiar con `if (evalLayer) evalLayer.clear();` y `evalLayer = Maps.addPoints(map, d.points, {legend: d.legend, infoFn: info, style: PointStyle.get("eval"), layer: "eval"})`. Una sola vez, al crear el mapa: `PointStyle.bind("map-eval", function(){ return evalLayer; })`. |
| 10 | `templates/evaluation/fase5_evaluacion.html` L2 y L83–84 | `map_box('map-eval', 480)` | Importar la macro y colocar antes de `map_box`: `<div class="d-flex justify-content-end mb-2">{{ point_style_control([("eval","Predicción en las muestras")], "map-eval") }}</div>`. |
| 11 | `map_tools.js::placeMarker` (L64–73) | `Marker` con `SymbolPath.CIRCLE`, `scale: 8` | `icon: Maps.iconFor(state.pointStyle, color)`; guardar `m.__color = color`. |
| 12 | `map_tools.js` `state` (L5–8) y `init` (L294) | — | Añadir `pointStyle` al estado; `init(opts)` lo toma de `opts.pointStyle`, o `window.PUBLIC.pointStyle`, o `PointStyle.get("predictions")`, o el genérico. Añadir `setPointStyle(partial)` y `layerAdapter` (ver abajo). |
| 13 | `map_tools.js` clic en modo predecir (L316) y `submitPoint` (L199), `runBatch` (L257) | usan `placeMarker` | Sin cambios de llamada: heredan el estilo. |
| 14 | `page_despliegue.js` `initMap` (L95–110) y `publish` (L126–137) | — | Tras `MapTools.init`, `PointStyle.bind("map-deploy", function(){ return MapTools.layerAdapter; })`. En `publish` el cuerpo añade `point_style: PointStyle.get("predictions")`. |
| 15 | `templates/deploy/fase6_despliegue.html` L2 y bloque `btn-group` (L44–47) | modos Consultar/Predecir | Importar la macro y añadir tras el `btn-group` `{{ point_style_control([("predictions","Marcadores de predicción")], "map-deploy") }}`. En la columna "Publicación" de cada fila publicada añadir `<button class="btn btn-sm btn-outline-dark ms-1" data-point-style-publish="{{ d.id }}" title="Aplicar el estilo actual al mapa público">Actualizar estilo público</button>`; `page_despliegue.js` lo enlaza a `POST …/point-style` con `{point_style: PointStyle.get("predictions")}`. |
| 16 | `page_public.js` L33–36 | `MapTools.init({...})` | Añadir `pointStyle: cfg.pointStyle`. `public/map.html`: `pointStyle: {{ dep.point_style|tojson }}` en `window.PUBLIC`. Sin control de estilo (el mapa público hereda). |
| 17 | `base.html` | — | `window.APP` gana `userId` y `mapStyle` (6.6); cargar `point_style.js`; enlace de navegación (7.1). |

`MapTools.layerAdapter = { setStyle(partial){ MapTools.setPointStyle(partial); }, getStyle(){ return Object.assign({}, state.pointStyle); } }`. `setPointStyle(partial)` hace `state.pointStyle = Object.assign({}, state.pointStyle, partial)` y recorre `state.markers` con `m.setIcon(Maps.iconFor(state.pointStyle, m.__color))`.

Prueba estática (8): ningún fichero de `app/static/js/*.js` contiene `google.maps.Circle`.

---

## 3. Modelo, esquema, trabajos y constantes compartidas

### 3.1 `Deployment.point_style_json`
`models.py`, clase `Deployment`, tras `allow_public_predict`:
```python
point_style_json = db.Column(db.Text, nullable=True)

@property
def point_style(self) -> dict:
    from .services.map_style import style_from_json
    return style_from_json("predictions", self.point_style_json)
```
`schema.py`: añadir a `MIGRATIONS["deployment"]` la tupla `("point_style_json", "TEXT")`.

### 3.2 `PipelineGraph`
`models.py` (tras `AuditLog`):
```python
class PipelineGraph(db.Model):
    __tablename__ = "pipeline_graph"
    __table_args__ = (db.UniqueConstraint("project_id", "task_type", name="uq_pipeline_graph_project_task"),)
    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    task_type = db.Column(db.String(14), nullable=False)
    graph_json = db.Column(db.Text, nullable=False, default="{}")
    version = db.Column(db.Integer, nullable=False, default=1)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)
    updated_by = db.Column(db.String(255))
    last_job_id = db.Column(db.Integer, nullable=True)      # sin FK (H12)

    @property
    def graph(self) -> dict:
        return json.loads(self.graph_json or "{}")
```
En `Project`: `pipeline_graphs = db.relationship("PipelineGraph", lazy="dynamic", cascade="all, delete-orphan")`. La tabla se crea con `db.create_all()` (ya invocado por `create_app` y `ensure_schema`); no va en `MIGRATIONS`.

### 3.3 `JobStore.set_result`
En `jobs/store.py`, método de `JobStore`:
```python
def set_result(self, job_id: int, result: dict) -> None:
    """Guarda result_json sin cambiar el estado (progreso parcial de un trabajo en curso)."""
    import json
    self.update(job_id, result_json=json.dumps(result or {}, ensure_ascii=False, default=str))
```
`finish()` no cambia y sobrescribe `result_json` al terminar.

### 3.4 Módulo compartido `app/options.py` (NUEVO)
Contiene lo que hoy está disperso en `blueprints/model.py`, `deploy.py`, `prep.py`:
```python
"""Opciones y rangos compartidos por blueprints y servicios (fuente única del catálogo del pipeline)."""
from __future__ import annotations
from .constants import TASK_CLF
from .ml.discretize import MAX_CLASSES, MIN_CLASSES, STRATEGIES as DISCRETIZE_KEYS
from .ml.estimators import PARAM_USAGE
from .ml.prepare import NULL_STRATEGIES, OUTLIER_STRATEGIES, SCALER_NAMES
from .ml.search import DEFAULT_CLF_GRIDS, DEFAULT_GRIDS, SCORINGS_CLF

SCALERS = ["standard", "minmax", "normalizer"]                       # escaladores de modelado/búsqueda
SCORING_LABELS = {"accuracy": "Accuracy", "balanced_accuracy": "Accuracy balanceada", "f1_macro": "F1 macro"}
DISCRETIZE_STRATEGIES = [("equal", "Rangos iguales (targeter)"), ("kmeans", "K-means"),
                         ("quantile", "Cuantiles"), ("uniform", "Uniforme")]
VARIOGRAMS = ("spherical", "exponential", "gaussian", "linear")
KRIGING_SOURCES = ("predicted", "original")
RANGES = {"test_size": (0.05, 0.5), "n_classes": (MIN_CLASSES, MAX_CLASSES), "n_iter": (1, 100), "cv": (2, 10),
          "nlags": (5, 1000), "block_size": (500, 50_000), "opacity": (0.1, 1.0)}
DEFAULT_RANDOM_STATE = 2025

def grids_for(task: str) -> dict:
    return DEFAULT_CLF_GRIDS if task == TASK_CLF else DEFAULT_GRIDS

def parse_gamma(value):
    if isinstance(value, str) and value.strip() in ("auto", "scale"):
        return value.strip()
    return float(value)
```
Reexportación (sin cambiar comportamiento ni nombres públicos):
* `blueprints/model.py`: borrar las definiciones locales de `SCALERS`, `SCORING_LABELS`, `_grids`, `_parse_gamma` y poner `from ..options import SCALERS, SCORING_LABELS, grids_for as _grids, parse_gamma as _parse_gamma`. Conservar `from ..ml.search import ... SCORINGS_CLF` donde se usa.
* `blueprints/deploy.py`: borrar `VARIOGRAMS = (...)`; `from ..options import VARIOGRAMS`.
* `blueprints/prep.py`: la lista `strategies=[...]` de `page()` pasa a `strategies=DISCRETIZE_STRATEGIES` (`from ..options import DISCRETIZE_STRATEGIES`).
* `app/services/__init__.py` no cambia. Los servicios nuevos importan de `..options`, nunca de `..blueprints`.
Prueba: `test_options.py::test_blueprints_reexport_same_objects` (identidad `model.SCALERS is options.SCALERS`, `deploy.VARIOGRAMS is options.VARIOGRAMS`).

### 3.5 Registro y constantes
* `blueprints/__init__.py`: importar `from .pipeline import bp as pipeline_bp` y añadirlo a la tupla (tras `deploy_bp`, antes de `api_bp`).
* `Config.APP_VERSION` **no se cambia** (`"3.0.0"`): `tests/test_assets.py` L63 exige el literal `?v=3.0.0`.
* `app/__init__.py::_register_errors`: sin cambios.

---

## 4. Esquema JSON del grafo LiteGraph admitido

### 4.1 Formato serializado (LiteGraph, `graph.serialize()`)
```json
{"last_node_id": 7, "last_link_id": 6, "version": 0.4, "config": {}, "groups": [], "extra": {"schema": 1},
 "nodes": [{"id": 1, "type": "landsat/fuente", "pos": [40, 60], "size": [240, 84], "flags": {}, "order": 0, "mode": 0,
            "inputs": [], "outputs": [{"name": "datos", "type": "datos", "links": [1]}],
            "properties": {}}],
 "links": [[1, 1, 0, 2, 0, "datos"]]}
```
* `links` es una lista de listas `[id, origin_id, origin_slot, target_id, target_slot, type]` (`LLink.serialize`). En tiempo de ejecución `graph.links` es un **objeto**; el cliente NUNCA lo lee, siempre envía `graph.serialize()` (con `data.extra = {schema: 1}`).
* El servidor lee solo: `nodes[i].id`, `.type`, `.pos`, `.properties` y `links[j]` (6 elementos). Todo lo demás (`inputs`, `outputs`, `flags`, `order`, `mode`, `size`, `title`, colores, `groups`, `config`) se descarta y `inputs`/`outputs` se regeneran (H2).
* `type` de nodo: `"landsat/<clave>"`. `type` de enlace: se reescribe con el tipo de la entrada destino.

### 4.2 Tipos de slot y compatibilidad
Tipos: `datos`, `particion`, `modelo`, `modelos`, `seleccionado`. Dos tipos son compatibles si el conjunto de sus partes (separadas por coma, en minúsculas) tiene intersección (misma regla que `LiteGraph.isValidConnection`, H11). Función servidor `slots_compatible(a, b) -> bool`.

### 4.3 Catálogo de los 11 tipos (`NODE_TYPES`, rango = posición en la cadena)
Entradas/salidas: `nombre:tipo`. Cada propiedad: tipo, defecto, rango/valores y **fuente de la validación**.

| Clave (rango) | Título | Entradas → Salidas | Propiedades |
|---|---|---|---|
| `fuente` (0) | Fuente de datos | — → `datos:datos` | ninguna editable (muestra el dataset activo) |
| `variables` (1) | Selección de variables | `datos:datos` → `datos:datos` | `feature_cols` list[str], defecto = `mapping.feature_cols`; ⊆ mapeo y no vacío (`prep.run_preparation` usa `payload.feature_cols or mapping.feature_cols`; `ml.prepare._validate`: "Seleccione al menos una variable predictora.") |
| `nulos` (2) | Valores nulos | datos → datos | `null_strategy` enum `NULL_STRATEGIES` = drop/mean/median, defecto `drop` (`run_preparation`, `ml/prepare.py` L17) |
| `atipicos` (3) | Atípicos | datos → datos | `outlier_strategy` enum `OUTLIER_STRATEGIES` = none/iqr/zscore, defecto `none` |
| `escalador` (4) | Escalador | datos → datos | `scaler_name` enum `SCALER_NAMES` = none/standard/minmax/normalizer, defecto `minmax` (Fase 3 preselecciona `minmax`) |
| `discretizador` (5) | Discretizador | datos → datos | `n_classes` int 2–10 defecto 4 (`prep/_discretize.html` min/max; `ml.discretize.MIN/MAX_CLASSES`); `discretize_strategy` enum equal/kmeans/quantile/uniform defecto `equal` |
| `particion` (6) | Partición | `datos:datos` → `particion:particion` | `test_size` float 0,05–0,5 defecto 0,2 (Fase 3: `min=0.05 max=0.5`, H7); `random_state` int 0–2 147 483 647 defecto 2025; `stratify` bool defecto `false` (solo clasificación; en regresión se ignora y se compila `false`) |
| `estimador` (7) | `KSVR` (regresión) / `KSVC` (clasificación) | `particion:particion` → `modelo:modelo` | `kernel` enum `grids_for(task)` (`model.manual`: "Kernel no disponible para este tipo de tarea"); `C` float >0 y ≤1e9; `gamma` float >0 y ≤1e9 o `"auto"`/`"scale"`; `coef0` float −1e6…1e6; `degree` int 1–10; `epsilon` float 0…1e6 (solo regresión; `manual()` lo ignora en clf); `class_weight` `""`/`"balanced"` (solo clasificación). Defectos regresión: kernel `triangle`, C 7742.64, gamma 78.476, coef0 0, degree 2, epsilon 0.1; clasificación: kernel `rbf`, C 10, gamma 0.6158, coef0 0, degree 2, class_weight `""` (valores de `fase4_modelado.html`). Rangos de C…epsilon: decisión del arquitecto (H4). Solo se validan y compilan los que aplican: `C` siempre; `gamma`/`coef0`/`degree` si están en `PARAM_USAGE[kernel]`; `epsilon` solo regresión; `class_weight` solo clasificación |
| `busqueda` (7) | Búsqueda aleatoria | `particion:particion` → `modelos:modelos` | `kernels` list[str] ⊆ `grids_for(task)` defecto regresión `["rbf"]` / clasificación `["rbf","radial_basic"]`; `scalers` list[str] ⊆ `SCALERS` defecto `["minmax"]`; `n_iter` int 1–100 defecto 10; `cv` int 2–10 defecto 5; `scoring` enum (regresión solo `r2`; clasificación `SCORINGS_CLF`) defecto regresión `r2` / clasificación `balanced_accuracy`; `class_weight` `""`/`"balanced"` (solo clasificación) |
| `evaluacion` (8) | Evaluación y selección | `modelo:modelo,modelos` → `seleccionado:seleccionado` | `criterion` enum: regresión `r2`/`rmse`/`cv_mean`, clasificación `accuracy`/`balanced_accuracy`/`f1_macro`/`cv_mean`; defecto `r2` / `balanced_accuracy`; `select` bool defecto `true` |
| `kriging` (9) | Kriging y despliegue | `seleccionado:seleccionado` → — | `sources` list ⊆ `KRIGING_SOURCES` defecto `["predicted"]`; `variogram_model` enum `VARIOGRAMS` defecto `spherical`; `nlags` int 5–1000 defecto 450; `block_size` int 500–50 000 defecto 5000; `opacity` float 0,1–1 defecto 0,6 (`deploy.kriging`, `_check_opacity`, `DEFAULT_OPACITY`) |

Reglas generales: máximo **un** nodo por tipo (todos `clonable = false`); `fuente` no tiene entradas; `kriging` no tiene salidas; el orden canónico es el de la columna "rango"; los opcionales son `nulos`, `atipicos`, `escalador`, `evaluacion`, `kriging` (y `discretizador` en regresión está **prohibido**, en clasificación es obligatorio). Valores por defecto de opcionales ausentes: `null_strategy="drop"`, `outlier_strategy="none"`, `scaler_name="none"`.

### 4.4 Cómo se leen
Pseudocódigo exacto (en `sanitize_graph`):
```
nodes = {n["id"]: n for n in graph["nodes"]}           # ids enteros >= 1, únicos
props = nodes[i]["properties"]                         # dict; solo claves de NODE_TYPES[tipo]["props"]
for link in graph["links"]:                            # [id, origin_id, origin_slot, target_id, target_slot, type]
    id, o, os, t, ts = link[:5]
    válido si: o != t, o y t existen, 0 <= os < len(salidas[o]), 0 <= ts < len(entradas[t]),
               slots_compatible(salidas[o][os].type, entradas[t][ts].type), la entrada (t, ts) sin otro enlace, id único
```
Coerción de propiedades (sin validar rangos; los rangos son errores de `compile_graph`): `int` acepta `int` o `float` entero (no `bool`); `float` acepta `int`/`float` finito (no `bool`); `bool` solo `bool`; `str` ≤ 80 caracteres; `list[str]` ≤ 200 elementos de ≤ 80 caracteres; `gamma` acepta número o `str` ≤ 10. Valor de tipo incorrecto → se restaura el defecto y se emite un aviso (`level:"warning"`).

---

## 5. `PipelineSpec`, `steps`, servicios y errores

### 5.1 `app/services/pipeline_graph.py` (NUEVO): firmas
```python
TYPE_PREFIX = "landsat/"
MAX_NODES = 30
MAX_BYTES = 256 * 1024
NODE_TYPES: dict[str, dict]      # clave -> {"title", "rank", "inputs": [(name, type)], "outputs": [(name, type)], "props": {name: PropSpec}}
CHAIN_ORDER = ("fuente","variables","nulos","atipicos","escalador","discretizador","particion","estimador","busqueda","evaluacion","kriging")

def slots_compatible(a: str, b: str) -> bool
def build_context(session, project) -> dict
def catalog(task: str, ctx: dict | None = None) -> dict
def sanitize_graph(raw: Any) -> tuple[dict, list[dict]]
def compile_graph(raw: Any, task: str, ctx: dict) -> dict
def build_chain_graph(task: str, nodes: list[tuple[str, dict]]) -> dict
def graph_from_state(session, project) -> tuple[dict, str, list[str]]
def pick_best(runs: list, criterion: str, task: str)          # -> ModelRun | None
```
* `build_context(session, project) -> dict`: `{"task", "dataset_ok": bool (dataset activo con `mapping.confirmed` y `target_col`), "dataset_id", "dataset_name", "features": mapping.feature_cols o [], "target", "has_shape": bool (Shape activo), "has_grid": bool (Grid activo), "units"}`. Usa `services.prep_service.active_dataset`.
* `sanitize_graph(raw) -> (grafo_saneado, issues)`: lanza `ValueError("El grafo debe ser un objeto JSON")` si `raw` no es `dict`, y `ValueError("El grafo tiene más de 30 nodos")` si `len(nodes) > 30`; lo demás se sanea sin lanzar. `issues = [{"node_id": int|None, "field": str|None, "message": str, "level": "error"|"warning"}]`. Se descartan: nodos con tipo fuera de lista blanca (issue `error`, mensaje `Tipo de nodo no permitido: «{type}»`, `node_id` = id del nodo), nodos con id inválido/duplicado (`warning`), enlaces inválidos (`warning`, `Enlace descartado: …`). Salida:
```json
{"last_node_id": <max id>, "last_link_id": <max id>, "version": 0.4, "config": {}, "groups": [], "extra": {"schema": 1},
 "nodes": [{"id": 2, "type": "landsat/variables", "pos": [320.0, 60.0], "properties": {"feature_cols": ["x","y"]},
            "inputs": [{"name": "datos", "type": "datos", "link": 1}],
            "outputs": [{"name": "datos", "type": "datos", "links": [2]}]}],
 "links": [[1, 1, 0, 2, 0, "datos"], [2, 2, 0, 3, 0, "datos"]]}
```
  `pos`: dos números finitos recortados a ±100 000; si faltan, `[40 + 280*(i % 4), 60 + 200*(i // 4)]`. `properties` solo contiene claves de la lista blanca (las ausentes se rellenan con el defecto de la tarea indicada en `catalog`; como `sanitize_graph` no conoce la tarea, **no rellena** defectos: deja solo lo recibido y válido). Las salidas sin enlaces llevan `"links": null`; las entradas sin enlace `"link": null`.
* `compile_graph(raw, task, ctx) -> dict`: `{"ok": bool, "errors": [{"node_id","field","message"}], "warnings": [str], "spec": PipelineSpec | None, "steps": [...], "order": [node_id,...]}`. Nunca lanza por contenido del grafo: los `ValueError` de `sanitize_graph` se devuelven como un único error `{"node_id": None, "field": None, "message": <mensaje>}`.
* `catalog(task, ctx)`: ver 6.2 (forma exacta).
* `build_chain_graph(task, nodes)`: `nodes = [("fuente", {}), ("variables", {...}), ...]` en orden; crea ids 1..n, enlaces `i→i+1` por slot 0, posiciones en cuadrícula de 4 columnas, y devuelve `sanitize_graph(...)[0]`. Lo usan `graph_from_state` y las pruebas. Aplica los defectos del catálogo a las propiedades omitidas.

### 5.2 Algoritmo de `compile_graph` (en este orden; acumular TODOS los errores)
1. `graph, issues = sanitize_graph(raw)`; los `issues` de nivel `error` pasan a `errors`, los `warning` a `warnings` (solo el mensaje).
2. Conteo por clave. Requeridos: `fuente`, `variables`, `particion`; ausente → error `node_id: None`. Duplicados: error para cada nodo salvo el primero (por id).
3. Estimador: ninguno de `estimador`/`busqueda` → error; ambos → error en el nodo `busqueda`.
4. Tarea: `discretizador` en regresión → error en ese nodo; clasificación sin `discretizador` → error `node_id: None`.
5. **Recorrido de la cadena**: `cur = id de fuente` (si no existe, se omiten 5–6). `chain = [cur]`. Repetir: `targets = [t for cada enlace con origin_id == cur]`; si `len(targets) == 0` terminar; si `> 1` → error en `cur` (fan-out) y terminar; `nxt = targets[0]`; si `nxt in chain` → error de ciclo en `nxt` y terminar; `chain.append(nxt); cur = nxt`.
6. Todo nodo existente fuera de `chain` → error `no conectado` en ese nodo. Luego orden: recorrer `chain` comparando `rank` (con `busqueda`/`estimador` ambos rango 7); si `rank[i] <= rank[i-1]` → error de orden en el nodo `i` y detener esta comprobación. La cadena debe terminar en un nodo de rango ≥ 7 (si no, el error 2/3 ya lo cubre).
7. Rellenar las propiedades ausentes con los defectos de `catalog(task)` y validar las de cada nodo **de la cadena** (5.5) y el contexto: `dataset_ok`, `feature_cols ⊆ ctx["features"]`, kriging (evaluación inmediatamente anterior con `select=true`, `has_shape` y `has_grid`), `cv_mean` con `estimador`, escalador `none` con `busqueda`.
8. Si hay errores: `ok=False`, `spec=None`, `steps=[]` (se devuelve `order` si hubo cadena). Si no: construir `spec` y `steps` (5.3, 5.5).

### 5.3 `PipelineSpec` (dict de tipos simples, picklable: R10)
```
{"task": "regresion"|"clasificacion",
 "prep": {...},                 # payload tal cual lo lee run_preparation
 "model": {"mode": "manual"|"search", ...},
 "evaluation": {"criterion": str, "select": bool} | None,
 "deploy": {"sources": [...], "variogram_model": str, "nlags": int, "block_size": int, "opacity": float} | None,
 "order": [node_id, ...]}       # ids de la cadena
```
* `prep` regresión: `{feature_cols, null_strategy, outlier_strategy, scaler_name, test_size, random_state}`; clasificación añade `n_classes, discretize_strategy, stratify`. Ausentes: 4.3 (opcionales).
* `model` manual: `{"mode":"manual","kernel","scaler_name": <escalador o "none">,"params":{...}}`; `params` = `C` (float) siempre, más `gamma` (float o `"auto"`/`"scale"`), `coef0` (float), `degree` (int) si el kernel los usa (`PARAM_USAGE`), más `epsilon` (float) en regresión o `class_weight: "balanced"` en clasificación solo si es `"balanced"`.
* `model` búsqueda: `{"mode":"search","kernels","scalers","n_iter","cv","scoring": <str|None>,"class_weight": "balanced"|None}`. `scalers` = `[scaler_name]` si hay nodo `escalador`; si no, `busqueda.scalers`. `scoring` es `None` en regresión (igual que `model.search`).

**Ejemplo A: regresión manual con evaluación y kriging**
Grafo (entrada mínima válida; el servidor regenera `inputs`/`outputs`):
```json
{"extra": {"schema": 1},
 "nodes": [
  {"id": 1, "type": "landsat/fuente", "pos": [40, 60], "properties": {}},
  {"id": 2, "type": "landsat/variables", "pos": [320, 60], "properties": {"feature_cols": ["x","y","band1","band2","band3","band4","band5","band6","band7"]}},
  {"id": 3, "type": "landsat/nulos", "pos": [600, 60], "properties": {"null_strategy": "drop"}},
  {"id": 4, "type": "landsat/atipicos", "pos": [880, 60], "properties": {"outlier_strategy": "none"}},
  {"id": 5, "type": "landsat/escalador", "pos": [40, 260], "properties": {"scaler_name": "minmax"}},
  {"id": 6, "type": "landsat/particion", "pos": [320, 260], "properties": {"test_size": 0.2, "random_state": 2025, "stratify": false}},
  {"id": 7, "type": "landsat/estimador", "pos": [600, 260], "properties": {"kernel": "rbf", "C": 10, "gamma": 0.6158, "coef0": 0, "degree": 2, "epsilon": 0.1}},
  {"id": 8, "type": "landsat/evaluacion", "pos": [880, 260], "properties": {"criterion": "r2", "select": true}},
  {"id": 9, "type": "landsat/kriging", "pos": [40, 460], "properties": {"sources": ["predicted"], "variogram_model": "spherical", "nlags": 450, "block_size": 5000, "opacity": 0.6}}],
 "links": [[1,1,0,2,0,"datos"],[2,2,0,3,0,"datos"],[3,3,0,4,0,"datos"],[4,4,0,5,0,"datos"],[5,5,0,6,0,"datos"],
           [6,6,0,7,0,"particion"],[7,7,0,8,0,"modelo,modelos"],[8,8,0,9,0,"seleccionado"]]}
```
`spec`:
```json
{"task": "regresion",
 "prep": {"feature_cols": ["x","y","band1","band2","band3","band4","band5","band6","band7"], "null_strategy": "drop",
          "outlier_strategy": "none", "scaler_name": "minmax", "test_size": 0.2, "random_state": 2025},
 "model": {"mode": "manual", "kernel": "rbf", "scaler_name": "minmax", "params": {"C": 10.0, "gamma": 0.6158, "epsilon": 0.1}},
 "evaluation": {"criterion": "r2", "select": true},
 "deploy": {"sources": ["predicted"], "variogram_model": "spherical", "nlags": 450, "block_size": 5000, "opacity": 0.6},
 "order": [1,2,3,4,5,6,7,8,9]}
```
(`rbf` solo usa `gamma`: `PARAM_USAGE["rbf"] == ("gamma",)`.) Este modelo reproduce `train_one` (que envía C=10, gamma=0.6158, coef0=0, degree=2): coef0 y degree no influyen en `rbf`.

**Ejemplo B: clasificación con búsqueda (sin opcionales ni kriging)**
```json
{"extra": {"schema": 1},
 "nodes": [
  {"id": 1, "type": "landsat/fuente", "pos": [40, 60], "properties": {}},
  {"id": 2, "type": "landsat/variables", "pos": [320, 60], "properties": {"feature_cols": ["x","y","band1","band2","band3","band4","band5","band6","band7"]}},
  {"id": 3, "type": "landsat/discretizador", "pos": [600, 60], "properties": {"n_classes": 4, "discretize_strategy": "equal"}},
  {"id": 4, "type": "landsat/particion", "pos": [880, 60], "properties": {"test_size": 0.2, "random_state": 2025, "stratify": false}},
  {"id": 5, "type": "landsat/busqueda", "pos": [40, 260], "properties": {"kernels": ["rbf"], "scalers": ["minmax"], "n_iter": 2, "cv": 2, "scoring": "balanced_accuracy", "class_weight": ""}},
  {"id": 6, "type": "landsat/evaluacion", "pos": [320, 260], "properties": {"criterion": "cv_mean", "select": true}}],
 "links": [[1,1,0,2,0,"datos"],[2,2,0,3,0,"datos"],[3,3,0,4,0,"datos"],[4,4,0,5,0,"particion"],[5,5,0,6,0,"modelo,modelos"]]}
```
`spec`:
```json
{"task": "clasificacion",
 "prep": {"feature_cols": ["x","y","band1","band2","band3","band4","band5","band6","band7"], "null_strategy": "drop",
          "outlier_strategy": "none", "scaler_name": "none", "test_size": 0.2, "random_state": 2025,
          "n_classes": 4, "discretize_strategy": "equal", "stratify": false},
 "model": {"mode": "search", "kernels": ["rbf"], "scalers": ["minmax"], "n_iter": 2, "cv": 2,
           "scoring": "balanced_accuracy", "class_weight": null},
 "evaluation": {"criterion": "cv_mean", "select": true},
 "deploy": null,
 "order": [1,2,3,4,5,6]}
```

### 5.4 `steps`
Un elemento por **nodo de la cadena**, en orden: `{"node_id": int, "kind": "<clave>", "phase": "prep"|"model"|"evaluation"|"kriging", "status": "pending", "seconds": null, "summary": "<texto estático>"}`. Fases: `fuente…particion` → `prep`; `estimador`/`busqueda` → `model`; `evaluacion` → `evaluation`; `kriging` → `kriging`. `summary` inicial estático: `fuente` «{dataset_name}»; `variables` «{n} variables»; `nulos`/`atipicos`/`escalador` el valor de la propiedad; `discretizador` «{k} clases · {estrategia}»; `particion` «prueba {test_size} · semilla {random_state}»; `estimador` «{kernel} · C={C}»; `busqueda` «{n} kernels × {m} escaladores · {n_iter} iter.»; `evaluacion` «{criterion}»; `kriging` «{variogram_model} · {n} capa(s)». Ejemplo (A, fragmento):
```json
[{"node_id": 1, "kind": "fuente", "phase": "prep", "status": "pending", "seconds": null, "summary": "landsat_model.csv"},
 {"node_id": 6, "kind": "particion", "phase": "prep", "status": "pending", "seconds": null, "summary": "prueba 0.2 · semilla 2025"},
 {"node_id": 7, "kind": "estimador", "phase": "model", "status": "pending", "seconds": null, "summary": "rbf · C=10"}]
```
Estados: `pending|running|done|error|skipped|cancelled`. Los nodos de una misma fase cambian de estado a la vez.

### 5.5 Tabla de errores de validación (mensajes EXACTOS; `{x}` se sustituye)
| # | Condición | `node_id` | `field` | Mensaje |
|---|---|---|---|---|
| E01 | JSON no objeto | None | None | `El grafo debe ser un objeto JSON` |
| E02 | > 30 nodos | None | None | `El grafo tiene más de 30 nodos` |
| E03 | tipo fuera de lista blanca | id | None | `Tipo de nodo no permitido: «{type}»` |
| E04 | falta `fuente`/`variables`/`particion` | None | None | `Falta el nodo «{título}»` |
| E05 | ni estimador ni búsqueda | None | None | `Falta un estimador (KSVR/KSVC) o una búsqueda aleatoria` |
| E06 | estimador y búsqueda | id búsqueda | None | `Use solo un estimador o una búsqueda aleatoria, no ambos` |
| E07 | tipo repetido | id (2.º en adelante) | None | `Solo se permite un nodo «{título}»` |
| E08 | discretizador en regresión | id | None | `El discretizador solo se usa en clasificación` |
| E09 | clasificación sin discretizador | None | None | `La clasificación requiere un nodo «Discretizador»` |
| E10 | fan-out | id origen | None | `La salida de «{título}» tiene más de un destino: el flujo debe ser una cadena lineal` |
| E11 | ciclo | id | None | `El grafo tiene un ciclo` |
| E12 | nodo suelto | id | None | `El nodo «{título}» no está conectado a la cadena` |
| E13 | orden | id | None | `El orden de los nodos no es válido: «{título}» no puede ir después de «{previo}»` |
| E14 | dataset sin mapeo | id fuente | None | `Confirme primero el mapeo del dataset activo (fase Datos)` |
| E15 | `feature_cols` vacío | id | `feature_cols` | `Seleccione al menos una variable predictora` |
| E16 | `feature_cols` fuera del mapeo | id | `feature_cols` | `Variables no disponibles en el mapeo: {a, b}` |
| E17 | nulos | id | `null_strategy` | `Estrategia de nulos no válida` |
| E18 | atípicos | id | `outlier_strategy` | `Estrategia de outliers no válida` |
| E19 | escalador | id | `scaler_name` | `Escalador no válido` |
| E20 | `n_classes` | id | `n_classes` | `El número de clases debe estar entre 2 y 10` |
| E21 | `discretize_strategy` | id | `discretize_strategy` | `Estrategia de discretización no válida` |
| E22 | `test_size` | id | `test_size` | `La proporción de prueba debe estar entre 0,05 y 0,5` |
| E23 | `random_state` | id | `random_state` | `La semilla debe ser un entero entre 0 y 2147483647` |
| E24 | kernel | id | `kernel` | `Kernel no disponible para este tipo de tarea` |
| E25 | `C` | id | `C` | `C debe ser un número mayor que 0 y menor o igual que 1e9` |
| E26 | `gamma` | id | `gamma` | `gamma debe ser un número positivo, «auto» o «scale»` |
| E27 | `coef0` | id | `coef0` | `coef0 debe ser un número entre -1e6 y 1e6` |
| E28 | `degree` | id | `degree` | `degree debe ser un entero entre 1 y 10` |
| E29 | `epsilon` | id | `epsilon` | `epsilon debe ser un número entre 0 y 1e6` |
| E30 | `class_weight` | id | `class_weight` | `Pesos de clase no válidos` |
| E31 | búsqueda sin kernels/escaladores | id | `kernels` | `Seleccione al menos un escalador y un kernel` |
| E32 | `n_iter` | id | `n_iter` | `Las iteraciones deben estar entre 1 y 100` |
| E33 | `cv` | id | `cv` | `Los pliegues de CV deben estar entre 2 y 10` |
| E34 | `scoring` | id | `scoring` | `Métrica de validación no válida` |
| E35 | `escalador=none` con búsqueda | id escalador | `scaler_name` | `La búsqueda aleatoria no admite escalador «none»` |
| E36 | `criterion` | id | `criterion` | `Criterio de selección no válido` |
| E37 | `cv_mean` con estimador | id | `criterion` | `El criterio «cv_mean» solo está disponible tras una búsqueda aleatoria` |
| E38 | kriging sin evaluación previa con `select` | id kriging | None | `El kriging requiere un nodo «Evaluación y selección» con «Seleccionar el mejor» activado` |
| E39 | sin shape o malla | id kriging | None | `El kriging requiere un shape y una malla activos (fase Datos)` |
| E40 | `sources` | id | `sources` | `Seleccione al menos una capa: predicho u original` |
| E41 | `variogram_model` | id | `variogram_model` | `Modelo de variograma no válido` |
| E42 | `nlags` | id | `nlags` | `nlags debe estar entre 5 y 1000` |
| E43 | `block_size` | id | `block_size` | `El tamaño de bloque debe estar entre 500 y 50000` |
| E44 | `opacity` | id | `opacity` | `La opacidad debe estar entre 0,1 y 1` |

`{título}` = título del nodo en español (`Fuente de datos`, `Selección de variables`, `Valores nulos`, `Atípicos`, `Escalador`, `Discretizador`, `Partición`, `KSVR`/`KSVC`, `Búsqueda aleatoria`, `Evaluación y selección`, `Kriging y despliegue`). Los errores E15–E37, E40–E44 solo se emiten para propiedades que aplican (4.3) y para nodos de la cadena.

### 5.6 `pick_best(runs, criterion, task)`
Candidatos: `status == "ok"`, `model_path` no vacío y valor del criterio no `None`/no finito. Atributo y sentido: regresión `r2` (máx.), `rmse` (mín.), `cv_mean` (máx.); clasificación `accuracy`, `balanced_accuracy`, `f1_macro`, `cv_mean` (máx.). Desempate: menor `id`. Sin candidatos → `None`. Criterio fuera de la lista de la tarea → `ValueError("Criterio de selección no válido")`.

### 5.7 `graph_from_state(session, project) -> (graph, source, notes)`
1. `ctx = build_context(...)`; `task = project.task_type`.
2. `prep = active_preparation(session, pid, task)`; `model` = `ModelRun` de `project.selected_model_id` si es de la tarea; si no, el último con `status == "ok"` y de la tarea (`id` descendente); `dep` = último `Deployment` del proyecto y la tarea (`id` descendente).
3. Nodos (en orden, mediante `build_chain_graph`): `fuente`; `variables` (`prep.feature_cols` o `ctx["features"]`); `nulos` (`prep.null_strategy` o `drop`); `atipicos`; `escalador` (`model.scaler_name`, o `prep.scaler_name`, o `minmax`); `discretizador` solo en clasificación (`prep.n_classes`, `prep.discretize_strategy` o 4/`equal`); `particion` (`prep.test_size`, `prep.random_state`, `prep.stratify` o 0,2/2025/false); `estimador` (de `model.kernel` y `model.params` filtrando claves conocidas; si el kernel no está en `grids_for(task)` usa el defecto y añade una nota; sin modelo, defectos de la tarea); `evaluacion` solo si `project.selected_model_id` o `dep`; `kriging` solo si hay `dep` (sus `variogram_model`, `nlags`, `block_size`, `opacity`; `sources` = fuentes de los despliegues con el mismo `job_id`, o `[dep.source]`).
4. `source = "state"` si existía `prep` o `model` o `dep`; si no `"defaults"` (en ese caso se incluye `kriging` solo si `has_shape and has_grid`, y `evaluacion` siempre). `notes`: textos de aviso en español.

---

## 6. Servidor: endpoints, runner y cambios en publicación

### 6.1 Blueprint `pipeline` (`app/blueprints/pipeline.py`, NUEVO)
`bp = Blueprint("pipeline", __name__, url_prefix="/projects/<int:pid>/pipeline")`. Todos los endpoints llevan `@admin_required`; los POST/PUT/DELETE exigen CSRF de doble envío (`X-CSRF-Token`, ya aplicado por `csrf_protect`). Acceso anónimo: la página redirige (302); los JSON con cabecera `X-CSRF-Token` dan 401; rol no admin → 403.

| Método y ruta | Endpoint | Cuerpo | Respuestas |
|---|---|---|---|
| `GET ""` | `pipeline.page` | — | 200 HTML `pipeline/editor.html` |
| `GET /catalog` | `pipeline.catalog` | — | 200 `{ok, ...catalog}` (6.2) |
| `GET /graph` | `pipeline.graph_get` | — | 200 `{ok, task, exists, graph, version, updated_at, updated_by, last_job_id}`; sin fila: `exists:false, graph:null, version:0, last_job_id:null` |
| `PUT /graph` | `pipeline.graph_put` | `{graph, version, force?}` | 200 `{ok, version, graph, warnings:[str]}`; 400 `{ok:false,error}` (JSON inválido, `El grafo supera 256 KB`, `El grafo tiene más de 30 nodos`); 409 `{ok:false, error:"El grafo cambió en otra sesión (versión {n})", code:"version_conflict", version:n}` |
| `DELETE /graph` | `pipeline.graph_delete` | — | 200 `{ok:true}` (idempotente) |
| `GET /template?from=current` | `pipeline.template` | — | 200 `{ok, graph, source:"state"\|"defaults", notes:[str]}`; `from` distinto de `current`/`defaults` → 400 `Origen de plantilla no válido`. No guarda nada |
| `POST /validate` | `pipeline.validate` | `{graph}` | 200 `{ok:true, valid:bool, errors:[...], warnings:[str], spec, steps}` (aunque `valid` sea false); 400 por cuerpo/tamaño inválido |
| `POST /run` | `pipeline.run` | `{graph, version}` | 202 `{ok, job_id, version, steps}`; 400 `{ok:false, error:"El grafo no es válido", errors:[...]}`; 409 `code:"job_running"` (`Ya hay un pipeline o un kriging en ejecución`) o `code:"version_conflict"` |

Reglas comunes:
* Tamaño: si `len(request.get_data()) > MAX_BYTES` → 400 `El grafo supera 256 KB`.
* `PUT /graph`: `expected = fila.version si existe, si no 0`. Si `force` es falso y `body.version != expected` → 409. Siempre guarda `sanitize_graph(graph)[0]` (admite borradores incompletos); `version = expected + 1`; `updated_by = current_email()`; `task_type = project.task_type`. `warnings` = mensajes de los `issues`.
* `POST /run`: (1) `compile_graph(body.graph, task, build_context(...))`; si `not ok` → 400 con `errors`; (2) 409 `job_running` si existe un `Job` del proyecto con `kind in ("pipeline","kriging")` y `status in ("pending","running")`; (3) guarda el grafo igual que `PUT` (mismo control de versión; `force` ausente); (4) `job = submit_job(project, "pipeline", {"spec": spec}, task_pipeline, {"spec": spec, "steps": steps, "user_email": current_email()})`; (5) `row.last_job_id = job.id`, `log_action(..., "ejecutar_pipeline", f"job {job.id}")`, commit; (6) devuelve 202.
* Catálogo y plantilla usan `build_context(db.session, project)`.

### 6.2 Forma de `catalog` (GET `/catalog`)
```json
{"ok": true, "task": "regresion", "schema": 1, "limits": {"max_nodes": 30, "max_bytes": 262144},
 "dataset": {"ok": true, "id": 3, "filename": "landsat_model.csv", "features": ["x","y","band1"], "target": "value",
             "has_shape": true, "has_grid": true},
 "param_usage": {"rbf": ["gamma"], "chisq": []},
 "types": [{"type": "landsat/estimador", "key": "estimador", "title": "KSVR", "rank": 7, "available": true,
            "inputs": [{"name": "particion", "type": "particion"}], "outputs": [{"name": "modelo", "type": "modelo"}],
            "properties": [{"name": "kernel", "label": "Kernel", "kind": "enum", "default": "triangle",
                            "values": [{"value": "rbf", "label": "rbf"}]},
                           {"name": "C", "label": "C", "kind": "float", "default": 7742.64, "min": 0, "max": 1e9, "tasks": null},
                           {"name": "gamma", "kind": "gamma", "default": 78.476, "usage": "gamma"},
                           {"name": "epsilon", "kind": "float", "default": 0.1, "min": 0, "max": 1e6, "tasks": ["regresion"]}]}]}
```
`kind` ∈ `enum`, `int`, `float`, `bool`, `multi` (lista con `values`), `columns` (lista tomada de `dataset.features`), `gamma`. `tasks`: lista de tareas a las que aplica o `null`. `usage`: nombre de parámetro que debe estar en `param_usage[kernel]` para mostrarse. `available` es `false` para `discretizador` en regresión. Las etiquetas (`label`) de los enumerados son las de los formularios (p. ej. `drop` «Eliminar fila», `mean` «Imputar media», `median` «Imputar mediana»; `none` «Ninguno», `iqr` «IQR (k = 1,5)», `zscore` «z-score (> 3)»; `standard` «StandardScaler», `minmax` «MinMaxScaler», `normalizer` «Normalizer»; estrategias de `DISCRETIZE_STRATEGIES`; métricas de `SCORING_LABELS`; criterios: `r2` «R² de prueba», `rmse` «RMSE de prueba», `cv_mean` «Media de validación cruzada», `accuracy` «Accuracy», `balanced_accuracy` «Accuracy balanceada», `f1_macro` «F1 macro»).

### 6.3 Runner `app/services/pipeline_runner.py` (NUEVO)
```python
def run_pipeline(session, storage, project, spec: dict, job_id: int, steps: list[dict], store, user_email: str | None = None) -> tuple[str, dict]
```
Devuelve `(outcome, result)` con `outcome` ∈ `"done"|"cancelled"|"error"`; `result = {"steps", "prep_id", "prep_version", "model_ids", "selected_model_id", "best_model_id", "deployment_ids", "error"?}`. `store` es `JobStore`. Pesos de progreso: `prep` 5, `model` 60, `evaluation` 5, `kriging` 30; el avance = 100 × (pesos de fases terminadas + peso × fracción parcial) / suma de pesos de las fases presentes; se publica con `store.progress(job_id, round(pct * 10), 1000, mensaje)`.

Algoritmo por fase presente (orden prep → model → evaluation → kriging):
```
si store.is_cancel_requested(job_id): marcar la fase actual "cancelled" y las siguientes "skipped"; return ("cancelled", result)
marcar nodos de la fase "running"; store.set_result(job_id, result)
t0 = time.perf_counter()
try: ejecutar fase; session.commit()
except cancelación (SearchCancelled / JobCancelled): session.rollback(); [kriging: despliegues -> error "Cancelado"]; fase "cancelled", siguientes "skipped"; return ("cancelled", result)
except Exception as exc: session.rollback(); [kriging: despliegues -> error]; fase "error" con summary=str(exc)[:200], siguientes "skipped"; result["error"]=str(exc); return ("error", result)
marcar nodos "done", seconds = t1 - t0 (redondeado a 2), summary; store.set_result(job_id, result)
```
* **prep**: `prep = run_preparation(session, storage, project, spec["prep"], user_email)`; commit; `prep_id`, `prep_version`; summary de `particion` = `v{version} · {n_train} entrenamiento / {n_test} prueba` (miles con punto).
* **model manual**: `train_manual(session, storage, project, prep, m["scaler_name"], m["kernel"], m["params"], origin="manual", job_id=job_id, user_email=user_email)`; `model_ids=[run.id]`; summary `Modelo #{id} · R² {r2}` (clasificación `accuracy {accuracy}`; decimales con coma).
* **model search**: `run_search_job(session, storage, job_id, project, prep.id, m["scalers"], m["kernels"], m["n_iter"], m["cv"], progress_cb, lambda: store.is_cancel_requested(job_id), task=spec["task"], scoring=m["scoring"], class_weight=m["class_weight"])` (con `origin="search"` interno); `model_ids = result["model_ids"]`; summary `{n} modelos`.
* **evaluation**: `runs` = `ModelRun` con id en `model_ids` y `status == "ok"`; `best = pick_best(runs, criterion, task)`; si `None` → error `No hay modelos válidos para seleccionar`; `best_model_id`; si `select`: `select_model(session, project, best, user_email)` y `selected_model_id`; summary `Mejor: #{id} {kernel}/{scaler} · {criterio} {valor}`.
* **kriging**: `model = session.get(ModelRun, selected_model_id)`; `deps = create_deployments(session, project, model, d["sources"], d["variogram_model"], d["nlags"], d["block_size"], user_email, opacity=d["opacity"])`; `session.flush()`; `dep.job_id = job_id`; `session.commit()`; `run_kriging_job(session, storage, ids, cb, cancel)` con `cb(done, total)` mapeado al peso 30; `deployment_ids = ids`; summary `{n} mapas`. En excepción o cancelación: `UPDATE deployment SET status='error', error_msg=… WHERE id IN ids` (igual que `task_kriging`) tras `rollback`.
* Cada `set_result` va tras mutar `result["steps"]`.

### 6.4 `jobs/tasks.py::task_pipeline(job_id, ctx)`
```python
def task_pipeline(job_id: int, ctx: dict) -> None:
    store = JobStore.for_url(ctx["db_url"]); store.update(job_id, status="running", started_at=_now())
    engine, session = _open(ctx["db_url"])
    try:
        project = session.get(Project, ctx["project_id"])
        storage = ProjectStorage.for_project(ctx["projects_dir"], project.id)
        outcome, result = run_pipeline(session, storage, project, ctx["spec"], job_id, ctx["steps"], store, ctx.get("user_email"))
        session.commit()
        msg = {"cancelled": "Cancelado por el usuario", "error": result.get("error", "Error"), "done": "Pipeline terminado"}[outcome]
        store.finish(job_id, outcome, result, message=msg)
    except Exception as exc:                     # fallo inesperado fuera de las fases
        session.rollback(); store.append_log(job_id, traceback.format_exc())
        store.finish(job_id, "error", {"error": str(exc)}, message=str(exc))
    finally:
        session.close(); engine.dispose()
```
`ctx` solo contiene tipos simples (R10). El log de cada fase se escribe con `store.append_log`.

### 6.5 Publicación y estilo en el despliegue (`blueprints/deploy.py`)
* `publish`: tras `allow_public_predict` añadir:
```python
if "point_style" in body:
    try:
        dep.point_style_json = None if body["point_style"] is None else dump_style(merge_style("predictions", body["point_style"]))
    except ValueError as exc:
        db.session.rollback(); return fail(str(exc))
```
  (la validación va ANTES de tocar `dep.slug`/`published`: mover el bloque justo tras `body = json_body()`). Estilo inválido → 400 con el mensaje de `map_style`. Sin la clave `point_style` el estilo no cambia.
* Nuevo endpoint: `POST /projects/<pid>/despliegue/<did>/point-style`, `@bp.post("/<int:did>/point-style")`, función `point_style`. Cuerpo `{"point_style": {...}|null}` (falta la clave → 400 `Falta point_style`). Respuestas: 200 `{ok, point_style: <estilo completo>}`; 400 con el mensaje de validación; 404 si el despliegue no es del proyecto. `null` restablece (`point_style_json = None`). Registra `log_action(..., "estilo_puntos", dep.slug or str(dep.id))`. No exige estar publicado.
* `public.py::meta`: añadir `"point_style": dep.point_style`. `public.page` no cambia (la plantilla usa `dep.point_style`).
* `api.py::_meta` (L397): añadir `"point_style": dep.point_style`.

### 6.6 Claves nuevas de `window.APP` / `window.PUBLIC` / `meta.json`
* `base.html` `window.APP` añade: `'userId': (current_user.id if current_user else None)` y `'mapStyle': MAP_STYLE`.
* `public/map.html` `window.PUBLIC` añade `pointStyle: {{ dep.point_style|tojson }}`.
* `meta.json` público y `api._meta`: `point_style` (dict completo de 5 claves; NULL → defecto de `predictions`).

---

## 7. Front-end del editor

### 7.1 Navegación y página
* `base.html`: dentro de `{% if project is defined and project and project.id %}` y tras el `{% for p in PHASES %}…{% endfor %}` añadir:
```jinja
<li class="nav-item"><a class="nav-link {{ 'active' if request.endpoint == 'pipeline.page' }}" href="{{ url_for('pipeline.page', pid=project.id) }}" title="Pipeline gráfico"><i class="fa-solid fa-diagram-project me-1"></i>Pipeline</a></li>
```
  No se toca `PHASES` ni el `stepper`.
* `templates/pipeline/editor.html`:
```jinja
{% extends "base.html" %}
{% from "_macros.html" import job_progress, task_badge %}
{% block title %}Pipeline · {{ project.name }}{% endblock %}
{% block head %}<link rel="stylesheet" href="{{ asset('vendor/litegraph/litegraph.css') }}">{% endblock %}
{% block crumb_tail %}<li class="breadcrumb-item active" aria-current="page">Pipeline</li>{% endblock %}
{% block content %}
<h1 class="h3 mb-0"><i class="fa-solid fa-diagram-project me-2"></i>Pipeline gráfico</h1>
<div class="text-muted small mb-2">{{ project.name }} {{ task_badge(project) }}</div>
<div id="pipeline-page" data-pid="{{ project.id }}" data-task="{{ project.task_type }}">
  <div class="pipeline-toolbar d-flex flex-wrap gap-2 mb-2" role="toolbar" aria-label="Acciones del pipeline">
    <select id="pl-add-type" class="form-select form-select-sm w-auto" aria-label="Tipo de nodo a agregar"></select>
    <button type="button" class="btn btn-sm btn-outline-dark" id="pl-add"><i class="fa-solid fa-plus me-1"></i>Agregar nodo</button>
    <button type="button" class="btn btn-sm btn-outline-dark" id="pl-validate"><i class="fa-solid fa-circle-check me-1"></i>Validar</button>
    <button type="button" class="btn btn-sm btn-outline-dark" id="pl-save"><i class="fa-solid fa-floppy-disk me-1"></i>Guardar</button>
    <button type="button" class="btn btn-sm btn-unir" id="pl-run"><i class="fa-solid fa-play me-1"></i>Ejecutar</button>
    <button type="button" class="btn btn-sm btn-outline-danger" id="pl-cancel" disabled><i class="fa-solid fa-ban me-1"></i>Cancelar</button>
    <button type="button" class="btn btn-sm btn-outline-dark" id="pl-template"><i class="fa-solid fa-wand-magic-sparkles me-1"></i>Generar desde formularios</button>
    <button type="button" class="btn btn-sm btn-outline-dark" id="pl-arrange"><i class="fa-solid fa-border-all me-1"></i>Ordenar</button>
    <button type="button" class="btn btn-sm btn-outline-dark" id="pl-fit"><i class="fa-solid fa-expand me-1"></i>Ajustar vista</button>
    <button type="button" class="btn btn-sm btn-outline-secondary" id="pl-discard"><i class="fa-solid fa-trash me-1"></i>Descartar guardado</button>
    <span class="badge text-bg-warning align-self-center" id="pl-dirty" hidden>Sin guardar</span>
    <span class="small text-muted align-self-center" id="pl-version"></span>
  </div>
  <div class="pipeline-layout">
    <div class="pipeline-canvas-wrap" id="pl-canvas-wrap" role="application" aria-label="Editor gráfico del pipeline">
      <canvas id="pl-canvas" tabindex="0"></canvas></div>
    <aside class="pipeline-side" aria-label="Panel lateral">
      <section><h2 class="h6">Nodos</h2><ul class="list-unstyled small" id="pl-node-list"></ul></section>
      <section><h2 class="h6">Propiedades</h2><div id="pl-props" aria-live="polite"><span class="text-muted small">Seleccione un nodo (clic o doble clic).</span></div></section>
      <section><h2 class="h6">Validación</h2><div id="pl-errors" role="alert"><ul class="list-unstyled small mb-0" id="pl-error-list"></ul></div></section>
      <section>{{ job_progress(0) }}</section>
    </aside>
  </div>
  <div class="modal fade" id="pl-conflict-modal" tabindex="-1" aria-labelledby="pl-conflict-title" aria-hidden="true"><div class="modal-dialog"><div class="modal-content">
    <div class="modal-header"><h2 class="modal-title h5" id="pl-conflict-title">El grafo cambió en otra sesión</h2></div>
    <div class="modal-body">Otra persona (u otra pestaña) guardó una versión más reciente. Puede recargar la versión guardada o sobrescribirla con la suya.</div>
    <div class="modal-footer"><button type="button" class="btn btn-outline-dark" id="pl-conflict-reload">Recargar</button>
      <button type="button" class="btn btn-danger" id="pl-conflict-force">Sobrescribir</button></div></div></div></div>
  <div class="modal fade" id="pl-run-modal" tabindex="-1" aria-labelledby="pl-run-title" aria-hidden="true"><div class="modal-dialog"><div class="modal-content">
    <div class="modal-header"><h2 class="modal-title h5" id="pl-run-title">Ejecutar el pipeline</h2></div>
    <div class="modal-body" id="pl-run-text"></div>
    <div class="modal-footer"><button type="button" class="btn btn-outline-dark" data-bs-dismiss="modal">Cancelar</button>
      <button type="button" class="btn btn-unir" id="pl-run-confirm">Ejecutar</button></div></div></div></div>
</div>
{% endblock %}
{% block scripts %}
<script src="{{ asset('vendor/litegraph/litegraph.js') }}"></script>
<script src="{{ asset('js/pipeline_nodes.js') }}"></script>
<script src="{{ asset('js/page_pipeline.js') }}"></script>
<script>document.addEventListener('DOMContentLoaded', () => PagePipeline.init());</script>
{% endblock %}
```
CSS (`app.css`, `.pipeline-*`): `.pipeline-layout{display:grid;grid-template-columns:minmax(0,1fr) 340px;gap:1rem}`; `.pipeline-canvas-wrap{position:relative;height:calc(100vh - 220px);min-height:480px;border:1px solid var(--line);border-radius:var(--r-md);overflow:hidden;background:#222}`; `#pl-canvas{display:block;width:100%;height:100%}`; `.pipeline-side{max-height:calc(100vh - 220px);overflow:auto}`; `.pipeline-error-item button{text-align:left}`; `@media (max-width: 991px){.pipeline-layout{grid-template-columns:1fr}}`. `base.html` NO carga litegraph (prueba estática).

### 7.2 `pipeline_nodes.js` (`window.PipelineNodes`)
```js
PipelineNodes = {
  STATUS_COLORS, LINK_COLORS,
  register(catalog),            // clearRegisteredTypes() + registra los tipos disponibles
  nodeKey(node),                // "estimador" a partir de node.type
  summary(node),                // texto de una línea según las propiedades
  setStatus(node, status, summaryText),
  applySteps(graph, steps),     // colorea cada nodo según steps[i].node_id
  clearStatus(graph),           // vuelve a "pending"/sin color
  markErrors(graph, errors), clearErrors(graph),
  onReject: function (msg) {}   // hook; lo fija page_pipeline.js (toast)
};
```
**Registro (orden obligatorio):**
1. `LiteGraph.clearRegisteredTypes();` (elimina los ~176 nodos del bundle; D7).
2. `LiteGraph.release_link_on_empty_shows_menu = false;`
3. Para cada `def` de `catalog.types` con `available`: crear la clase y registrar con `LiteGraph.registerNodeType("landsat/" + def.key, N)`.
Clase generada:
```js
function N() {
  this.properties = clone(defaultsOf(def));                 // defaults del catálogo
  def.inputs.forEach(function (s) { this.addInput(s.name, s.type); }, this);
  def.outputs.forEach(function (s) { this.addOutput(s.name, s.type); }, this);
  this.size = [240, 84];
  this.serialize_widgets = false;
}
N.title = def.title;                    // "KSVR" o "KSVC" según catalog.task para el estimador
N.prototype.clonable = false;
N.prototype.onConnectInput  = function (slot, type, outSlot, outNode) { /* ver abajo */ };
N.prototype.onConnectOutput = function (slot, type, inSlot, inNode) { /* ver abajo */ };
N.prototype.onDrawForeground = function (ctx) { /* una línea (this.statusSummary || summary(this)), fuente 11px, recortada al ancho */ };
N.prototype.getMenuOptions = function () { var node = this; return [{content: "Propiedades", callback: function () { PagePipeline.showProps(node); }}, {content: "Eliminar", callback: function () { node.graph.remove(node); }}]; };
```
* `onConnectInput`: devuelve `false` (y llama `PipelineNodes.onReject(mensaje)`) si `outNode === this` («Un nodo no puede conectarse consigo mismo») o si seguir los enlaces salientes de `this` alcanza `outNode` («La conexión crearía un ciclo»).
* `onConnectOutput`: devuelve `false` si `this.outputs[slot].links && this.outputs[slot].links.length >= 1` («Cada salida admite una sola conexión: el flujo es una cadena lineal»).
* La compatibilidad de tipos la impone `LiteGraph.isValidConnection` (H11; CA4).
* Colores de enlaces: `LGraphCanvas.link_type_colors = Object.assign(LGraphCanvas.link_type_colors || {}, {"datos":"#0098CD","particion":"#B6A760","modelo":"#48B283","modelos":"#48B283","modelo,modelos":"#48B283","seleccionado":"#EE6946"})`.

**Colores de estado** (`node.boxcolor` = punto del título, `node.bgcolor` = cuerpo): 
| Estado | `boxcolor` | `bgcolor` | Significado |
|---|---|---|---|
| `pending` | `#9AA0A6` | `#3A3D40` | gris |
| `running` | `#0098CD` | `#0F3D52` | azul |
| `done` | `#48B283` | `#1E4A37` | verde |
| `error` | `#E5484D` | `#5A1F22` | rojo |
| `cancelled` | `#F5A524` | `#5C4310` | ámbar |
| `skipped` | `#6C757D` | `#2B2E31` | gris oscuro |
Error de validación: `node.color = "#B3261E"` (barra de título); se limpia con `node.color = undefined`. `setStatus` guarda `node.statusSummary = summary` y llama `node.setDirtyCanvas(true, true)`.

### 7.3 `page_pipeline.js` (`const PagePipeline`)
Estado: `{pid, task, catalog, graph, canvas, version, snapshot, running, jobId, loading}`. Funciones (todas obligatorias):
* `init()`: lee `#pipeline-page`; `GET catalog` → `PipelineNodes.register(catalog)`; `graph = new LiteGraph.LGraph()`; `canvas = new LiteGraph.LGraphCanvas("#pl-canvas", graph)`; `canvas.allow_searchbox = false; canvas.background_image` se deja; `canvas.getMenuOptions = function(){ return [{content: "Agregar nodo", has_submenu: true, callback: LiteGraph.LGraphCanvas.onMenuAdd}]; }`; `canvas.onShowNodePanel = function(n){ showProps(n); }`; `canvas.onNodeSelected = showProps`; `canvas.onNodeDeselected = function(){ showProps(null); }`; `graph.onNodeAdded` (impone un nodo por tipo: si ya hay otro del mismo `type` y `!state.loading` → `graph.remove(node)` + toast «Solo se permite un nodo «{título}»»); `graph.onNodeRemoved`/`onConnectionChange` → `refreshNodeList()`. Llama `resizeCanvas()` y se enlaza a `window.resize`. Rellena `#pl-add-type`. Enlaza todos los botones. `loadInitial()`. Arranca `setInterval(updateDirty, 1000)`.
* `resizeCanvas()`: `canvas.resize()` (lee el padre `#pl-canvas-wrap`, que tiene altura explícita; R8).
* `serialize()`: `const d = graph.serialize(); d.extra = {schema: 1}; return d;`
* `normalized()`: `JSON.stringify({nodes: [...] ordenados por id con {id, type, pos redondeada, properties}], links})`; `isDirty()` compara con `state.snapshot`.
* `updateDirty()`: muestra/oculta `#pl-dirty`.
* `loadGraph(data)`: `state.loading = true; graph.configure(JSON.parse(JSON.stringify(data))); state.loading = false;` elimina nodos con `has_errors` (tipos no registrados) avisando por toast; `PipelineNodes.clearStatus(graph)`; `fitView()`; `refreshNodeList()`.
* `loadInitial()`: `GET graph`; si `exists` → `loadGraph(res.graph)`, `state.version = res.version`; si no → `GET template?from=current`. Fija `state.snapshot = normalized()`. Si `last_job_id`: `GET /api/jobs/<id>`; si está `running/pending` → `watchJob(id)`; si tiene `result.steps` → `PipelineNodes.applySteps`.
* `showProps(node)`: dibuja en `#pl-props` un formulario a partir de `catalog.types[...].properties` (etiquetas `<label for>`, `aria` correcto); filtra por `tasks` y `usage`/`param_usage[kernel]`; cambios → `node.properties[name] = valor` (coerción numérica; vacío → `null`), `node.statusSummary = undefined`, `node.setDirtyCanvas(true,true)`, `updateDirty()`. Tipo `columns`: casillas + botones «Todas»/«Ninguna». Tipo `multi`: casillas. `fuente`: texto de solo lectura con el dataset.
* `refreshNodeList()`: `<li><button class="btn btn-link btn-sm" data-node="id">Título · resumen</button></li>`; el clic llama `focusNode(id)`.
* `focusNode(id)`: `canvas.centerOnNode(n); canvas.selectNode(n); showProps(n)`.
* `addNode()`: crea `LiteGraph.createNode(select.value)`, `node.pos = [visible_area[0]+40, visible_area[1]+40]`, `graph.add(node)`.
* `fitView()`: calcula caja `{x,y,w,h}` de los nodos; `scale = Math.min(canvas.canvas.width/(w+80), canvas.canvas.height/(h+80), 1.2)`; `canvas.ds.scale = scale; canvas.ds.offset[0] = canvas.canvas.width/(2*scale) - x - w/2; canvas.ds.offset[1] = canvas.canvas.height/(2*scale) - y - h/2; canvas.setDirty(true, true)`. Sin nodos: `ds.reset()`.
* `arrange()`: recorre la cadena desde `fuente` siguiendo enlaces; posiciona `pos = [40 + 280*(i % 4), 60 + 200*Math.floor(i / 4)]`; los nodos fuera de la cadena van debajo; luego `fitView()`.
* `validate()`: `POST validate {graph: serialize()}` → `renderErrors(res)`.
* `renderErrors(res)`: limpia `#pl-error-list`; marca nodos (`PipelineNodes.markErrors`); por cada error `<li class="pipeline-error-item">` con `<button data-node="id">` (clic → `focusNode`) o texto si `node_id` es null; válido → alerta verde «El grafo es válido: {n} pasos».
* `save(force)`: `PUT graph {graph: serialize(), version: state.version, force: !!force}`; éxito → `state.version = res.version`, `state.snapshot = normalized()`, toast «Grafo guardado (versión n)», muestra `warnings`; error `409` con `err.data.code === "version_conflict"` → `showConflict()`.
* `showConflict()`: abre `#pl-conflict-modal` (Bootstrap `Modal`). «Recargar» → `GET graph` y `loadGraph`; «Sobrescribir» → `state.version = err.data.version; save(true)`.
* `run()`: valida primero; si hay errores → `renderErrors` y no ejecuta. Abre `#pl-run-modal` con el texto de efectos (R9): «Se creará una preparación nueva y activa, se entrenarán modelos{, se cambiará el modelo seleccionado del proyecto si «Seleccionar el mejor» está activo}{ y se generarán mapas de kriging}.». «Ejecutar» → `POST run {graph, version}`; 202 → `startWatch(job_id, steps)`; 400 → `renderErrors`; 409 `job_running` → toast; 409 `version_conflict` → `showConflict()`.
* `startWatch(jobId, steps)`: `state.running = true; canvas.read_only = true;` deshabilita Guardar/Ejecutar/Validar y habilita `#pl-cancel`; `showPanel(panel, jobId); bindCancel(panel)`; `PipelineNodes.applySteps(graph, steps)`; `pollJob(jobId, panel, 1500, onTick)`.
* `onTick(job)`: `PipelineNodes.applySteps(graph, (job.result || {}).steps || [])`; `canvas.setDirty(true, true)`. Al terminar (`done|error|cancelled`): `state.running=false; canvas.read_only=false;` rehabilita botones; toast según estado (`error` en rojo con `job.message`); no recarga la página.
* `cancel()`: `apiFetch("/api/jobs/" + jobId + "/cancel")` y toast «Cancelación solicitada».
* `discard()`: `confirm` → `DELETE graph` → `state.version = 0` → `GET template`.
* `template()`: si `isDirty()` o hay nodos: `confirm("Se reemplazará el grafo actual por uno generado desde los formularios.")`; `GET template?from=current` → `loadGraph`; muestra `notes`.
* `beforeunload`: `window.addEventListener("beforeunload", function (e) { if (isDirty() && !state.running) { e.preventDefault(); e.returnValue = ""; } });`.

### 7.4 Manejo de 409 y errores (resumen)
`apiFetch` lanza `Error` con `err.status` y `err.data`. `409` + `data.code === "version_conflict"` → modal de conflicto; `409` + `data.code === "job_running"` → toast «Ya hay un pipeline o un kriging en ejecución»; `400` con `data.errors` → lista de errores.

### 7.5 `common.js` (cambios compatibles; H9)
* En `apiFetch`, antes de lanzar: `const e = new Error(msg); e.status = res.status; e.data = data; throw e;`.
* `pollJob(jobId, panel, intervalMs, onTick)`: tras `updatePanel(panel, job)` ejecutar `if (onTick) onTick(job);`.

### 7.6 Fases 3, 4 y 6 (D12)
* `prep.page`, `model.page`, `deploy.page` pasan `pipeline_saved = db.session.execute(select(PipelineGraph.id).where(PipelineGraph.project_id == pid, PipelineGraph.task_type == project.task_type)).first() is not None`.
* Las 3 plantillas muestran, justo tras el `stepper`: `{% if pipeline_saved %}<div class="alert alert-info small py-2"><i class="fa-solid fa-diagram-project me-1"></i>Este proyecto tiene un grafo guardado en <a href="{{ url_for('pipeline.page', pid=project.id) }}">Pipeline</a>. Ejecutarlo crea los mismos registros que este formulario.</div>{% endif %}`.
* **Precarga de la Fase 3**: `prep.page` pasa `active_prep = active_preparation(db.session, pid, project.task_type)`. En `fase3_preparacion.html`: las casillas `feature_cols` y sus interruptores de grupo se marcan con `{{ 'checked' if (not active_prep) or (f in active_prep.feature_cols) }}`; los `<option>` de nulos/outliers/escalador llevan `selected` si coinciden con `active_prep` (si no hay, el comportamiento actual: `minmax`); `test_size` y `random_state` toman `active_prep.test_size`/`random_state` (si no, 0.2 y 2025); en `_discretize.html`, `n_classes`, estrategia y `stratify` toman los de `active_prep` si existe y es de clasificación. `PagePreparacion.bindGroups` ya sincroniza los interruptores de grupo (`syncToggle`).

---

## 8. Plan de pruebas y orden de implementación

### 8.1 Pruebas por fichero (alineadas con el §9 del plan)
Ayudas nuevas en `tests/helpers.py`: `chain(task, specs) -> dict` (envuelve `build_chain_graph`), `put_graph(c, pid, graph, version=0, force=False)`, `run_graph(c, pid, graph, version)`, `CTX_OK` (dict: `task`, `dataset_ok=True`, `dataset_name="d.csv"`, `features=FEATURES`, `target="value"`, `has_shape=True`, `has_grid=True`, `units=""`). `compile_graph` es pura: las pruebas unitarias no usan base de datos.

| Fichero | Pruebas |
|---|---|
| `tests/test_map_style.py` | `test_defaults_match_plan_d3`, `test_validate_accepts_valid_partial`, `test_validate_rejects_unknown_key`, `test_validate_rejects_bad_shape_message`, `test_size_bounds_and_integer`, `test_size_rejects_bool_and_string`, `test_opacity_bounds_and_rounding`, `test_stroke_must_be_bool`, `test_color_hex_uppercase_and_null`, `test_merge_style_fills_missing_keys`, `test_merge_style_unknown_layer`, `test_style_from_json_tolerant`, `test_client_config_shape`, `test_maps_js_shapes_match_server` (regex sobre `maps.js`), `test_macro_renders_7_shapes` |
| `tests/test_options.py` | `test_blueprints_reexport_same_objects`, `test_ranges_match_blueprint_clamps` |
| `tests/test_job_store.py` | `test_set_result_keeps_status`, `test_finish_overrides_result` |
| `tests/test_pipeline_compile.py` | `test_regression_manual_template_valid`, `test_classification_search_template_valid`, `test_spec_regression_manual_exact` (ejemplo A), `test_spec_classification_search_exact` (ejemplo B), `test_steps_one_per_chain_node`, `test_optional_nodes_absent_use_defaults`, `test_escalador_in_search_sets_scalers`, `test_unknown_properties_dropped`, `test_unknown_type_error_E03`, `test_not_object_E01`, `test_too_many_nodes_E02`, `test_missing_required_E04`, `test_missing_estimator_E05`, `test_estimator_and_search_E06`, `test_duplicate_type_E07`, `test_discretizer_in_regression_E08`, `test_clf_without_discretizer_E09`, `test_fanout_E10`, `test_cycle_E11`, `test_loose_node_E12`, `test_wrong_order_E13`, `test_dataset_not_confirmed_E14`, `test_features_empty_E15`, `test_features_outside_mapping_E16`, `test_test_size_range_E22`, `test_kernel_not_in_task_E24`, `test_search_empty_lists_E31`, `test_scaler_none_with_search_E35`, `test_cv_mean_with_estimator_E37`, `test_kriging_needs_evaluation_select_E38`, `test_kriging_needs_shape_grid_E39`, `test_kriging_ranges_E42_E43_E44`, `test_params_filtered_by_param_usage`, `test_all_errors_have_exact_messages` (tabla 5.5), `test_spec_is_json_picklable`, `test_sanitize_rebuilds_inputs_outputs`, `test_sanitize_drops_incompatible_and_duplicate_links`, `test_link_format_roundtrip_with_litegraph_arrays` |
| `tests/test_pipeline_best.py` | `test_best_r2_max`, `test_best_rmse_min`, `test_best_cv_mean`, `test_best_clf_balanced_accuracy`, `test_ties_pick_lowest_id`, `test_skips_runs_without_model_or_error`, `test_none_when_no_candidates`, `test_invalid_criterion_for_task` |
| `tests/test_pipeline_template.py` | `test_defaults_template_without_state`, `test_template_matches_active_prep_and_selected_model`, `test_template_uses_last_ok_model_when_none_selected`, `test_template_includes_kriging_from_deployment`, `test_unknown_kernel_falls_back_with_note`, `test_template_is_valid_after_sanitize` (usa BD con la app) |
| `tests/test_schema_migration.py` (ampliada) | en la prueba existente: `point_style_json` ∈ columnas de `deployment` y `"pipeline_graph"` ∈ tablas; segunda ejecución de `ensure_schema()` devuelve `[]` |
| `tests/test_assets.py` (ampliada) | `test_no_google_maps_circle_in_js`, `test_base_html_has_no_litegraph`, `test_editor_loads_litegraph_from_vendor`, `test_pipeline_nodes_calls_clear_registered_types`, `test_no_eval_in_own_js`, `test_point_style_js_loaded_in_base`, `test_pipeline_pages_have_no_external_urls` |
| `tests/test_routes_point_style.py` | `test_publish_saves_valid_point_style`, `test_publish_rejects_invalid_style_400`, `test_publish_without_style_keeps_null`, `test_point_style_endpoint_updates_without_republish`, `test_point_style_null_resets`, `test_point_style_invalid_400_and_csrf_required`, `test_point_style_other_project_404`, `test_public_page_has_point_style_default`, `test_public_page_inherits_published_style`, `test_public_meta_includes_point_style`, `test_api_meta_includes_point_style`, `test_legacy_deployment_null_style_renders` |
| `tests/test_routes_pipeline.py` (`JOB_EXECUTOR=thread`; fixtures de módulo) | `test_anonymous_redirected_and_json_401`, `test_non_admin_403`, `test_page_renders_with_nav_link`, `test_catalog_regression_and_classification` (discretizador `available`), `test_graph_get_empty`, `test_graph_put_get_roundtrip`, `test_graph_put_draft_incomplete_ok`, `test_graph_put_version_conflict_409`, `test_graph_put_force_overrides`, `test_graph_put_too_big_400`, `test_graph_put_requires_csrf`, `test_graph_delete_idempotent`, `test_one_graph_per_project_and_task`, `test_template_endpoint_and_invalid_origin_400`, `test_validate_valid_and_invalid_with_node_ids`, `test_run_invalid_graph_400_with_errors`, `test_run_regression_manual_r2_equals_form` (R² idéntico a `train_one`, tol. 1e-9; 1 `Preparation` activa; 1 `ModelRun` seleccionado), `test_run_classification_search_reduced` (n_iter 2, cv 2; `ModelRun.job_id` = job; mejor seleccionado), `test_run_steps_in_job_result` (todos `done`, `seconds` no nulo), `test_run_concurrent_409`, `test_run_cancel_marks_cancelled_and_skipped`, `test_run_failure_keeps_preparation_and_skips_rest` (kernel forzado a fallar con `monkeypatch` de `train_manual`), `test_run_kriging_creates_done_deployments` (malla 8000 m, `nlags` 20), `test_run_writes_audit_log`, `test_run_spec_picklable_process_mode`, `test_forms_unchanged_after_pipeline` (fases 3, 4, 6 devuelven 200 y listan los registros), `test_phase_pages_show_pipeline_notice`, `test_prep_page_preloads_active_preparation` |
| `tests/test_e2e_points.py` (marker `e2e`, Playwright, Google Maps simulado con `add_init_script`) | `test_default_marker_sizes_and_shapes` (samples 12/circle, grid 6/square, eval 12/circle, predictions 22/pin; `icon.scale == size/2`), `test_style_change_live_and_persists_after_reload`, `test_reset_restores_defaults`, `test_corrupt_localstorage_does_not_break`, `test_style_is_per_user_key`, `test_public_map_uses_published_style`, `test_setstyle_500_points_under_300ms`, `test_no_console_errors` |
| `tests/test_e2e_pipeline.py` (marker `e2e`) | `test_editor_registers_only_landsat_types`, `test_add_menu_lists_only_landsat_category`, `test_regression_has_no_discretizer_clf_has`, `test_invalid_connection_rejected`, `test_generate_from_forms_validate_save_reload_identical`, `test_conflict_modal_on_stale_version`, `test_run_colors_nodes_green`, `test_beforeunload_when_dirty`, `test_no_console_errors`; capturas en `docs/capturas_sprint4/` |
| `tests/test_acceptance_pipeline.py` (marker `acceptance`) | `test_regression_graph_reproduces_form_r2`, `test_classification_graph_equal_4_minmax_rbf_accuracy` (equal, 4 clases, MinMax, rbf C=12.9155 γ=0.6158, `stratify=false`: accuracy 0,8276 ± 0,012) |

### 8.2 Orden de implementación y verificación
| Bloque | Contenido | Verificación |
|---|---|---|
| **B0 Base** | `options.py` + reexportaciones (3.4); `map_style.py`; `Deployment.point_style_json`/propiedad; `PipelineGraph` + relación; migración; `JobStore.set_result`; registro vacío del blueprint no (se hace en B4) | `python -m pytest -q` (185 + `test_map_style` parte Python, `test_options`, `test_job_store`, migración) |
| **B1 Mapas cliente** | `maps.js` (1.2), `point_style.js`, macro y CSS, `base.html` (APP, script), `map_tools.js`, `page_datos.js`, `page_evaluacion.js`, `page_despliegue.js` (solo `bind`), plantillas fase2/5/6 (sitios 1–15 de la sección 2) | `python -m pytest tests/test_assets.py tests/test_map_style.py tests/test_pages_smoke.py -q` |
| **B2 Mapas servidor** | `deploy.py` (publish + `point-style`), `public.py`, `api._meta`, `public/map.html`, `page_public.js`, botón «Actualizar estilo público» | `python -m pytest tests/test_routes_point_style.py -q && python -m pytest -q` |
| **B3 Pipeline servicios** | `pipeline_graph.py` completo | `python -m pytest tests/test_pipeline_compile.py tests/test_pipeline_best.py tests/test_pipeline_template.py -q` |
| **B4 Pipeline servidor** | `pipeline_runner.py`, `task_pipeline`, `blueprints/pipeline.py`, registro en `blueprints/__init__.py`, plantilla mínima del editor (con `{% extends %}` y los ids de 7.1) | `python -m pytest tests/test_routes_pipeline.py -q && python -m pytest -q` |
| **B5 Editor cliente** | `common.js` (7.5), `pipeline_nodes.js`, `page_pipeline.js`, `editor.html` completo, enlace en `base.html`, CSS `.pipeline-*` | `python -m pytest tests/test_assets.py -q` y `python -m pytest tests/test_e2e_pipeline.py -q -m e2e` |
| **B6 Sincronía** | avisos en fases 3, 4 y 6; precarga de Fase 3 (7.6) | `python -m pytest tests/test_routes_pipeline.py -q -k "notice or preloads or forms_unchanged" && python -m pytest -q` |
| **B7 E2E, aceptación, README** | `test_e2e_points.py`, capturas, `test_acceptance_pipeline.py`, README (sección Sprint 4) | `python -m pytest -q -m e2e && python -m pytest -q -m acceptance tests/test_acceptance_pipeline.py` y `python -m pytest -q` final |

---

## 9. Diagramas

### 9.1 Secuencia de ejecución del pipeline
```mermaid
sequenceDiagram
    participant U as Editor (page_pipeline.js)
    participant API as blueprint pipeline
    participant R as JobRunner (hilo/proceso)
    participant T as task_pipeline / run_pipeline
    participant S as Servicios (prep, training, deployment)
    participant DB as Job / BD
    U->>API: POST /pipeline/run {graph, version}
    API->>API: compile_graph + 409 si hay pipeline/kriging activo + guardar grafo
    API->>R: submit_job(kind="pipeline", spec, steps)
    API-->>U: 202 {job_id, steps}
    loop cada 1,5 s
        U->>API: GET /api/jobs/<id>
        API->>DB: job_dict (progress, result.steps)
        API-->>U: estado + steps (colorea nodos)
    end
    R->>T: task_pipeline(job_id, ctx)
    T->>S: run_preparation (commit)
    T->>DB: set_result(steps)
    T->>S: train_manual o run_search_job (commit)
    T->>DB: set_result(steps)
    T->>S: pick_best + select_model (commit)
    T->>S: create_deployments + run_kriging_job (commit)
    T->>DB: finish(done | cancelled | error, result)
    U->>API: POST /api/jobs/<id>/cancel (opcional)
    API->>DB: cancel_requested = true
    T->>DB: is_cancel_requested -> fase cancelled, siguientes skipped
```

### 9.2 Componentes
```mermaid
flowchart LR
    subgraph Cliente
      MJ[maps.js: addPoints / iconFor / SHAPES] --> PL[PointLayer]
      PS[point_style.js + macro point_style_control] --> PL
      MT[map_tools.js] --> MJ
      PN[pipeline_nodes.js] --> LG[(vendor/litegraph)]
      PP[page_pipeline.js] --> PN
    end
    subgraph Servidor
      MS[services/map_style.py] --> DEP[Deployment.point_style_json]
      OP[options.py] --> BP[blueprints prep/model/deploy]
      OP --> PG[services/pipeline_graph.py]
      PG --> BPI[blueprints/pipeline.py]
      BPI --> TK[jobs/tasks.task_pipeline]
      TK --> PR[services/pipeline_runner.py]
      PR --> SV[prep_service / training / deployment]
      BPI --> PGM[(pipeline_graph)]
      TK --> JS[JobStore.set_result]
    end
    PP -- JSON --> BPI
    PS -- point_style --> BP
    MS --> OP
```
