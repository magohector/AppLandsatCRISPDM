# ARQUITECTURA · Sprint 3

Autor: agente arquitecto (Sonnet). Lo ejecuta Haiku **al pie de la letra**, en el orden de las secciones 1 a 10. Insumos: `PLAN_SPRINT3.md` (aprobado), `DIAGNOSTICO_SPRINT3.md` (con su anexo), código actual de `app_web/` y `insumos/clasifier.py`.
Raíz de trabajo: `/home/claude/landsat/app_web` (todas las rutas relativas parten de ahí; `app/` = paquete Flask). Línea base: `python3 -m pytest -q` → 104 passed. **Tras cada sección ejecute `python3 -m pytest -q` y no avance con pruebas en rojo.**

## 0. Reglas generales y decisiones del arquitecto

### 0.1 Reglas
1. Todo texto de UI, mensajes de error y avisos en español. Errores JSON siempre `{"ok": false, "error": "<mensaje>"}` con el código HTTP indicado (helper `fail()` de `blueprints/_common.py`).
2. No modificar `geo/colors.py::colorize`, `NOTEBOOK_COLORS` ni los kernels de `ml/kernels.py`. Los 104 tests actuales deben seguir en verde (solo se edita el aserto de `test_pages_smoke.py`, ver 1.7).
3. Los proyectos de regresión no cambian de comportamiento. Valores por defecto: `task_type="regresion"`.
4. Fuentes de verdad numéricas: los valores citados en 9.7 se **verificaron** con scikit-learn 1.9.1 en el contenedor (prototipos en `/tmp/proto`, no se copian al repo salvo los fragmentos de este documento).
5. Estilo de código: el existente (tipado `from __future__ import annotations`, docstrings cortos en español, sin comentarios superfluos).

### 0.2 Hallazgos que corrigen o precisan el plan (obligatorios)
| # | Hallazgo (verificado) | Decisión |
|---|---|---|
| H1 | **D4 del plan es inadecuado para las curvas.** Con el mejor modelo `equal` (MMScaler+rbf), ROC-AUC macro con `decision_function` = **0.834** (<0.85 exigido) y la clase 1 da AUC 0.43; con `predict_proba` (Platt) = **0.932**, PR-AUC macro 0.709. Sucede en los 4 modelos probados (0.82–0.85 frente a 0.91–0.94). | **ROC/PR/AUC se calculan con `predict_proba`** (el ajuste final siempre usa `probability=True, random_state=2025`, por lo que es determinista). `decision_function` solo es respaldo si el modelo no tiene `predict_proba`. La **clase** siempre sale de `predict`. Se guarda `score_source` en el JSON de métricas y la UI lo explica en una nota. |
| H2 | `SVC(probability=True)` está **deprecado en sklearn 1.9** (FutureWarning, se elimina en 1.11). | `requirements.txt`: `scikit-learn>=1.4,<1.11`. `KSVC.fit` envuelve el ajuste en `warnings.catch_warnings()` filtrando ese `FutureWarning`. Riesgo registrado en 9.8. |
| H3 | `ml/search.py::import_search_csv` solo entiende el prefijo `svr__`; el CSV de clasificación usa `svc__`. | Se generaliza (ver 5.5). Falla con `KeyError` si no se hace. |
| H4 | En el notebook los kernels `chi2`, `laplacian` y `sigmoid` se pasan como *callables* de sklearn (`chi2_kernel`, `laplacian_kernel`, `sigmoid_kernel`), que **ignoran `gamma`** de la rejilla (usan sus valores por defecto). Nuestros kernels sí usan `gamma`. Al reentrenar los modelos importados con esos 3 kernels la accuracy NO reproduce la del CSV (equal: chi2 0.8276 frente a 0.8046; laplacian 0.5632 frente a 0.7931; sigmoid 0.7701 frente a 0.7126). | No se replica el defecto. Las pruebas de aceptación usan solo los pares que sí reproducen (rbf, radial_basic, cosine, y los demás verificados). La UI de importación muestra el aviso: «Los kernels chi2, laplacian y sigmoid del notebook ignoraban gamma; al reentrenar pueden diferir de la accuracy importada». |
| H5 | `colorize()` deja RGB azul (0,0,255) en píxeles con alfa 0 → halo del KMZ. | `apply_opacity` pone RGB=0 con alfa 0 y `export_all` rellena (“sangrado”) el color de los píxeles transparentes antes de reproyectar y los vuelve a poner a 0 después (ver 2.3). |
| H6 | El bug 3 se debe a que Google Maps pone `position:relative` inline al div del mapa (anexo del diagnóstico). | Wrapper posicionado + div del mapa con `width/height:100%` + `min-height:360px` en TODOS los mapas (sección 3). |
| H7 | `page_modelado.js` usa `m.id`, `m.r2`… pero `apiFetch` devuelve `{ok, model:{...}}`; hoy imprime «Modelo #undefined». | Corregir: `const mod = res.model`. |
| H8 | `ParameterSampler` con rejillas más pequeñas que `n_iter` (kernels `linear`, `chisq`, `cosine`, solo C: 10 combinaciones) devuelve menos candidatos que `n_iter`; el total de progreso actual (`pares × n_iter`) quedaría mal. | Calcular los candidatos de todos los pares ANTES del bucle y `total = sum(len(candidatos))`. |
| H9 | Los endpoints públicos POST no pueden exigir CSRF (no hay sesión). | Añadir `public.predict` y `public.predict_csv` a `CSRF_EXEMPT_ENDPOINTS` en `auth_jwt.py`. |

### 0.3 Constantes y configuración nuevas
`app/constants.py` (NUEVO):
```python
"""Constantes compartidas del sprint 3."""
TASK_REG = "regresion"
TASK_CLF = "clasificacion"
TASK_TYPES = (TASK_REG, TASK_CLF)
TASK_LABELS = {TASK_REG: "Regresión", TASK_CLF: "Clasificación"}
SEED = 2025
```
`app/config.py` (añadir a `Config`, sin tocar lo demás):
```python
APP_VERSION = "3.0.0"
PUBLIC_PREDICT_PER_MIN = _env_int("PUBLIC_PREDICT_PER_MIN", 30)
PUBLIC_SAMPLE_PER_MIN = _env_int("PUBLIC_SAMPLE_PER_MIN", 120)
PUBLIC_BATCH_MAX_ROWS = _env_int("PUBLIC_BATCH_MAX_ROWS", 200)
ADMIN_BATCH_MAX_ROWS = _env_int("ADMIN_BATCH_MAX_ROWS", 2000)
PREDICT_CSV_MAX_KB = _env_int("PREDICT_CSV_MAX_KB", 1024)
```
Añadir las mismas 5 variables comentadas a `.env.example` (sin `APP_VERSION`). `requirements.txt`: cambiar `scikit-learn>=1.4` por `scikit-learn>=1.4,<1.11`; añadir `playwright>=1.40` como comentario de dependencia opcional de pruebas (`# playwright>=1.40  (solo pruebas e2e)`).

`app/__init__.py` (create_app):
1. Importar `url_for` de flask. Tras `app.jinja_env.filters["fmt"]` añadir:
```python
app.jinja_env.globals["asset"] = lambda path: url_for("static", filename=path, v=current_app.config["APP_VERSION"])
app.jinja_env.globals["TASK_LABELS"] = TASK_LABELS
```
(`from .constants import TASK_LABELS`). En `inject_globals()` añadir `"APP_VERSION": current_app.config["APP_VERSION"]`.
2. Reemplazar la importación `ensure_schema` de `auth_jwt` por `from .schema import ensure_schema` (ver sección 8) y en el mapa del filtro `es` añadir `"regresion": "regresión", "clasificacion": "clasificación"`.

---

## 1. Vendor local (HU-S3-B1)

### 1.1 Estructura final (todo bajo `app/static/vendor/`)
```
vendor/
  VERSIONS.txt
  bootstrap/   css/bootstrap.min.css  js/bootstrap.bundle.min.js  LICENSE
  fontawesome/ css/all.min.css  webfonts/{fa-brands-400,fa-regular-400,fa-solid-900,fa-v4compatibility}.{woff2,ttf}  LICENSE.txt
  highcharts/  highcharts.js  highcharts-more.js  LICENSE.txt
               modules/{heatmap,exporting,offline-exporting,export-data,accessibility}.js
  fonts/       fonts.css  *.woff2 (8 ficheros)  LICENSE-plus-jakarta-sans  LICENSE-source-serif-4
```
Versiones (las de `/tmp/vendor_src/node_modules`, NO `/tmp/cdn`): Bootstrap 5.3.3 (MIT), Font Awesome Free 6.5.2 (CC BY 4.0 iconos, SIL OFL 1.1 fuentes, MIT código), Highcharts 12.6.2 (licencia Highsoft, uso académico/no comercial), Plus Jakarta Sans 5.3.1 y Source Serif 4 5.3.2 (Fontsource, SIL OFL 1.1).

### 1.2 Comandos exactos (ejecutar una vez desde `/home/claude/landsat/app_web`)
```bash
V=/tmp/vendor_src/node_modules
D=app/static/vendor
mkdir -p $D/bootstrap/css $D/bootstrap/js $D/fontawesome/css $D/fontawesome/webfonts $D/highcharts/modules $D/fonts
# Bootstrap
cp $V/bootstrap/dist/css/bootstrap.min.css       $D/bootstrap/css/
cp $V/bootstrap/dist/js/bootstrap.bundle.min.js  $D/bootstrap/js/
cp $V/bootstrap/LICENSE                          $D/bootstrap/LICENSE
# Font Awesome 6.5.2 (todos los webfonts: all.min.css referencia .woff2 y .ttf)
cp $V/@fortawesome/fontawesome-free/css/all.min.css   $D/fontawesome/css/
cp $V/@fortawesome/fontawesome-free/webfonts/*        $D/fontawesome/webfonts/
cp $V/@fortawesome/fontawesome-free/LICENSE.txt       $D/fontawesome/LICENSE.txt
# Highcharts 12.6.2
cp $V/highcharts/highcharts.js $V/highcharts/highcharts-more.js $D/highcharts/
for m in heatmap exporting offline-exporting export-data accessibility; do cp $V/highcharts/modules/$m.js $D/highcharts/modules/; done
cp $V/highcharts/LICENSE.txt $D/highcharts/LICENSE.txt
# Fuentes (woff2 latin)
for w in 400 500 600 700 800; do cp $V/@fontsource/plus-jakarta-sans/files/plus-jakarta-sans-latin-$w-normal.woff2 $D/fonts/; done
cp $V/@fontsource/source-serif-4/files/source-serif-4-latin-400-normal.woff2 $D/fonts/
cp $V/@fontsource/source-serif-4/files/source-serif-4-latin-600-normal.woff2 $D/fonts/
cp $V/@fontsource/source-serif-4/files/source-serif-4-latin-400-italic.woff2 $D/fonts/
cp $V/@fontsource/plus-jakarta-sans/LICENSE $D/fonts/LICENSE-plus-jakarta-sans
cp $V/@fontsource/source-serif-4/LICENSE   $D/fonts/LICENSE-source-serif-4
# Quitar las referencias a mapas de fuente (evita 404 en DevTools)
sed -i '/^\/\*# sourceMappingURL=.*\*\/$/d' $D/bootstrap/css/bootstrap.min.css
sed -i '/^\/\/# sourceMappingURL=/d' $D/bootstrap/js/bootstrap.bundle.min.js $D/highcharts/highcharts.js $D/highcharts/highcharts-more.js $D/highcharts/modules/*.js
```
`$D/VERSIONS.txt` (texto literal):
```
Recursos de terceros servidos localmente (sin CDN). La única carga externa de la aplicación es la API de Google Maps JS (maps.googleapis.com).
Bootstrap 5.3.3 .......... MIT .......................... bootstrap/LICENSE
Font Awesome Free 6.5.2 .. CC BY 4.0 / SIL OFL 1.1 / MIT . fontawesome/LICENSE.txt
Highcharts 12.6.2 ........ Highsoft (no comercial/académico; el uso comercial requiere licencia) . highcharts/LICENSE.txt
Plus Jakarta Sans 5.3.1 .. SIL OFL 1.1 (Fontsource) ...... fonts/LICENSE-plus-jakarta-sans
Source Serif 4 5.3.2 ..... SIL OFL 1.1 (Fontsource) ...... fonts/LICENSE-source-serif-4
```

### 1.3 `app/static/vendor/fonts/fonts.css` (literal)
```css
/* Fuentes locales (Fontsource, SIL OFL 1.1). Solo el subconjunto latin: cubre el español. */
@font-face{font-family:"Plus Jakarta Sans";font-style:normal;font-display:swap;font-weight:400;src:url(./plus-jakarta-sans-latin-400-normal.woff2) format("woff2");}
@font-face{font-family:"Plus Jakarta Sans";font-style:normal;font-display:swap;font-weight:500;src:url(./plus-jakarta-sans-latin-500-normal.woff2) format("woff2");}
@font-face{font-family:"Plus Jakarta Sans";font-style:normal;font-display:swap;font-weight:600;src:url(./plus-jakarta-sans-latin-600-normal.woff2) format("woff2");}
@font-face{font-family:"Plus Jakarta Sans";font-style:normal;font-display:swap;font-weight:700;src:url(./plus-jakarta-sans-latin-700-normal.woff2) format("woff2");}
@font-face{font-family:"Plus Jakarta Sans";font-style:normal;font-display:swap;font-weight:800;src:url(./plus-jakarta-sans-latin-800-normal.woff2) format("woff2");}
@font-face{font-family:"Source Serif 4";font-style:normal;font-display:swap;font-weight:400;src:url(./source-serif-4-latin-400-normal.woff2) format("woff2");}
@font-face{font-family:"Source Serif 4";font-style:normal;font-display:swap;font-weight:600;src:url(./source-serif-4-latin-600-normal.woff2) format("woff2");}
@font-face{font-family:"Source Serif 4";font-style:italic;font-display:swap;font-weight:400;src:url(./source-serif-4-latin-400-italic.woff2) format("woff2");}
```

### 1.4 `templates/base.html` (cambios exactos)
Sustituir TODO el bloque desde `<link rel="preconnect"…>` hasta `<link href="{{ url_for('static', filename='css/app.css') }}" …>` por:
```html
  <link rel="icon" type="image/svg+xml" href="{{ asset('img/favicon.svg') }}">
  <link rel="stylesheet" href="{{ asset('vendor/fonts/fonts.css') }}">
  <link rel="stylesheet" href="{{ asset('vendor/bootstrap/css/bootstrap.min.css') }}">
  <link rel="stylesheet" href="{{ asset('vendor/fontawesome/css/all.min.css') }}">
  <link rel="stylesheet" href="{{ asset('css/app.css') }}">
```
(eliminar el `<link rel="icon" …>` anterior para no duplicarlo). Sustituir los `<script src=…>` finales (Highcharts CDN, Bootstrap CDN, common/charts/maps) por, **en este orden**:
```html
<script>window.APP = {{ {'csrf': csrf_token(), 'pid': (project.id if (project is defined and project) else None), 'mapsKey': GOOGLE_MAPS_API_KEY, 'taskType': (project.task_type if (project is defined and project) else None)}|tojson }};</script>
<script src="{{ asset('vendor/highcharts/highcharts.js') }}"></script>
<script src="{{ asset('vendor/highcharts/highcharts-more.js') }}"></script>
<script src="{{ asset('vendor/highcharts/modules/heatmap.js') }}"></script>
<script src="{{ asset('vendor/highcharts/modules/exporting.js') }}"></script>
<script src="{{ asset('vendor/highcharts/modules/offline-exporting.js') }}"></script>
<script src="{{ asset('vendor/highcharts/modules/export-data.js') }}"></script>
<script src="{{ asset('vendor/highcharts/modules/accessibility.js') }}"></script>
<script src="{{ asset('vendor/bootstrap/js/bootstrap.bundle.min.js') }}"></script>
<script src="{{ asset('js/common.js') }}"></script>
<script src="{{ asset('js/charts.js') }}"></script>
<script src="{{ asset('js/charts_clf.js') }}"></script>
<script src="{{ asset('js/maps.js') }}"></script>
<script src="{{ asset('js/map_tools.js') }}"></script>
{% block scripts %}{% endblock %}
```
Además, todos los `url_for('static', filename=…)` restantes de `base.html`, `_macros.html`, `auth/*.html`, `error.html` y de los `{% block scripts %}` de cada plantilla (`page_*.js`) pasan a `asset('…')` (mismo `filename`). Los enlaces `<a href="https://…">` del pie (UNIR, Highcharts, redes) **se conservan**.

### 1.5 `templates/public/map.html` (cabecera y scripts; el cuerpo se reescribe en 3.3)
Eliminar `preconnect`, Google Fonts, jsDelivr y cdnjs; usar el mismo juego de 5 `<link>` de 1.4 (con `asset()`), y al final `common.js`, `maps.js`, `map_tools.js` (solo si `dep.allow_public_predict` o siempre: **siempre**, también sirve el clic) y `page_public.js`, todos con `asset()`. La página pública NO carga Highcharts ni Bootstrap JS.

