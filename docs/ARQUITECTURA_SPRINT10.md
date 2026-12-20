# ARQUITECTURA · Sprint 10: armonización de satélites

## 1. Vista general

```
 Satélite (escenas) + shape activo            Armonización (sprint 10)
 ─────────────────────────────────            ────────────────────────────────────────────────────────
 POST /run ─► job_runner ─► task_harmonize ─► run_harmonize_job
                                 │
       origen «imagenes» (por omisión)                    origen «datasets»
       images.select → make_grid (celda 500 m)            load_frame (x, y, bandas, objetivo)
       process_scene por bloques: nubes fuera                         │
       media por celda → media del periodo                            │
       add_target (estaciones, opcional)                              │
                                 └───────────────┬────────────────────┘
                                                 ▼
                core.harmonize: pares por región del espectro, reflectancia 0-1
                                                 │
       paso 1   to_cells (media por celda, cobertura mínima) ─► celdas coincidentes ─► holdout (bloques)
       paso 2   fit_line con las de ajuste · agreement antes/después con las reservadas
                                                 │
                unión: conjunto | promedio | referencia · coincidentes | todas
                                                 │
              ┌──────────────────────────────────┴──────────────────────┐
              ▼                                                          ▼
 harmonize/arm_<trabajo>/result.json + celdas.csv       dataset activo con mapeo confirmado
```

## 2. Componentes

| Archivo | Responsabilidad |
|---|---|
| `app/harmonize/core.py` | `SENSORS`, `detect_sensor`, `spectral_columns`, `reflectance_factor`, `spacing`, `pixel_size`, `to_cells`, `holdout`, `fit_line`, `agreement`, `calibrate`, `merge` y `harmonize`. Solo numpy, pandas y scipy |
| `app/harmonize/images.py` | `available`, `select`, `aggregate_scene`, `satellite_table` y `add_target`. Reutiliza `recipe_for`, `make_grid` y `process_scene` de Reflectancia |
| `app/harmonize/job.py` | `eligible` (datasets candidatos; el objetivo es opcional), `load_frame`, `run_harmonize_job`, `_from_images`, `_from_datasets`, `_register` y `load_result` |
| `app/blueprints/harmonize.py` | Página, `/status`, `/run` (valida parámetros), `/resultados/<id>`, `/celdas.csv` y `/dataset.csv` |
| `app/jobs/tasks.py · task_harmonize` | Estados, cancelación y errores. `ctx` solo lleva tipos simples |
| `templates/harmonize/armonizacion.html`, `static/js/page_armonizacion.js` | Formulario, trabajos (consulta cada 1,5 s si hay activos), veredicto, tabla y 4 gráficos Highcharts. Todo el texto se escribe con `textContent` |

## 3. Emparejamiento espectral y unidades

| Región | Landsat 4-7 | Landsat 8-9 | MODIS | Sentinel-2 |
|---|---|---|---|---|
| Azul | 1 | 2 | 3 | 02 |
| Verde | 2 | 3 | 4 | 03 |
| Rojo | 3 | 4 | 1 | 04 |
| NIR | 4 | 5 | 2 | 8A (o 08) |
| SWIR 1 | 5 | 6 | 6 | 11 |
| SWIR 2 | 7 | 7 | 7 | 12 |

Se aceptan columnas `band1`, `band_1`, `B1` o `B01`. Se usan las regiones presentes en los dos datasets.

`reflectance_factor` mira la mediana: si es mayor que 2, MODIS y Sentinel-2 se multiplican por 0,0001. Landsat en DN se
rechaza, porque su conversión necesita además un desplazamiento y ya la hace el módulo Reflectancia.

## 4. Paso 1: malla común

### 4.1 Desde las imágenes

