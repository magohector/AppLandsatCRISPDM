# ARQUITECTURA — Plataforma Landsat + CRISP-DM (MVP F0–F3)

Documento para el programador. Se sigue al pie de la letra. Fuente funcional: `docs/PLAN.md`; fuente de dominio: `insumos/regressor.py`.
Decisiones que prevalecen sobre PLAN.md: URL pública = **`/p/<slug>`** (no `/m/<token>`); CSRF propio simple (sin Flask-WTF); datos tabulares internos en **CSV/npz** (no Parquet: `pyarrow` no está en el entorno de prueba); kernels como clases con `__call__(X, Y) -> ndarray`.

Convenciones globales: Python 3.10–3.13; `pathlib` siempre; textos de UI en español; identificadores en inglés/español según este documento; **CRS de cálculo = EPSG:3857** (constante `CALC_EPSG = 3857`); web = EPSG:4326. Internamente toda tabla de puntos usa columnas `x`, `y` (metros 3857).

---
## 1. Árbol de directorios (archivo por archivo)

```
app_web/
├── run.py                      # Punto de entrada dev: create_app().run(); protegido con if __name__=="__main__" (spawn/Windows)
├── wsgi.py                     # app = create_app() para waitress/gunicorn
├── requirements.txt            # §7
├── .env.example                # §7
├── .gitignore                  # .env, instance/, __pycache__/, .pytest_cache/
├── pytest.ini                  # [pytest] testpaths=tests ; pythonpath=.
├── app/
│   ├── __init__.py             # create_app(config=None): config, extensions, blueprints, filtros Jinja, errores, CSRF, init_db
│   ├── config.py               # Config (lee .env con python-dotenv), TestConfig
│   ├── extensions.py           # db = SQLAlchemy(); oauth = OAuth(); job_runner (JobRunner) ; init_extensions(app)
│   ├── security.py             # admin_required, login_user_session, csrf_token(), csrf_protect (before_request), allowed_file, safe_name, new_slug
│   ├── models.py               # Todas las tablas SQLAlchemy (§2)
│   ├── storage.py              # ProjectStorage(project_id): rutas en disco, mkdirs, load/save helpers (§2.3)
│   ├── phases.py               # PHASES (lista ordenada de 6 fases: key, label, icon, endpoint) + phase_index()
│   ├── blueprints/
│   │   ├── __init__.py         # register_blueprints(app)
│   │   ├── auth.py             # bp "auth" (/auth): login, google, callback, logout, dev-login
│   │   ├── projects.py         # bp "projects" (/): tablero, CRUD proyecto, fase 1 Negocio
│   │   ├── data.py             # bp "data" (/projects/<pid>/datos): fase 2 (CSV, mapeo, shape, malla, EDA, mapa)
│   │   ├── prep.py             # bp "prep": fase 3 Preparación
│   │   ├── model.py            # bp "model": fase 4 Modelado (manual, búsqueda, importar CSV)
│   │   ├── evaluation.py       # bp "evaluation": fase 5 Evaluación
│   │   ├── deploy.py           # bp "deploy": fase 6 Despliegue (kriging, descargas, publicar)
│   │   ├── api.py              # bp "api" (/api): JSON Highcharts/Maps/Jobs
│   │   └── public.py           # bp "public" (/p): mapa público sin auth
│   ├── services/               # Orquestación con DB+disco; SIN request/Flask context (invocables desde workers)
│   │   ├── __init__.py
│   │   ├── datasets.py         # ingest_csv, propose_mapping, save_mapping, build_normalized_dataset
│   │   ├── shapes.py           # ingest_shape (zip/sueltos) -> Shape row + archivos
│   │   ├── grids.py            # ingest_grid_csv, generate_grid
│   │   ├── prep_service.py     # run_preparation(preparation_id) -> archivos train/test
│   │   ├── training.py         # train_manual(...), import_search_csv(...)
│   │   ├── deployment.py       # run_kriging(deployment_id, progress_cb), export_all(deployment_id)
│   │   └── eda.py              # funciones que devuelven dicts listos para Highcharts (§4)
│   ├── jobs/
│   │   ├── __init__.py
│   │   ├── runner.py           # JobRunner (ProcessPoolExecutor/ThreadPool), submit(), cancel(), mark_orphans()
│   │   ├── store.py            # JobStore: update_progress(job_id,...), is_cancel_requested(job_id) con SQLAlchemy Core (engine propio)
│   │   └── tasks.py            # Funciones de nivel módulo ejecutadas en el worker: task_search(job_id, ctx), task_kriging(job_id, ctx)
│   ├── ml/                     # LIBRERÍA PURA (numpy/pandas/sklearn; sin Flask, sin DB)
│   │   ├── __init__.py
│   │   ├── kernels.py          # Clases de kernel vectorizadas + KERNEL_REGISTRY + make_kernel()
│   │   ├── estimators.py       # KSVR
│   │   ├── prepare.py          # PrepConfig, clean_frame(), make_scaler(), split_data(), prepare_dataset()
│   │   ├── search.py           # DEFAULT_GRIDS, SCALERS, run_random_search(), parse_best_param(), import_search_csv()
│   │   └── metrics.py          # regression_metrics(y, yhat) -> dict
│   ├── geo/                    # LIBRERÍA PURA (numpy/geopandas/rasterio/pykrige; sin Flask, sin DB)
│   │   ├── __init__.py
│   │   ├── crs.py              # transformadores pyproj, to_3857(), bounds_to_4326()
│   │   ├── shapes.py           # read_shape_files(), dissolve_to_polygon(), polygon_geojson_4326(), safe_extract_zip()
│   │   ├── mapping.py          # detect_xy_mapping(), MappingProposal
│   │   ├── grid.py             # generate_grid(), detect_spacing()
│   │   ├── kriging.py          # krige_blocks(), KrigingResult
│   │   ├── colors.py           # NOTEBOOK_COLORS, colorize(), legend_stops()
│   │   ├── raster.py           # GridSpec, points_to_matrix(), matrix_to_rgba()
│   │   └── export.py           # write_png(), write_geotiff_3857(), reproject_to_4326(), write_kmz()
│   ├── templates/
│   │   ├── base.html           # layout (navbar negra, flashes, scripts CDN, bloque head/scripts)
│   │   ├── _macros.html        # macros: stepper, card, form_csrf, job_progress, map_box
│   │   ├── error.html          # 403/404/500
│   │   ├── auth/login.html, auth/dev_login.html
│   │   ├── projects/index.html, projects/form.html
│   │   ├── projects/fase1_negocio.html
│   │   ├── data/fase2_datos.html          # pestañas: CSV | Mapeo | Shape | Malla | EDA | Mapa
│   │   ├── prep/fase3_preparacion.html
│   │   ├── model/fase4_modelado.html
│   │   ├── evaluation/fase5_evaluacion.html
│   │   ├── deploy/fase6_despliegue.html
│   │   └── public/map.html               # página pública (no extiende de base.html con navbar admin)
│   └── static/
│       ├── css/app.css         # variables UNIR, navbar, stepper, tarjetas
│       ├── img/logo.svg        # marca de texto "UNIR" (placeholder)
│       └── js/
│           ├── common.js       # csrf fetch wrapper (apiFetch), toasts, pollJob(), formatters
│           ├── charts.js       # funciones Highcharts reutilizables (histogram, boxplot, heatmap, scatter, line)
│           ├── maps.js         # initMap(), loadGoogleMaps(), addShapeLayer(), addPointCircles(), addOverlay(), legend
│           ├── page_negocio.js     # (mínimo; confirmar archivar)
│           ├── page_datos.js       # subidas, mapeo, EDA charts, mapa muestras/malla
│           ├── page_preparacion.js
│           ├── page_modelado.js    # lanzar job, polling, cancelar, tabla de resultados
│           ├── page_evaluacion.js  # tabla comparativa, scatter real/predicho, residuos
│           ├── page_despliegue.js  # lanzar kriging, variograma, comparación, overlay, publicar
│           └── page_public.js      # mapa público + control de opacidad
├── tests/
│   ├── conftest.py             # fixtures: DATA dir, app, client, admin_client (§8)
│   ├── test_kernels.py, test_estimators.py, test_mapping.py, test_shapes_grid.py
│   ├── test_raster_export.py, test_kriging.py, test_search.py
│   └── test_routes.py
└── instance/                   # (generado) app.db, projects/<id>/..., logs/app.log
```

---
## 2. Modelo de datos

### 2.1 Tablas (Flask-SQLAlchemy, todas con `id` Integer PK y `created_at` DateTime default utcnow)