### 1.6 Highcharts local y sin servidor de exportación (`static/js/charts.js`)
Dentro del `Highcharts.setOptions({...})` existente añadir:
```js
exporting: {
  fallbackToExportServer: false,
  libURL: "/static/vendor/highcharts/lib",
  buttons: { contextButton: { menuItems: ["viewFullscreen", "printChart", "separator", "downloadPNG", "downloadJPEG", "downloadSVG", "separator", "downloadCSV", "downloadXLS"] } },
},
lang: { decimalPoint: ",", thousandsSep: ".", contextButtonTitle: "Menú del gráfico", viewFullscreen: "Pantalla completa", exitFullscreen: "Salir de pantalla completa", printChart: "Imprimir gráfico", downloadPNG: "Descargar PNG", downloadJPEG: "Descargar JPEG", downloadSVG: "Descargar SVG", downloadCSV: "Descargar CSV", downloadXLS: "Descargar XLS", viewData: "Ver tabla de datos", hideData: "Ocultar tabla de datos", noData: "Sin datos", resetZoom: "Restablecer zoom" },
```
No se ofrece PDF (requeriría el servidor de exportación). Highcharts 12 con `accessibility.js` cargado no emite avisos para series estándar; si algún gráfico emitiera «Highcharts warning/error», corregirlo en ese gráfico (típico: categorías duplicadas, datos `null` en heatmap).

### 1.7 Pruebas del apartado 1
* `tests/test_pages_smoke.py`: cambiar el aserto `assert "Plus+Jakarta+Sans" in html` por `assert "vendor/fonts/fonts.css" in html`. Es el único cambio permitido en tests existentes.
* NUEVO `tests/test_assets.py` (todas sin red):
  1. `test_no_external_assets_in_templates`: recorre `app/templates/**/*.html` (texto crudo). Con regex `<(script|link|img|iframe|source)\b[^>]*\b(src|href)=["']([^"']+)["']` extrae URLs; si empiezan por `http://`, `https://` o `//` y su host no es `maps.googleapis.com` → fallo. Las etiquetas `<a href>` no se examinan. Además el texto de ninguna plantilla contiene `preconnect`, `fonts.googleapis`, `jsdelivr`, `cdnjs`, `code.highcharts`.
  2. `test_no_external_assets_in_rendered_pages`: con `admin` (fixture) crea un proyecto y pide `/`, `/projects/new`, `/projects/1`, `/projects/1/{datos,preparacion,modelado,evaluacion,despliegue}`, `/auth/login` (cliente anónimo) y una página pública (fixture `published_dep` de 6.7). Aplica la misma extracción al HTML devuelto.
  3. `test_css_has_no_external_urls`: para `app/static/css/*.css` y `app/static/vendor/**/*.css` ningún `url(` ni `@import` apunta a `http(s)://` ni `//` (las `data:` se ignoran).
  4. `test_own_js_no_external_hosts`: en `app/static/js/*.js` todo `https?://host` tiene host `maps.googleapis.com`.
  5. `test_vendor_files_exist`: del HTML renderizado de `/auth/login` y de la página admin saca todas las URLs `/static/vendor/...` (quitando `?v=`); `client.get()` de cada una → 200. Comprueba además que cada `url(../webfonts/X)` de `all.min.css` y cada `url(./X)` de `fonts.css` existe en disco, y que existen `VERSIONS.txt` y las 5 LICENSE.
  6. `test_fontawesome_classes_exist`: reúne los tokens `fa-[a-z0-9-]+` de plantillas y JS (excluyendo `fa-solid fa-regular fa-brands fa-fw fa-spin fa-lg fa-sm fa-xs fa-2x fa-3x`) y verifica que cada uno aparece como `.fa-<token>` en `all.min.css`.
  7. `test_cache_busting`: el HTML de `/auth/login` contiene `css/app.css?v=3.0.0`, `vendor/bootstrap/css/bootstrap.min.css?v=3.0.0` y `js/common.js?v=3.0.0` (igual a `app.config["APP_VERSION"]`).

---

## 2. Bug KMZ: opacidad y RGB nulo (HU-S3-B2)

### 2.1 `geo/raster.py` (cambios)
Añadir (con `import numpy as np` ya presente):
```python
def apply_opacity(rgba: np.ndarray, opacity: float = 1.0) -> np.ndarray:
    """Alfa interior = round(255*opacity); alfa 0 fuera; RGB = 0 donde el alfa es 0. No modifica la entrada."""
    op = float(opacity)
    if not 0.0 < op <= 1.0:
        raise ValueError("La opacidad debe estar en el intervalo (0, 1]")
    out = np.array(rgba, dtype=np.uint8, copy=True)
    inside = out[..., 3] > 0
    out[..., 3] = np.where(inside, int(round(255 * op)), 0).astype(np.uint8)
    out[~inside, :3] = 0
    return out


def matrix_to_rgba(mat, vmin: float, vmax: float, opacity: float = 1.0) -> np.ndarray:
    return apply_opacity(colorize(mat, vmin, vmax), opacity)


def classes_to_rgba(cls_mat, palette: list[tuple[int, int, int]], opacity: float = 1.0) -> np.ndarray:
    """cls_mat (ny,nx) con índices de clase; <0 o NaN = fuera. palette[k] = (r,g,b) de la clase k."""
    c = np.asarray(cls_mat, dtype=np.float64)
    valid = np.isfinite(c) & (c >= 0)
    idx = np.where(valid, c, 0).astype(np.int64).clip(0, len(palette) - 1)
    pal = np.asarray(palette, dtype=np.uint8)
    out = np.zeros(c.shape + (4,), dtype=np.uint8)
    out[..., :3] = pal[idx]
    out[..., 3] = np.where(valid, 255, 0).astype(np.uint8)
    return apply_opacity(out, opacity)
```
`round(255*0.6)=153`, `round(255*1.0)=255`, `round(255*0.25)=64`.

### 2.2 `geo/colors.py` (solo AÑADIR al final; no tocar lo existente)
```python
def class_palette(k: int) -> list[tuple[int, int, int]]:
    """K colores ordinales (frío → cálido) tomados de la rampa del notebook en los puntos medios (i+0.5)/K."""
    t = (np.arange(int(k)) + 0.5) / int(k)
    rgba = colorize(t, 0.0, 1.0)
    return [tuple(int(c) for c in rgba[i, :3]) for i in range(int(k))]


def class_legend(edges, labels, palette=None) -> list[dict]:
    """[{value:k, color:'#rrggbb', label:'a–b u', lo:e_k, hi:e_k+1}] (value = índice de clase 0-based)."""
    k = len(edges) - 1
    pal = palette or class_palette(k)
    return [{"value": i, "color": to_hex([c / 255.0 for c in pal[i]]), "label": labels[i],
             "lo": float(edges[i]), "hi": float(edges[i + 1])} for i in range(k)]
```
Para K=4 resulta `[(0,64,... )]` (valores exactos los fija la rampa; la prueba comprueba solo que son 4 colores distintos, el primero con B>R y el último con R>B).

### 2.3 `geo/export.py` (cambios)
1. `from .raster import GridSpec, apply_opacity  # noqa: F401` (reexporta `apply_opacity`); `from scipy import ndimage`.
2. Añadir:
```python
def bleed_rgb(rgba: np.ndarray) -> np.ndarray:
    """Copia el color del píxel válido más cercano a los píxeles con alfa 0 (evita halos al interpolar)."""
    out = np.array(rgba, dtype=np.uint8, copy=True)
    inside = out[..., 3] > 0
    if inside.all() or not inside.any():
        return out
    idx = ndimage.distance_transform_edt(~inside, return_distances=False, return_indices=True)
    out[..., :3] = out[idx[0], idx[1], :3]
    return out
```
3. `reproject_to_4326`: dejar el remuestreo (bilineal RGB, `nearest` alfa) y, **después** del `with rasterio.open(dst_tif, "w")`, añadir:
```python
    with rasterio.open(dst_tif, "r+") as dst:
        arr = dst.read()
        arr[:3, arr[3] == 0] = 0
        dst.write(arr)
```
4. `write_kmz(png_4326, bounds_4326, path, name)`: en el KML, entre `<name>` y `<Icon>` del `GroundOverlay` insertar (en este orden, requisito del esquema KML):
```
      <color>ffffffff</color>
      <drawOrder>1</drawOrder>
```
(`ffffffff` = sin tinte; la transparencia va en el PNG).
5. `export_all(rgba, spec, out_dir, name)` conserva firma y salidas. `rgba` llega YA con `apply_opacity`. Secuencia: `write_png(rgba)`, `write_geotiff_3857(rgba)`, escribe `layer_3857_bleed.tmp.tif` con `bleed_rgb(rgba)`, `reproject_to_4326(tmp, tif4326)`, borra el temporal, `rgba_from_tif(tif4326)` → `write_kmz`.

### 2.4 Modelo y servicio
* `Deployment.opacity` (FLOAT NULL). NULL = despliegue antiguo con PNG opaco.
* `services/deployment.py::create_deployments(session, project, model_run, sources, variogram_model, nlags, block_size, user_email=None, opacity=0.6)`: valida `0.1 <= opacity <= 1.0` (si no, `ValueError("La opacidad debe estar entre 0,1 y 1")`) y asigna `dep.opacity = round(float(opacity), 2)`, `dep.task_type = model_run.task_type`.
* Función común (la usan el kriging y «regenerar»):
```python
def render_layers(storage, dep: Deployment, layer: "LayerData", vmin: float, vmax: float,
                  opacity: float, name: str, palette=None) -> dict:
    """Genera PNG/TIF/KMZ de dep.task_type a partir de layer.z / layer.cls y actualiza las rutas de dep."""
    ddir = storage.path("kriging", str(dep.id))
    if dep.task_type == TASK_CLF:
        rgba = classes_to_rgba(layer.cls.astype(float), palette, opacity)   # layer.cls: -1 fuera
    else:
        rgba = matrix_to_rgba(layer.z, vmin, vmax, opacity)
    info = export_all(rgba, layer.spec, ddir, name=name)
    dep.png_path = storage.rel(ddir / info["png"]); dep.tif3857_path = storage.rel(ddir / info["tif3857"])
    dep.tif4326_path = storage.rel(ddir / info["tif4326"]); dep.kmz_path = storage.rel(ddir / info["kmz"])
    dep.bounds_4326_json = json_dumps(info["bounds_4326"]); dep.bounds_3857_json = json_dumps(info["bounds_3857"])
    dep.width, dep.height = info["width"], info["height"]
    dep.opacity = round(float(opacity), 2)
    return info
```
`LayerData` se define en `geo/sample.py` (6.2): campos `z, ss` (ny,nx float64, NaN fuera), `cls` (ny,nx int8, −1 fuera; `None` en regresión) y `spec: GridSpec`.
* **Endpoint «Regenerar capas»** (síncrono, SIN kriging) en `blueprints/deploy.py`:
`POST /projects/<pid>/despliegue/<did>/regenerate` · `@admin_required` · body JSON opcional `{"opacity": 0.6}` (por defecto `dep.opacity` o 0.6; se valida 0.1–1).
  1. `dep.status == "done"` o `fail("El mapa aún no está listo", 400)`.
  2. `layer = services.layers.load_layer(storage, dep, db.session)` (6.2; si falta `layer.npz` lo reconstruye desde `z.npy`/`ss.npy` + malla activa y valida `len(z) == len(gx)`; si no coincide: `fail("La malla activa cambió; ejecute de nuevo el kriging", 400)`); `db.session.commit()` si se creó.
  3. `render_layers(...)` con `vmin=dep.vmin, vmax=dep.vmax`, `palette` = `[hex→rgb]` de `json.loads(dep.classes_json)["colors"]` en clasificación; `name = dep.title or project.name`.
  4. `log_action(..., "regenerar_capas", f"mapa {dep.id} opacidad {op}")`, `commit`, responder `ok(opacity=dep.opacity, overlay_url=...)`.
* UI (`fase6_despliegue.html`): campo «Opacidad de la capa» en `form-kriging` (`<input type="range" id="k-opacity" min="0.1" max="1" step="0.05" value="0.6">` con `<output id="k-opacity-out">0,60</output>`); el JS lo envía como `opacity`. En la tabla de capas, columna «Descargas», botón `btn btn-sm btn-outline-dark` con `data-regenerate="{{ d.id }}"` y título «Regenerar capas (aplica la opacidad sin repetir el kriging)». Si algún `d.opacity is none` y `d.status == 'done'`, alerta `alert-info` sobre la tabla: «Hay mapas generados antes del sprint 3 con capa opaca. Use «Regenerar capas» para aplicar la opacidad (0,6) al PNG, los GeoTIFF y el KMZ.».
* Visualización: el overlay de Google se dibuja con `opacity: 1` porque la transparencia ya está en el PNG; el deslizador del panel es una opacidad **adicional** multiplicativa (valor inicial `1`; para despliegues con `opacity` NULL el inicial es `0.6`). `_meta()` de `api.py` añade `"opacity": dep.opacity` y `"needs_regenerate": dep.opacity is None`.

### 2.5 Pruebas: `tests/test_kmz_alpha.py` (NUEVO)
Datos sintéticos (sin fixtures pesadas): `v = np.full((20,30), np.nan); v[3:17,4:26] = np.linspace(0,1,14*22).reshape(14,22)`; `spec = GridSpec(xmin=-8700000., ymax=200000., dx=5000., dy=5000., nx=30, ny=20)`.
* `test_apply_opacity_values`: op 0.6 → alfas únicos `{0,153}`; op 1.0 → `{0,255}`; op 0.25 → `{0,64}`; RGB==0 donde alfa==0; op 0 y 1.2 → `ValueError`; la entrada no se muta.
* `test_matrix_to_rgba_default_opacity_is_255`: `matrix_to_rgba(v,0,1)[...,3]` ⊂ {0,255}.
* `test_kmz_alpha[0.6|1.0]`: `rgba = matrix_to_rgba(v,0,1,op)`; `export_all(rgba, spec, tmp_path, "T")`; abre `layer.kmz` con `zipfile`, lee `overlay.png` con PIL: alfa único ⊂ `{0, round(255*op)}` y ≥1 píxel opaco; `(alpha==0)` ⇒ RGB (0,0,0) (**sin azul**); `(alpha>0)` ⇒ ninguna suma RGB ==0 (sin borde negro); `doc.kml` contiene `<color>ffffffff</color>` y `<drawOrder>1</drawOrder>`; `layer.png`, `layer_3857.tif` (banda 4) y `layer_4326.tif` tienen el mismo conjunto de alfas, y en los 3 RGB=0 donde alfa=0.
* `test_classes_to_rgba`: matriz con clases 0..3 y −1; alfa 153 en clases, 0 fuera; el color del píxel clase k es `palette[k]`.
* `test_class_palette_and_legend`: `class_palette(4)` → 4 colores distintos; primero `b>r`, último `r>b`; `class_legend(edges, labels)` devuelve 4 dicts con `value` 0..3 y `color` `^#[0-9a-f]{6}$`.
* `test_regenerate_endpoint` (en `test_sample_predict.py`, 6.7): con el despliegue de la fixture, `opacity` se pone a NULL, `POST …/regenerate {"opacity":0.6}` → 200, `dep.opacity==0.6` y el alfa del PNG es {0,153}.

---

## 3. Bug del mapa de altura 0 (HU-S3-B3)

### 3.1 Causa y regla
Google Maps añade `style="position: relative; overflow: hidden;"` al div que recibe en `new google.maps.Map(div)`. Si la altura de ese div dependía de `position:fixed/absolute` + `top/bottom`, al pasar a `relative` colapsa a 0. **Regla obligatoria para TODOS los mapas:** el div del mapa (`.map-canvas`) nunca depende de su propio `position`; vive dentro de un contenedor posicionado con altura definida (`.map-wrap` / `.public-main`) y solo declara `width:100%; height:100%; min-height:360px`.

### 3.2 Macro `_macros.html::map_box` (reemplazo exacto)
```jinja
{% macro map_box(id, height=480) -%}
<div class="map-box map-wrap" style="--map-h: {{ height }}px;">
  <div id="{{ id }}" class="map-canvas"></div>
</div>
{%- endmacro %}
```
Los `id` (`map-data`, `map-eval`, `map-deploy`) no cambian, por lo que el JS existente sigue funcionando. Las plantillas que llaman `map_box('…', 520)` / `480` se dejan igual. **Prohibido** poner `style="height…"` en el div con `id` del mapa.

