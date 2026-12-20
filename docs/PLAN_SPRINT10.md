# PLAN · Sprint 10: armonización y unión de dos satélites

**Encargo (15/12/2026).** Una funcionalidad que una los datos de dos satélites diferentes, armonizados, para producir un
dataset nuevo que sirva de entrada a Preparación y Modelado.

**Precisión del encargo (15/12/2026).** El proceso es independiente de `landsat_model.csv` y `modis_model.csv`: junta el
conjunto de características de las **imágenes satelitales**.

**Método aprobado.** Adaptado de HLS de NASA (Claverie et al., 2018), solo los pasos 1 y 2:
1. Malla común: el satélite más fino se agrega al píxel del más grueso.
2. Ajuste lineal por banda (ganancia y desplazamiento) en los puntos donde coinciden ambos.

La corrección BRDF por ángulos queda fuera. La validación compara error y sesgo, antes y después, en puntos no usados
para ajustar.

## 1. Objetivos

1. Extraer las bandas de las escenas descargadas de dos satélites, sin nubes y en una malla común.
2. Reunir en cada celda las bandas de los dos satélites, en la misma escala radiométrica.
3. Medir en celdas reservadas si el ajuste funciona, y avisar cuando no es fiable.
4. Registrar el resultado como dataset activo y dejar trazables los coeficientes (JSON) y el detalle por celda (CSV).

## 2. Alcance

**Incluido**
- Menú **Armonización**, con dos orígenes:
  - **imágenes descargadas en Satélite** (por omisión): Landsat 4-7 C2 L2 y MODIS MOD09A1/MYD09A1, con periodo opcional y
    variable objetivo opcional;
  - dos datasets del proyecto, como alternativa.
- Resultado con todas las bandas de los dos satélites (por omisión), o solo las comunes: promedio o con prioridad de la
  referencia.
- Solo celdas coincidentes o todas; celda, cobertura mínima, reserva, bloque de validación y semilla configurables.
- Trabajo en segundo plano cancelable, con avance por escena.
- Resultados: veredicto, tabla por banda, RMSE y sesgo antes y después, dispersión, mapa de procedencia y dos CSV.

**No incluido**
- Corrección BRDF (ángulos), corregistro geométrico y los demás pasos de HLS.
- Sentinel-2, Landsat 8-9 y MODIS de 250 m (MOD09Q1) como **imágenes**: la app no tiene para ellos el filtro de nubes o
  las bandas necesarias. Sentinel-2 y Landsat 8-9 sí se admiten con el origen «dos datasets».
- Emparejamiento escena a escena por fecha: se promedia lo despejado del periodo. Si las fechas de los dos satélites no
  se solapan, se avisa.

## 3. Decisiones de diseño

| Decisión | Motivo |
|---|---|
| Bandas emparejadas por **región del espectro**, no por número | La banda 1 es azul en Landsat 7 y roja en MODIS. Emparejar por número compararía colores distintos |
| Conversión a reflectancia 0–1 antes de comparar (MODIS viene en DN × 10 000) | Si no, la «mejora» del ajuste sería solo el cambio de unidades |
| Las imágenes se filtran con el **mismo preprocesamiento del módulo Reflectancia** | Un solo criterio de nubes y de unidades en toda la app |
| Los 30 m se **promedian** dentro de la celda | Reflectancia remuestrea por vecino más cercano: un píxel de 30 m no representa 500 m |
| Lectura por bloques de 1024 píxeles | Memoria acotada: 451 MB de pico con las escenas reales |
| Celda de 500 m por omisión; nunca menor que el píxel más grueso | Una celda más fina repetiría píxeles de MODIS |
| Con dos datasets, el píxel es el menor entre la separación real de los puntos y el nominal del sensor | En un dataset de estaciones la separación (4950 m) no es el tamaño del píxel |
| Coordenada de la celda = la del punto del satélite grueso | Conserva las coordenadas originales de las estaciones, y Validación puede emparejarlas |
| Cobertura mínima de la celda: 50 % | Una celda de 500 m con unos pocos píxeles de 30 m no la representa |
| Reserva del 30 % por **bloques de 20 km** | Las celdas vecinas no son independientes (sprint 9) |
| Los coeficientes aplicados son los ajustados sin las celdas reservadas | Las métricas corresponden exactamente a la recta que se usa |
| Aviso «revisar» si la ganancia es ≤ 0 o si r < 0,5 en validación | Con correlación baja, la recta devuelve casi la media: el RMSE baja mucho, pero no hay información. El umbral 0,5 es una convención |
| Una banda **solo se ajusta si el RMSE baja** en validación | Si los satélites ya concuerdan, ajustar añadiría error |
| Por omisión, **todas las bandas de los dos satélites en columnas propias** | Es lo que pide el encargo. No se pierde la térmica de Landsat ni la de 1240 nm de MODIS |
| En ese modo, un ajuste no fiable tampoco se aplica | Cada satélite tiene su columna: es mejor el dato original |
| Objetivo opcional, tomado de cualquier dataset del proyecto | Las imágenes no miden irradiancia. Las estaciones de una misma celda se promedian |
| Se rechaza «manda la referencia» con «solo coincidentes» | El resultado sería la referencia sin cambios |
| El objetivo puede venir de cualquiera de los dos. Si difiere, manda la referencia y se avisa | Permite ajustar con reflectancia densa y modelar solo donde hay estaciones |
| Al fundir las bandas, las que no tienen equivalente se excluyen salvo que se pidan | No existen en el otro satélite |
| El nombre conserva «IRRADIANCIA_SINTETICA» si el objetivo lo es | Convención del sprint 8 |
| Sin tablas nuevas | Sin migración de la base de la app |