| Tabla / clase | Columnas (tipo) | Relaciones y notas |
|---|---|---|
| `user` / `User` | email (String 255, unique), name (String 255), picture (String 500, null), last_login (DateTime) | Creado al primer login admitido. |
| `project` / `Project` | name (String 150, unique, not null), description (Text), target_name (String 80), units (String 40), territory (String 150), phase (String 20, default `negocio`; valores `negocio,datos,preparacion,modelado,evaluacion,despliegue`), archived (Boolean, default False), selected_model_id (Integer FK `model_run.id` null, `use_alter=True`), owner_id (FK user) | 1—N con todas las demás. `db_url` de cascada: `cascade="all, delete-orphan"` en hijos. |
| `dataset` / `Dataset` | project_id FK, filename (String 255), stored_path (String 500, relativa a carpeta del proyecto), n_rows (Integer), n_cols (Integer), columns_json (Text: lista de nombres), sep (String 2), preview_json (Text: 20 filas), is_active (Boolean) | Un proyecto puede tener varios; **uno activo**. |
| `column_mapping` / `ColumnMapping` | dataset_id FK null, grid_id FK null (exactamente uno no nulo), x_col, y_col (String 80), target_col (String 80, null para malla), feature_cols_json (Text lista), epsg (Integer), names_inverted (Boolean), pct_inside (Float null), confirmed (Boolean) | Se guarda por archivo (§6.2 del plan). |
| `shape` / `Shape` | project_id FK, original_name, source_epsg (Integer), area_km2 (Float), bbox_4326_json (Text `[minlon,minlat,maxlon,maxlat]`), bbox_3857_json (Text), polygon_path (String 500: `shape/polygon_3857.wkb`), geojson_path (String 500: `shape/polygon_4326.geojson`), is_active | Un activo por proyecto. |
| `grid` / `Grid` | project_id FK, origin (String 12: `upload`/`generated`), filename, stored_path (`grid/grid_3857.npz`), n_points (Integer), dx (Float), dy (Float), nx (Integer), ny (Integer), bbox_3857_json, is_active | Archivo npz: arrays `x`, `y` float64. |
| `preparation` / `Preparation` | project_id FK, version (Integer, autoincrement por proyecto), target_col, feature_cols_json, null_strategy (`drop`/`mean`/`median`), outlier_strategy (`none`/`iqr`/`zscore`), scaler_name (`none`/`standard`/`minmax`/`normalizer`), test_size (Float 0.2), random_state (Integer 2025), n_rows_before, n_rows_after, n_train, n_test, data_path (`prep/<v>/data.npz`), is_active | `data.npz` guarda `X_train,X_test,y_train,y_test,idx_train,idx_test,feature_names`. Cada ejecución crea una versión nueva (no se sobrescribe). **El escalador NO se aplica en la preparación**: se guarda su nombre como valor por defecto del modelado (evita fuga de datos; el escalador va en el Pipeline). |
| `model_run` / `ModelRun` | project_id FK, preparation_id FK, job_id FK null, origin (`manual`/`search`/`imported`), scaler_name (String 20), kernel (String 30), params_json (Text: `{C,gamma,coef0,degree,epsilon}`), cv_mean (Float null), cv_std (Float null), r2, mae, rmse, medae (Float; sobre test), r2_train (Float), fit_seconds (Float), model_path (String 500: `models/<id>.joblib`), preds_path (`models/<id>_preds.npz`: `y_true,y_pred,idx` de TODO el dataset limpio y partición `is_test`), sklearn_version (String 20), status (`ok`/`error`), error_msg (Text), is_selected (Boolean) | `is_selected` único por proyecto (también `Project.selected_model_id`). |
| `job` / `Job` | project_id FK, kind (`search`/`kriging`/`export`), status (`pending`/`running`/`done`/`error`/`cancelled`), progress (Float 0–100), done_units (Integer), total_units (Integer), message (String 255), log (Text; se **añade** línea a línea, máx. 20 000 car.), params_json (Text), result_json (Text), cancel_requested (Boolean), started_at, finished_at (DateTime null) | Polling por `/api/jobs/<id>`. |
| `deployment` / `Deployment` | project_id FK, model_run_id FK, job_id FK null, source (`predicted`/`original`), variogram_model (String 20 `spherical`), nlags (Integer 450), block_size (Integer 5000), status (`pending`/`running`/`done`/`error`), vmin, vmax (Float), units (String 40), z_path (`kriging/<id>/z.npy`), ss_path (`kriging/<id>/ss.npy`), variogram_json (Text: lags, semivariance, fitted curve, params), png_path (3857), tif3857_path, tif4326_path, kmz_path (String 500), bounds_4326_json (Text `{"west":..,"south":..,"east":..,"north":..}` bounds EXTERIORES del raster 3857 convertidos), bounds_3857_json, width, height (Integer), title (String 150), description (Text), slug (String 40, unique, null), published (Boolean default False), published_at (DateTime null) | Es la "MapPublication": un deployment por capa (predicted/original). Publicar = `slug` generado + `published=True`. |
| `audit_log` / `AuditLog` | project_id FK null, user_email, action (String 80), detail (Text) | Bitácora RF-01; helper `log_action(project, action, detail)` en `services/__init__.py`. |

Mapeo: `Dataset.mapping` y `Grid.mapping` (uselist=False) → `ColumnMapping`. `Project.datasets/shapes/grids/preparations/model_runs/jobs/deployments` (lazy dynamic). Todas las fechas en UTC naive.

### 2.2 Estados de fase (`Project.phase`)
Avanza (nunca retrocede automáticamente) al completar: `datos` al confirmar mapeo del dataset; `preparacion` al crear preparación; `modelado` al existir ModelRun ok; `evaluacion` al seleccionar modelo; `despliegue` al terminar un kriging. El stepper deja navegar a cualquier fase ≤ la actual+1.

### 2.3 Disco: `instance/projects/<id>/` (clase `ProjectStorage`, `root = Path(app.instance_path)/"projects"/str(id)`)
```
raw/      <nombre seguro del csv original>
data/     dataset_3857.csv        # columnas: x,y,<target>,<features...> (+ las demás originales), ya en 3857
shape/    upload/<archivos subidos>, polygon_3857.wkb, polygon_4326.geojson
grid/     grid_3857.npz
prep/<version>/data.npz
models/   <model_id>.joblib, <model_id>_preds.npz, search_<job_id>_cv.json
kriging/<deployment_id>/  z.npy, ss.npy, layer.png (3857 RGBA), layer_3857.tif, layer_4326.tif, layer.kmz
```
API `ProjectStorage`: `.root`, `.ensure()`, `.path(*parts) -> Path`, `.rel(Path) -> str` (relativa a root; es lo que se guarda en DB), `.abs(rel) -> Path`, `.delete_all()`. Todas las rutas en DB son relativas con `/` como separador.

---
## 3. Núcleo ML/geo (librería pura)

Todo se importa como `from app.ml.kernels import ...`. Sin `print`, sin globales mutables, sin `np.seterr` global (usar `np.errstate` local). Cabecera GPL del autor (H. A. Mora Paz, UNIR) en `kernels.py` y `estimators.py`.

### 3.1 `app/ml/kernels.py`
```python
class BaseKernel:                      # picklable: solo atributos simples, clases de nivel módulo
    name: str = ""
    def __init__(self, gamma: float = 0.01, degree: int = 2, coef0: float = 0.0): ...
    def __call__(self, X: np.ndarray, Y: np.ndarray) -> np.ndarray:   # (n,d),(m,d) -> (n,m) float64
        raise NotImplementedError
    def __repr__(self): ...            # "TriangleKernel(gamma=..., degree=..., coef0=...)"
    def __eq__/__hash__ por (type, gamma, degree, coef0)
```
Helper `_as2d(X)` (np.atleast_2d, float64). Distancias con `scipy.spatial.distance.cdist`. Fórmulas (x∈X, y∈Y, d = nº columnas):

| name (canónico) | alias | Clase | Fórmula K(x,y) |
|---|---|---|---|
| `polynomial` | — | `PolynomialKernel` | `(gamma·x·y + 1)**degree` |
| `mrbf` | — | `MRBFKernel` | `exp(-Σ gamma·|x-y|**degree)` (idéntico al notebook si degree par) |
| `hyperbolic` | — | `HyperbolicKernel` | `tanh(gamma·x·y + coef0)` |
| `triangle` | — | `TriangleKernel` | `max(0, 1 - ‖x-y‖₂/gamma)` |
| `radial_basic` | — | `RadialBasicKernel` | `(Σ exp(-gamma·(x-y)²))**degree` |
| `rquadratic` | — | `RQuadraticKernel` | `1 - r²/(r²+coef0)`, r=‖x-y‖₂ (usa **coef0**, ignora gamma) |
| `canberra` | `can` | `CanberraKernel` | `1 - (1/d)·Σ gamma·|x-y|/(|x|+|y|)` con 0/0→0 |
| `truncated` | `tru` | `TruncatedKernel` | `(1/d)·Σ max(0, 1-|x-y|/gamma)` |
| `chisq` | — | `ChiSquaredKernel` | `-Σ (x-y)²/(x+y)` con 0/0→0 (aditivo). **Exige X,Y ≥ 0** |
| `chi2` | — | `Chi2Kernel` | `exp(gamma·(-Σ (x-y)²/(x+y)))` = `exp(-gamma·Σ…)`, 0/0→0. Exige ≥ 0. **Corrige el bug** (retorna el valor, sin print) |
| `laplacian` | — | `LaplacianKernel` | `exp(-gamma·Σ|x-y|)` (cdist cityblock) |
| `sigmoid` | — | `SigmoidKernel` | `tanh(gamma·x·y + coef0)` |
| `cosine` | — | `CosineKernel` | `x·y/(‖x‖‖y‖)`, norma 0 → 0 |

