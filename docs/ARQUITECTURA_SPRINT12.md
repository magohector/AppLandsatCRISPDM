# Arquitectura · Sprint 12

Serie de escenas 2020-2025, módulo de kernels, SVM o MLP y búsqueda de hiperparámetros. El alcance y las decisiones están en
`PLAN_SPRINT12.md`.

## 1. Piezas nuevas

| Pieza | Archivos | Qué hace |
|---|---|---|
| Kernels compuestos | `app/ml/compose.py` | Catálogo, validación del árbol, matriz de Gram |
| Mercer | `app/ml/mercer.py` | Reglas de construcción y prueba numérica de valores propios |
| KKT | `app/ml/kkt.py` | Resuelve la SVM de muestra y mide cada condición |
| MLP | `app/ml/mlp.py` | `KMLPRegressor` y `KMLPClassifier` sobre scikit-learn |
| Búsqueda | `app/ml/tuning.py` | Optuna: aleatoria, genética y bayesiana |
| Serie de escenas | `app/series/` | Catálogo, lectura parcial, tablas y trabajo de carga |
| Turno de trabajos pesados | `app/jobs/turn.py` | Bloqueo de archivo: una búsqueda o una escena a la vez |
| Páginas | `blueprints/kernels.py`, `blueprints/series.py` | Módulos → Kernels y Módulos → Serie de escenas |

## 2. Kernels, Mercer y KKT

Un kernel compuesto es un árbol JSON. Las hojas son kernels del catálogo, con sus parámetros y, si se quiere, un subconjunto de
variables. Los nodos son suma ponderada, producto, escala, desplazamiento, potencia, exponencial y normalización. Admite 4 hojas y
3 niveles. `validate_tree` solo acepta esas claves: no se ejecuta texto como código.

La validez se decide en dos pasos:

1. **Reglas.** Si las partes son semidefinidas positivas y las operaciones lo conservan, el árbol es válido para cualquier dato.
2. **Números.** Se calcula el menor valor propio de la Gram. Uno negativo refuta la validez; que no aparezca no la demuestra.

Los kernels que no pasan se pueden usar, con aviso: el dual deja de ser convexo y cumplir las KKT no asegura el óptimo global.

`kkt.solve` entrena la SVM con la Gram precalculada y mide estacionariedad, factibilidad, holgura por grupo de puntos y brecha de
dualidad. La tolerancia depende de C.

Al guardar un kernel se crea una fila en `kernel_spec`. **El modelo guarda su propia copia del árbol**, así que borrar el kernel no
afecta a los modelos ya entrenados.

## 3. Modelado

- `model_run.algorithm` vale `svm` o `mlp`; los modelos anteriores quedan como `svm`. `extra_json` guarda las 5 semillas del MLP o el
  resumen de la búsqueda.
- El MLP exige escalador `minmax` o `standard` y estandariza el objetivo. Se repite con 5 semillas para informar media y desviación;
  el modelo guardado es el de la semilla elegida.
- `rquadratic` exige `coef0 > 0`: con 0 la Gram es la identidad.

**Búsqueda.** `run_tuning` crea un estudio por método y semilla, todos con los mismos pliegues y el mismo número de evaluaciones. Solo
usa la partición de entrenamiento. Después se entrena **un** modelo con la mejor configuración y se mide una vez en la de prueba. El
detalle queda en `models/tuning_<trabajo>.json`.

La búsqueda anterior sigue en la pestaña «Rejillas del TFM», **con sus rangos originales**, para reproducir resultados. Los rangos
nuevos sí se limitan a la zona donde el kernel es válido (canberra con γ ≤ 1, mrbf con p ≤ 2).

**Pipeline.** El nodo Estimador gana `algorithm` y los campos del MLP; el nodo Búsqueda, `method`, `algorithm`, `n_trials` y `scheme`.
Las propiedades nuevas no entran en la huella mientras tengan su valor por omisión: los nodos ya ejecutados siguen al día. Se comprobó
con los tres grafos guardados en la base real.

**Validación** recibe todos los parámetros del modelo, incluidos el árbol del kernel y los del MLP.

## 4. Serie de escenas

### 4.1 Lectura

1. **Catálogo**: consulta STAC de Planetary Computer con el polígono del proyecto. Solo metadatos. Si MODIS repite un compuesto
   reprocesado, queda la versión más reciente.