### 3.3 `public/map.html`: cuerpo (reemplazo completo de `<body>` hasta `</body>`)
```html
<body class="public-body">
<header class="public-header">
  <a href="{{ url_for('projects.index') }}"><img src="{{ asset('img/logo-unir-blanco.svg') }}" alt="UNIR - La Universidad en Internet"></a>
  <span class="title text-truncate">{{ dep.title }}</span>
</header>
<main class="public-main">
  <div id="public-map" class="public-map"></div>
  <aside class="public-panel card shadow-sm" aria-label="Panel del mapa">
    <div class="card-body">
      <h1 class="h5 mb-1">{{ dep.title }}</h1>
      <p class="small text-muted mb-2">{{ dep.description or '' }}</p>
      <div id="public-legend" class="mb-2"></div>
      <label class="form-label small mb-0" for="opacity">Opacidad adicional</label>
      <input type="range" class="form-range" id="opacity" min="0" max="1" step="0.05" value="{{ '1' if dep.opacity else '0.6' }}">
      <div class="small text-muted mb-2"><i class="fa-solid fa-hand-pointer me-1"></i>Haga clic en el mapa para consultar el valor aproximado en ese punto.</div>
      {% if dep.allow_public_predict %}
      <button type="button" class="btn btn-sm btn-cta w-100 mb-2" id="mt-mode-predict"><i class="fa-solid fa-crosshairs me-1"></i>Predecir punto</button>
      {% include "deploy/_predict_panel.html" %}
      {% endif %}
      <div class="d-grid gap-1 mt-2">
        <a class="btn btn-sm btn-outline-dark" href="{{ url_for('public.download', slug=dep.slug, fmt='png') }}"><i class="fa-solid fa-image me-1"></i>PNG</a>
        <a class="btn btn-sm btn-outline-dark" href="{{ url_for('public.download', slug=dep.slug, fmt='tif3857') }}"><i class="fa-solid fa-file-image me-1"></i>GeoTIFF EPSG:3857</a>
        <a class="btn btn-sm btn-outline-dark" href="{{ url_for('public.download', slug=dep.slug, fmt='tif4326') }}"><i class="fa-solid fa-file-image me-1"></i>GeoTIFF EPSG:4326</a>
        <a class="btn btn-sm btn-primary" href="{{ url_for('public.download', slug=dep.slug, fmt='kmz') }}"><i class="fa-solid fa-earth-americas me-1"></i>KMZ (Google Earth)</a>
      </div>
    </div>
  </aside>
</main>
<footer class="public-footer"><span>© UNIR - Universidad Internacional de La Rioja</span><span>· {{ APP_NAME }}</span></footer>
<script>
  window.PUBLIC = {
    slug: {{ dep.slug|tojson }}, mapsKey: {{ GOOGLE_MAPS_API_KEY|tojson }}, bounds: {{ dep.bounds_4326|tojson }},
    overlay: {{ overlay_url|tojson }}, geojson: {{ url_for('public.geojson', slug=dep.slug)|tojson }},
    legend: {{ legend|tojson }}, units: {{ (dep.units or '')|tojson }}, vmin: {{ dep.vmin|tojson }}, vmax: {{ dep.vmax|tojson }},
    taskType: {{ dep.task_type|tojson }}, targetName: {{ (dep.project.target_name or 'Valor')|tojson }},
    opacityBaked: {{ ('true' if dep.opacity else 'false') }}, allowPredict: {{ ('true' if dep.allow_public_predict else 'false') }},
    urls: { sample: {{ url_for('public.sample', slug=dep.slug)|tojson }}, form: {{ url_for('public.predict_form', slug=dep.slug)|tojson }},
            predict: {{ url_for('public.predict', slug=dep.slug)|tojson }}, csv: {{ url_for('public.predict_csv', slug=dep.slug)|tojson }} }
  };
</script>
<script src="{{ asset('js/common.js') }}"></script>
<script src="{{ asset('js/maps.js') }}"></script>
<script src="{{ asset('js/map_tools.js') }}"></script>
<script src="{{ asset('js/page_public.js') }}"></script>
</body>
```
`public.page` pasa `overlay_url=url_for('public.overlay', slug=slug, v=overlay_version(dep))` y `legend=legend_for(dep)` (2.4/5.9). `overlay_version(dep)` = `int(os.path.getmtime(storage.abs(dep.png_path)))` (0 si falla). Idem `api._meta()["overlay_url"]` con `v=`.

### 3.4 `static/css/app.css`
**Reemplazar** la sección «9. MAPA PÚBLICO» completa por (tokens existentes, nada de `position:fixed` en el mapa):
```css
/* ===== 9. MAPAS: contenedor posicionado + div 100% (nunca depender de position del div que usa Google) ===== */
.map-wrap { position:relative; width:100%; height:var(--map-h,480px); min-height:360px; }
.map-box { border:1px solid var(--line); border-radius:var(--r-md); background:var(--bg-alt); overflow:hidden; }
.map-canvas { width:100%; height:100%; min-height:360px; }

/* ===== 10. MAPA PÚBLICO /p/<slug> ===== */
.public-body { height:100vh; height:100dvh; margin:0; display:flex; flex-direction:column; overflow:hidden; }
.public-header { flex:0 0 56px; height:56px; background:var(--unir-black); border-bottom:3px solid var(--unir-blue); color:#fff; display:flex; align-items:center; gap:1rem; padding:0 var(--sp-4); z-index:10; }
.public-header img { height:32px; width:auto; } .public-header .title { font-weight:600; font-size:.9rem; color:#fff; }
.public-main { position:relative; flex:1 1 auto; min-height:360px; }
.public-map { width:100%; height:100%; min-height:360px; }
.public-panel { position:absolute; top:14px; right:14px; width:320px; max-height:calc(100% - 28px); overflow:auto; z-index:9; }
.public-footer { flex:0 0 30px; height:30px; background:var(--unir-black); color:var(--gray-400); font-size:.7rem; display:flex; align-items:center; justify-content:center; gap:.5rem; z-index:10; }
@media (max-width:600px){ .public-panel{ left:10px; right:10px; width:auto; top:auto; bottom:10px; max-height:46%; } }
```
Y **eliminar** la regla antigua `.map-box { width:100%; border:…; background:… }` de la sección 8 (ahora vive en la sección 9). Añadir al final del fichero los componentes nuevos (sección 10 de este documento recopila todos; aquí los de mapas):
```css
/* ===== 11. LEYENDA DE CLASES, INFOWINDOW, PANEL DE PREDICCIÓN, GRUPOS ===== */
.class-legend { list-style:none; margin:0; padding:0; font-size:var(--fs-sm); }
.class-legend li { display:flex; align-items:center; gap:.5rem; margin:.15rem 0; }
.class-legend .sw { flex:0 0 18px; height:14px; border:1px solid var(--line-strong); border-radius:var(--r-sm); }
.mt-iw { font-size:var(--fs-sm); color:var(--ink); min-width:190px; }
.mt-iw .mt-iw-title { font-weight:700; color:var(--unir-black); }
.mt-iw .mt-iw-muted { color:var(--muted); font-size:var(--fs-xs); }
.mt-iw .mt-iw-warn { color:var(--warn-tx); font-size:var(--fs-xs); }
.map-mode-active { background:var(--unir-blue-dark) !important; color:#fff !important; }
.predict-panel { border:1px solid var(--line); border-left:4px solid var(--coral); border-radius:var(--r-md); background:#fff; padding:var(--sp-3); }
.predict-panel fieldset { border:1px solid var(--line); border-radius:var(--r-md); padding:.5rem .75rem; margin-bottom:.5rem; }
.predict-panel legend { float:none; width:auto; font-size:var(--fs-sm); font-weight:700; padding:0 .35rem; margin:0; }
.predict-panel .hint { font-size:var(--fs-xs); color:var(--muted); }
.predict-panel td.warn { color:var(--warn-tx); }
.table-group th { background:var(--unir-blue-50) !important; color:var(--unir-blue-deeper); font-size:var(--fs-sm); text-transform:uppercase; letter-spacing:.04em; }
.badge-task { background:var(--unir-blue-100); color:var(--unir-blue-deeper); }
.badge-task.is-clf { background:var(--coral-50); color:var(--coral-dark); }
.group-pill { display:inline-block; font-size:var(--fs-xs); font-weight:700; padding:.05rem .5rem; border-radius:999px; background:var(--bg-alt); color:var(--ink); }
```
Macro nueva en `_macros.html` (insignia del tipo de tarea; se usa en la cabecera de las 6 fases y en el listado):
```jinja
{% macro task_badge(project) -%}
<span class="badge badge-task {{ 'is-clf' if project.task_type == 'clasificacion' }}" title="Tipo de tarea del proyecto">{{ TASK_LABELS.get(project.task_type, 'Regresión') }}</span>
{%- endmacro %}
```
Usarla en `<div class="text-muted small mb-2">{{ project.name }} {{ task_badge(project) }}</div>` de las 5 plantillas de fase (importar la macro), en `fase1_negocio.html` junto al `h1` y en `projects/index.html` junto al nombre.

### 3.5 JS
* `maps.js::initMap`: sin cambios funcionales, **salvo** añadir `fullscreenControl: false` (libera la esquina superior derecha para el panel público).
* `maps.js::addShapeLayer`: el estilo pasa a `{ strokeColor:"#0098CD", strokeWeight:2, fillColor:"#0098CD", fillOpacity:0.08, clickable:false }` (para que el clic llegue al mapa).
* `maps.js::addOverlay(map, url, bounds, opacity)`: valor por defecto de `opacity` = `1` y opciones `{ opacity: …, clickable: false }`.
* `page_datos.js::bindMap` (línea del `setStyle`) añadir `clickable:false` también.

### 3.6 Pruebas
`tests/test_assets.py` (añadir):
* `test_public_layout_css`: lee `app.css`; con una función `rule(sel)` (regex sobre `sel\s*\{([^}]*)\}`) comprueba: `.public-body` contiene `display:flex` y `flex-direction:column`; `.public-main` contiene `position:relative` y `flex:1 1 auto` y `min-height:360px`; `.public-map` contiene `height:100%` y `min-height:360px` y **no** contiene `position`; `.map-wrap` contiene `position:relative`; `.map-canvas` contiene `height:100%`, `width:100%` y `min-height:360px` y no contiene `position`.
* `test_public_html_structure`: página pública (fixture `published_dep`, 6.7): con `html.parser` verificar que existe `body.public-body > main.public-main > div#public-map`.
* `test_map_box_macro_wraps_canvas`: HTML de `/projects/1/despliegue` contiene `class="map-box map-wrap"` con `style="--map-h: 520px;"` y dentro `<div id="map-deploy" class="map-canvas">` sin atributo `style`.

`tests/test_e2e_maps.py` (NUEVO, marca `e2e`, omitir si no hay Chrome/Playwright):
```python
import shutil, threading, pytest
pytest.importorskip("playwright.sync_api")
CHROME = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
pytestmark = [pytest.mark.e2e, pytest.mark.skipif(CHROME is None, reason="No hay Chrome/Chromium")]
```
* Fixture `live(app_with_data)`: `werkzeug.serving.make_server("127.0.0.1", 0, app, threaded=True)` en un hilo `daemon`; devuelve `http://127.0.0.1:<port>`.
* Datos: usuario admin (fixture `admin`), proyecto, `Deployment` publicado mínimo (fixture `published_dep`, 6.7; para el mapa basta con la fila y `bounds_4326_json`; `overlay`/`geojson` pueden dar 404 sin romper la prueba) y un `ModelRun` `status="ok"` con `model_path="x"` (para que la página de Evaluación pinte `map-eval`).
* Navegador: `p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])`; `context.route("**/*", handler)` que **aborta** toda petición cuyo host no sea `127.0.0.1` (así no hay red; la API de Maps falla y `Maps.load()` escribe el aviso dentro de `#public-map`, sin cambiar su tamaño). Para páginas admin: `context.add_cookies([{"name":"access_token","value": admin.get_cookie("access_token").value,"url": base}])`.
* Casos (parametrizar viewport `(1536, 864)` y `(390, 844)`):
  1. `/p/<slug>`: `page.evaluate("document.getElementById('public-map').style.position='relative'")` (simula a Google) y `box = page.locator('#public-map').bounding_box()` → `box["height"] >= 360` y, en escritorio, `box["height"] >= 0.5 * 864`; `box["width"] >= 0.9 * viewport_width`.
  2. `/projects/1/despliegue`: igual con `#map-deploy` (`height >= 360`).
  3. `/projects/1/evaluacion`: `#map-eval` (`height >= 360`).
  4. `/projects/1/datos`: `page.click("#tab-mapa")`, esperar 500 ms, `#map-data` (`height >= 360`).
* Además en cada página: `page.on("console", …)` acumula mensajes `error` que NO contengan `maps`/`Google`/`ERR_FAILED`/`GOOGLE_MAPS_API_KEY`; al final la lista debe estar vacía (cubre CA6: sin errores propios de JS).

---

## 4. Grupos de columnas (HU-S3-F3)

### 4.1 Almacenamiento
* `ColumnMapping.column_groups_json` TEXT NULL: objeto JSON `{columna: grupo}` con las columnas **tal y como están en `data/dataset_3857.csv`** (`x`, `y` y el resto con su nombre original). Claves de grupo (constantes en `services/column_groups.py`): `GROUP_KEYS = ("coordenadas", "reflectancia", "termica", "otras", "objetivo")`, `GROUP_LABELS = {"coordenadas":"Coordenadas","reflectancia":"Reflectancia (0–1)","termica":"Térmica","otras":"Otras","objetivo":"Objetivo"}`.
* `ColumnMapping.groups_confirmed` BOOLEAN NOT NULL DEFAULT false.
* Propiedad en el modelo: `ColumnMapping.column_groups -> dict | None` (`json.loads` o `None`).
* Mapeos antiguos (sin grupos): `load_groups()` los autodetecta al leerlos (sin escribir en BD) y los marca `confirmed=False`.

### 4.2 `app/services/column_groups.py` (NUEVO)
```python
THERMAL_NAME = re.compile(r"^(b(and)?_?(10|11)|tir\d*|therm\w*|lst\w*|bt\w*|temp\w*|temperatura\w*)$", re.I)
REFLECT_NAME = re.compile(r"^b(and)?_?\d+$", re.I)
REFLECT_RANGE = (-0.01, 1.01)   # >= 99 % de los valores dentro
```
Funciones (firmas exactas):
```python
def detect_groups(df: pd.DataFrame, x_col: str, y_col: str, target_col: str | None) -> dict:
    """-> {"groups": {col: clave}, "warnings": [str], "ranges": {col: [min, max]}}   (solo columnas numéricas)"""
def validate_groups(payload: dict | None, df_columns, x_col: str, y_col: str, target_col: str | None,
                    detected: dict) -> dict:
    """Normaliza lo enviado por la UI: clave desconocida -> ValueError('Grupo no válido: <g>').
    Fuerza x_col/y_col='coordenadas' y target_col='objetivo'. Columnas sin grupo enviado usan `detected`.
    Devuelve {col: clave} con las claves ya renombradas al CSV 3857 (x_col->'x', y_col->'y')."""
def load_groups(storage, mapping) -> dict:
    """-> {"groups": {col: clave}, "confirmed": bool, "warnings": [str]}. Si mapping.column_groups existe lo usa;
    si no, lee data/dataset_3857.csv y llama detect_groups(df, 'x', 'y', mapping.target_col)."""
def ordered_groups(groups: dict, cols: list[str]) -> list[dict]:
    """-> [{"key","label","cols":[...]}] en el orden GROUP_KEYS, solo grupos no vacíos; columnas sin grupo -> 'otras'."""
def current_groups(session, storage, project) -> dict:
    """Grupos del dataset activo ({} si no hay mapeo). Para guardar en ModelRun.feature_ranges_json."""
```
Reglas de `detect_groups` (en este orden por columna numérica distinta de x/y/objetivo):
1. `THERMAL_NAME` → `termica`.
2. `REFLECT_NAME` y ≥99 % de los valores finitos en `[-0.01, 1.01]` → `reflectancia`.
3. `REFLECT_NAME` fuera de ese rango → `termica` y aviso: `f"{col}: valores {mn:.1f}–{mx:.1f} fuera de [0, 1]; parece térmica{sufijo}"` con `sufijo = " (temperatura de brillo, K)"` si la media está en `[200, 400]`, si no `""` (ejemplo: «band6: valores 286.1–302.2 fuera de [0, 1]; parece térmica (temperatura de brillo, K)»).
4. Resto → `otras`. `x_col`,`y_col` → `coordenadas`; `target_col` → `objetivo`.
`ranges[col] = [min, max]` (float, redondeado a 6 decimales) de todas las numéricas.

### 4.3 Cambios en servicios y rutas
* `geo/mapping.py::MappingProposal`: añadir campos `groups: dict = field(default_factory=dict)`, `group_warnings: list = field(default_factory=list)`, `ranges: dict = field(default_factory=dict)` y volcarlos en `to_dict()`.
* `services/datasets.py`: nueva `propose(df, bbox, is_grid=False)` = `detect_xy_mapping(...)` + `detect_groups(df, p.x_col, p.y_col, p.target_col)` rellenando `p.groups/group_warnings/ranges` (claves = nombres originales del CSV). `ingest_csv` usa `propose`.
* `save_dataset_mapping`: tras validar, `det = detect_groups(df, x_col, y_col, target)`; `groups = validate_groups(payload.get("column_groups"), df.columns, x_col, y_col, target, det)`; al crear `ColumnMapping(...)` añadir `column_groups_json=json_dumps(groups)` y `groups_confirmed=bool(payload.get("column_groups"))` (si la UI manda grupos el usuario los ha confirmado). Devolver además `"groups_warnings": det["warnings"]` en el resultado.
* `blueprints/data.py::page`: calcula `raw` (ya existe) y para `sel` añade `groups` (de `m.column_groups` traduciendo `x→x_col`, `y→y_col`, o de `detect_groups(raw, …)`), `groups_confirmed`, `group_warnings`, `ranges`. El JSON de `POST /datos/csv` añade `groups`, `group_warnings`, `ranges` en `proposal`.
* `blueprints/api.py` (EDA) usa `load_groups(storage_for(project), ds.mapping)["groups"]`:
  * `GET /api/projects/<pid>/eda/stats` → `eda.stats(df, cols, groups)`: cada fila añade `"group": clave`; la respuesta añade `"groups": [{"key","label","cols"}]` (de `ordered_groups`) y `rows` ordenadas por grupo.
  * NUEVO `GET /api/projects/<pid>/eda/box-groups` → `{"ok":true,"charts":[{"group":"reflectancia","label":"Reflectancia (0–1)","categories":[...],"data":[[min,q1,med,q3,max],...],"outliers":[[i,v],...]}, …]}` con un gráfico por grupo no vacío entre `reflectancia`, `termica`, `otras`, `objetivo` (nunca coordenadas). Usa `eda.boxplot(df, cols)`. `GET /eda/box` se conserva.
  * `GET /eda/corr`: `eda.corr(df, cols)` recibe las columnas ya ordenadas por `ordered_groups` y añade `"label_groups": [clave por etiqueta]`.