Canberra/chi: calcular con broadcasting por bloques de filas de X (`block=256`) para no crear tensor (n,m,d) enorme; división con `np.divide(num, den, out=np.zeros_like(num), where=den != 0)`. Kernels de datos no negativos: `ChiSquaredKernel`/`Chi2Kernel` lanzan `ValueError("El kernel X requiere datos >= 0; use MinMaxScaler o 'sin escalador'")` si `X.min() < 0`.

```python
KERNEL_REGISTRY: dict[str, type[BaseKernel]]    # incluye alias: "can"->CanberraKernel, "tru"->TruncatedKernel
SKLEARN_NATIVE = {"linear", "poly", "rbf"}      # los resuelve SVR directamente
def canonical_name(name: str) -> str            # resuelve alias; ValueError("Kernel desconocido: ...") si no existe
def make_kernel(name: str, gamma: float, degree: int = 2, coef0: float = 0.0) -> BaseKernel
def scalar_reference(name: str) -> Callable[[np.ndarray, np.ndarray, int, float, float], float]   # SOLO para tests: versiones escalares del notebook (copiadas, chi2 corregida)
```
Prueba obligatoria: `pickle.loads(pickle.dumps(make_kernel("triangle", 2.0)))` funciona y da la misma matriz; Gram vectorizada vs escalar con 50 vectores ≤ 1e-9.

### 3.2 `app/ml/estimators.py` — `KSVR`
Decisión de diseño (corrige el bug del notebook): `KSVR(BaseEstimator, RegressorMixin)` que **envuelve** un `sklearn.svm.SVR` interno; **nunca** modifica sus parámetros en `fit`.
```python
class KSVR(RegressorMixin, BaseEstimator):
    def __init__(self, kernel="rbf", degree=2, gamma="scale", coef0=0.0, tol=1e-3, C=1.0,
                 epsilon=0.1, shrinking=True, cache_size=200, verbose=False, max_iter=-1): ...  # SOLO asigna (requisito clone)
    def fit(self, X, y, sample_weight=None) -> "KSVR"
    def predict(self, X) -> np.ndarray
    # atributos ajustados: kernel_name_ (canónico), gamma_ (float), svr_ (SVR), X_fit_ (solo si kernel propio), kernel_fn_ (BaseKernel|None), n_features_in_
```
`fit`: `X = check_array(X)`, `y`; `name = canonical_name(self.kernel)` (error explícito si no existe). `gamma_`: si `gamma=="auto"` → `1/n_features`; `"scale"` → `1/(n_features·X.var())` (si var=0 → `1/n_features`); si número → ese valor. Si `name in SKLEARN_NATIVE`: `svr_ = SVR(kernel=name, degree, gamma=self.gamma, coef0, ...)`, `fit(X,y)`. Si no: `kernel_fn_ = make_kernel(name, gamma_, degree, coef0)`; `svr_ = SVR(kernel="precomputed", C, epsilon, tol, shrinking, cache_size, max_iter, verbose)`; `K = kernel_fn_(X, X)`; `svr_.fit(K, y, sample_weight)`; guarda `X_fit_ = X`. `predict`: nativo → `svr_.predict(X)`; propio → `svr_.predict(kernel_fn_(X, X_fit_))` por bloques de 5 000 filas. `get_params/set_params/clone` heredados de `BaseEstimator`: **`clone(KSVR(kernel="triangle")).kernel == "triangle"`**. Es picklable (joblib). Notas de parámetros por kernel (para UI): `PARAM_USAGE = {"triangle": ("gamma",), "rquadratic": ("coef0",), "hyperbolic": ("gamma","coef0"), "polynomial": ("gamma","degree"), "mrbf": ("gamma","degree"), "radial_basic": ("gamma","degree"), "canberra": ("gamma",), "truncated": ("gamma",), "chi2": ("gamma",), "chisq": (), "laplacian": ("gamma",), "sigmoid": ("gamma","coef0"), "cosine": (), "rbf": ("gamma",), "linear": (), "poly": ("gamma","degree","coef0")}` (también en este módulo; la UI muestra solo los campos aplicables).

### 3.3 `app/ml/prepare.py`
```python
@dataclass
class PrepConfig:
    target_col: str; feature_cols: list[str]
    null_strategy: str = "drop"          # drop|mean|median
    outlier_strategy: str = "none"       # none|iqr|zscore
    test_size: float = 0.2; random_state: int = 2025
def clean_frame(df: pd.DataFrame, cfg: PrepConfig) -> tuple[pd.DataFrame, dict]
    # devuelve df limpio (reindexado con índice original conservado en columna "_idx") y {"n_before","n_after","n_null_removed","n_outliers_removed"}
    # Valida: target no en features, len(features)>=1, columnas existentes y numéricas (ValueError con mensaje en español).
    # outliers: iqr k=1.5 y zscore>3 sobre target + features; imputación media/mediana antes de outliers.
def make_scaler(name: str):              # "standard"->StandardScaler, "minmax"->MinMaxScaler, "normalizer"->Normalizer, "none"->None
def make_pipeline(scaler_name: str, kernel: str, **svr_params) -> Pipeline   # pasos "scaler" (omitido si none) y "svr"=KSVR(...)
def split_data(df_clean, cfg) -> dict    # train_test_split(X, y, test_size, random_state) con numpy; devuelve X_train,X_test,y_train,y_test,idx_train,idx_test,feature_names
def prepare_dataset(df, cfg) -> tuple[dict, dict]    # (arrays de split, estadísticas de limpieza)
```
Regla: `Pipeline` usa nombres de paso estables `scaler` y `svr` (los parámetros de búsqueda son `svr__C`, `svr__gamma`, `svr__kernel`, `svr__coef0`). La indexación es por nombres de columna del mapeo (nunca `iloc`). En el dataset normalizado las features por defecto son `["x","y","band1",…,"band7"]` (x,y entran como features, como en el notebook).

### 3.4 `app/ml/metrics.py`
`regression_metrics(y_true, y_pred) -> {"r2","mae","rmse","medae"}` (floats Python; rmse = `sqrt(mean_squared_error)`).

### 3.5 `app/ml/search.py`
```python
SCALER_LABELS = {"standard": "SScaler", "minmax": "MMScaler", "normalizer": "NMScaler"}   # nombres de columna "Scaler" del CSV del notebook
DEFAULT_GRIDS: dict[str, dict[str, list]]    # kernel -> {"svr__kernel":[k], "svr__C": logspace(0,5,10).tolist(), "svr__gamma"/"svr__coef0": logspace(-4,4,20).tolist()}
    # rquadratic: C, coef0, gamma=["auto"]; rbf,truncated,canberra,radial_basic,triangle,hyperbolic: C + gamma  (como celda 31 del notebook; truncated/canberra con nombre canónico)
def run_random_search(X_train, y_train, X_test, y_test, scalers: list[str], kernels: list[str], n_iter: int = 10, cv: int = 5,
        random_state: int = 2025, grids: dict | None = None,
        progress_cb: Callable[[int,int,str], None] | None = None,      # (hechos, total, mensaje)
        should_cancel: Callable[[], bool] | None = None) -> list[dict]
def parse_best_param(text: str) -> dict          # parser seguro: regex r"np\.float64\((.*?)\)" -> "\1"; luego ast.literal_eval; JAMÁS eval
def import_search_csv(path_or_df) -> list[dict]  # lee regresor_search.csv; cada dict: scaler_name (SScaler->standard, MMScaler->minmax, NMScaler->normalizer), kernel (alias->canónico), params {C,gamma,coef0}, cv_mean, cv_std, r2 (columna score)
```
`run_random_search` (reemplaza `random_searchFit`; se implementa **por candidato**, no con `RandomizedSearchCV`, para dar progreso/cancelación): para cada (scaler, kernel): `candidates = list(ParameterSampler(grid, n_iter, random_state=random_state))`; para cada candidato `cross_val_score(make_pipeline(...).set_params(**c), X_train, y_train, cv=cv, scoring="r2", n_jobs=1)`; tras cada candidato llamar `progress_cb(done,total,msg)` y comprobar `should_cancel()` (si True → lanza `SearchCancelled`). Mejor candidato por media CV → reajuste en train → métricas en test (`regression_metrics`) + `fit_seconds`. Devuelve una dict por (scaler,kernel): `{scaler_name, kernel, params (sin prefijo "svr__"), cv_mean, cv_std, r2, mae, rmse, medae, fit_seconds, cv_results: list[{params, mean, std}]}`. Combinaciones inválidas (`chisq/chi2` con `standard`/`normalizer`, negativos) se omiten con mensaje en log (no cuentan en `total`). `total = n_pares_válidos × n_iter`. Con `n_jobs=1` dentro de cada worker (el paralelismo es entre jobs).

### 3.6 `app/geo/crs.py`
```python
CALC_EPSG = 3857
def transformer(src: int, dst: int) -> pyproj.Transformer      # always_xy=True, con lru_cache
def to_3857(x, y, src_epsg) -> tuple[np.ndarray, np.ndarray]   # si src==3857 devuelve igual
def bounds_to_4326(west, south, east, north, src_epsg=3857) -> dict   # {"west","south","east","north"} vía transformer.transform_bounds
```