## 4. Historias de usuario y criterios de aceptación

**HU-10.1 · Como investigador quiero juntar las características de las imágenes de Landsat y MODIS.**
- Basta con las escenas descargadas y el shape del área; no hace falta ningún dataset.
- Cada fila es una celda con las bandas de los dos satélites (`landsat7_band1`…, `modis_band1`…) en reflectancia 0–1; la
  térmica, en kelvin.
- Si se elige una variable objetivo, Preparación y Modelado lo usan sin pasos adicionales. Sin ella, la app avisa.

**HU-10.2 · Como investigador quiero saber si la armonización es fiable.**
- La tabla muestra sesgo y RMSE antes y después, en celdas no usadas para ajustar.
- Cada banda lleva la marca «ajustada», «ya concuerda» o «revisar», con el motivo.

**HU-10.3 · Como lector del TFM quiero reproducir el resultado.**
- Coeficientes, semilla y configuración quedan en `result.json`; cada celda, en `celdas.csv`.

## 5. Resultados

### 5.0 Con imágenes reales (uso principal)

Condiciones: 2 escenas Landsat 7 del 14/10/2002 (009/059 y 009/060) y 6 MOD09A1 del 14/09 al 24/10/2002. Celda de 500 m
sobre el shape de Nariño (128 778 celdas), semilla 2025.

- Landsat cubre 33 687 celdas despejadas y MODIS 79 160. **Coinciden 32 035**: 22 405 para ajustar y 9 630 para validar.
- Dataset: 32 035 filas × 14 bandas. La extracción tardó 51 s.

| Banda (Landsat ↔ MODIS) | Ganancia | Desplaz. | Sesgo antes → después | RMSE antes → después | r | Lectura |
|---|---|---|---|---|---|---|
| Azul (1 ↔ 3) | 0,862 | 0,0058 | −0,0051 → −0,0051 | 0,0113 → 0,0115 | 0,84 | ya concuerda |
| Verde (2 ↔ 4) | 0,894 | −0,0040 | 0,0057 → −0,0063 | 0,0139 → 0,0141 | 0,83 | ya concuerda |
| Rojo (3 ↔ 1) | 1,001 | −0,0065 | 0,0016 → −0,0049 | 0,0142 → 0,0150 | 0,90 | ya concuerda |
| NIR (4 ↔ 2) | 0,750 | 0,0354 | 0,0305 → −0,0064 | 0,0447 → 0,0309 | 0,84 | ajustada |
| SWIR 1 (5 ↔ 6) | 0,975 | −0,0364 | 0,0304 → −0,0125 | 0,0451 → 0,0356 | 0,88 | ajustada |
| SWIR 2 (7 ↔ 7) | 1,001 | −0,0091 | 0,0032 → −0,0058 | 0,0240 → 0,0245 | 0,92 | ya concuerda |

**Lectura**
1. Con imágenes sin nubes los dos satélites concuerdan en las seis bandas (r de 0,83 a 0,92).
2. El ajuste reduce el RMSE del NIR un 31 % y el de SWIR 1 un 21 %. En las otras cuatro no mejora y no se aplica.
3. Decidir con las celdas de validación si una banda se ajusta hace algo optimistas esas dos mejoras.
4. Es una sola fecha de Landsat: los coeficientes no deben extrapolarse a otros periodos.
5. No se ha medido si juntar las bandas mejora la estimación de la irradiancia: faltan mediciones reales.