* `blueprints/prep.py::page`: pasa `feature_groups = ordered_groups(groups, features)` y `groups_confirmed`/`group_warnings` (de `load_groups`).

### 4.4 UI
**Pestaña «Mapeo» (`data/fase2_datos.html`)**: sustituir el bloque «Variables predictoras» (chips `#m-features`) por:
```html
<div class="col-12">
  <label class="form-label fw-semibold">Variables predictoras y grupo de columnas</label>
  {% if not sel.groups_confirmed %}<div class="alert alert-info small py-2 mb-2"><i class="fa-solid fa-circle-info me-1"></i>Los grupos son una propuesta automática y están <strong>sin confirmar</strong>: revíselos y pulse «Confirmar mapeo».</div>{% endif %}
  {% for w in (sel.group_warnings or []) %}<div class="alert alert-warning small py-2 mb-2"><i class="fa-solid fa-triangle-exclamation me-1"></i>{{ w }}</div>{% endfor %}
  <table class="table table-sm align-middle" id="m-groups">
    <thead><tr><th>Usar</th><th>Columna</th><th>Grupo</th><th>Rango observado</th></tr></thead>
    <tbody>
    {% for c in numeric %}
      {% set g = sel.groups.get(c, 'otras') %}{% set rg = (sel.ranges or {}).get(c) %}
      <tr data-col="{{ c }}" data-out01="{{ '1' if rg and (rg[0] < -0.01 or rg[1] > 1.01) else '0' }}">
        <td><input class="form-check-input m-feat" type="checkbox" value="{{ c }}" {{ 'checked' if c in sel.feature_cols }}></td>
        <td><code>{{ c }}</code></td>
        <td><select class="form-select form-select-sm m-group" data-col="{{ c }}">
              {% for k, lab in [('reflectancia','Reflectancia (0–1)'),('termica','Térmica'),('otras','Otras')] %}<option value="{{ k }}" {{ 'selected' if g == k }}>{{ lab }}</option>{% endfor %}
            </select><span class="group-pill m-fixed" hidden></span>
            <div class="hint text-danger small m-hint" hidden>Valores fuera de [0, 1]: no parece reflectancia.</div></td>
        <td class="small text-muted">{{ ('%.4g – %.4g' % (rg[0], rg[1])) if rg else '—' }}</td>
      </tr>
    {% endfor %}
    </tbody>
  </table>
</div>
```
`page_datos.js`:
* `refreshGroupRows()` (se llama al cargar, tras `applyProposal` y en `change` de `#m-x`, `#m-y`, `#m-target`): para cada fila, si `col === m-x|m-y` → ocultar el `select`, mostrar `.m-fixed` con texto «Coordenadas»; si `col === m-target` → «Objetivo»; si no → mostrar el `select`. Si el `select` está en `reflectancia` y `tr.dataset.out01 === "1"` mostrar `.m-hint`.
* `applyProposal(p)`: además de `m-x/m-y/m-epsg/m-target` marca `.m-feat` según `p.feature_cols` y fija cada `.m-group` desde `p.groups[col]` (si el valor no es una opción, `otras`); llama `(p.group_warnings||[]).forEach(w => toast(w))`.
* `confirmMapping`: `feature_cols` = `.m-feat:checked`; añade `column_groups` = `{col: select.value}` para cada `.m-group` visible (más nada para x/y/objetivo: el servidor los fuerza).
* `renderStats(res)`: agrupa por `res.groups`: antes de las filas de cada grupo inserta `<tr class="table-group"><th colspan="10">{label}</th></tr>`; los `<select>` `#eda-hist-col` y `#eda-scatter-col` se rellenan con `<optgroup label="{label}">` por grupo (excluyendo `coordenadas` del selector de dispersión no es necesario; se incluyen todos).
* Boxplots: reemplazar la tarjeta única `#chart-box` por `<div class="row g-3" id="box-groups"></div>`; `loadStats()` llama a `/eda/box-groups` y por cada `chart` crea `<div class="col-lg-6"><div class="card app-card"><div class="card-header">Boxplot · {label}</div><div class="card-body"><div class="chart" id="chart-box-{group}"></div></div></div></div>` y llama `Charts.boxplot(el, chart)`. Para `reflectancia` el título del eje Y es «Reflectancia (0–1)».
**Preparación (`prep/fase3_preparacion.html`)**: sustituir los chips por
```html
{% for g in feature_groups %}{% if g.key != 'objetivo' %}
<div class="mb-2"><label class="chip fw-semibold"><input type="checkbox" data-group-toggle="{{ g.key }}" checked> {{ g.label }} (seleccionar todo)</label>
  <div class="d-flex flex-wrap gap-2 mt-1 ms-3">
    {% for f in g.cols %}{% if f != target %}<label class="chip"><input type="checkbox" name="feature_cols" data-group="{{ g.key }}" value="{{ f }}" checked> {{ f }}</label>{% endif %}{% endfor %}
  </div></div>
{% endif %}{% endfor %}
{% if not groups_confirmed %}<div class="alert alert-info small">Grupos sin confirmar: confirme el mapeo en <a href="{{ url_for('data.page', pid=project.id) }}">Datos</a>.</div>{% endif %}
```
y en `page_preparacion.js` el manejador: el `change` de `[data-group-toggle]` marca/desmarca todos los `input[data-group=<clave>]`; el `change` de un miembro actualiza el estado del `toggle` (`indeterminate` si mezcla).

---

## 5. Clasificación completa (HU-S3-F1)

### 5.1 Modelos SQLAlchemy (`app/models.py`) — columnas nuevas (todas con `server_default` para que `create_all` y la migración coincidan)
Añadir estas columnas (el resto de cada clase no cambia). Importar `from sqlalchemy import text` solo si se usa `server_default=text(...)`; aquí se usan literales.

```python
# Project
task_type = db.Column(db.String(14), default="regresion", server_default="regresion", nullable=False)

# ColumnMapping
column_groups_json = db.Column(db.Text, nullable=True)
groups_confirmed = db.Column(db.Boolean, default=False, server_default=db.false(), nullable=False)
@property
def column_groups(self) -> dict | None:
    return json.loads(self.column_groups_json) if self.column_groups_json else None

# Preparation
task_type = db.Column(db.String(14), default="regresion", server_default="regresion", nullable=False)
n_classes = db.Column(db.Integer, nullable=True)                 # clases efectivas
discretize_strategy = db.Column(db.String(10), nullable=True)
class_edges_json = db.Column(db.Text, nullable=True)             # [e0..eK]
class_labels_json = db.Column(db.Text, nullable=True)            # ["188.5–203.2 kW/m²", ...]
class_counts_json = db.Column(db.Text, nullable=True)            # sobre los datos limpios completos
stratify = db.Column(db.Boolean, default=False, server_default=db.false(), nullable=False)
feature_ranges_json = db.Column(db.Text, nullable=True)          # {"names","min","max","mean","groups"} (train)
@property
def class_edges(self) -> list: return json.loads(self.class_edges_json or "[]")
@property
def class_labels(self) -> list: return json.loads(self.class_labels_json or "[]")
@property
def class_counts(self) -> list: return json.loads(self.class_counts_json or "[]")

# ModelRun
task_type = db.Column(db.String(14), default="regresion", server_default="regresion", nullable=False)
cv_scoring = db.Column(db.String(20), nullable=True)             # NULL = r2 (regresión)
accuracy = db.Column(db.Float); balanced_accuracy = db.Column(db.Float); f1_macro = db.Column(db.Float)
f1_weighted = db.Column(db.Float); roc_auc_macro = db.Column(db.Float); pr_auc_macro = db.Column(db.Float)
accuracy_train = db.Column(db.Float)
metrics_path = db.Column(db.String(500), nullable=True)          # models/<id>_metrics.json
feature_ranges_json = db.Column(db.Text, nullable=True)          # igual contrato que Preparation
@property
def feature_ranges(self) -> dict | None:
    return json.loads(self.feature_ranges_json) if self.feature_ranges_json else None

# Deployment
task_type = db.Column(db.String(14), default="regresion", server_default="regresion", nullable=False)
opacity = db.Column(db.Float, nullable=True)                     # NULL = despliegue antiguo (PNG opaco)
layer_path = db.Column(db.String(500), nullable=True)            # kriging/<id>/layer.npz
cls_path = db.Column(db.String(500), nullable=True)              # kriging/<id>/cls.npy (solo clasificación)
classes_json = db.Column(db.Text, nullable=True)                 # {"edges","labels","mids","colors","counts"}
allow_public_predict = db.Column(db.Boolean, default=False, server_default=db.false(), nullable=False)
@property
def classes(self) -> dict | None:
    return json.loads(self.classes_json) if self.classes_json else None

# NUEVA tabla
class RateEvent(db.Model):
    __tablename__ = "rate_event"
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(120), nullable=False, index=True)       # "predict:<slug>:<ip>" | "sample:<slug>:<ip>"
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)
```
`feature_ranges_json` (contrato único): `{"names":["x","y","band1",…],"min":[…],"max":[…],"mean":[…],"groups":{"x":"coordenadas","band1":"reflectancia","band6":"termica",…}}` calculado sobre `X_train`, en el orden de `feature_cols`.

### 5.2 Servicio de tipo de tarea (`services/projects.py`, NUEVO)
```python
def set_task_type(session, project, new_type: str, user_email: str | None = None) -> dict:
    """Valida new_type ∈ TASK_TYPES. Si cambia y el modelo seleccionado es de otro tipo: is_selected=False,
    project.selected_model_id=None. Auditoría 'cambiar_tarea'. Devuelve {"changed": bool, "deselected": bool}."""
```
Rutas (`blueprints/projects.py`):
* `_form_values()` añade `"task_type": f.get("task_type") if f.get("task_type") in TASK_TYPES else "regresion"`; en `create` se asigna al `Project`; en `edit` se llama `set_task_type(...)` antes de asignar el resto y, si `deselected`, `flash("El modelo seleccionado era de otro tipo de tarea y se deseleccionó.", "warning")`.
* NUEVO `POST /projects/<pid>/task-type` (`@admin_required`, JSON `{"task_type": "clasificacion"}`) → `ok(task_type=…, changed=…, deselected=…)`; 400 si el valor no es válido.
* `form.html`: añadir antes de «Territorio» un `<select class="form-select" name="task_type" id="task_type">` con opciones «Regresión (predecir un valor continuo)» y «Clasificación (predecir un intervalo de valores)»; ayuda: «Se puede cambiar después; los modelos y mapas de cada tipo se conservan por separado.».
* `fase1_negocio.html`: fila `<dt>Tipo de tarea</dt><dd>{{ task_badge(project) }}</dd>` en el `dl` y, bajo «Estado», tarjeta «Tipo de tarea» con el `select` `#task-type-select` + botón «Cambiar» (`apiFetch('/projects/<pid>/task-type', {json})`, luego `location.reload()`); script inline mínimo en `{% block scripts %}`.

### 5.3 `ml/discretize.py` (NUEVO, verificado: reproduce bordes/conteos del plan)
```python
"""Discretización del objetivo continuo en clases ordinales (targeter + KBinsDiscretizer)."""
from __future__ import annotations

import warnings
from dataclasses import dataclass, field

import numpy as np
from sklearn.preprocessing import KBinsDiscretizer

STRATEGIES = ("equal", "kmeans", "quantile", "uniform")
MIN_CLASSES, MAX_CLASSES = 2, 10
MIN_PER_CLASS = 5


@dataclass
class Discretization:
    labels_idx: np.ndarray
    edges: list
    counts: list
    mids: list
    labels_txt: list
    n_requested: int
    n_effective: int
    strategy: str
    warnings: list = field(default_factory=list)

    def to_dict(self) -> dict:
        n = int(sum(self.counts))
        return {"strategy": self.strategy, "n_requested": self.n_requested, "n_effective": self.n_effective,
                "edges": self.edges, "counts": self.counts, "mids": self.mids, "labels": self.labels_txt,
                "percents": [round(100.0 * c / n, 2) if n else 0.0 for c in self.counts],
                "warnings": list(self.warnings)}


def format_interval(lo: float, hi: float, units: str = "", decimals: int = 1) -> str:
    return f"{lo:.{decimals}f}–{hi:.{decimals}f} {units}".strip()


def apply_edges(values, edges) -> np.ndarray:
    """Clase de cada valor: [e_i, e_i+1), el máximo y todo lo superior en la última; NaN -> -1."""
    v = np.asarray(values, dtype=np.float64)
    out = np.digitize(v, np.asarray(edges, dtype=np.float64)[1:-1]).astype(np.int64)
    out[~np.isfinite(v)] = -1
    return out


def class_mids(edges) -> np.ndarray:
    e = np.asarray(edges, dtype=np.float64)
    return (e[:-1] + e[1:]) / 2.0


def discretize(y, n_classes: int = 4, strategy: str = "equal", units: str = "") -> Discretization:
    y = np.asarray(y, dtype=np.float64).ravel()
    if strategy not in STRATEGIES:
        raise ValueError(f"Estrategia de discretización desconocida: {strategy}")
    if not MIN_CLASSES <= int(n_classes) <= MAX_CLASSES:
        raise ValueError(f"El número de clases debe estar entre {MIN_CLASSES} y {MAX_CLASSES}")
    if not np.all(np.isfinite(y)):
        raise ValueError("El objetivo contiene valores no finitos")
    n_classes = int(n_classes)
    if float(y.max()) == float(y.min()):
        raise ValueError("El objetivo es constante: no se puede discretizar")
    warns: list[str] = []
    if strategy == "equal":                      # equivale a la función targeter del notebook
        edges = np.linspace(y.min(), y.max(), n_classes + 1)
    else:
        kw = {"subsample": None} if strategy == "kmeans" else (
            {"quantile_method": "linear"} if strategy == "quantile" else {})
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            kb = KBinsDiscretizer(n_bins=n_classes, encode="ordinal", strategy=strategy, **kw)
            kb.fit(y.reshape(-1, 1))
        edges = np.asarray(kb.bin_edges_[0], dtype=np.float64)
        if len(edges) - 1 < n_classes:
            warns.append(f"Se pidieron {n_classes} clases pero solo hay {len(edges) - 1} "
                         "(intervalos de anchura casi nula descartados)")
    k = len(edges) - 1
    if k < MIN_CLASSES:
        raise ValueError("La discretización produjo menos de 2 clases; use otra estrategia o menos clases")
    idx = apply_edges(y, edges)
    counts = np.bincount(idx, minlength=k).astype(int)
    decimals = 1 if float(np.min(np.diff(edges))) >= 0.5 else 3
    labels = [format_interval(edges[i], edges[i + 1], units, decimals) for i in range(k)]
    for i, c in enumerate(counts):
        if c == 0:
            warns.append(f"La clase {i + 1} ({labels[i]}) no tiene muestras")
        elif c < MIN_PER_CLASS:
            warns.append(f"La clase {i + 1} ({labels[i]}) tiene solo {c} muestras (< {MIN_PER_CLASS}): "
                         "la validación cruzada puede ser inestable")
    return Discretization(labels_idx=idx, edges=[float(e) for e in edges], counts=[int(c) for c in counts],
                          mids=[float(m) for m in class_mids(edges)], labels_txt=labels,
                          n_requested=n_classes, n_effective=k, strategy=strategy, warnings=warns)
```
Valores verificados sobre `landsat_model.csv` (`value`, 434 filas, unidades `kW/m²`):
| estrategia | bordes | conteos |
|---|---|---|
| equal y uniform | 188.5, 203.2, 217.9, 232.6, 247.3 | 251, 37, 67, 79 |
| kmeans | 188.5, 203.77045, 218.65551, 231.76132, 247.3 | 253, 36, 59, 86 |
| quantile | 188.5, 196.3, 199.1, 228.3, 247.3 | 102, 114, 109, 109 |
`labels_txt[0]` (equal) = `"188.5–203.2 kW/m²"`. Las clases se numeran 0-based en datos/API y 1-based («Clase 1») en la interfaz.