### 3.7 `app/geo/shapes.py`
```python
REQUIRED_EXT = (".shp", ".shx", ".dbf", ".prj")
def safe_extract_zip(zip_path: Path, dest: Path, max_bytes: int = 200_000_000) -> list[Path]   # rechaza rutas con "..", absolutas, symlinks; solo extensiones de shapefile
def check_components(files: list[Path]) -> tuple[Path, list[str]]   # (ruta .shp, faltantes); mensaje de error en español "Falta el componente .shx"
def read_shape_files(shp: Path, epsg_override: int | None = None) -> gpd.GeoDataFrame   # geopandas.read_file(engine="pyogrio"); si crs None y no override -> ValueError("El shapefile no tiene .prj; indique el EPSG")
def dissolve_to_polygon(gdf, target_epsg=3857) -> shapely.geometry.base.BaseGeometry    # to_crs(3857); union_all (o unary_union si no existe); make_valid; solo Polygon/MultiPolygon
def polygon_geojson_4326(poly_3857) -> dict                  # FeatureCollection con 1 Feature; shapely.ops.transform con transformer(3857,4326)
def polygon_info(poly_3857) -> dict                          # {"area_km2","bbox_3857":[...],"bbox_4326":[...]}  (área en 3857 es sobreestimada; calcular área con geod: pyproj.Geod(ellps="WGS84").geometry_area_perimeter sobre el polígono 4326)
def save_polygon(poly, path) / load_polygon(path)            # shapely.to_wkb / from_wkb
```

### 3.8 `app/geo/mapping.py` — autodetección (obligatorio, plan §6.2)
```python
@dataclass
class MappingProposal:
    x_col: str; y_col: str; epsg: int            # 3857 o 4326
    names_inverted: bool                          # el nombre contradice el rol (p.ej. x_col="latitude")
    pct_inside: float | None                      # fracción 0..1 de puntos dentro del bbox del shape (None si no hay shape)
    target_col: str | None; feature_cols: list[str]
    warnings: list[str]                           # mensajes en español, p. ej. "Nombres invertidos detectados: 'latitude' contiene valores de este (X)."
def detect_xy_mapping(df: pd.DataFrame, shape_bbox_3857: tuple | None = None, is_grid: bool = False) -> MappingProposal
```
Algoritmo exacto: (1) candidatas = columnas numéricas cuyo nombre (minúsculas) coincide con regex `^(x|y|este|norte|easting|northing|lon\w*|lng|lat\w*)$`; si hay <2, tomar las dos primeras columnas numéricas no `Unnamed`. Descartar siempre columnas `Unnamed: *`. (2) Si ambas candidatas cumplen `|v|≤180` (máx. abs) ⇒ grados (epsg=4326): x_col = la que tiene máx |v| > 90, si ninguna → la de nombre `lon*/x`; epsg 4326 se convierte luego a 3857. (3) Si son metros (epsg=3857): para cada asignación (A: c1→x,c2→y; B: c2→x,c1→y) contar puntos dentro del bbox del shape (o, sin shape, dentro de los límites válidos de 3857 `|x|≤20037508, |y|≤20048966`; en empate usar nombre); elegir la de más puntos. (4) `names_inverted = x_col` coincide con `lat\w*|y|norte|northing` **o** `y_col` coincide con `lon\w*|lng|x|este|easting`; si es así añadir warning. (5) `target_col`: columna `value` si existe, sino la última numérica; `feature_cols` = `[x,y]` renombradas + resto numéricas excepto target (en el servicio, para `landsat_model.csv`: `["x","y","band1"…"band7"]`). Si `is_grid`, `target_col=None`. Resultado esperado: `landsat_model.csv` → `x_col="latitude", y_col="longitude", epsg=3857, names_inverted=True`; `gridNarinio.csv` → `x_col="lat", y_col="lon"`, `names_inverted=True`.

### 3.9 `app/geo/grid.py`
```python
def detect_spacing(x: np.ndarray, y: np.ndarray) -> dict      # {"dx","dy","nx","ny","xmin","xmax","ymin","ymax"}
    # ux=np.unique(np.round(x,3)); dx=min(np.diff(ux)) ; idem dy; nx=int(round((xmax-xmin)/dx))+1 ; ny idem
def generate_grid(polygon_3857, dx: float, dy: float | None = None, max_points: int = 1_000_000) -> tuple[np.ndarray, np.ndarray]
    # xs=np.arange(xmin, xmax+dx*0.5, dx); ys=np.arange(ymin, ymax+dy*0.5, dy); XX,YY=np.meshgrid(xs,ys); mask=shapely.contains_xy(polygon,XX,YY); devuelve XX[mask],YY[mask] (float64); ValueError si supera max_points o queda vacío
```
Con `gridNarinio.csv` debe dar `nx==ny==450`, `dx≈523.16`, `dy≈556.24`, 109 747 puntos.

### 3.10 `app/geo/kriging.py`
```python
@dataclass
class KrigingResult: z: np.ndarray; ss: np.ndarray; variogram: dict   # z,ss shape (n,) con NaN fuera de máscara
def krige_blocks(x, y, values, gx, gy, mask: np.ndarray | None = None, variogram_model="spherical", nlags=450,
                 block_size=5000, progress_cb=None, should_cancel=None) -> KrigingResult
```
Implementación: `ok = OrdinaryKriging(x, y, values, variogram_model=variogram_model, nlags=nlags, enable_plotting=False, coordinates_type="euclidean")` **una sola vez**; `idx = np.flatnonzero(mask)` (mask=contains_xy del polígono; `None` ⇒ todos); para cada bloque `ok.execute("points", gx[b], gy[b])` → rellena `z[b], ss[b]` (`z,ss` inicializados con `np.nan`); `progress_cb(done_pts,total_pts)` tras cada bloque; `should_cancel()` entre bloques (lanza `JobCancelled`). `variogram` = `{"model","lags":ok.lags.tolist(),"semivariance":ok.semivariance.tolist(),"fitted":{"lags": same,"values": ok.variogram_function(ok.variogram_model_parameters, ok.lags).tolist()},"params": ok.variogram_model_parameters.tolist(),"sill","range","nugget"}`. Si `nlags > n_muestras`, avisar en `variogram["warning"]` (no fallar). Convertir `values` a `np.asarray(float)` y exigir `len>=3`.

### 3.11 `app/geo/colors.py`
```python
NOTEBOOK_COLORS = [(0,0,1),(0,0.7,0),(0,1,0),(0.9,1,0),(1,0.7,0),(1,0.5,0),(1,0,0)]   # idénticos a getcolormap
def colorize(values: np.ndarray, vmin: float, vmax: float, colors=NOTEBOOK_COLORS, n_levels: int = 100) -> np.ndarray
    # -> uint8 (...,4) RGBA. t=clip((v-vmin)/(vmax-vmin),0,1); cuantizar a n_levels (round(t*(n_levels-1))/(n_levels-1)); interpolar lineal por canal con np.interp sobre posiciones np.linspace(0,1,len(colors)); alfa=255 donde v finito, 0 donde NaN. vmax==vmin -> t=0.
def legend_stops(vmin, vmax, colors=NOTEBOOK_COLORS, n=7) -> list[dict]   # [{"value": float, "color": "#rrggbb"}] para leyenda CSS/Highcharts
def to_hex(rgb01) -> str
```
Regla de escala común: para comparar original vs predicho, `vmin/vmax` = min/max conjuntos de ambas capas ya krigeadas (si existe la otra); si no, de la propia capa (nanmin/nanmax).

### 3.12 `app/geo/raster.py`
```python
@dataclass(frozen=True)
class GridSpec: xmin: float; ymax: float; dx: float; dy: float; nx: int; ny: int   # xmin/ymax = CENTRO del primer píxel (esquina sup-izq)
    @property bounds -> (west, south, east, north)   # bordes exteriores: xmin-dx/2, ymax-(ny-1)*dy-dy/2, xmin+(nx-1)*dx+dx/2, ymax+dy/2
    @property transform -> rasterio.Affine           # from_origin(xmin-dx/2, ymax+dy/2, dx, dy)
def grid_spec_from_points(x, y) -> GridSpec          # usa detect_spacing; xmin=min(x), ymax=max(y)
def points_to_matrix(x, y, values, spec: GridSpec) -> np.ndarray   # (ny, nx) float64 NaN; col=np.rint((x-spec.xmin)/spec.dx).astype(int); row=np.rint((spec.ymax-y)/spec.dy).astype(int); validar 0<=col<nx, 0<=row<ny (ValueError si no); mat[row,col]=values (vectorizado, sin iterrows)
def matrix_to_rgba(mat, vmin, vmax) -> np.ndarray   # (ny,nx,4) uint8 vía colors.colorize
```
Corrige el bug del notebook: matriz `(ny, nx)` con filas = y, columnas = x, fila 0 = norte.