### 5.0.1 Origen alternativo: los dos CSV del TFM

Lo que sigue usa el origen «dos datasets» en modo promedio. Se conserva como contraste.

### 5.1 Ajuste por banda (celdas de validación)

| Banda (Landsat ↔ MODIS) | Ganancia | Desplaz. | Sesgo antes → después | RMSE antes → después | R² después | r |
|---|---|---|---|---|---|---|
| Azul (1 ↔ 3) | 0,007 | 0,0936 | 0,2501 → 0,0013 | 0,2537 → 0,0128 | −0,02 | −0,13 |
| Verde (2 ↔ 4) | −0,055 | 0,0995 | 0,2678 → 0,0009 | 0,2710 → 0,0114 | 0,04 | −0,22 |
| Rojo (3 ↔ 1) | −0,065 | 0,0757 | 0,2805 → 0,0009 | 0,2834 → 0,0081 | 0,07 | −0,29 |
| NIR (4 ↔ 2) | 0,470 | 0,0783 | 0,1688 → 0,0061 | 0,1771 → 0,0526 | 0,09 | 0,32 |
| SWIR 1 (5 ↔ 6) | 0,349 | 0,0252 | 0,1913 → 0,0065 | 0,1944 → 0,0344 | 0,07 | 0,35 |
| SWIR 2 (7 ↔ 7) | 0,152 | 0,0223 | 0,1486 → 0,0031 | 0,1498 → 0,0163 | 0,02 | 0,28 |

**Lectura**
1. El ajuste elimina casi todo el sesgo y baja el RMSE entre 70 % y 97 %.
2. **Ese descenso no prueba que los satélites concuerden.** El R² después del ajuste es casi 0: la recta predice poco
   más que la media de Landsat. Las seis bandas quedan como «revisar».
3. La reflectancia de `modis_model.csv` es alta en el visible (media de 0,33 a 0,34, frente a 0,05 a 0,10 en Landsat).
   **Se comprobó que son nubes**: el azul medio es 0,343 y el NDVI 0,16, frente a 0,020 y 0,81 en observaciones
   despejadas de MOD09A1. El filtro de la app sí las descarta (queda un 0,09 % con azul > 0,1).
4. Con MODIS limpio (MOD09A1 2018–2019, 47 fechas) pasan a ser fiables 4 de las 6 bandas. Conviene no usar
   `modis_model.csv` para conclusiones del TFM.

### 5.2 ¿Mejora la estimación de la irradiancia?

Se usó la validación del sprint 9 (SVR rbf, C = 10, gamma = 0,6158, k = 5, semilla 2025) en las 424 estaciones comunes.
RMSE:

| Esquema | MODIS (6 bandas) | Landsat (6 bandas) | Landsat (7, con térmica) | **Armonizado (promedio)** | p por bloques vs. Landsat 6 | p por bloques vs. Landsat 7 |
|---|---|---|---|---|---|---|
| aleatoria | 9,10 | 6,72 | 6,63 | **6,11** | 0,0017 | 0,059 |
| bloques 20 km | 9,75 | 7,21 | 7,05 | **6,59** | 0,0025 | 0,15 |
| bloques 40 km | 10,12 | 7,47 | 7,34 | **6,84** | < 0,0001 | 0,039 |
| bloques 179 km (rango) | 11,55 | 9,55 | 9,35 | **9,13** | 0,0027 | 0,18 |

**Lectura**
1. Con las mismas 6 bandas, el armonizado tiene menor error que Landsat en todos los esquemas y en las 4 semillas
   probadas (p por bloques ≤ 0,022).
2. Frente a Landsat **con la banda térmica**, el RMSE también es menor, pero la diferencia **casi nunca es
   significativa** con la prueba por bloques (1 de 16 comparaciones).
3. Control: con las filas de MODIS barajadas entre estaciones la mejora desaparece (9,76 en el esquema más exigente).
   Por tanto viene de MODIS y no del suavizado al promediar.
4. Con **todas** las celdas la ventaja se pierde. En una validación aleatoria, las 21 estaciones rellenadas solo con
   MODIS tienen un RMSE cercano a 16, frente a 7 en las comunes. Al incluir las 10 que solo ve Landsat, el promedio ya
   no mejora a Landsat (p por bloques ≥ 0,35). De ahí que por omisión se usen solo las coincidentes.

