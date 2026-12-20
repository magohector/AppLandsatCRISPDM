# ARQUITECTURA · Sprint 9: validación del modelado

## 1. Vista general

```
 Datos (datasets con mapeo confirmado)          Validación (sprint 9)
 ─────────────────────────────────────          ───────────────────────────────────────────────────────────────
 landsat_model.csv / R3 landsat (sprint 8) ─┐   POST /run ─► job_runner ─► task_validation ─► run_validation_job
 modis_model.csv   / R3 modis   (sprint 8) ─┴─► load_frame (x,y EPSG:3857, objetivo, rasgos del mapeo)
                                               │
                                               ▼
                                         align_sources: estaciones comunes por (x, y) redondeadas a 0,1 m,
                                                        y el objetivo debe coincidir
                                               │
                                 variogram_range (PyKrige, esférico) ─► lado de bloque sugerido = rango
                                               │
                     por esquema (aleatoria, bloques L1..Ln, bloques = rango):
                         pliegues comunes ─► por fuente: oof_predict (make_pipeline: escalador + KSVR)
                                          ─► métricas, distancia a entrenamiento
                         por par de fuentes: Wilcoxon sobre |e_A| − |e_B|
                                               │
                                               ▼
                      instance/projects/<id>/validation/exp_<trabajo>/result.json + oof.csv
                      Job.result: fuente con menor RMSE en el esquema más exigente
```

## 2. Componentes

| Archivo | Responsabilidad |
|---|---|
| `app/validation/spatial.py` | `folds_random`, `block_ids`, `folds_spatial`, `nearest_train_distance`, `variogram_range`, `oof_predict`, `paired_test`, `align_sources`, `run_experiment`. Solo numpy, pandas, scipy, PyKrige y el pipeline del proyecto |
| `app/validation/job.py` | `eligible` (datasets candidatos), `load_frame` (aplica el mapeo confirmado: reproyección y rasgos), `source_name` (landsat, modis o nombre de archivo), `run_validation_job`, `load_result` y limpieza de NaN para que el JSON sea válido |
| `app/blueprints/validation.py` | Página, `/status`, `/run` (valida datasets, k, semilla, bloques, kernel, escalador, C, gamma y ε), `/experimentos/<id>` y `/experimentos/<id>/oof.csv`. Comprueba que el trabajo sea del proyecto y de tipo `validation` |
| `app/jobs/tasks.py · task_validation` | Estados, cancelación y errores. `ctx` solo lleva tipos simples, así que funciona con ejecutor de hilos o de procesos |
| `templates/validation/validacion.html`, `static/js/page_validacion.js` | Formulario, trabajos (polling cada 1,5 s si hay activos y cada 15 s si no), veredicto, tablas y 4 gráficos Highcharts sin animación. Todo el texto se escribe con `textContent` |

## 3. Pliegues espaciales

`block_ids` asigna cada estación a una celda cuadrada de lado L: ⌊x/L⌋ y ⌊y/L⌋ en EPSG:3857, combinados en un
código entero.

`folds_spatial` asigna esos bloques a los pliegues:
1. Baraja los bloques con la semilla.
2. Los ordena del más poblado al menos poblado, con un orden estable que conserva el barajado entre empates.
3. Pone cada bloque en el pliegue que tiene menos estaciones.

Resultado: un bloque nunca se parte, y los pliegues quedan balanceados en número de estaciones. La prueba
`test_spatial_folds_keep_blocks_whole` lo comprueba.

`nearest_train_distance` mide, para cada estación, la distancia a la estación de entrenamiento más cercana en su
partición (con un cKDTree). Es la forma de ver por qué la validación aleatoria es optimista: la distancia media es
5,8 km con la aleatoria y 37,3 km con bloques del rango.

## 4. Sin fuga de información y con pareo

- `make_pipeline` crea un escalador más un KSVR nuevos en cada pliegue. El escalador se ajusta con `fit(X_train)`.
- Cuando se empareja, los pliegues se calculan una vez sobre las estaciones comunes (`fold_cache["comun"]`) y se
  reutilizan para todas las fuentes. La prueba lo verifica comparando las columnas `pliegue` del CSV.
- Wilcoxon (`scipy.stats.wilcoxon`, `zero_method="wilcox"`, bilateral) compara |e_A| y |e_B| de la misma estación.
  También se reportan la mediana de la diferencia y el número de estaciones donde gana cada fuente.
- Como las estaciones vecinas no son independientes, la misma prueba se aplica sobre la diferencia media por bloque
  de 20 km (`p_bloques`). El veredicto usa esa prueba prudente. El ganador se decide por el signo de la diferencia
  media.
- El optimismo compara cada esquema por bloques con una partición aleatoria del mismo número de pliegues. Si hay
  menos bloques que k, el número de pliegues baja y la aleatoria de comparación baja con él.
- La zona de exclusión opcional (`buffer_km`) quita del entrenamiento las estaciones a menos de esa distancia de
  cualquier estación de prueba.
- Las filas con coordenadas repetidas se promedian antes de emparejar.

## 5. Variograma

`variogram_range` ajusta un variograma esférico (PyKrige, 20 lags) a la variable objetivo en las estaciones. Si hay
más de 3000, usa una muestra con la semilla, porque la memoria crece con n². Si falla, devuelve `range = None` y el
experimento sigue sin el bloque sugerido.

Un lado que deja un solo bloque se omite (`omitidos` en `result.json`) y el resto del experimento continúa.

Con «Añadir el rango del variograma», el lado redondeado a km se suma a la lista de bloques; es el esquema más
exigente y el veredicto se basa en él. En Nariño el rango es de 178,6 km. Con ese lado quedan 6 bloques, como se ve
en el mapa de pliegues.

## 6. Datos sintéticos

`eligible` y `run_validation_job` marcan como sintético el dataset cuyo nombre contiene «SINTETICA» (la convención
del sprint 8). La marca aparece en tres lugares:
- en la lista de fuentes (insignia amarilla);
- en el log;
- en el veredicto, con fondo amarillo y la aclaración de que el resultado solo valida el procedimiento.

## 7. Seguridad y operación

- Solo administradores. Los datasets se validan contra el proyecto. Los resultados se leen por id de trabajo, que
  debe ser del proyecto y de tipo `validation`; si no, la respuesta es 404. Las rutas de archivo salen del id
  entero, nunca de texto del usuario.
- El experimento con 424 estaciones, 2 fuentes y 6 esquemas tarda alrededor de 1,5 s y usa poca memoria.
- No usa PostgreSQL ni modifica datasets, mapeos ni modelos del proyecto: solo escribe en
  `validation/exp_<id>/`.