### 5.4 `ml/estimators.py`: `KSVC` (añadir; `KSVR` solo delega `_resolve_gamma`)
Imports nuevos: `import warnings`, `from sklearn.base import ClassifierMixin`, `from sklearn.svm import SVC`, `from sklearn.utils.metaestimators import available_if`, `from sklearn.utils.multiclass import check_classification_targets`.
```python
def resolve_gamma(gamma, X: np.ndarray) -> float:
    n_features = X.shape[1]
    if isinstance(gamma, str):
        if gamma == "auto":
            return 1.0 / n_features
        if gamma == "scale":
            var = float(X.var())
            return 1.0 / (n_features * var) if var > 0 else 1.0 / n_features
        raise ValueError(f"gamma desconocido: {gamma}")
    return float(gamma)
# KSVR._resolve_gamma(self, X): return resolve_gamma(self.gamma, X)   (comportamiento idéntico)


class KSVC(ClassifierMixin, BaseEstimator):
    """Clasificador SVC con los kernels de Belanche (+ chisq, chi2, laplacian, sigmoid, cosine).
    Solo asigna parámetros en __init__ y no muta kernel/gamma (clone y get_params funcionan)."""

    def __init__(self, kernel="rbf", degree=2, gamma="scale", coef0=0.0, tol=1e-3, C=1.0, shrinking=True,
                 probability=False, cache_size=200, class_weight=None, verbose=False, max_iter=-1,
                 decision_function_shape="ovr", random_state=None):
        self.kernel = kernel; self.degree = degree; self.gamma = gamma; self.coef0 = coef0; self.tol = tol
        self.C = C; self.shrinking = shrinking; self.probability = probability; self.cache_size = cache_size
        self.class_weight = class_weight; self.verbose = verbose; self.max_iter = max_iter
        self.decision_function_shape = decision_function_shape; self.random_state = random_state

    def fit(self, X, y, sample_weight=None):
        X = check_array(X, dtype=np.float64)
        y = np.asarray(y).ravel()
        check_classification_targets(y)
        if np.unique(y).size < 2:
            raise ValueError("Se necesitan al menos 2 clases en el conjunto de entrenamiento")
        name = canonical_name(self.kernel)
        self.kernel_name_ = name
        self.gamma_ = resolve_gamma(self.gamma, X)
        self.n_features_in_ = X.shape[1]
        common = dict(C=self.C, tol=self.tol, shrinking=self.shrinking, probability=self.probability,
                      cache_size=self.cache_size, class_weight=self.class_weight, verbose=self.verbose,
                      max_iter=self.max_iter, decision_function_shape=self.decision_function_shape,
                      random_state=self.random_state)
        with warnings.catch_warnings():     # SVC(probability=True) está deprecado en sklearn >= 1.9
            warnings.filterwarnings("ignore", category=FutureWarning, message=".*probability.*")
            if name in SKLEARN_NATIVE:
                self.kernel_fn_, self.X_fit_ = None, None
                self.svc_ = SVC(kernel=name, degree=self.degree, gamma=self.gamma, coef0=self.coef0, **common)
                self.svc_.fit(X, y, sample_weight=sample_weight)
            else:
                self.kernel_fn_ = make_kernel(name, self.gamma_, degree=self.degree, coef0=self.coef0)
                self.svc_ = SVC(kernel="precomputed", **common)
                self.svc_.fit(self.kernel_fn_(X, X), y, sample_weight=sample_weight)
                self.X_fit_ = X
        self.classes_ = self.svc_.classes_
        return self

    def _apply(self, X, method: str) -> np.ndarray:
        if not hasattr(self, "svc_"):
            raise NotFittedError("El estimador KSVC no está ajustado.")
        X = check_array(X, dtype=np.float64)
        fn = getattr(self.svc_, method)
        if self.kernel_fn_ is None:
            return fn(X)
        parts = [fn(self.kernel_fn_(X[s:s + PREDICT_BLOCK], self.X_fit_)) for s in range(0, X.shape[0], PREDICT_BLOCK)]
        return np.concatenate(parts, axis=0)

    def predict(self, X): return self._apply(X, "predict")
    def decision_function(self, X): return self._apply(X, "decision_function")   # (n,K) si K>2; (n,) si K=2

    @available_if(lambda self: self.probability)
    def predict_proba(self, X): return self._apply(X, "predict_proba")
```
Kernels soportados (los mismos que `KSVR`; nombres canónicos de `canonical_name`): `linear, poly, rbf, polynomial, mrbf, hyperbolic, triangle, radial_basic, rquadratic, canberra(can), truncated(tru), chisq, chi2, laplacian, sigmoid, cosine`. `chisq`/`chi2` exigen datos ≥ 0 → el pipeline inserta el paso `clip` (5.5).

### 5.5 `ml/prepare.py`
* Nuevos imports: `from sklearn.preprocessing import FunctionTransformer`, `from ..constants import TASK_CLF, TASK_REG`, `from .discretize import discretize`, `from .estimators import KSVC, KSVR`.
* Constantes: `NEEDS_NONNEG = {"chisq", "chi2"}` (se **mueve** aquí; `ml/search.py` hace `from .prepare import NEEDS_NONNEG`).
* `PrepConfig` añade al final: `task_type: str = TASK_REG; n_classes: int = 4; discretize_strategy: str = "equal"; stratify: bool = False; units: str = ""`.
* Paso `clip` picklable (función de módulo):
```python
def clip_nonneg(X):
    return np.clip(X, 0.0, None)

def make_pipeline(scaler_name: str, kernel: str, task: str = TASK_REG, **est_params) -> Pipeline:
    """Regresión: [scaler] → svr. Clasificación: [scaler] → [clip si chisq/chi2] → svc. Pasos 'scaler','clip','svr'|'svc'."""
    kc = canonical_name(kernel)
    steps = []
    scaler = make_scaler(scaler_name)
    if scaler is not None:
        steps.append(("scaler", scaler))
    if task == TASK_CLF:
        if kc in NEEDS_NONNEG:
            steps.append(("clip", FunctionTransformer(clip_nonneg, validate=True)))
        steps.append(("svc", KSVC(kernel=kc, **est_params)))
    else:
        steps.append(("svr", KSVR(kernel=kc, **est_params)))
    return Pipeline(steps)
```
(las llamadas existentes `make_pipeline(scaler, kernel, **svr_params)` siguen válidas porque `task` tiene valor por defecto).
* `split_data(df_clean, cfg, disc=None)`: la rama de regresión NO cambia. Rama `cfg.task_type == TASK_CLF` (exige `disc`, si no `ValueError`):
```python
yk = disc.labels_idx                                     # int64 0..K-1, calculado sobre TODOS los datos limpios
strat = yk if cfg.stratify else None
if strat is not None and np.bincount(yk).min() < 2:
    raise ValueError("Para estratificar, cada clase necesita al menos 2 muestras")
X_tr, X_te, k_tr, k_te, v_tr, v_te, i_tr, i_te = train_test_split(
    X, yk, y, idx, test_size=cfg.test_size, random_state=cfg.random_state, stratify=strat)
return {"X_train": X_tr, "X_test": X_te, "y_train": k_tr, "y_test": k_te,
        "ycont_train": v_tr, "ycont_test": v_te, "idx_train": i_tr, "idx_test": i_te,
        "feature_names": np.array(feats, dtype=str), "class_edges": np.asarray(disc.edges, dtype=np.float64)}
```
(sin estratificar, la permutación es la misma que en regresión: con 434 filas y `test_size=0.2`, `random_state=2025` → train 347 / test 87 y conteos de test `[49, 9, 11, 18]` para equal).
* `prepare_dataset(df, cfg)`:
```python
clean, stats = clean_frame(df, cfg)
disc = None
if cfg.task_type == TASK_CLF:
    disc = discretize(clean[cfg.target_col].to_numpy(), cfg.n_classes, cfg.discretize_strategy, cfg.units)
    stats["discretization"] = disc.to_dict()
return split_data(clean, cfg, disc), stats
```
`clean_frame` valida además `cfg.task_type in (TASK_REG, TASK_CLF)`.

### 5.6 `ml/search.py` (cambios; regresión intacta)
```python
SCORINGS_CLF = ("accuracy", "balanced_accuracy", "f1_macro")
CLF_KERNELS_CANON = ...   # no hace falta: las claves de DEFAULT_CLF_GRIDS ya son canónicas
DEFAULT_CLF_GRIDS = {                      # rejillas del notebook (+ linear, poly, mrbf); paso "svc"
    "linear":       {"svc__kernel": ["linear"], "svc__C": _C_RANGE},
    "poly":         {"svc__kernel": ["poly"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE, "svc__degree": [2, 3]},
    "rbf":          {"svc__kernel": ["rbf"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE},
    "mrbf":         {"svc__kernel": ["mrbf"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE, "svc__degree": [1, 2, 3]},
    "hyperbolic":   {"svc__kernel": ["hyperbolic"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE},
    "triangle":     {"svc__kernel": ["triangle"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE},
    "radial_basic": {"svc__kernel": ["radial_basic"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE},
    "rquadratic":   {"svc__kernel": ["rquadratic"], "svc__C": _C_RANGE, "svc__coef0": _G_RANGE, "svc__gamma": ["auto"]},
    "canberra":     {"svc__kernel": ["canberra"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE},
    "truncated":    {"svc__kernel": ["truncated"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE},
    "chisq":        {"svc__kernel": ["chisq"], "svc__C": _C_RANGE},
    "chi2":         {"svc__kernel": ["chi2"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE},
    "laplacian":    {"svc__kernel": ["laplacian"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE},
    "sigmoid":      {"svc__kernel": ["sigmoid"], "svc__C": _C_RANGE, "svc__gamma": _G_RANGE},
    "cosine":       {"svc__kernel": ["cosine"], "svc__C": _C_RANGE},
}
```
`_clean_params(params, step="svr")` filtra por prefijo `f"{step}__"`.

`run_random_search(X_train, y_train, X_test, y_test, scalers, kernels, n_iter=10, cv=5, random_state=2025, grids=None, progress_cb=None, should_cancel=None, task=TASK_REG, scoring=None, fixed_params=None)`:
1. `step = "svc" if clf else "svr"`; `grids = grids or (DEFAULT_CLF_GRIDS if clf else DEFAULT_GRIDS)`; `scoring = scoring or ("accuracy" if clf else "r2")`; si clf y `scoring not in SCORINGS_CLF` → `ValueError("Métrica de validación no válida")`. `y_train` en clf se convierte con `np.asarray(y_train).astype(int)` (no float).
2. Pares: en regresión se conserva `_pair_valid` (omite chi con negativos). En clasificación **no se omite ningún par** (el clip lo resuelve).
3. **(H8)** Antes del bucle: `plans = [(scaler, kc, list(ParameterSampler(grids[kc], n_iter=n_iter, random_state=random_state)))]` envuelto en `warnings.catch_warnings(); simplefilter("ignore")`; `total = sum(len(c) for *_, c in plans)`; si 0 → `ValueError("Ninguna combinación válida de escalador y kernel")`. (Para regresión `total` coincide con `pares×n_iter` mientras `n_iter` ≤ tamaño de la rejilla, que es el caso de las pruebas actuales.)
4. CV: clasificación → `cv_eff = max(2, min(int(cv), int(np.bincount(y_train)[np.bincount(y_train) > 0].min())))` y `splitter = StratifiedKFold(n_splits=cv_eff)` (sin barajar; igual que `cv=5` del notebook); regresión → `cv` entero como hoy. `cross_val_score(pipe, X_train, y_train, cv=splitter, scoring=scoring, n_jobs=1, error_score=np.nan)` con `pipe = make_pipeline(scaler, kc, task, **(fixed_params or {})).set_params(**cand)`.
5. Final por par: se reajusta el mejor en train **sin probabilidad** (es solo para las métricas rápidas) y se evalúa en test: regresión `regression_metrics`; clasificación `basic_clf_scores(y_test, pred)` (accuracy, balanced_accuracy, f1_macro, f1_weighted). El dict de resultado: regresión igual que hoy; clasificación `{"scaler_name","kernel","params","cv_mean","cv_std","accuracy","balanced_accuracy","f1_macro","f1_weighted","fit_seconds","cv_results"}`.
6. Mensajes de progreso: `f"{SCALER_LABELS[s]} · {kc}: {done}/{total}"` como hoy.

`import_search_csv(path_or_df)`: detectar el paso con `step = "svc" if "svc__" in str(df["best_param"].iloc[0]) else "svr"` y usar `f"{step}__"` en lugar de `"svr__"` (en `bp.get(...)` y en el filtro de claves). Cada fila devuelve además `"task_type": TASK_CLF|TASK_REG`; en clasificación la clave `"r2"` se sustituye por `"accuracy"` (= columna `score`) y se mantienen `cv_mean`=`mean_test_score`, `cv_std`=`std_test_score`. `canonical_name("tru"/"can")` ya resuelve los alias del CSV. Para `rquadratic` los parámetros importados son `{"C":…, "coef0":…, "gamma":"auto"}`.

### 5.7 `ml/metrics.py` (añadir; `regression_metrics` intacto; **código verificado**)
```python
import warnings
from sklearn.metrics import (accuracy_score, average_precision_score, balanced_accuracy_score,
                             classification_report, confusion_matrix, f1_score, precision_recall_curve,
                             precision_score, recall_score, roc_auc_score, roc_curve)

MAX_CURVE_POINTS = 200
MACRO_GRID = 101


def _thin(a, b, max_points=MAX_CURVE_POINTS):
    n = len(a)
    if n <= max_points:
        return a, b
    idx = np.unique(np.linspace(0, n - 1, max_points).round().astype(int))
    return a[idx], b[idx]


def full_scores(scores, model_classes, n_classes: int, fill: float | None = None) -> np.ndarray:
    """Lleva la salida del modelo (columnas = model_classes) a (n, n_classes); binario 1-D -> [-s, s].
    Las clases ausentes del entrenamiento reciben `fill` (por defecto min-1; use 0.0 con probabilidades)."""
    s = np.asarray(scores, dtype=np.float64)
    if s.ndim == 1:
        s = np.column_stack([-s, s])
    if fill is None:
        fill = float(s.min()) - 1.0 if s.size else -1.0
    out = np.full((s.shape[0], int(n_classes)), fill, dtype=np.float64)
    for j, c in enumerate(model_classes):
        out[:, int(c)] = s[:, j]
    return out


def basic_clf_scores(y_true, y_pred) -> dict:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return {"accuracy": float(accuracy_score(y_true, y_pred)),
                "balanced_accuracy": float(balanced_accuracy_score(y_true, y_pred)),
                "f1_macro": float(f1_score(y_true, y_pred, average="macro", zero_division=0)),
                "f1_weighted": float(f1_score(y_true, y_pred, average="weighted", zero_division=0))}


def classification_metrics(y_true, y_pred, scores=None, n_classes: int | None = None,
                           labels_txt: list[str] | None = None) -> dict:
    yt = np.asarray(y_true, dtype=np.int64).ravel()
    yp = np.asarray(y_pred, dtype=np.int64).ravel()
    k = int(n_classes if n_classes is not None else max(yt.max(), yp.max()) + 1)
    labels = list(labels_txt) if labels_txt else [f"Clase {i + 1}" for i in range(k)]
    idx = list(range(k))
    warns: list[str] = []
    support = np.bincount(yt, minlength=k)
    for i in idx:
        if support[i] == 0:
            warns.append(f"La clase {i + 1} ({labels[i]}) no tiene muestras en el conjunto evaluado")
    out = {"n_samples": int(len(yt)), "n_classes": k, **basic_clf_scores(yt, yp)}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        out["precision_macro"] = float(precision_score(yt, yp, labels=idx, average="macro", zero_division=0))
        out["recall_macro"] = float(recall_score(yt, yp, labels=idx, average="macro", zero_division=0))
        rep = classification_report(yt, yp, labels=idx, output_dict=True, zero_division=0)
    trio = (("precision", "precision"), ("recall", "recall"), ("f1", "f1-score"))
    out["report"] = {
        "classes": [{"index": i, "label": labels[i], "precision": float(rep[str(i)]["precision"]),
                     "recall": float(rep[str(i)]["recall"]), "f1": float(rep[str(i)]["f1-score"]),
                     "support": int(rep[str(i)]["support"])} for i in idx],
        "macro avg": {m: float(rep["macro avg"][s]) for m, s in trio} | {"support": int(rep["macro avg"]["support"])},
        "weighted avg": {m: float(rep["weighted avg"][s]) for m, s in trio} | {"support": int(rep["weighted avg"]["support"])},
        "accuracy": float(rep["accuracy"]),
    }
    cm = confusion_matrix(yt, yp, labels=idx)
    rows = cm.sum(axis=1, keepdims=True)
    norm = np.divide(cm, rows, out=np.zeros(cm.shape, dtype=np.float64), where=rows > 0)
    out["confusion"] = {"labels": labels, "matrix": cm.astype(int).tolist(), "normalized": np.round(norm, 6).tolist()}

    out["roc"] = out["pr"] = None
    out["roc_auc_macro"] = out["pr_auc_macro"] = None
    present = [i for i in idx if 0 < support[i] < len(yt)]
    if scores is not None and present and len(set(yt.tolist())) >= 2:
        sc = np.asarray(scores, dtype=np.float64)
        roc_cls, pr_cls, aucs, aps, tprs = [], [], [], [], []
        grid = np.linspace(0.0, 1.0, MACRO_GRID)
        for i in idx:
            if i not in present:
                roc_cls.append({"index": i, "label": labels[i], "auc": None, "fpr": [], "tpr": []})
                pr_cls.append({"index": i, "label": labels[i], "ap": None, "recall": [], "precision": [],
                               "prevalence": float(support[i] / len(yt))})
                continue
            yb = (yt == i).astype(int)
            fpr, tpr, _ = roc_curve(yb, sc[:, i])
            auc = float(roc_auc_score(yb, sc[:, i]))
            pre, rec, _ = precision_recall_curve(yb, sc[:, i])
            ap = float(average_precision_score(yb, sc[:, i]))
            aucs.append(auc); aps.append(ap); tprs.append(np.interp(grid, fpr, tpr))
            f2, t2 = _thin(fpr, tpr)
            order = np.argsort(rec, kind="stable")
            r2, p2 = _thin(rec[order], pre[order])
            roc_cls.append({"index": i, "label": labels[i], "auc": auc,
                            "fpr": np.round(f2, 5).tolist(), "tpr": np.round(t2, 5).tolist()})
            pr_cls.append({"index": i, "label": labels[i], "ap": ap, "recall": np.round(r2, 5).tolist(),
                           "precision": np.round(p2, 5).tolist(), "prevalence": float(support[i] / len(yt))})
        out["roc_auc_macro"] = float(np.mean(aucs))
        out["pr_auc_macro"] = float(np.mean(aps))
        out["roc"] = {"classes": roc_cls, "macro": {"auc": out["roc_auc_macro"], "fpr": grid.tolist(),
                                                    "tpr": np.round(np.mean(tprs, axis=0), 5).tolist()}}
        out["pr"] = {"classes": pr_cls, "macro_ap": out["pr_auc_macro"]}
    else:
        warns.append("No se calcularon las curvas ROC/PR: se necesitan al menos dos clases en el conjunto evaluado")
    out["warnings"] = warns
    return out
```
Comportamiento verificado: clase ausente en test → `auc None`, avisos, sin excepción; confusión normalizada con filas sin soporte = 0; con 5 000 muestras las curvas se reducen a 200 puntos; si solo hay una clase en test → `roc=None`, `pr=None`, aviso.