2. **Calidad primero**: se lee la banda de calidad en los centros de la malla de 450 m. Landsat usa `QA_PIXEL` (nube, nube dilatada,
   cirro y sombra); MODIS, el estado de MOD09. Si quedan menos de 50 puntos despejados, la escena se registra como vacía y no se bajan
   las bandas.
3. **Solo los bloques necesarios**: con los puntos despejados se calcula qué bloques del archivo hacen falta, se unen los rangos
   cercanos y se piden por HTTP. Cada byte se cuenta.

`cog.py` abre los archivos con `rasterio.open(nombre, opener=…)`. Hay dos alternativas que **no** sirven: pasar el objeto a
`rasterio.open` copia el archivo entero a memoria, y `/vsicurl` hizo caer el proceso en el equipo de desarrollo.

Landsat tiene dos lecturas. La **completa** toma el píxel de 30 m más cercano, como el módulo Reflectancia. La **reducida** toma la
versión de 120 m que trae el mismo archivo. Una serie no mezcla ambas: al cambiar de lectura, las escenas Landsat vuelven a quedar
pendientes.

### 4.2 Tablas

En las mismas bases `landsat` y `modis`. `conjunto` y `reflectancia` no se modifican.

| Tabla o vista | Contenido |
|---|---|
| `serie_malla` | Malla de cada proyecto, con su huella |
| `punto` | Coordenadas de cada punto, una sola vez |
| `escena` | Todas las escenas del catálogo: estado, nubes, conteos, bytes y segundos |
| `reflectancia_escena` | Fecha, escena, punto y 7 bandas en `real`; partida por año, con índice BRIN |
| `serie_mensual`, `serie_anual` | Promedio por sensor, periodo y punto |

- Los sensores se guardan **sin ajustar entre sí**; las vistas agrupan por sensor para no mezclarlos.
- En Landsat, `band6` es la temperatura y queda nula en las escenas que no la traen.
- Si el shape cambia después de la primera carga, se rechaza la siguiente: los números de punto ya no coincidirían.

El plan preveía ampliar `reflectancia_mensual` y `reflectancia_anual`. Se crearon vistas aparte porque Distribuido no lee esas vistas,
sino la tabla. En su lugar, **Distribuido** ofrece la serie como origen (Reflectancia → Serie de escenas → sensor). Convierte a doble
precisión antes de sumar: en precisión simple la suma por partes no coincidía con la directa.

### 4.3 Trabajo de carga

- Ejecutor propio de un hilo. Cada escena se guarda en una transacción; se puede cancelar y seguir después sin duplicar.
- Toma el turno pesado por escena, no por carga: una búsqueda puede entrar entre dos escenas.
- Cuatro intentos por petición. Cinco escenas seguidas con error detienen la carga. También se detiene con menos de 15 GB libres.
- «Cargar todas» exige haber leído un piloto de cada sensor y confirmar el tráfico, el tiempo y el disco estimados.
- Las credenciales de PostgreSQL van en memoria, nunca en la tabla de trabajos. Planetary Computer no pide cuenta; los mensajes de error
  no incluyen la URL, que lleva un token temporal.

## 5. Pruebas

| Archivo | Qué cubre |
|---|---|
| `test_s12_kernels.py` | Operaciones frente a su cálculo escalar, Mercer, KKT y MLP |
| `test_s12_tuning.py` | Presupuesto, repetibilidad, pliegues y cancelación |
| `test_s12_routes.py` | Rutas, pipeline, Validación, Kriging y Despliegue con MLP y kernel compuesto |
| `test_s12_series.py` | Lectura parcial con servidor HTTP local, igualdad con Reflectancia, reanudación, rutas y Distribuido |
| `test_e2e_s12.py` | Las páginas nuevas en el navegador; `CAPTURAS=1` regenera `docs/capturas_sprint12/` |

## 6. Límites conocidos

- La irradiancia medida no cubre 2020-2025: la serie amplía las variables de entrada, no el objetivo.
- `QA_PIXEL` deja pasar nubes en algunas escenas de nivel T2; el nivel queda en la columna `nivel` para poder excluirlas.
- Con 434 estaciones, la diferencia entre los tres métodos de búsqueda puede no ser significativa. Use la opción de 5 semillas.
