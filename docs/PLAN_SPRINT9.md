# PLAN · Sprint 9: validación del modelado. Landsat vs. MODIS con validación cruzada espacial

**Elección (con libertad dada por Héctor, 15/12/2026).** Validar el modelado sobre R3: comparar Landsat y MODIS con el
mismo SVR y las mismas particiones de estaciones, con validación cruzada aleatoria frente a espacial por bloques y
prueba pareada de Wilcoxon.

**Por qué.**
- Es la pregunta central del TFM: qué fuente satelital estima mejor la irradiancia en Nariño.
- La partición aleatoria que usa el pipeline (Preparación → `split_data`) da métricas optimistas, porque las
  estaciones vecinas están correlacionadas.
- Funciona con los datos reales del TFM (`landsat_model.csv` y `modis_model.csv`, que comparten 424 estaciones con
  la misma irradiancia medida) y con los R3 del sprint 8.

## 1. Objetivos

1. Comparar fuentes en igualdad de condiciones:
   - mismas estaciones (intersección por coordenadas, verificando que el objetivo coincida);
   - mismo modelo e hiperparámetros;
   - **mismos pliegues**.
2. Medir cuánto se equivoca la validación aleatoria frente a una espacial por bloques. El lado del bloque se sugiere
   con el rango del variograma de la irradiancia.
3. Decidir con una prueba estadística pareada por estación (Wilcoxon), no solo comparando dos RMSE.
4. Dejar trazables las predicciones fuera de pliegue (CSV) y los resultados (JSON) por experimento.

## 2. Alcance

**Incluido**
- Menú **Validación**:
  - selección de fuentes, entre los datasets con mapeo confirmado;
  - k, semilla, lados de bloque (km), opción de añadir el rango del variograma y opción de emparejar;
  - SVR: kernel, C, gamma, epsilon y escalador;
  - trabajo en segundo plano cancelable.
- Resultados:
  - veredicto en texto;
  - tabla por fuente y esquema: RMSE, MAE, R², RMSE por pliegue con media ± d.e., optimismo de la aleatoria y
    distancia media a la estación de entrenamiento más cercana;
  - curva de RMSE según el esquema;
  - variograma con su ajuste esférico;
  - tabla de Wilcoxon;
  - observado vs. predicho y mapa de pliegues para el esquema elegido;
  - descarga del CSV.

**No incluido**
- Búsqueda de hiperparámetros con validación espacial: el SVR usa los valores del formulario. Por omisión son los
  del pipeline (rbf, C = 10, gamma = 0,6158, ε = 0,1, minmax). Queda como mejora siguiente.
- Cambiar la partición del pipeline existente. Este sprint la evalúa y la documenta, no la reemplaza.

## 3. Decisiones de diseño