### 5.8 Servicios
**`services/prep_service.py`**
* `run_preparation`: `task = project.task_type`; lee `n_classes` (por defecto 4), `discretize_strategy` (por defecto `"equal"`), `stratify` (bool); construye `PrepConfig(..., task_type=task, n_classes=…, discretize_strategy=…, stratify=…, units=project.units or "")`. Tras `prepare_dataset`, si es clasificación:`disc = stats["discretization"]`. `Preparation(...)` recibe `task_type=task`, y en clasificación `n_classes=disc["n_effective"]`, `discretize_strategy`, `class_edges_json=json_dumps(disc["edges"])`, `class_labels_json=json_dumps(disc["labels"])`, `class_counts_json=json_dumps(disc["counts"])`, `stratify`; siempre `feature_ranges_json=json_dumps(compute_feature_ranges(arrays["X_train"], features, current_groups(session, storage, project)))`. Si `disc["warnings"]` no está vacío se devuelven en la respuesta.
* Nuevas: `compute_feature_ranges(X_train, names, groups=None) -> dict` (contrato de 5.1; `groups.get(n)` y, si falta, `"coordenadas"` para `x`/`y` y `"otras"` para el resto); `class_info(prep) -> dict | None` = `{"labels":…, "edges":…, "counts":…, "colors":[hex…]}` con `colors = [to_hex([c/255 for c in rgb]) for rgb in class_palette(len(labels))]` (solo si `prep.task_type == TASK_CLF`); `active_preparation(session, project_id, task_type=None)` filtra además por `Preparation.task_type == task_type` cuando se pasa.
* La respuesta de `POST /preparacion` (`blueprints/prep.py::run`) añade `task_type` y, en clasificación, `n_classes`, `edges`, `labels`, `counts`, `warnings`.

**`services/training.py`**
```python
def fit_and_store(storage, run, arrays, scaler, kernel, params, groups=None, class_info=None) -> ModelRun
```
* `task = run.task_type`. `est_params = dict(params)`; en clasificación `est_params.update(probability=True, random_state=SEED)` (NO se guardan en `params_json`). `pipe = make_pipeline(scaler, kernel, task, **est_params)`.
* Regresión: exactamente como hoy.
* Clasificación: `p_tr, p_te = pipe.predict(Xtr), pipe.predict(Xte)`; `k = len(class_info["labels"])`; **(H1)** `scores = full_scores(pipe.predict_proba(Xte), pipe.classes_, k, fill=0.0)` y `source = "predict_proba"` si `hasattr(pipe, "predict_proba")`, si no `full_scores(pipe.decision_function(Xte), pipe.classes_, k)` y `"decision_function"`. `m = classification_metrics(yte, p_te, scores, k, class_info["labels"])`. Asigna `run.accuracy, balanced_accuracy, f1_macro, f1_weighted, roc_auc_macro, pr_auc_macro`, `run.accuracy_train = accuracy_score(ytr, p_tr)`. Escribe `models/<id>_metrics.json` = `{**m, "score_source": source, "train": {"accuracy": …}, "classes": {"labels": …, "edges": …, "colors": …, "counts": class_info["counts"], "counts_train": bincount(ytr,k), "counts_test": bincount(yte,k)}}` y `run.metrics_path = storage.rel(...)`.
* Siempre: `preds_path` npz con `y_true, y_pred, idx, is_test` (en clasificación enteros); `run.feature_ranges_json = json_dumps(compute_feature_ranges(Xtr, arrays["feature_names"], groups))`; `run.sklearn_version`.
* `train_manual(session, storage, project, prep, scaler, kernel, params, origin="manual", job_id=None, user_email=None)`: valida `prep.task_type == project.task_type` (si no `ValueError("La preparación es de otro tipo de tarea")`), crea `ModelRun(..., task_type=prep.task_type)`, llama `fit_and_store(..., groups=current_groups(session, storage, project), class_info=class_info(prep))`. `retrain` hace lo mismo (comprobando `run.task_type == prep.task_type`).
* `import_search_results`: `rows = import_search_csv(csv)`; si `rows[0]["task_type"] != project.task_type` → `ValueError("El CSV es de {tipo del CSV} y el proyecto es de {tipo del proyecto}")`. Cada `ModelRun` lleva `task_type` y, en clasificación, `accuracy=row["accuracy"], cv_scoring="accuracy"` (sin `r2`).
* `delete_model` borra también `metrics_path`. `select_model` exige `run.task_type == project.task_type` (`ValueError("El modelo es de otro tipo de tarea que el proyecto")`).
* `run_search_job(session, storage, job_id, project, prep_id, scalers, kernels, n_iter, cv, progress_cb, should_cancel, task=TASK_REG, scoring=None, class_weight=None)`: pasa `task`, `scoring`, `fixed_params={"class_weight": class_weight} if class_weight else None` a `run_random_search`; al crear cada `ModelRun` con `train_manual(…, {**r["params"], **fixed})` fija `run.cv_mean`, `run.cv_std` y, en clasificación, `run.cv_scoring = scoring or "accuracy"`. `jobs/tasks.py::task_search` lee de `ctx`: `task` (`ctx.get("task", "regresion")`), `scoring`, `class_weight` y los pasa.

**`services/deployment.py`** (kriging; el resto de la lógica actual se conserva)
* `run_kriging_job`: `task = model.task_type`. `prep = session.get(Preparation, model.preparation_id)`.
  * Regresión: igual que hoy, más `layer.npz` (abajo).
  * Clasificación: `edges = np.asarray(prep.class_edges)`, `mids = class_mids(edges)`; `yp_cls = pipe.predict(X_all).astype(int)`; `values_pred = mids[yp_cls]`; `values_orig = mids[y_all.astype(int)]` (con `y_all` = etiquetas enteras de `arrays`). Cada capa: `values = values_pred if dep.source == "predicted" else values_orig`.
  * **Guarda de valores constantes (R13):** si `np.ptp(values) == 0`, no se llama a `krige_blocks`: `z = np.where(mask, values[0], np.nan)`, `ss = np.where(mask, 0.0, np.nan)`, `variogram = {"model": dep.variogram_model, "lags": [], "semivariance": [], "fitted": {"lags": [], "values": []}, "params": [], "sill": None, "range": None, "nugget": None, "warning": "Todas las muestras tienen el mismo valor: la capa es constante."}`.
  * Tras `krige_blocks`: `np.save(z.npy)`, `np.save(ss.npy)` (como hoy); clasificación: `cls = np.full(z.shape, -1, np.int8); fin = np.isfinite(z); cls[fin] = apply_edges(z[fin], edges)`; `np.save(ddir/"cls.npy", cls)`; `dep.cls_path = storage.rel(...)`; `dep.classes_json = json_dumps({"edges": prep.class_edges, "labels": prep.class_labels, "mids": mids.tolist(), "colors": [hex…] (class_info), "counts": prep.class_counts})`.
  * `layer.npz`: `np.savez(ddir/"layer.npz", z=points_to_matrix(gx,gy,z,spec), ss=points_to_matrix(gx,gy,ss,spec), cls=<matriz int8 (−1 fuera) o vacío array([]) en regresión>, spec=np.array([spec.xmin, spec.ymax, spec.dx, spec.dy, spec.nx, spec.ny], float))`; `dep.layer_path = storage.rel(...)`. (Para la matriz de clases: `np.where(np.isnan(m), -1, m).astype(np.int8)` con `m = points_to_matrix(gx, gy, cls.astype(float), spec)`.)
  * `vmin/vmax`: regresión como hoy (mínimo/máximo comunes de las capas); clasificación `vmin, vmax = edges[0], edges[-1]`.
  * Exportación: `render_layers(storage, dep, LayerData(...), vmin, vmax, dep.opacity if dep.opacity is not None else 0.6, name, palette=class_palette(K))` (2.4).
* `legend_for(dep) -> list[dict]` (nueva, reutilizada por `api._meta`, `public.page`, `public.meta`): regresión → `legend_stops(dep.vmin, dep.vmax)`; clasificación → `class_legend(c["edges"], c["labels"])` con `c = dep.classes`.
* `services/layers.py` (NUEVO): `load_layer(storage, dep, session=None) -> LayerData` (6.2).

### 5.9 Rutas y API
* `blueprints/prep.py`: `page` filtra `versions` por `Preparation.task_type == project.task_type`, pasa `task`, `n_classes_default=4`, `strategies` (`[("equal","Rangos iguales (targeter)"),("kmeans","K-means"),("quantile","Cuantiles"),("uniform","Uniforme")]`); `activate` exige `prep.task_type == project.task_type` (400 si no).
* `blueprints/model.py`: ver 5.10. `blueprints/evaluation.py::page`: `runs` filtrados por `ModelRun.task_type == project.task_type`; pasa `task`.
* `blueprints/deploy.py`: `page` filtra `deployments` por `Deployment.task_type == project.task_type`; `kriging` valida `model.task_type == project.task_type` (si no `fail("El modelo seleccionado es de otro tipo de tarea")`), lee `opacity` (por defecto 0.6) y la pasa a `create_deployments`; `publish` acepta `allow_public_predict` (bool) y lo guarda; NUEVO `POST …/<did>/allow-public-predict` `{"allow": true|false}` → `ok(allow_public_predict=…)`; NUEVO `regenerate` (2.4).
* `blueprints/api.py`:
  * `_common.model_dict` añade `task_type, cv_scoring, accuracy, balanced_accuracy, f1_macro, f1_weighted, roc_auc_macro, pr_auc_macro, accuracy_train, has_metrics: bool(m.metrics_path)`.
  * `models_compare` filtra `ModelRun.task_type == project.task_type`; `chart` en clasificación = `{"categories": labels, "accuracy": […], "balanced_accuracy": […], "f1_macro": […], "roc_auc_macro": […]}`.
  * `model_real_vs_pred` y `model_residuals`: si `run.task_type == "clasificacion"` → `fail("No disponible para modelos de clasificación", 400)`.
  * NUEVO `GET /api/models/<mid>/clf-metrics` (`admin_required`): 404 `fail("El modelo no tiene métricas detalladas; reentrénelo", 404)` si no hay `metrics_path`; devuelve `{"ok": true, **json_del_fichero, "model": {"id","kernel","scaler"}}` con las claves de 5.8.
  * NUEVO `POST /api/projects/<pid>/prep/discretize-preview` (`admin_required`, JSON `{"feature_cols":[…], "null_strategy":"drop", "outlier_strategy":"none", "n_classes":4, "discretize_strategy":"equal"}`): lee `dataset_3857.csv`, aplica `clean_frame` con el objetivo del mapeo y `discretize(...)`. Respuesta:
```json
{"ok": true, "strategy": "equal", "n_requested": 4, "n_effective": 4, "n_rows": 434,
 "edges": [188.5, 203.2, 217.9, 232.6, 247.3], "counts": [251, 37, 67, 79], "percents": [57.83, 8.53, 15.44, 18.2],
 "mids": [195.85, 210.55, 225.25, 239.95], "labels": ["188.5–203.2 kW/m²", "..."], "warnings": [],
 "colors": ["#0000ff", "..."], "target_name": "value", "units": "kW/m²",
 "hist": {"centers": [..30..], "counts": [..30..], "width": 1.96}}
```
    (`hist` = `np.histogram(y, bins=30)`; `centers` = punto medio de cada bin, `width` = ancho de bin). 400 si `ValueError`.
  * `geo_points?source=pred` en clasificación: cada punto `{"lat","lng","v": clase_predicha(int),"real": int,"pred": int,"real_label","pred_label","correct": bool}` y `legend = class_legend(...)` (con `value` 0-based y `label`), `vmin/vmax` = bordes extremos y `"discrete": true`. Para `source=dataset` (valor continuo) no cambia.
  * `_meta(dep)` añade: `task_type`, `opacity`, `needs_regenerate`, `discrete` (= clasificación), `classes` (= `dep.classes`), `allow_public_predict`, y `legend = legend_for(dep)`; `overlay_url` con `v=`.

### 5.10 Plantillas y JS de clasificación
**Preparación** (`prep/_discretize.html`, incluida en `fase3_preparacion.html` bajo el formulario cuando `task == 'clasificacion'`):
```html
<div class="card app-card mt-3"><div class="card-header"><i class="fa-solid fa-tags me-2"></i>Discretización del objetivo</div><div class="card-body">
  <div class="row g-3">
    <div class="col-md-3"><label class="form-label" for="d-n">Número de clases</label><input class="form-control" type="number" id="d-n" name="n_classes" min="2" max="10" value="4" form="form-prep"></div>
    <div class="col-md-5"><label class="form-label" for="d-strategy">Estrategia</label><select class="form-select" id="d-strategy" name="discretize_strategy" form="form-prep">{% for k, lab in strategies %}<option value="{{ k }}">{{ lab }}</option>{% endfor %}</select></div>
    <div class="col-md-4 d-flex align-items-end"><label class="chip"><input type="checkbox" id="d-stratify" name="stratify" form="form-prep"> Estratificar por clase (recomendado)</label></div>
  </div>
  <p class="small text-muted mt-2 mb-2">Los bordes se calculan con todos los datos limpios, antes de la partición (como en el notebook); la fuga es mínima porque solo se fijan los límites de las clases.</div>
  <button type="button" class="btn btn-outline-dark" id="d-preview"><i class="fa-solid fa-magnifying-glass-location me-1"></i>Vista previa</button>
  <div id="d-warnings" class="mt-2"></div>
  <div class="row g-3 mt-1"><div class="col-lg-6"><div id="chart-d-hist" class="chart"></div></div><div class="col-lg-6"><div id="chart-d-counts" class="chart"></div></div></div>
  <div class="table-responsive mt-2"><table class="table table-sm" id="d-table"><thead><tr><th>Clase</th><th>Límite inferior</th><th>Límite superior</th><th>Etiqueta</th><th class="text-end">Conteo</th><th class="text-end">%</th></tr></thead><tbody></tbody></table></div>
</div></div>
```
(cerrar bien los `div`; el `<p>` y su cierre deben estar balanceados.) `page_preparacion.js`: en `submit` añadir al cuerpo `n_classes: Number(...)`, `discretize_strategy`, `stratify: checked` solo si existe `#d-n`. `#d-preview` llama `POST /api/projects/<pid>/prep/discretize-preview` con las variables marcadas y las estrategias de nulos/outliers del formulario; con la respuesta: (1) `ChartsClf.histEdges("chart-d-hist", d.hist, d.edges, d.colors)`; (2) `ChartsClf.counts("chart-d-counts", {labels: d.labels, counts: d.counts, colors: d.colors})`; (3) rellena la tabla (límites con `fmt(x,1)`), (4) cada `warnings[i]` en `<div class="alert alert-warning py-2 small">`. La respuesta de `POST /preparacion` en clasificación se muestra con «Clases: …».

**Modelado** (`model/fase4_modelado.html`, `task = project.task_type`):
* Manual: en clasificación se oculta `epsilon` y aparece `<select id="mm-cw"><option value="">Sin pesos de clase</option><option value="balanced">Pesos balanceados (recomendado con clases desbalanceadas)</option></select>`. Valores por defecto de C=`10`, gamma=`0.6158`, kernel `rbf`.
* Búsqueda: añade `<select id="ms-scoring">` con `accuracy` («Accuracy»), `balanced_accuracy` («Accuracy balanceada»), `f1_macro` («F1 macro») y `<label class="chip"><input type="checkbox" id="ms-cw"> Pesos balanceados</label>`; kernels = `sorted(DEFAULT_CLF_GRIDS)` con `rbf` y `radial_basic` marcados.
* Importar: etiqueta «CSV del notebook (equal.csv, kmean.csv, quatil.csv, uniform.csv)» más el aviso de H4 en `small.text-muted`.
* Tabla de modelos: en clasificación columnas `# · Origen · Escalador · Kernel · Parámetros · CV ({{cv_scoring}}) · Accuracy test · Acc. bal. · F1 macro · AUC macro · Archivo`.
* `page_modelado.js`: `submitManual` usa `const mod = res.model` (**H7**) y muestra en clasificación `Accuracy ${fmt(mod.accuracy,4)} · F1 macro ${fmt(mod.f1_macro,3)}`; el cuerpo añade `class_weight: $("mm-cw").value || null` solo si existe el elemento; `submitSearch` añade `scoring` y `class_weight`.
* `blueprints/model.py::manual`: acepta `class_weight` ∈ {`null`, `"balanced"`} solo en clasificación; `epsilon` solo en regresión; `gamma` acepta `"auto"`/`"scale"`/número; el kernel debe estar en la rejilla del tipo (si no, `fail("Kernel no disponible para este tipo de tarea")`). `search`: valida `scoring` (`SCORINGS_CLF`) y `class_weight`; el contexto del job incluye `task`, `scoring`, `class_weight`.