1. `select` toma las escenas del periodo que tienen todas las bandas y la de calidad.
2. `make_grid` crea la malla sobre el shape activo (EPSG:3857).
3. `aggregate_scene` recorre la malla en bloques de hasta 1024 píxeles finos por lado y omite los que no toca la escena.
   Cada celda se divide en k × k (k = celda / píxel nominal: 17 para Landsat y 1 para MODIS con 500 m).
4. `process_scene` lee, convierte unidades y clasifica nubes. Se promedian los píxeles válidos; la celda se descarta si
   no llegan a la cobertura mínima (50 %).
5. `satellite_table` promedia las escenas despejadas de cada celda. Una escena ilegible se anota y no detiene el resto.
6. `add_target` asigna a cada celda la media de sus estaciones.

En EPSG:3857 la distancia está algo estirada (menos de 0,2 % en Nariño), sin efecto práctico.

### 4.2 Desde dos datasets

1. `spacing`: mediana de la distancia al vecino más cercano (cKDTree; consulta hasta 20 000 puntos).
2. `pixel_size`: el menor entre esa separación y el píxel nominal.
3. Celda = el mayor de los dos píxeles, o la indicada por el usuario, que no puede ser menor.
4. `to_cells`: la malla se ancla en un punto del satélite grueso, de modo que sus puntos quedan en el centro de las
   celdas. Cada celda es la media de sus puntos.
5. Cobertura: se esperan (celda / separación)² puntos por celda, como mínimo 1. Se descartan las que no llegan al
   porcentaje pedido.

La coordenada de salida es la del satélite grueso; si no tiene punto en la celda, el centroide del fino.

## 5. Paso 2: ajuste y validación

- Se exigen 30 celdas coincidentes como mínimo.
- `holdout` baraja los bloques con la semilla y los reserva enteros hasta llegar al porcentaje. Con menos de 5 bloques
  reserva celdas al azar, y el log lo indica.
- `fit_line`: mínimos cuadrados, referencia ≈ ganancia · otro + desplazamiento, solo con las celdas de ajuste.
- `agreement`: sesgo, RMSE, MAE y R² respecto a la recta 1:1, solo con las reservadas.
- `calibrate` marca la banda como no fiable si la ganancia es ≤ 0 o r < 0,5.
- El ajuste se aplica solo si el RMSE baja en validación. En modo conjunto, además, debe ser fiable. `result.json` lo
  guarda por banda (`fiable`, `ayuda`, `aplicado`).

## 6. Unión y registro

- **Conjunto** (por omisión): columnas `<satélite>_bandN` con todas las bandas de los dos. Con todas las celdas, las
  bandas del satélite que falta quedan vacías.
- **Promedio**: media de la referencia y del otro ya ajustado. **Referencia**: manda la referencia y el otro rellena.
- **Solo coincidentes** (por omisión) o **todas** las celdas.
- Solo pasan al dataset las celdas con las bandas completas (salvo el caso anterior) y con objetivo, si se eligió. Todas quedan en `celdas.csv`, con su
  origen y su conjunto (ajuste o validación).
- El CSV tiene la estructura de `landsat_model.csv`: `latitude, longitude, bandas…, objetivo`, donde `latitude` guarda la X.
- Los grupos de columnas (reflectancia o térmica) se pasan explícitos: el detector solo reconoce `bandN`.
- `_register` usa `ingest_csv` y `save_dataset_mapping`, como el sprint 8. Si algo falla, revierte la base, borra la
  copia de `raw/` y restaura `data/dataset_3857.csv`.

## 7. Seguridad y operación

- Solo administradores. Los datasets y los trabajos se comprueban contra el proyecto; si no son suyos, la respuesta es
  400 o 404. Las rutas de archivo salen del id entero del trabajo.
- No modifica los datasets de entrada. Sí cambia el dataset activo del proyecto, igual que al subir un CSV.
- No usa PostgreSQL ni añade tablas o dependencias.
- `result.json` lleva como máximo 1500 puntos por gráfico; el detalle completo está en `celdas.csv`.