| Decisión | Motivo |
|---|---|
| Pliegues por **bloques cuadrados enteros**, balanceados por número de estaciones (asignación voraz del bloque más poblado al pliegue con menos estaciones, con semilla) | Ninguna estación de prueba comparte bloque con el entrenamiento. Los pliegues quedan de tamaño parecido |
| Lado del bloque = lista del usuario + **rango del variograma** esférico de la irradiancia (PyKrige) | El rango es la distancia a partir de la cual dos estaciones dejan de estar correlacionadas |
| Si hay menos bloques que k, se usan tantos pliegues como bloques; con 1 bloque, error claro | Evita pliegues vacíos |
| **Mismos pliegues para todas las fuentes** cuando se empareja | Así la diferencia de error por estación es pareada |
| Escalador dentro del pipeline, ajustado solo con el pliegue de entrenamiento | Evita fuga de información |
| Wilcoxon de rangos con signo sobre \|e_A\| − \|e_B\| por estación, bilateral. Se omite si hay menos de 10 diferencias no nulas | Los errores no son normales y las muestras son pareadas |
| Optimismo = (RMSE espacial − RMSE aleatoria **con el mismo número de pliegues**) / RMSE aleatoria | Cuánto subestima el error la partición aleatoria, sin mezclarlo con el efecto de entrenar con menos datos cuando hay menos bloques que k |
| Wilcoxon también sobre la diferencia media por **bloque de 20 km** | Las estaciones vecinas no son independientes; la prueba por estación exagera la significancia |
| Zona de exclusión opcional (km) en los esquemas por bloques | Quita del entrenamiento las vecinas inmediatas de las estaciones de prueba que están en el borde de un bloque |
| Un lado de bloque inviable (un solo bloque) se omite y se registra; el experimento continúa | Un valor exagerado no debe tumbar todo el experimento |
| Coordenadas repetidas en una fuente se promedian y se informa cuántas | Evita fuga entre entrenamiento y prueba y un emparejamiento que dependa del orden de las filas |
| Variograma sobre una muestra de 3000 estaciones como máximo | PyKrige calcula todas las distancias por pares: la memoria crece con n² |
| Resultados en archivos del proyecto (`validation/exp_<trabajo>/result.json` y `oof.csv`), sin tablas nuevas | Sin migración de la base de la app |
| Las fuentes con «SINTETICA» en el nombre (R3 del sprint 8) se marcan en el log, en la lista y en el veredicto | Para no confundir la validación del procedimiento con una conclusión |

## 4. Historias de usuario y criterios de aceptación

**HU-9.1 · Como investigador quiero saber qué fuente estima mejor la irradiancia.**
- Con landsat y modis, el veredicto nombra la fuente con menor RMSE en el esquema más exigente.
- Muestra el valor p de Wilcoxon.

**HU-9.2 · Como investigador quiero saber cuánto infla la validación aleatoria.**
- La tabla muestra el optimismo por esquema.
- La curva muestra cómo cambia el RMSE con el lado del bloque.
- La distancia media a la estación de entrenamiento más cercana explica por qué.

**HU-9.3 · Como lector del TFM quiero reproducir el experimento.**
- Semilla, configuración y modelo quedan en `result.json`.
- Las predicciones fuera de pliegue se descargan en CSV.

## 5. Resultados con los datos reales del TFM

Condiciones:
- `landsat_model.csv` (434 estaciones) y `modis_model.csv` (445), con 424 estaciones comunes.
- Rasgos x, y, band1..band7.
- SVR rbf, C = 10, gamma = 0,6158, minmax.
- k = 5, semilla 2025.
- Variograma esférico de la irradiancia: **rango 178,6 km**, meseta 417, pepita 0.

| Esquema | RMSE Landsat | RMSE MODIS | R² Landsat | R² MODIS | Dist. media (km) | Wilcoxon p por estación | p por bloques de 20 km (91) |
|---|---|---|---|---|---|---|---|
| aleatoria | 6,63 | 8,96 | 0,850 | 0,727 | 5,8 | 0,0006 | 0,0096 |
| bloques 5 km | 6,53 | 9,09 | 0,855 | 0,719 | 5,9 | < 0,0001 | 0,0028 |
| bloques 10 km | 6,63 | 9,09 | 0,850 | 0,719 | 7,0 | 0,0004 | 0,0159 |
| bloques 20 km | 7,05 | 9,66 | 0,831 | 0,683 | 8,8 | < 0,0001 | 0,0011 |
| bloques 40 km | 7,34 | 10,02 | 0,817 | 0,658 | 14,4 | 0,0013 | 0,0085 |
| **bloques 179 km (rango)** | **9,35** | **11,51** | **0,703** | **0,549** | 37,3 | **0,0002** | **0,0336** |

**Lectura**
1. **Landsat estima mejor que MODIS** en todos los esquemas. Con bloques del rango, Landsat tiene menor error
   absoluto en 245 de 424 estaciones (p = 0,0002 por estación). La prueba prudente, que promedia la diferencia en
   91 bloques de 20 km porque las estaciones vecinas no son independientes, sigue siendo significativa (p = 0,034).