**Evaluación** (`evaluation/fase5_evaluacion.html` + `evaluation/_clf_detail.html`):
* Regresión: sin cambios. Clasificación: tabla `#eval-table` con columnas `# · Kernel · Escalador · CV · Accuracy · Acc. bal. · F1 macro · F1 pond. · ROC-AUC macro · PR-AUC macro · Acc. train · Tiempo · [Seleccionar]` (atributos `data-*` para ordenar iguales a los de hoy: `data-accuracy`, `data-balanced_accuracy`, `data-f1_macro`, `data-f1_weighted`, `data-roc_auc_macro`, `data-pr_auc_macro`, `data-accuracy_train`). Las columnas **Acc. bal.** y **F1 macro** llevan `class="fw-bold"` (R2: el desbalance de clases).
* Parcial `_clf_detail.html` (se incluye cuando hay `runs`): tarjetas con ids `chart-clf-bars` (accuracy/balanced/F1 por modelo), `chart-roc`, `chart-pr`, `chart-cm` con el selector `<div class="btn-group" role="group"><input type="radio" class="btn-check" name="cm-mode" id="cm-abs" value="absolute" checked><label class="btn btn-sm btn-outline-dark" for="cm-abs">Absoluta</label><input type="radio" class="btn-check" name="cm-mode" id="cm-norm" value="normalized"><label class="btn btn-sm btn-outline-dark" for="cm-norm">Normalizada por fila</label></div>`, `#clf-report` (tabla del informe), `#clf-warnings` y la nota «Las curvas ROC y PR usan las probabilidades calibradas del modelo (Platt); la clase se predice con el SVM.».
* `page_evaluacion.js`: si `window.APP.taskType === "clasificacion"`: `loadCompare()` llama `ChartsClf.bars("chart-clf-bars", d.chart)`; `loadModel(mid)` pide `GET /api/models/<mid>/clf-metrics` y dibuja `ChartsClf.roc("chart-roc", d.roc, d.classes.colors)`, `ChartsClf.pr("chart-pr", d.pr, d.classes.colors)`, `ChartsClf.confusion("chart-cm", d.confusion, mode)` (re-dibuja al cambiar `cm-mode`), la tabla del informe (columnas Clase · Intervalo · Precisión · Recall · F1 · Soporte, y filas «macro avg», «weighted avg», «accuracy») y los avisos `d.warnings`; si la respuesta es 404 muestra «Este modelo no tiene métricas detalladas; reentrénelo en Modelado.». NO pide `real-vs-pred` ni `residuals`. El mapa de predicción usa la leyenda discreta (`Maps.renderLegend` detecta `legend[0].label`).

**`static/js/charts_clf.js`** (NUEVO; cargado en `base.html`). Exporta `window.ChartsClf = { roc, pr, confusion, counts, histEdges, bars }`. Contratos:
```js
function shortLabel(i, label) { return "C" + (i + 1) + " · " + label; }
// confusion(el, cm, mode)   cm = {labels, matrix, normalized}; mode "absolute" | "normalized"
//   Highcharts heatmap: xAxis.categories = yAxis.categories = labels.map(shortLabel) (yAxis.reversed:true),
//   data = puntos {x, y, value, dataLabels:{color: value/max > 0.55 ? "#FFFFFF" : "#121212"}},
//   colorAxis {min:0, max: normalized ? 1 : max(matrix), stops:[[0,"#FFFFFF"],[1,"#0098CD"]]},
//   dataLabels.formatter: normalized ? fmt(v*100,0)+" %" : v ; tooltip con "Real"/"Predicha"; xAxis.labels.rotation -25.
// roc(el, roc, colors)      roc = {classes:[{index,label,auc,fpr,tpr}], macro:{auc,fpr,tpr}}
//   una serie 'line' por clase con auc!==null (name = shortLabel + " (AUC " + fmt(auc,3) + ")", color colors[index], lineWidth 2, marker off),
//   serie macro punteada negra, serie "Azar (AUC 0,5)" [[0,0],[1,1]] gris punteada sin tooltip. Ejes 0–1: "Tasa de falsos positivos (FPR)" / "Tasa de verdaderos positivos (TPR)".
// pr(el, pr, colors)        pr = {classes:[{index,label,ap,recall,precision,prevalence}], macro_ap}
//   una serie por clase con ap!==null (name con "(AP " + fmt(ap,3) + ")") y, por cada una, una serie fina punteada [[0,prev],[1,prev]]
//   del mismo color con showInLegend:false y enableMouseTracking:false (línea base = prevalencia). Ejes 0–1: "Recall" / "Precisión".
// counts(el, {labels, counts, colors})      columnas con un color por clase (points: {y, color}); yAxis "Muestras"
// histEdges(el, {centers, counts, width}, edges, colors)  columnas [[center,count]] con pointRange=width y xAxis.plotLines
//   (uno por borde interior: {value: edge, color:"#121212", width:1, dashStyle:"Dash"}); xAxis.title = "Valor del objetivo"
// bars(el, chart)           chart = {categories, accuracy, balanced_accuracy, f1_macro, roc_auc_macro}: columnas agrupadas, yAxis 0–1
```
Colores por clase: los de `classes.colors` (misma rampa que el mapa). `Charts.hist` y el resto de funciones de regresión no cambian.

### 5.11 Despliegue de clases (resumen operativo; el código está en 5.8 y 2.4)
1. El formulario de kriging no cambia salvo opacidad. En clasificación el selector de capas muestra las mismas fuentes (Predicho = clase predicha en cada muestra; Original = clase observada).
2. Kriging ordinario del **punto medio** de la clase, `z` continuo, reclasificación con `apply_edges` → `cls`, PNG/TIF/KMZ con la paleta `class_palette(K)` y `opacity`.
3. Leyenda discreta en Despliegue y en la página pública (`Maps.renderLegend`): `<ul class="class-legend"><li><span class="sw" style="background:#…"></span>Clase 1 · 188.5–203.2 kW/m²</li>…</ul>`.
4. Publicación y descargas: sin cambios (el KMZ lleva alfa 153). `meta.json` público añade `task_type`, `classes`, `discrete`.
5. Ejemplo de `maps.js::renderLegend` ampliado (al inicio de la función, tras comprobar vacío):
```js
if (legend[0].label !== undefined) {   // leyenda discreta de clases
  node.innerHTML = '<ul class="class-legend">' + legend.map(function (s) {
    return '<li><span class="sw" style="background:' + s.color + '"></span>Clase ' + (s.value + 1) + " · " + esc(s.label) + "</li>";
  }).join("") + "</ul>";
  return;
}
```
y `function esc(s){return String(s).replace(/[&<>"']/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c];});}` expuesta como `Maps.esc`.

---

## 6. Consulta por clic en el mapa (HU-S3-F2)

### 6.1 `geo/sample.py` (NUEVO)
```python
from dataclasses import dataclass
import numpy as np
from pyproj import Transformer

_T4326_3857 = Transformer.from_crs(4326, 3857, always_xy=True)

@dataclass
class LayerData:
    z: np.ndarray          # 2D float64 (NaN fuera del polígono), fila 0 = norte
    ss: np.ndarray         # 2D float64
    cls: np.ndarray | None # 2D int8 (-1 fuera) o None en regresión
    spec: "GridSpec"       # xmin, ymax = CENTRO del primer píxel

def lonlat_to_xy(lon: float, lat: float) -> tuple[float, float]:
    x, y = _T4326_3857.transform(lon, lat)
    return float(x), float(y)

def sample_xy(layer: LayerData, x: float, y: float) -> dict:
    """Interpolación bilinear sobre vecinos finitos. Devuelve
    {"inside": bool, "value": float|None, "std": float|None, "class_index": int|None}.
    fx=(x-xmin)/dx ; fy=(ymax-y)/dy ; i0=floor(fy), j0=floor(fx). Si la celda más cercana
    (round) está fuera de la rejilla o es NaN -> inside=False y todo None.
    Si no, se pondera bilinealmente solo con las 4 esquinas finitas (pesos renormalizados).
    class_index = cls de la celda más cercana (-1 -> None)."""
```
Prototipo verificado: sobre un campo lineal reproduce el valor exacto; fuera del polígono → `inside=False`.

### 6.2 `services/layers.py` (NUEVO)
`load_layer(storage, dep, session=None) -> LayerData`: si `dep.layer_path` existe lee el npz (`z, ss, cls, spec`); si no (despliegue antiguo) reconstruye desde `z.npy`/`ss.npy` (planos) con `points_to_matrix` y la rejilla de `dep` (`GridSpec` de `rebuild_grid(project, dep.cell_size)`), guarda `layer.npz`, fija `dep.layer_path` y hace `session.commit()` si se pasa `session`. Cache en memoria `dict[(dep.id, mtime)]` de máximo 8 entradas.

### 6.3 Endpoints (mismo cuerpo, dos rutas)
* Admin: `GET /api/deployments/<did>/sample?lat=..&lon=..&layer=<idx|nombre opcional>` (`admin_required`).
* Público: `GET /p/<slug>/sample?lat=..&lon=..` (publicado y `status=="done"`, si no 404; sin autenticación; límite `PUBLIC_SAMPLE_PER_MIN` por IP).
Función común `sample_response(storage, dep, lat, lon) -> dict` en `services/layers.py`.

Contrato de respuesta (200):
```json
{"ok": true, "lat": 4.7, "lon": -74.1, "x": -8247000.1, "y": 521000.3, "inside": true,
 "value": 212.4, "std": 3.1, "class_index": 1, "class_label": "203.2–217.9 kW/m²", "class_color": "#00a0c8",
 "units": "kW/m²", "target_name": "value", "task_type": "clasificacion"}
```
* Regresión: `class_*` = `null`. Fuera: `inside=false`, `value/std/class_* = null`.
* `lat` ∈ [−90, 90], `lon` ∈ [−180, 180] numéricos finitos; si no → **400** `{"ok": false, "error": "lat y lon deben ser números válidos"}`.
* Para el público, no devolver rutas ni ids internos; solo los campos de arriba.
* `value` en clasificación = valor continuo del kriging del punto medio; la interfaz muestra «Clase {class_index+1}» y el intervalo.

### 6.4 `maps.js`
`Maps.enableClickInfo(map, {url, fmt})`: listener `map.addListener("click", e => ...)` → `fetch(url + "?lat=" + lat + "&lon=" + lng)` → `InfoWindow` con clase `mt-iw`:
```
<div class="mt-iw"><b>{target_name}</b><div>Valor: {value} {units}</div><div>Incertidumbre (±σ): {std}</div>[<div>Clase {n}: {label}</div>]</div>
```
o «Fuera del área de estudio». Un solo `InfoWindow` reutilizado; se cierra en el siguiente clic; texto siempre escapado con `Maps.esc`. Los `GroundOverlay` y la capa Data son `clickable:false` (3.x), de modo que el clic llega al mapa. En el admin se activa en Despliegue y Evaluación (mapa de predicción no); en público siempre (si el modo «Predecir punto» no está activo).

---

## 7. Predicción en otro punto (HU-S3-F3)

### 7.1 `services/predict.py` (NUEVO)
```python
class PredictError(Exception):
    def __init__(self, message: str, status: int = 400): ...

@dataclass
class ModelBundle:
    pipe: Pipeline; feature_names: list[str]; ranges: dict; groups: dict
    task_type: str; class_labels: list[str]; class_edges: list[float]; class_colors: list[str]
    target_name: str; units: str

def load_bundle(storage, run: ModelRun, project) -> ModelBundle
    # joblib.load(run.model_path); ranges = run.feature_ranges o, si es None (modelo antiguo),
    # se calcula al vuelo desde arrays train (npz de su Preparation) y NO se persiste.
def predict_point(bundle, layer: LayerData | None, spec_xy: tuple, features: dict, lat, lon) -> dict
def predict_batch(bundle, layer, rows: list[dict], max_rows: int) -> list[dict]
def validate_features(bundle, features: dict) -> tuple[np.ndarray, list[str]]
```
Reglas de `validate_features`:
* `x`,`y` NO se piden en `features`: se derivan de `lat/lon` con `lonlat_to_xy` (columnas `x`,`y` si están en `feature_names`).
* Faltante o no numérico/no finito → `PredictError("Falta la variable 'band3'" | "La variable 'band3' no es un número válido")` (400).
* Fuera del rango `[min, max]` de entrenamiento → NO es error: aviso `"band3=0.9 está fuera del rango de entrenamiento [0.01, 0.62]"` (extrapolación). Para `x`/`y` el aviso es «El punto está fuera del rango espacial de entrenamiento».
* Variables extra no usadas se ignoran.
Clase: `pipe.predict`; probabilidades: `pipe.predict_proba` (el modelo se entrena con `probability=True`; si el bundle no tiene `predict_proba` se omite `probabilities`).

### 7.2 Contratos
`GET /api/deployments/<did>/predict-form` y `GET /p/<slug>/predict-form` (el público solo si `allow_public_predict`, si no 403 `{"ok":false,"error":"La predicción pública no está habilitada"}`):
```json
{"ok": true, "task_type": "clasificacion", "target_name": "value", "units": "kW/m²",
 "groups": [{"key": "reflectancia", "label": "Reflectancia", "features": [
    {"name": "band1", "min": 0.01, "max": 0.62, "mean": 0.2, "step": 0.0001}]}],
 "classes": {"labels": ["..."], "colors": ["#..."]}}
```
`step` = `10^floor(log10((max-min)/200))` con mínimo 1e-6. Los grupos siguen `ORDER_GROUPS` y excluyen `coordenadas` (se toman del clic en el mapa).

`POST /api/deployments/<did>/predict` y `POST /p/<slug>/predict` (JSON):
```json
{"lat": 4.7, "lon": -74.1, "features": {"band1": 0.2, "band2": 0.3, "...": 0.1}}
```
Respuesta 200:
```json
{"ok": true, "task_type": "clasificacion", "lat": 4.7, "lon": -74.1, "x": -8247000.1, "y": 521000.3, "inside": true,
 "value": null, "class_index": 1, "class_label": "203.2–217.9 kW/m²", "class_color": "#00a0c8",
 "probabilities": [{"index": 0, "label": "...", "p": 0.12}, {"index": 1, "label": "...", "p": 0.7}],
 "layer": {"value": 212.4, "std": 3.1, "class_index": 1, "class_label": "..."},
 "agree": true, "diff": null, "warnings": ["band3=0.9 está fuera del rango de entrenamiento [0.01, 0.62]"],
 "inputs": {"band1": 0.2}}
```
* Regresión: `value` = predicción del modelo, `class_*`/`probabilities`/`agree` = `null`, `diff = value - layer.value` (`null` si fuera del polígono). Clasificación: `value=null`, `agree = (class_index == layer.class_index)`, `diff=null`.
* `layer` = `sample_response` del mismo punto (o `null` si el punto está fuera: `inside=false`).
* Errores: 400 (JSON inválido, lat/lon inválidos, variable faltante/no numérica), 403 (público sin `allow_public_predict`), 404 (no publicado/no terminado), 429 `{"ok":false,"error":"Demasiadas solicitudes; intente de nuevo en N s"}` con cabecera `Retry-After`.
* El modelo que se usa es `Project.selected_model_id` del despliegue: `dep.model_id` (columna existente).

`POST /api/deployments/<did>/predict-csv` y `POST /p/<slug>/predict-csv` (`multipart/form-data`, campo `file`):
* Límites: archivo ≤ `PREDICT_CSV_MAX_KB` (413 si más), filas ≤ `ADMIN_BATCH_MAX_ROWS` (admin) o `PUBLIC_BATCH_MAX_ROWS` (público); si no 400 `"El archivo supera el máximo de N filas"`.
* Cabecera: obligatorias `lat`/`lon` (alias aceptados: `latitude/latitud`, `lng/long/longitude/longitud`, insensible a mayúsculas) + todas las variables del modelo salvo `x`,`y`; si faltan → 400 `"Faltan columnas: band1, band3"`. Separador `,` o `;`; UTF-8 con o sin BOM.
* Respuesta: `{"ok": true, "n": 3, "n_errors": 1, "task_type": "...", "columns": ["row","lat","lon",...], "rows": [{"row": 1, "lat":…, "lon":…, "x":…, "y":…, "inside": true, "value":…, "class_index":…, "class_label":…, "layer_value":…, "layer_class_index":…, "diff":…, "agree":…, "warnings": ["…"], "error": null, "features": {"band1": 0.2}}]}`. Una fila inválida NO aborta el lote: `error` con el texto y el resto `null`.
* La plantilla de CSV se genera en el cliente: cabecera `lat,lon,<variables>` más una fila de medias.