### 3.13 `app/geo/export.py`
```python
def write_png(rgba: np.ndarray, path: Path) -> None                       # Pillow Image.fromarray(rgba,"RGBA").save(path, optimize=True)
def write_geotiff_3857(rgba: np.ndarray, spec: GridSpec, path: Path, values: np.ndarray | None = None) -> None
    # rasterio.open(path,"w",driver="GTiff",height=ny,width=nx,count=4,dtype="uint8",crs="EPSG:3857",transform=spec.transform,compress="deflate"); bandas 1..4 = R,G,B,A; ColorInterp rgba; si values: segundo archivo NO; (opcional) se omite en MVP
def reproject_to_4326(src_tif: Path, dst_tif: Path) -> dict
    # rasterio.warp.calculate_default_transform(src.crs,"EPSG:4326",w,h,*src.bounds); reproject por banda: bilinear en 1-3, nearest en 4 (alfa); dst uint8, crs EPSG:4326; devuelve {"west","south","east","north","width","height"} (bounds exteriores 4326 del tif)
def write_kmz(png_4326: Path | np.ndarray, bounds_4326: dict, path: Path, name: str = "Mapa") -> None
    # zipfile.ZipFile(path,"w",ZIP_DEFLATED): "doc.kml" (GroundOverlay, <Icon><href>overlay.png</href></Icon>, <LatLonBox><north/><south/><east/><west/><rotation>0</rotation></LatLonBox>, nombre XML-escapado con xml.sax.saxutils.escape) y "overlay.png"
def rgba_from_tif(path) -> np.ndarray       # lee las 4 bandas -> (h,w,4) (para PNG 4326 que alimenta el KMZ)
def export_all(rgba, spec, out_dir: Path, name: str) -> dict
    # genera layer.png (3857), layer_3857.tif, layer_4326.tif, layer.kmz; devuelve {"png","tif3857","tif4326","kmz","bounds_3857":{...},"bounds_4326":{...},"width","height"} (rutas str relativas a out_dir)
```
`bounds_4326` publicado para Google Maps = `crs.bounds_to_4326(*spec.bounds)` (PNG 3857, plan §6.1), **no** los bounds del tif 4326. Sin `subprocess`, sin `osgeo`.

---
## 4. Rutas Flask

Todas requieren `@admin_required` salvo las marcadas "pública". Los POST de formularios llevan `csrf_token` (hidden); los `fetch` llevan cabecera `X-CSRF-Token`. Los POST HTML redirigen (PRG) con `flash`. Los errores de validación en endpoints JSON → `{"ok": false, "error": "mensaje"}` con 400. Éxitos → `{"ok": true, ...}`. Plantillas en §5.

### 4.1 Auth (`auth`, prefijo `/auth`)
| Método | URL | Auth | Respuesta | Descripción |
|---|---|---|---|---|
| GET | `/auth/login` | no | `auth/login.html` | Botón "Entrar con Google"; si dev-login disponible muestra enlace al login local. |
| GET | `/auth/google` | no | redirect | `oauth.google.authorize_redirect(url_for("auth.callback", _external=True))`; 404 si no hay credenciales OAuth. |
| GET | `/auth/callback` | no | redirect | `token=oauth.google.authorize_access_token()`; `userinfo`; exige `email_verified` y `email.lower() in ADMIN_EMAILS` else 403 (`error.html`); upsert `User`; `login_user_session`. |
| GET/POST | `/auth/dev-login` | no | `auth/dev_login.html` | **Solo** si `app.config["DEBUG"]` y no hay `GOOGLE_CLIENT_ID/SECRET`; si no → `abort(404)`. POST: email del `ADMIN_EMAILS` (select) → login. |
| POST | `/auth/logout` | sí | redirect `/auth/login` | `session.clear()`. |

OAuth: `oauth.register("google", server_metadata_url="https://accounts.google.com/.well-known/openid-configuration", client_kwargs={"scope": "openid email profile"})`, solo si hay credenciales.

### 4.2 Proyectos y fase 1 (`projects`)
| Método | URL | Respuesta | Descripción |
|---|---|---|---|
| GET | `/` | `projects/index.html` | Tablero: tarjetas con mini-stepper; filtro archivados. |
| GET/POST | `/projects/new` | `projects/form.html` | Crear (nombre único obligatorio, target_name, units, territory, description). Crea carpeta de disco; redirect a fase 1. |
| GET | `/projects/<int:pid>` | `projects/fase1_negocio.html` | Fase 1: resumen, objetivos, estado, bitácora (últimas 20 AuditLog). |
| GET/POST | `/projects/<int:pid>/edit` | `projects/form.html` | Editar. |
| POST | `/projects/<int:pid>/archive` | redirect | Alterna `archived`. |

### 4.3 Fase 2 Datos (`data`, prefijo `/projects/<int:pid>/datos`)
| Método | URL | Respuesta | Descripción |
|---|---|---|---|
| GET | `/projects/<pid>/datos` | `data/fase2_datos.html` | Página única con pestañas; contexto: dataset/mapping/shape/grid activos. |
| POST | `/projects/<pid>/datos/csv` | JSON | multipart `file`; valida ext `.csv`, ≤ `MAX_CSV_MB`; `pd.read_csv(sep=None, engine="python")`; descarta `Unnamed:*`; guarda en `raw/`; devuelve `{dataset_id, n_rows, n_cols, columns, preview(20), proposal:{x_col,y_col,epsg,names_inverted,target_col,feature_cols,warnings,pct_inside}}`. |
| POST | `/projects/<pid>/datos/mapping` | JSON | JSON `{dataset_id|grid_id, x_col,y_col,target_col,feature_cols,epsg}`; valida; escribe `data/dataset_3857.csv` (renombra x,y; reproyecta si epsg=4326); calcula `pct_inside` (alerta si <0.9); avanza fase. |
| POST | `/projects/<pid>/datos/shape` | JSON | multipart `files[]` (un `.zip` o `.shp/.shx/.dbf/.prj` sueltos) + `epsg` opcional; valida; devuelve `{area_km2,bbox_4326,source_epsg}`. |
| POST | `/projects/<pid>/datos/grid/upload` | JSON | multipart `file` CSV de malla + mapeo con autodetección (misma lógica, `is_grid=True`); devuelve `{grid_id,n_points,dx,dy,nx,ny,proposal}`; el cliente confirma con `/datos/mapping`. |
| POST | `/projects/<pid>/datos/grid/generate` | JSON | `{resolution_m}`; requiere shape; `generate_grid`; advierte si >250 000. |
| POST | `/projects/<pid>/datos/activate` | JSON | `{kind: dataset|shape|grid, id}` activa uno. |

### 4.4 Fase 3 Preparación (`prep`)
| GET | `/projects/<pid>/preparacion` | `prep/fase3_preparacion.html` | Formulario (features multi-check, objetivo, nulos, outliers, escalador por defecto, test_size, semilla) + historial de versiones. |
| POST | `/projects/<pid>/preparacion` | JSON | Ejecuta `prepare_dataset`; crea `Preparation`; devuelve `{version, n_before, n_after, n_train, n_test, n_null_removed, n_outliers_removed}`. |

### 4.5 Fase 4 Modelado (`model`)
| GET | `/projects/<pid>/modelado` | `model/fase4_modelado.html` | Pestañas: Manual \| Búsqueda aleatoria \| Importar CSV; tabla de ModelRuns; panel Job. |
| POST | `/projects/<pid>/modelado/manual` | JSON | `{preparation_id, scaler_name, kernel, C, gamma, coef0, degree, epsilon}`; entrena síncrono (<5 s), guarda joblib+preds+métricas (`ModelRun origin=manual`); devuelve métricas. |
| POST | `/projects/<pid>/modelado/search` | JSON | `{preparation_id, scalers:[...], kernels:[...], n_iter, cv}`; crea `Job(kind=search)`, `job_runner.submit(task_search, job_id, ctx)`; devuelve `{job_id}` (202). |
| POST | `/projects/<pid>/modelado/import` | JSON | multipart CSV `regresor_search.csv` → `import_search_csv` → ModelRuns `origin=imported` sin joblib (`status ok`, `model_path` null); devuelve filas. |
| POST | `/projects/<pid>/modelado/<int:mid>/retrain` | JSON | Reentrena un ModelRun importado/buscado con su `params_json` sobre la preparación activa (crea joblib). |
| POST | `/projects/<pid>/modelado/<int:mid>/delete` | JSON | Borra ModelRun y archivos. |

### 4.6 Fase 5 Evaluación (`evaluation`)
| GET | `/projects/<pid>/evaluacion` | `evaluation/fase5_evaluacion.html` | Tabla comparativa ordenable, gráficos del modelo elegido en el selector, mapa de predicción. |
| POST | `/projects/<pid>/evaluacion/select` | JSON | `{model_id}`; marca `is_selected` (exige joblib existente); fase → `evaluacion`. |

### 4.7 Fase 6 Despliegue (`deploy`)
| GET | `/projects/<pid>/despliegue` | `deploy/fase6_despliegue.html` | Parámetros de kriging, panel Job, variogramas, mapa con overlays (predicho/original), descargas, publicar. |
| POST | `/projects/<pid>/despliegue/kriging` | JSON | `{sources:["predicted","original"], variogram_model, nlags, block_size}`; crea `Deployment(s)` + `Job(kind=kriging)`; `task_kriging`; devuelve `{job_id, deployment_ids}` (202). Exige modelo seleccionado, shape y malla activos. |
| GET | `/projects/<pid>/despliegue/<int:did>/download/<fmt>` | archivo | `fmt ∈ png,tif3857,tif4326,kmz`; `send_file(as_attachment=True)`. |
| POST | `/projects/<pid>/despliegue/<int:did>/publish` | JSON | `{title, description}`; genera `slug=secrets.token_urlsafe(12)` si no hay; `published=True`; devuelve `{url: "/p/<slug>"}`. |
| POST | `/projects/<pid>/despliegue/<int:did>/unpublish` | JSON | `published=False` (el slug se conserva pero la ruta pública responde 404). |
| POST | `/projects/<pid>/despliegue/<int:did>/delete` | JSON | Borra deployment y carpeta. |