2. **La partición aleatoria es optimista.** Con bloques del rango del variograma, el RMSE de Landsat sube 40,9 % y el
   de MODIS 28,4 %. El R² de Landsat baja de 0,85 a 0,70. Las métricas aleatorias describen la interpolación entre
   estaciones vecinas, no la predicción en zonas sin estaciones.
3. Con bloques de 5 a 10 km la diferencia con la aleatoria es despreciable: la distancia media a la estación de
   entrenamiento más cercana apenas cambia (5,8 → 7 km). El efecto aparece desde unos 20 km.

## 6. Impacto en el código

- Nuevo paquete `app/validation/`:
  - `spatial.py`: pliegues, predicción fuera de pliegue, variograma, Wilcoxon, alineación de fuentes y experimento;
  - `job.py`: carga de datasets, trabajo y archivos de resultado.
- `app/blueprints/validation.py`: página, `/status`, `/run`, `/experimentos/<id>` y `/experimentos/<id>/oof.csv`.
- `app/jobs/tasks.py · task_validation`. Usa el `job_runner` común.
- `app/templates/validation/validacion.html` y `app/static/js/page_validacion.js`.
- `app/blueprints/__init__.py` y `base.html`: menú «Validación».
- `tests/test_validation.py` (11) y `tests/test_e2e_validation.py` (3).

## 7. Plan de pruebas

**Unitarias**
- Pliegues aleatorios balanceados y reproducibles.
- Bloques que nunca se parten y que se balancean; k se reduce si hay pocos bloques; error si hay un solo bloque.
- Distancia de prueba a entrenamiento mayor con bloques.
- Alineación de 424 estaciones comunes y error si el objetivo difiere.
- Wilcoxon detecta la fuente mejor.
- Experimento real: Landsat < MODIS, aleatoria optimista, mismos pliegues entre fuentes.
- Una sola fuente sin emparejar.

**Rutas**
- Validación de parámetros.
- Trabajo completo con un dataset marcado sintético.
- El experimento de otro proyecto da 404.
- Acceso solo para administradores.

**Navegador**: formulario, ejecución desde la página, veredicto, tablas, 4 gráficos y descarga. Capturas en
`docs/capturas_sprint9/`.

## 8. Tareas

1. Respaldo `AppLandsatCRISPDM_respaldo_sprint8`. **Hecho.**
2. `spatial.py` y prueba con los datos reales. **Hecho.**
3. Trabajo, rutas, página y JS. **Hecho.**
4. Pruebas, capturas y revisión independiente. **Hecho.** El revisor encontró 11 puntos y se corrigieron 9:
   - Wilcoxon por bloques;
   - optimismo con el mismo k;
   - zona de exclusión;
   - omitir bloques inviables;
   - duplicados;
   - muestra para el variograma;
   - min y max en JS sin `apply`;
   - ganador por el signo de la media;
   - texto cuando no hay optimismo.

   Quedan documentados como límites del método:
   - el variograma se ajusta sobre el objetivo y no sobre los residuos;
   - los hiperparámetros por omisión vienen de una búsqueda previa sobre todos los datos, lo que añade algo de
     optimismo a todos los esquemas por igual;
   - no hay corrección por comparaciones múltiples, aunque todos los p por bloques quedan por debajo de 0,034;
   - el emparejamiento es por coordenadas redondeadas a 0,1 m y es exacto para R3, que comparte la malla de R2.
5. Documentación y zip. **Hecho.**

## 9. Siguientes pasos sugeridos

- Usar la validación espacial dentro de la búsqueda de hiperparámetros (Modelado), con bloques del rango, para
  elegir C y gamma sin optimismo.
- Con irradiancia real de estaciones para R2 (sprint 8), repetir este experimento sobre R3 de Landsat y MODIS
  generados por la app.