Cautela: el modo promedio con celdas coincidentes se eligió con estos mismos datos, así que la mejora puede ser algo optimista. No hay
corrección por comparaciones múltiples.

## 6. Impacto en el código

- Nuevo paquete `app/harmonize/`:
  - `images.py`: selección de escenas, agregación por celda y unión con las estaciones;
  - `core.py`: sensores, unidades, malla común, ajuste, validación y unión;
  - `job.py`: origen de los datos, registro del resultado y archivos.
- `app/blueprints/harmonize.py`: página, `/status`, `/run`, `/resultados/<id>` y sus dos CSV.
- `app/jobs/tasks.py · task_harmonize`. Usa el `job_runner` común.
- `app/templates/harmonize/armonizacion.html` y `app/static/js/page_armonizacion.js`.
- `app/blueprints/__init__.py` y `base.html`: menú «Armonización».
- `app/validation/job.py · source_name`: el dataset armonizado aparece como «armonizado» y no como «landsat».
- `tests/test_harmonize.py` (23) y `tests/test_e2e_harmonize.py` (4).

## 7. Plan de pruebas

**Unitarias con verdad conocida** (Landsat a 100 m y MODIS a 500 m simulados)
- Detección del satélite, pares de bandas y unidades.
- Agregación de 25 puntos finos por celda y descarte por cobertura.
- Recupera la ganancia y el desplazamiento conocidos y elimina el sesgo.
- Alterar las celdas reservadas no cambia el ajuste.
- La reserva toma bloques enteros.
- Modos de unión, relleno, objetivo en cualquiera de los dos y errores explicados.

- Modo conjunto: 14 bandas, las que no tienen homóloga sin tocar y las no fiables con su dato original.

**Imágenes simuladas** (GeoTIFF en las proyecciones y unidades de cada producto)
- Ninguna nube se cuela; recupera ganancia y desplazamiento; los 30 m se promedian dentro de la celda.
- Trabajo completo sin ningún dataset en el proyecto, y con estaciones hasta entrenar un SVR.
- Fechas, satélites, celda, shape u objetivo no válidos; periodo sin escenas; aviso de fechas sin solape.

**Con los datos reales del TFM**
- 424 celdas comunes, sesgo reducido y todas las bandas marcadas para revisar.

**Rutas**
- Validación de parámetros; trabajo completo hasta entrenar un SVR; un trabajo fallido no cambia el proyecto; marca de
  sintético; otro proyecto da 404; solo administradores.

**Navegador**: formulario, unión de las imágenes, descarga, objetivo y paso a Preparación. Capturas en
`docs/capturas_sprint10/`, hechas con las imágenes reales de 5.0 e irradiancia sintética.

## 8. Tareas

1. Respaldo `AppLandsatCRISPDM_respaldo_sprint9`. **Hecho.**
2. `core.py` y prueba con los datos reales. **Hecho.**
3. Trabajo, rutas, página y JS. **Hecho.**
4. Extracción desde las imágenes y modo conjunto. **Hecho.**
5. Pruebas y capturas. **Hecho.** Resultado del 15/12/2026:
   - suite: 441 pasan y 9 se omiten (8 de PostgreSQL y 1 por falta de `fontTools`);
   - navegador: 88 pasan y 6 se omiten (PostgreSQL);
   - **sin ejecutar**: 14 pruebas de PostgreSQL de los sprints 7 y 8 (8 de la suite y 6 de navegador), porque
     `PG_TEST_*` no estaba configurado, y las de aceptación (`-m acceptance`). Este sprint no cambia ese código;
   - página y trabajo comprobados también, con las imágenes reales, sobre una copia de la instancia.
6. Documentación y zip. **Hecho.**

Límites del método:
- la regresión supone que el error está solo en la referencia: si el otro satélite tiene ruido, la ganancia sale
  atenuada;
- sin BRDF ni emparejamiento por fecha, parte de la diferencia entre satélites no es radiométrica;
- las bandas homólogas no tienen exactamente la misma anchura espectral.

## 9. Siguientes pasos sugeridos

- Descargar más escenas de Landsat del mismo periodo que MODIS para cubrir más celdas.
- Emparejar por fecha cercana antes de promediar.
- Añadir Landsat 8-9 y Sentinel-2 como imágenes, con su filtro de nubes.
- Repetir con irradiancia medida.