### 4.8 API JSON (`api`, prefijo `/api`, todas GET salvo indicación; `@admin_required`)
Formatos listos para Highcharts (los JS solo hacen `Highcharts.chart(el, cfg)` con datos recibidos).

| URL | Respuesta (JSON) |
|---|---|
| `/api/jobs/<int:jid>` | `{id,kind,status,progress,done_units,total_units,message,log_tail(últimas 30 líneas),result,started_at,finished_at,seconds}` (polling cada 1.5 s). |
| `POST /api/jobs/<jid>/cancel` | `{ok:true}`; pone `cancel_requested=True`. |
| `/api/projects/<pid>/eda/stats` | `{rows:[{col,count,mean,std,min,q25,q50,q75,max,nulls,dtype}],n_rows,n_cols}` (describe de pandas del dataset normalizado). |
| `/api/projects/<pid>/eda/hist?col=<c>&bins=20` | `{col,categories:[ "a–b",...],counts:[...],bin_edges:[...]}` (np.histogram). |
| `/api/projects/<pid>/eda/box` | `{categories:[cols],data:[[min,q1,median,q3,max],...],outliers:[[idxCat,value],...]}` (formato `boxplot` y `scatter` de Highcharts). |
| `/api/projects/<pid>/eda/corr` | `{labels:[cols],data:[[i,j,r],...]}` (heatmap Highcharts, r Pearson). |
| `/api/projects/<pid>/eda/scatter?col=<c>` | `{col,target,points:[[x,y],...],r}` (máx. 2000 puntos). |
| `/api/projects/<pid>/geo/shape.geojson` | FeatureCollection EPSG:4326 (contenido de `polygon_4326.geojson`). |
| `/api/projects/<pid>/geo/bounds` | `{shape:{west,south,east,north}|null, dataset:{...}|null, grid:{...}|null}` en 4326. |
| `/api/projects/<pid>/geo/points?source=dataset|grid|pred&max=5000&model_id=<id>` | `{source,n_total,n_shown,vmin,vmax,units,points:[{lat,lng,v,real?,pred?,res?}],legend:[{value,color}]}`; `grid` submuestreo aleatorio con semilla fija 2025 (máx 5 000); `dataset`: todas (≤5 000); `pred`: real/predicho/residuo del modelo. Coordenadas ya transformadas 3857→4326; `color` no se calcula en servidor: JS usa `legend`. |
| `/api/projects/<pid>/models/compare` | `{rows:[{id,scaler,kernel,params,cv_mean,cv_std,r2,mae,rmse,medae,fit_seconds,origin,is_selected,has_model}],chart:{categories:[...],r2:[...],mae:[...],rmse:[...]}}`. |
| `/api/models/<int:mid>/real-vs-pred` | `{train:[[real,pred],...],test:[[real,pred],...],line:[[min,min],[max,max]],r2}`. |
| `/api/models/<int:mid>/residuals` | `{scatter:[[pred,res],...],hist:{categories,counts},mean,std}` (residuo = real − predicho). |
| `/api/deployments/<int:did>/meta` | `{id,source,status,title,description,vmin,vmax,units,bounds_4326,width,height,overlay_url,legend,published,slug,public_url,downloads:{png,tif3857,tif4326,kmz}}`. `overlay_url` = `/api/deployments/<did>/overlay.png`. |
| `/api/deployments/<int:did>/overlay.png` | PNG 3857 (`send_file`, `Cache-Control: private`). |
| `/api/deployments/<int:did>/variogram` | `variogram_json` (lags, semivariance, fitted, params) para Highcharts. |
| `/api/projects/<pid>/deployments/compare` | `{predicted:{meta}, original:{meta}, mean_abs_diff: float|null, vmin, vmax}` (dif. media absoluta sobre celdas válidas comunes, calculada de z.npy). |

### 4.9 Público (`public`, prefijo `/p`, **sin autenticación**, solo lectura)
| GET | `/p/<slug>` | `public/map.html` | Mapa con overlay, leyenda, título/descripción, control de opacidad, enlaces de descarga. 404 si no existe o `published=False`. |
| GET | `/p/<slug>/meta.json` | JSON | Subconjunto seguro de `meta` (sin ids internos de proyecto; sin rutas de disco). |
| GET | `/p/<slug>/overlay.png` | PNG | `Cache-Control: public, max-age=3600`. |
| GET | `/p/<slug>/geojson` | JSON | Shape del proyecto en 4326 (contorno). |
| GET | `/p/<slug>/download/<fmt>` | archivo | `png,tif3857,tif4326,kmz`. |

---
## 5. Diseño de UI

### 5.1 Estilo (`static/css/app.css`)
Variables: `--unir-blue:#0098CD; --unir-black:#000000; --ink:#1a1a1a; --bg:#ffffff; --muted:#6b7280`. Bootstrap 5.3 por CDN; sobreescribir `.btn-primary` (fondo y borde `--unir-blue`, hover oscurecido 10 %), `.navbar` (fondo negro, texto blanco, marca "UNIR · Landsat CRISP-DM", borde inferior 3 px azul), enlaces activos azules, tarjetas con borde gris claro y cabecera con línea azul. Contraste AA: texto sobre azul siempre blanco y negrita ≥14 px.

CDN en `base.html` (con versiones fijas):
```html
<link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css" rel="stylesheet">
<link href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.2/css/all.min.css" rel="stylesheet">
<script src="https://code.highcharts.com/highcharts.js"></script>
<script src="https://code.highcharts.com/highcharts-more.js"></script>     <!-- boxplot -->
<script src="https://code.highcharts.com/modules/heatmap.js"></script>
<script src="https://code.highcharts.com/modules/exporting.js"></script>
<script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/js/bootstrap.bundle.min.js"></script>
```
Pie de página: "Gráficos con Highcharts (licencia no comercial/académica; uso comercial requiere licencia de Highsoft)."

### 5.2 Layout y stepper
`base.html`: navbar (marca, enlace Proyectos, nombre/correo del usuario, botón Salir [POST+CSRF]); banner rojo "Modo desarrollo" si `config.DEV_LOGIN_ACTIVE`; bloque `flashes`; `{% block content %}`; `{% block scripts %}`. Se inyecta `window.APP = {csrf, pid, mapsKey}` en una etiqueta script. Macro `stepper(project, active)` en `_macros.html`: 6 pasos horizontales con círculos numerados; completado = azul relleno + check; activo = borde azul grueso; futuro = gris. `phases.py`:

| # | key | Etiqueta | Icono FA6 | Endpoint |
|---|---|---|---|---|
| 1 | negocio | Entendimiento del negocio | `fa-bullseye` | `projects.detail` |
| 2 | datos | Entendimiento de los datos | `fa-database` | `data.page` |
| 3 | preparacion | Preparación de los datos | `fa-filter` | `prep.page` |
| 4 | modelado | Modelado | `fa-gears` | `model.page` |
| 5 | evaluacion | Evaluación | `fa-chart-line` | `evaluation.page` |
| 6 | despliegue | Despliegue | `fa-map-location-dot` | `deploy.page` |

Macros adicionales: `form_csrf()` (input hidden), `job_progress(id)` (barra Bootstrap + estado + log `<pre>` + botón Cancelar; elementos con `data-job-panel`), `map_box(id, height)` (div con altura fija 520 px).