### 7.3 Límite de tasa (`services/ratelimit.py`, NUEVO)
```python
def hit(session, key: str, limit: int, window_s: int = 60) -> tuple[bool, int]:
    """Purga eventos > 1 h; cuenta eventos de `key` en los últimos window_s; si count >= limit devuelve (False, retry_after_s);
    si no inserta RateEvent y devuelve (True, 0)."""
def client_ip(request) -> str   # primer valor de X-Forwarded-For si existe, si no request.remote_addr
```
Claves: `predict:{slug}:{ip}` (límite `PUBLIC_PREDICT_PER_MIN`, aplica a predict y predict-csv; un CSV cuenta 1) y `sample:{slug}:{ip}` (`PUBLIC_SAMPLE_PER_MIN`). El admin NO tiene límite. Añadir a `CSRF_EXEMPT_ENDPOINTS` (H9): `public.predict`, `public.predict_csv`.

### 7.4 Interfaz: `static/js/map_tools.js` (NUEVO) y panel
`window.MapTools`:
* `MapTools.init({map, urls:{sample, form, predict, csv}, mode:"admin"|"public", taskType, colors})`, `MapTools.setUrls(urls)`.
* Modos (botones `#mt-mode-query` «Consultar» y `#mt-mode-predict` «Predecir punto», clase `active` en el activo): en «consultar» el clic muestra la `InfoWindow` (6.4); en «predecir» el clic coloca un `google.maps.Marker` (símbolo `google.maps.SymbolPath.CIRCLE`, color de clase tras predecir) y rellena `#pp-lat`/`#pp-lon`.
* Panel parcial `deploy/_predict_panel.html` (incluido en `deploy/fase7_despliegue.html` y en `public/map.html` si `allow_public_predict`): `#pp-form` (campos por grupo: `<fieldset class="table-group"><legend><span class="group-pill">Reflectancia</span></legend>` con `input[type=number][name=<var>][min][max][step]` y placeholder = media), `#pp-lat`, `#pp-lon`, `#pp-submit` «Predecir», `#pp-result` (resultado + `.alert-warning` por aviso), `#pp-table` (historial de la sesión: `# · lat · lon · predicción/clase · capa · diferencia/concordancia · avisos`), `#pp-csv-file` + `#pp-csv-run` (lote), `#pp-download` «Descargar CSV» (cliente: `Blob` con BOM `﻿`, separador `,`, columnas = `columns` de la respuesta).
* Todo texto insertado con `textContent` o `Maps.esc`. Mensajes de error visibles en `#pp-result` (`alert-danger`); 429 muestra «Demasiadas solicitudes, espere N s».
* Cada predicción añade un marcador y fila en la tabla; «Limpiar» (`#pp-clear`) borra marcadores y tabla.

### 7.5 Publicación
`POST /projects/<pid>/despliegue/<did>/publish` acepta `allow_public_predict`; `POST …/<did>/allow-public-predict` lo alterna. En `public/map.html` el panel `#pp-panel` solo se renderiza si `dep.allow_public_predict`; `window.PUBLIC.predict` es `null` en caso contrario y `map_tools.js` no muestra el botón «Predecir punto». En el admin se añade a la tarjeta de publicación el interruptor `#pub-predict` («Permitir predicción pública»).

---

## 8. Migración (`app/schema.py`, NUEVO) — HU-S3-F4

```python
"""Migración idempotente de columnas/tablas nuevas (SQLite y PostgreSQL)."""
from sqlalchemy import inspect, text
from .extensions import db

BOOL_F = "BOOLEAN NOT NULL DEFAULT FALSE"   # SQLite acepta FALSE desde 3.23; en PG es nativo
MIGRATIONS: dict[str, list[tuple[str, str]]] = {
    "project": [("task_type", "VARCHAR(14) NOT NULL DEFAULT 'regresion'")],
    "column_mapping": [("column_groups_json", "TEXT"), ("groups_confirmed", BOOL_F)],
    "preparation": [("task_type", "VARCHAR(14) NOT NULL DEFAULT 'regresion'"), ("n_classes", "INTEGER"),
                    ("discretize_strategy", "VARCHAR(10)"), ("class_edges_json", "TEXT"), ("class_labels_json", "TEXT"),
                    ("class_counts_json", "TEXT"), ("stratify", BOOL_F), ("feature_ranges_json", "TEXT")],
    "model_run": [("task_type", "VARCHAR(14) NOT NULL DEFAULT 'regresion'"), ("cv_scoring", "VARCHAR(20)"),
                  ("accuracy", "FLOAT"), ("balanced_accuracy", "FLOAT"), ("f1_macro", "FLOAT"), ("f1_weighted", "FLOAT"),
                  ("roc_auc_macro", "FLOAT"), ("pr_auc_macro", "FLOAT"), ("accuracy_train", "FLOAT"),
                  ("metrics_path", "VARCHAR(500)"), ("feature_ranges_json", "TEXT")],
    "deployment": [("task_type", "VARCHAR(14) NOT NULL DEFAULT 'regresion'"), ("opacity", "FLOAT"),
                   ("layer_path", "VARCHAR(500)"), ("cls_path", "VARCHAR(500)"), ("classes_json", "TEXT"),
                   ("allow_public_predict", BOOL_F)],
}

def ensure_schema() -> list[str]:
    """db.create_all() (crea rate_event y tablas nuevas) y luego, por cada tabla existente,
    ALTER TABLE ... ADD COLUMN para las columnas ausentes. Devuelve la lista 'tabla.columna' añadidas.
    Usa inspect(db.engine).get_columns(tabla); no falla si la tabla no existe (create_all ya la creó)."""
    db.create_all()
    insp = inspect(db.engine)
    added = []
    with db.engine.begin() as conn:
        for table, cols in MIGRATIONS.items():
            if not insp.has_table(table):
                continue
            have = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in cols:
                if name not in have:
                    conn.execute(text(f'ALTER TABLE "{table}" ADD COLUMN {name} {ddl}'))
                    added.append(f"{table}.{name}")
    return added
```
* Los nombres de tabla reales son los de `__tablename__` de `models.py`; verificar con `grep __tablename__` y ajustar las claves de `MIGRATIONS` si alguno difiere (p. ej. `column_mapping`).
* `auth_jwt.ensure_schema` pasa a ser `from .schema import ensure_schema` re-exportado (se conserva el nombre para los llamadores existentes) y conserva su lógica previa de usuarios solo si existía; el lugar de llamada en `create_app` no cambia.
* Los registros antiguos quedan: `task_type='regresion'`, `opacity=NULL` (UI avisa «Este mapa se generó con opacidad fija; regenere la capa»), `layer_path=NULL` (carga perezosa), `feature_ranges_json=NULL` (cálculo al vuelo), `groups_confirmed=false` (la UI pide confirmar grupos).
* Idempotencia: ejecutar dos veces devuelve lista vacía la segunda vez.

---

## 9. Pruebas

### 9.1 Infraestructura
* `pytest.ini`: `markers = e2e, acceptance` y `addopts = -m "not acceptance"` (las pruebas de aceptación se ejecutan con `pytest -m acceptance`; e2e con Playwright se omiten con `pytest.importorskip("playwright")`).
* `tests/helpers.py` (NUEVO): `make_project(client, task_type)`, `upload_and_map(client, pid, csv_path)`, `run_prep(client, pid, **kw)`, `train_one(client, pid, kernel="rbf")`, `publish_dep(client, pid, did)`; todos devuelven JSON.
* Fixtures `module_app`/`module_admin` de alcance módulo en `conftest.py` para no recrear la app. Para kriging en pruebas: malla `cell_size=8000` y `nlags=20`.

### 9.2 Pruebas nuevas (archivo → casos)
* `test_assets.py` (7): sin URLs http(s) en plantillas/CSS/JS salvo `maps.googleapis.com` y `<a href>` informativos; existen los archivos de `static/vendor/**` listados en VERSIONS.txt; `fonts.css` referencia solo rutas relativas existentes; `asset()` añade `?v=3.0.0`; base.html y public/map.html no contienen `cdn.jsdelivr`/`cdnjs`/`fonts.googleapis`; Highcharts incluye módulos heatmap y exporting; `exporting.fallbackToExportServer` = false.
* `test_kmz_alpha.py`: `apply_opacity` con alfa 0 → RGB=0 y A=0; con opacidad 0.6 → A=153 donde el valor es finito; `matrix_to_rgba(..., opacity=1.0)` mantiene A=255; el KMZ generado contiene `<color>ffffffff</color>` y `<drawOrder>1</drawOrder>`; abrir el PNG de `overlay` y comprobar que en píxeles con A=0 RGB=(0,0,0) tras reproyección; `POST regenerate` cambia `dep.opacity` y los PNG (hash distinto) sin llamar a `krige_blocks` (monkeypatch que lanza si se invoca); 404 en otro proyecto; opacidad fuera de [0.05,1] → 400.
* `test_public_layout_css` / `test_public_html_structure` / `test_map_box_macro_wraps_canvas` (en `test_assets.py` o `test_layout.py`): `.map-wrap{position:relative}` y `.map-canvas{position:absolute;inset:0;width:100%;height:100%}` presentes; `public/map.html` incluye `#public-map` dentro de `.map-box`; la macro `map_box` produce wrapper + canvas. `test_e2e_maps.py` (marker e2e): Playwright + `/usr/bin/google-chrome`, servidor werkzeug en vivo, se aborta todo request fuera de 127.0.0.1, se inyecta `style="position:relative"` en el div del mapa y se comprueba que `getBoundingClientRect().height > 300` en 1536x864 y 390x844 y sin errores de consola salvo los de Google Maps bloqueado.
* `test_discretize.py`: equal sobre `landsat_model.csv` → bordes `[188.5, 203.2, 217.9, 232.6, 247.3]` (approx 1e-6) y conteos `[251, 37, 67, 79]`; kmeans `[253, 36, 59, 86]`; quantile `[102, 114, 109, 109]` con bordes `[188.5, 196.3, 199.1, 228.3, 247.3]`; uniform == equal; `apply_edges` incluye el máximo en la última clase y NaN→−1; `n_classes=1` → ValueError; constante → ValueError; aviso por clase con < 5 muestras; `labels_txt[0] == "188.5–203.2 kW/m²"`.
* `test_ksvc.py`: `clone(KSVC())` y `get_params` con los 16 kernels; no muta `kernel`/`gamma` tras `fit`; `predict` coincide con `SVC` de sklearn en `rbf` (mismos parámetros); `chisq`/`chi2` con datos negativos fallan sin `clip` y funcionan dentro de `make_pipeline(..., task="clasificacion")`; `predict_proba` solo con `probability=True` (AttributeError si no); bloque de predicción > 5000 filas coincide con una sola llamada; una sola clase → ValueError; reproducibilidad con `random_state`.
* `test_clf_metrics.py`: matriz absoluta suma n; normalizada con filas que suman 1 (o 0 si sin soporte); clase ausente en test → `auc None`, aviso y sin excepción; `roc_auc_macro` = media de AUC por clase; curvas ≤ 200 puntos; `full_scores` con binario 1-D; solo una clase → `roc is None`; `report.classes[i].support` suma n.
* `test_schema_migration.py`: se crea una BD SQLite con el DDL de sprint 2 escrito a mano (project, column_mapping, preparation, model_run, deployment sin columnas nuevas) con una fila en cada tabla; `ensure_schema()` devuelve las columnas esperadas; segunda ejecución devuelve `[]`; la fila antigua queda con `task_type == "regresion"`, `groups_confirmed` falso, `opacity` NULL; existe la tabla `rate_event`.
* `test_column_groups.py`: `detect_groups` sobre `landsat_model.csv` coloca `band1..band5,band7` en reflectancia, `band6` en térmica, `x`/`y` en coordenadas y `value` en objetivo; aviso de band6 (texto de 4.x) presente; `validate_groups` rechaza una variable en dos grupos, grupo desconocido y objetivo como característica; `POST` de mapeo con `column_groups` persiste y `groups_confirmed=true`; `eda/box-groups` devuelve un grupo por clave; `prep` con `data-group-toggle` excluye todo un grupo.
* `test_sample_predict.py` (fixture `published_dep`: proyecto de regresión completo, kriging de malla gruesa, publicado con `allow_public_predict=true`): `sample` admin y público devuelven el contrato de 6.3; punto fuera del polígono → `inside=false`; lat inválida → 400; no publicado → 404; `predict-form` agrupa y excluye coordenadas; `predict` con todas las variables → 200, la fila 0 del lote coincide con `pipe.predict` (`pytest.approx(rel=1e-6)`); variable faltante → 400; valor fuera de rango → 200 con aviso; `allow_public_predict=false` → 403; el 31.º predict por minuto → 429 con `Retry-After`; CSV con 201 filas público → 400, con una fila inválida → `n_errors == 1`; columnas faltantes → 400; archivo > 1 MB → 413; sin CSRF en los POST públicos (H9). Cobertura de clasificación en el mismo archivo con un proyecto `clasificacion` (modo `agree` y `probabilities` suman ≈1).
* `test_routes_clf.py`: crear proyecto con `task_type=clasificacion`; `prep` con `n_classes=4` devuelve `edges/counts`; entrenamiento manual devuelve `res.model` con `accuracy`; `clf-metrics` 200 con `roc`/`pr`/`confusion`; `real-vs-pred` → 400; `POST task-type` deselecciona un modelo de otro tipo; `import_search_csv` desde un CSV `svc__` no lanza KeyError; búsqueda con `scoring` inválido → 400; `models_compare` solo lista modelos del tipo del proyecto; kriging con modelo de otro tipo → error; despliegue de clasificación tiene `cls.npy`, `classes_json` con 4 colores y leyenda discreta en `meta`.
* Ajuste de pruebas existentes: solo `test_pages_smoke.py` (aserción → `vendor/fonts/fonts.css`); el resto de pruebas de regresión debe seguir en verde sin cambios.

### 9.3 Aceptación de clasificación (`tests/test_acceptance_clf.py`, marker `acceptance`; datos `/home/claude/landsat/insumos/`)
Sobre `landsat_model.csv`, `test_size=0.2`, `random_state=2025`, escalador MinMax, `stratify=False`:
| discretización | kernel/parámetros | accuracy test |
|---|---|---|
| equal | rbf (mejores del CSV `equal.csv`) | ≈ 0.8276 (tol 0.005) |
| equal | radial_basic / triangle / cosine (mejores del CSV) | ≈ 0.8276 |
| kmeans | cosine | ≈ 0.8161 |
| quantile | radial_basic | ≈ 0.7011 |
(no se prueba chi2/laplacian/sigmoid: H4.)
Además: `import_search_csv("equal.csv")` → 36 modelos, el mejor con `accuracy ≈ 0.8276`; búsqueda reducida (MinMax, rbf + cosine, `cv=5`, `n_iter=10`) con `cv_mean ≥ 0.78` y rbf ≈ 0.827; con `predict_proba` la `roc_auc_macro ≥ 0.85` (≈ 0.93); la matriz de confusión es 4×4 y suma 87; despliegue de clases: `cls` ⊂ {−1,0,1,2,3}, alfa 153 en el PNG, leyenda de 4 intervalos con las etiquetas de 5.3.

---

## 10. Archivos nuevos y modificados

**Nuevos:** `app/schema.py`, `app/ml/discretize.py`, `app/geo/sample.py`, `app/services/column_groups.py`, `app/services/projects.py`, `app/services/layers.py`, `app/services/predict.py`, `app/services/ratelimit.py`, `app/static/js/charts_clf.js`, `app/static/js/map_tools.js`, `app/static/vendor/**` (incl. `fonts/fonts.css`, `VERSIONS.txt`), `app/templates/prep/_discretize.html`, `app/templates/evaluation/_clf_detail.html`, `app/templates/deploy/_predict_panel.html`, `pytest.ini`, `tests/helpers.py`, `tests/test_assets.py`, `tests/test_kmz_alpha.py`, `tests/test_e2e_maps.py`, `tests/test_discretize.py`, `tests/test_ksvc.py`, `tests/test_clf_metrics.py`, `tests/test_schema_migration.py`, `tests/test_column_groups.py`, `tests/test_sample_predict.py`, `tests/test_routes_clf.py`, `tests/test_acceptance_clf.py`.

**Modificados:** `app/constants.py`, `app/config.py`, `app/__init__.py`, `app/models.py`, `app/auth_jwt.py` (CSRF + `ensure_schema`), `requirements.txt`, `app/ml/{estimators,prepare,search,metrics}.py`, `app/geo/{raster,colors,export}.py`, `app/services/{datasets,prep_service,training,deployment}.py`, `app/jobs/tasks.py`, `app/blueprints/{projects,data,prep,model,evaluation,deploy,api,public,_common}.py`, `app/templates/{base.html,public/map.html,projects/form.html,projects/fase1_negocio.html,data/*,prep/fase3_preparacion.html,model/fase4_modelado.html,evaluation/fase5_evaluacion.html,deploy/fase7_despliegue.html,_macros.html}`, `app/static/css/app.css`, `app/static/js/{charts,maps,page_datos,page_preparacion,page_modelado,page_evaluacion,page_despliegue}.js`, `tests/conftest.py`, `tests/test_pages_smoke.py`.

### Orden de ejecución y puntos de control
1. Vendor local (§1) → `pytest tests/test_assets.py`. 2. KMZ (§2) → `test_kmz_alpha.py`. 3. Mapa (§3). 4. Grupos (§4). 5. Esquema (§8, antes de usar columnas nuevas) → `test_schema_migration.py`. 6. Clasificación (§5) → `test_discretize/ksvc/clf_metrics/routes_clf`. 7. Consulta y predicción (§6–7) → `test_sample_predict.py`. 8. Suite completa `pytest` y luego `pytest -m acceptance`.