### 5.3 Plantillas y contenido
| Plantilla | Contenido |
|---|---|
| `auth/login.html` | Tarjeta centrada, botón azul "Entrar con Google" (`fa-brands fa-google`), enlace "Login local (desarrollo)" si aplica. |
| `auth/dev_login.html` | Select de `ADMIN_EMAILS` + botón; aviso rojo. |
| `projects/index.html` | Botón "Nuevo proyecto"; grid de tarjetas (nombre, territorio, fase actual con mini-barra 6 segmentos, fecha). |
| `projects/form.html` | Formulario crear/editar. |
| `projects/fase1_negocio.html` | Stepper, ficha del proyecto (objetivo/unidades/territorio/descripción), resumen de estado (conteos: datasets, modelos, mapas), bitácora, botones siguientes pasos. |
| `data/fase2_datos.html` | Pestañas Bootstrap: **CSV** (dropzone + vista previa tabla 20 filas) · **Mapeo** (selects X/Y/objetivo/features, EPSG, alerta amarilla "Nombres invertidos detectados", % dentro del shape) · **Shape** (subida zip/sueltos, ficha área/bbox) · **Malla** (subir CSV con mapeo, o generar con resolución en metros; muestra nº puntos, dx, dy) · **EDA** (tabla describe, selector de variable → histograma, boxplots, heatmap correlación, dispersión vs objetivo) · **Mapa** (Google Maps con polígono, muestras coloreadas, malla submuestreada con interruptores). |
| `prep/fase3_preparacion.html` | Formulario de preparación + tarjeta de resultado (filas antes/después, train/test) + tabla de versiones (activar). |
| `model/fase4_modelado.html` | Pestañas: Manual (select escalador/kernel, campos según `PARAM_USAGE`, botón Entrenar → muestra métricas), Búsqueda (checks escaladores y kernels, `n_iter`, `cv`, botón Lanzar → panel Job), Importar CSV. Tabla de ModelRuns (acciones reentrenar/eliminar). |
| `evaluation/fase5_evaluacion.html` | Tabla comparativa (orden por clic en encabezado; botón "Seleccionar"); gráficos: barras R²/RMSE por modelo, real vs predicho (scatter + línea y=x), residuos vs predicho, histograma de residuos; mapa de predicción con infowindow (real/predicho/residuo). |
| `deploy/fase6_despliegue.html` | Formulario kriging (variograma, nlags, block_size, checks predicho/original) → panel Job; variograma Highcharts; mapa con selector de capa y control de opacidad; comparación lado a lado + diferencia media; botones de descarga (PNG/TIF3857/TIF4326/KMZ); formulario Publicar (título, descripción) con URL copiable y botón Despublicar. |
| `public/map.html` | Sin navbar de admin: cabecera mínima negra con título; mapa a pantalla; panel flotante: descripción, rampa de leyenda (min/max/unidades), slider de opacidad, enlaces de descarga. |

### 5.4 JS (`static/js`)
- `common.js`: `apiFetch(url, {method, json, formData})` (añade `X-CSRF-Token: APP.csrf`, parsea JSON, lanza `Error(error)` si `ok:false`); `toast(msg, type)`; `pollJob(jobId, onUpdate, intervalMs=1500)` devuelve promesa que resuelve al estado final (`done/error/cancelled`) y actualiza el panel `[data-job-panel]`; `fmt(n, d)`.
- `charts.js`: `hist(el, data)`, `boxplot(el, data)`, `heatmap(el, data)` (paleta azul UNIR↔blanco↔gris, `colorAxis`), `scatterLine(el, data, opts)`, `lineSeries(el, ...)` (variograma: serie scatter de puntos experimentales + línea del ajuste), `bars(el, ...)`. Todas aplican `Highcharts.setOptions({colors:['#0098CD','#1a1a1a','#6b7280','#00b4a6'], credits:{enabled:false}})`.
- `maps.js`: ver §5.5.
- `page_*.js`: cada uno expone `init()` invocado desde `{% block scripts %}` de su plantilla (`PageDatos.init()` etc.), consulta el DOM por `data-*`, no usa variables globales salvo `window.APP`.

### 5.5 Google Maps
Carga: `loadGoogleMaps()` inyecta `<script src="https://maps.googleapis.com/maps/api/js?key=${APP.mapsKey}&callback=__gmapsReady&loading=async&v=weekly">` una sola vez y devuelve una Promise resuelta por `window.__gmapsReady`. Si `mapsKey` está vacío muestra aviso "Configure GOOGLE_MAPS_API_KEY" y no rompe la página.
- `initMap(el, {center:{lat:1.5,lng:-77.9}, zoom:8})` → `google.maps.Map` (`mapTypeId:'roadmap'`).
- `addShapeLayer(map, geojsonUrl)`: `map.data.loadGeoJson(url)`; `map.data.setStyle({strokeColor:'#0098CD', strokeWeight:2, fillColor:'#0098CD', fillOpacity:0.08})`; `fitBounds` con bounds de la API.
- `addPointCircles(map, points, legend)`: por punto un `google.maps.Circle` (radio 600 m si ≤5000 puntos; `strokeWeight:0, fillOpacity:0.85`, color = interpolado en cliente con `legend`) — máximo 5 000 círculos; infowindow único reutilizado al `click` con real/predicho/residuo. Alternativa permitida: `google.maps.Marker` con `icon: {path: google.maps.SymbolPath.CIRCLE, scale:4, fillColor, fillOpacity:.9, strokeWeight:0}`.
- `addOverlay(map, url, bounds4326, opacity)`: `new google.maps.GroundOverlay(url, {north,south,east,west}, {opacity})`; `setMap(map)`; `overlay.setOpacity()` desde el slider.
- `renderLegend(el, legend, units)`: barra CSS `linear-gradient` con los stops + valores min/max.
- La malla (110 k) nunca se pinta completa: se pide `geo/points?source=grid&max=5000`.

---
## 6. Seguridad (`app/security.py`)
```python
def admin_required(f):   # functools.wraps
    # exige session["user_email"] y que .lower() esté en current_app.config["ADMIN_EMAILS"]; si no: navegador (Accept html) -> redirect auth.login?next=; JSON (/api o X-CSRF-Token) -> 401 {"ok":false,"error":"No autenticado"}; email no admitido -> abort(403)
def login_user_session(user): session.clear(); session["user_email"]=user.email; session["csrf"]=secrets.token_urlsafe(32); session.permanent=True
def csrf_token() -> str         # crea session["csrf"] si falta; registrada como global Jinja
@app.before_request csrf_protect: para POST/PUT/PATCH/DELETE (excepto endpoint "auth.callback") compara hmac.compare_digest(session.get("csrf",""), request.headers.get("X-CSRF-Token") or request.form.get("csrf_token","")); si falla -> 400 "CSRF inválido"
ALLOWED_EXT = {"csv": {".csv"}, "shape": {".zip",".shp",".shx",".dbf",".prj",".cpg"}}
def allowed_file(filename, kind) -> bool
def safe_name(filename) -> str   # werkzeug.utils.secure_filename; si queda vacío -> "archivo"
def new_slug() -> str            # secrets.token_urlsafe(12)  (>=16 caracteres)
```
Configuración de sesión: `SESSION_COOKIE_HTTPONLY=True`, `SESSION_COOKIE_SAMESITE="Lax"`, `SESSION_COOKIE_SECURE = not DEBUG`. `MAX_CONTENT_LENGTH = MAX_UPLOAD_MB*1024*1024` (def. 50); error 413 → JSON/HTML amigable. Validar tamaño CSV ≤ `MAX_CSV_MB` (def. 20). Zip: `safe_extract_zip` (anti path traversal, solo extensiones permitidas, límite de tamaño descomprimido). Todas las consultas filtran por `project_id` del URL y verifican pertenencia (`get_or_404`). Las rutas públicas solo exponen deployment con `published=True` y nunca devuelven rutas de disco ni emails. `/p/*` exento de `admin_required` y de CSRF (solo GET). Cabeceras: `X-Content-Type-Options: nosniff`. La clave de Google Maps es de navegador (restringir por referer en consola de Google).

Job en segundo plano y orfandad: al crear la app, `JobRunner.mark_orphans()` marca como `error` ("Interrumpido por reinicio") los jobs `pending/running`.

---
## 7. Configuración y ejecución

`app/config.py`: `class Config` con `SECRET_KEY` (obligatoria; en DEBUG sin valor usa `"dev-insecure-key"`), `SQLALCHEMY_DATABASE_URI = DATABASE_URL or "sqlite:///" + instance_path/app.db` (resolver en `create_app`), `ADMIN_EMAILS` (lista en minúsculas), `GOOGLE_CLIENT_ID/SECRET`, `GOOGLE_MAPS_API_KEY`, `DEBUG`, `MAX_UPLOAD_MB`, `MAX_CSV_MB`, `JOB_EXECUTOR` (`process`|`thread`), `JOB_WORKERS`, `DEV_LOGIN_ACTIVE` (calculado: `DEBUG and not (ID and SECRET)`). `TestConfig(Config)`: `TESTING=True`, `DEBUG=True`, BD en memoria/tmp, `JOB_EXECUTOR="thread"`, sin credenciales OAuth, `ADMIN_EMAILS=["admin@test.com"]`, `WTF`-free.

**.env.example**
```
SECRET_KEY=cambie-esta-clave-larga-y-aleatoria
DEBUG=true
ADMIN_EMAILS=admin1@unir.net,admin2@unir.net
GOOGLE_CLIENT_ID=
GOOGLE_CLIENT_SECRET=
GOOGLE_MAPS_API_KEY=
DATABASE_URL=
MAX_UPLOAD_MB=50
MAX_CSV_MB=20
JOB_EXECUTOR=process
JOB_WORKERS=2
APP_NAME=UNIR · Landsat CRISP-DM
```
(`DATABASE_URL` vacío ⇒ SQLite en `instance/app.db`. `DEBUG` acepta `true/1/yes`.)

**requirements.txt**
```
Flask>=3.0
Flask-SQLAlchemy>=3.1
Authlib>=1.3
requests>=2.31
python-dotenv>=1.0
numpy>=1.26
pandas>=2.1
scipy>=1.11
scikit-learn>=1.4
joblib>=1.3
pykrige>=1.7
geopandas>=0.14
pyogrio>=0.7
shapely>=2.0
pyproj>=3.6
rasterio>=1.3
Pillow>=10.0
waitress>=3.0; sys_platform == "win32"
gunicorn>=21.2; sys_platform != "win32"
pytest>=8.0
```
(Authlib `client` Flask integration requiere `requests`.)

**Ejecución Linux/macOS**
```bash
cd app_web && python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env     # editar valores
python run.py            # http://127.0.0.1:5000  (DEBUG: login local en /auth/dev-login)
# producción: gunicorn -w 2 -b 0.0.0.0:8000 wsgi:app
```
**Windows (PowerShell)**
```powershell
cd app_web; py -3 -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
python run.py            # producción: waitress-serve --listen=0.0.0.0:8000 wsgi:app
```
`run.py`: `from app import create_app; app = create_app(); if __name__ == "__main__": app.run(debug=app.config["DEBUG"], use_reloader=False)` (**sin reloader**, evita doble proceso con ProcessPoolExecutor en Windows). OAuth: registrar redirect URI `http://127.0.0.1:5000/auth/callback`.

`JobRunner` (`jobs/runner.py`): `submit(fn, *args)` → `ProcessPoolExecutor(max_workers=JOB_WORKERS, mp_context=get_context("spawn"))` creado perezosamente (o `ThreadPoolExecutor` si `JOB_EXECUTOR=="thread"`, usado en tests). Las tareas reciben solo tipos simples: `ctx = {"db_url": str, "project_root": str, "job_id": int, ...ids y parámetros}` y abren su propio engine SQLAlchemy Core (`jobs/store.py`) — **no** usan `current_app`. `task_search`: lee `prep/<v>/data.npz`, llama `run_random_search` con `progress_cb → JobStore.update(job_id, done, total, msg, append_log)`, `should_cancel → JobStore.is_cancel_requested(job_id)`; al terminar guarda un `ModelRun` por par, `joblib.dump`, CV completo en `models/search_<job_id>_cv.json`, estado `done`; en excepción estado `error` + traceback en `log`. `task_kriging`: carga dataset/shape/grid/model, genera `yp` (`model.predict` sobre todas las filas limpias del dataset), `krige_blocks` por cada `source`, escala común, `colorize`, `export_all`, actualiza `Deployment`; progreso = puntos krigeados / total (todas las capas).

---
## 8. Plan de implementación (pasos pequeños; marcar cada uno solo si sus pruebas pasan)

**F0 Base**
1. Estructura de carpetas, `requirements.txt`, `.env.example`, `.gitignore`, `pytest.ini`, venv e instalación.
2. `config.py`, `extensions.py`, `create_app` (sin blueprints), `run.py`, `wsgi.py`. Prueba: `create_app(TestConfig)` instancia.
3. `models.py` + `db.create_all()` en `create_app`; `storage.py`. Prueba: crear Project y carpeta.
4. `security.py` (decoradores, CSRF) + blueprint `auth` (Google + dev-login) + `login.html`. Pruebas PA-01 (403 no admin; dev-login 404 con DEBUG False).
5. `base.html`, `_macros.html`, `app.css`, `common.js`, `phases.py`; blueprint `projects` (tablero, crear, editar, archivar, fase 1). Prueba PA-02.

**F1 Núcleo (sin Flask; ejecutar `pytest tests/test_*.py` por módulo)**
6. `ml/kernels.py` + `scalar_reference` + `tests/test_kernels.py` (PA-08: 1e-9, chi2≠0, sin stdout, pickle).
7. `ml/estimators.py` (KSVR) + `test_estimators.py` (clone, get_params, MinMax+triangle γ=78.476, C=7742.64 con split 80/20 seed 2025 ⇒ R² test ≥ 0.90; pickle/joblib recarga mismas predicciones).
8. `ml/metrics.py`, `ml/prepare.py` + pruebas (target fuera de features, semilla reproducible).
9. `geo/crs.py`, `geo/shapes.py`, `geo/mapping.py`, `geo/grid.py` + `test_mapping.py`, `test_shapes_grid.py` (PA-03 mapeo, PA-04 bbox y `.shx` faltante, PA-06 malla 450×450, dx/dy).
10. `geo/colors.py`, `geo/raster.py`, `geo/export.py` + `test_raster_export.py` (PA-12: 450×450, 4 bandas, crs, transform origen `(xmin-dx/2, ymax+dy/2)`, alfa 0 fuera del polígono, KMZ con `doc.kml` y `overlay.png`).
11. `geo/kriging.py` + `test_kriging.py` (subconjunto: 300 puntos de malla, nlags=30, comparación bloques vs una sola llamada ≤1e-9; NaN fuera de máscara).
12. `ml/search.py` + `test_search.py` (PA-09: búsqueda 2×2 n_iter=3 con progreso monótono; `import_search_csv` parsea 21 filas incl. `np.float64`; `parse_best_param` no usa eval).

**F2 Flujo MVP**
13. `services/datasets.py`, `shapes.py`, `grids.py`, blueprint `data` (csv, mapping, shape, grid upload/generate, activate) + plantilla fase 2 pestañas CSV/Mapeo/Shape/Malla + `page_datos.js` + `maps.js` mínimo.
14. `services/eda.py`, endpoints `/api/.../eda/*`, `charts.js`; pestaña EDA. Prueba PA-05.
15. Endpoints geo (`shape.geojson`, `bounds`, `points`) y pestaña Mapa.
16. `prep_service.py`, blueprint `prep`, plantilla y JS. Prueba: preparación por defecto da 347/87 filas (434×0.8).
17. `services/training.py`, blueprint `model` (manual), tabla de ModelRuns. Prueba PA-07 vía ruta.
18. Blueprint `evaluation` + endpoints compare/real-vs-pred/residuals + gráficos + `select`.
19. `jobs/*` (`runner`, `store`, `tasks.task_kriging`), `services/deployment.py`, blueprint `deploy` (kriging, descargas, variograma, overlay, publish/unpublish) + `/api/jobs`. Pruebas PA-10/12.
20. Blueprint `public` + `public/map.html` + `page_public.js` (PA-13: 404 tras despublicar).

**F3 Búsqueda y jobs**
21. `tasks.task_search` + ruta `/modelado/search` + progreso y cancelación en UI. Prueba PA-09 con `JOB_EXECUTOR=thread`.
22. Importar `regresor_search.csv` + reentrenar fila.
23. Generación de malla (ruta `grid/generate`) con UI; comparación predicho/original con escala común y `mean_abs_diff` (PA-11); variograma en UI.
24. README corto (solo instrucciones §7), revisión con checklist PA-01…PA-14, `ruff` opcional.

### 8.1 Pruebas pytest mínimas
`tests/conftest.py`:
```python
ROOT = Path(__file__).resolve().parents[2] / "insumos"      # /home/claude/landsat/insumos
@pytest.fixture(scope="session") def landsat_df(): return pd.read_csv(ROOT/"Datasets/landsat_model.csv", index_col=0 if "Unnamed: 0" ...)  # descartar columnas Unnamed
@pytest.fixture(scope="session") def narino_poly(): gdf=read_shape_files(ROOT/"narino/narino_3857.shp"); return dissolve_to_polygon(gdf)
@pytest.fixture(scope="session") def grid_df(): return pd.read_csv(ROOT/"narino/gridNarinio.csv")   # columnas lat(X), lon(Y)
@pytest.fixture def app(tmp_path): create_app(TestConfig con instance_path=tmp_path)
@pytest.fixture def admin_client(app): c=app.test_client(); c.post("/auth/dev-login", data={"email":"admin@test.com","csrf_token":<obtenido de GET>}); return c
```
Para CSRF en tests: `with client.session_transaction() as s: s["csrf"]="t"; s["user_email"]="admin@test.com"` y enviar `headers={"X-CSRF-Token":"t"}`.

Pruebas clave (nombres de función fijos): `test_kernels_match_scalar`, `test_chi2_returns_value_no_print` (usa `capsys`), `test_kernel_pickle`, `test_ksvr_clone_keeps_kernel`, `test_ksvr_triangle_reference_r2` (≥ 0.90), `test_detect_mapping_landsat` (x=latitude, epsg 3857, names_inverted True, pct_inside ≥ 0.95), `test_detect_mapping_grid`, `test_shape_bbox_4326` (lon −79.0…−76.8, lat 0.3…2.7), `test_shape_missing_shx_error`, `test_grid_spacing` (450, 450, dx≈523.16±0.05, dy≈556.24±0.05), `test_generate_grid_inside_polygon`, `test_raster_alignment_and_alpha`, `test_geotiff_transform` (leer con rasterio: `crs.to_epsg()==3857`, `transform == spec.transform`), `test_reproject_4326`, `test_kmz_contents`, `test_krige_blocks_equals_single`, `test_parse_best_param`, `test_import_search_csv_21_rows`, `test_search_progress_and_cancel`, `test_routes_auth_and_crud` (anónimo → redirect/401; admin crea proyecto; no admin 403; dev-login 404 si DEBUG False), `test_public_404_when_unpublished`, `test_api_eda_stats` (tras subir CSV de Nariño por la ruta).

**Criterios de aceptación MVP**: `pytest` en verde; PA-01…PA-13 manuales/automáticos en Nariño con modelo manual MinMax+triangle; búsqueda reducida con progreso y cancelación; sin imports de `osgeo`, sin `subprocess` a GDAL, sin `print` en `app/ml` ni `app/geo`.
