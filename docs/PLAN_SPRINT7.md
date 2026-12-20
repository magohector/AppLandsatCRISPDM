# PLAN · Sprint 7: composición del conjunto de imágenes, preprocesamiento y reflectancia en PostgreSQL (módulo 2 del TFM)

Este sprint corresponde al punto 2 del plan del TFM: «Crear otro módulo para que se aplique el preprocesamiento del
artículo *Landsat and MODIS satellite image processing for solar irradiance estimation in the department of
Nariño-Colombia*, crear una base de datos por nombre de satélite (Landsat, MODIS) con una tabla de reflectancia,
utilizar PostgreSQL». Trabaja sobre las escenas que descarga el módulo 1 (sprint 6).

El artículo es Cabrera, Champutiz, Calderón y Pantoja, STSIVA 2016, DOI 10.1109/STSIVA.2016.7743306.

## 0. Alcance pedido por Héctor (14/12/2026)

Héctor pidió que se vea que se aplica **un algoritmo para componer el conjunto de imágenes** y su preprocesamiento.
La referencia es la **Figura 1** del artículo (*Block diagram of the proposed methodology*), solo en la parte
**Processing and Data Cleaning**. Solo se incluyen datos satelitales: la irradiancia (VAISALA/3TIER) y los modelos de
regresión quedan fuera.

Este sprint no tuvo acceso directo al PDF. Héctor se lo envió a otra sesión, y de ahí vienen los fragmentos que se
citan abajo. Conviene cotejarlos con el texto original.

Rama satelital de la Figura 1, tal como se implementa:

| Paso del artículo | Implementación |
|---|---|
| Conjunto de imágenes que cubre el área (Fig. 3a) | `group_scenes` agrupa por satélite y periodo (automático: Landsat por mes, porque las órbitas 009 y 010 pasan en días distintos; MODIS por fecha). `compose_set` forma un **mosaico**: recorre las escenas de menos a más nubosidad y cada píxel toma el primer valor válido. |
| *Reproject to EPSG:3857* («performed using GDAL») | `warp_to_grid`: `rasterio.warp.reproject` (GDAL) a una malla uniforme de **450 m** (`RF_GRID_M`), con vecino más cercano, como `gdalwarp`. |
| *Clipper* (recorte a Nariño, Fig. 3b) | Máscara con el shape activo del proyecto. |
| *Convert to DN* | Landsat C2 L2: DN → reflectancia (× 0,0000275 − 0,2); banda 6 → temperatura (× 0,00341802 + 149). MODIS: DN sin escalar (× 10 000), como `modis_model.csv` (decisión de Héctor). |
| *Apply filter* | Landsat: **ACCA** (primera pasada, 8 filtros de umbral secuenciales) clasifica en no nube, **ambiguo**, **nube caliente** y **nube fría**. MODIS: banderas **MODIS Cloud Mask** de MOD09 (nublado con cirro = fría; nublado sin cirro = caliente; mixto, sombra o nube interna = ambiguo). |
| *Remove data null* | Se quitan el relleno, lo que no tiene cobertura y los píxeles con alguna banda inválida. |
| Bases de datos | Dos bases PostgreSQL, una por fuente: `landsat` y `modis`. Guardan la reflectancia de los puntos de la malla uniforme, sus coordenadas y la fecha. |
| Tabla 1 | Por fuente y por conjunto: imágenes procesadas, datos totales, nubes calientes, nubes frías, ambiguos, nulos y datos válidos. |

**Adaptaciones, por diferencias de producto:**

- **Landsat:** el artículo aplica ACCA sobre DN de Landsat 7 L1, convertidos a reflectancia y temperatura de brillo
  en el techo de la atmósfera. El módulo 1 descarga Landsat 7 Colección 2 L2. Por eso los mismos umbrales se aplican
  sobre la reflectancia de superficie y la temperatura de superficie. Esto puede variar algo los conteos de nubes.
  `qa_pixel` solo se usa para el relleno.
- **MODIS:** el artículo usa MOD09GA (diario) y el módulo 1 descarga MOD09A1 (compuesto de 8 días). Las banderas de
  estado son las mismas (bits 0–1 nube, 2 sombra, 8–9 cirro, 10 nube interna). MOD09 no trae banda térmica. Por eso
  la separación entre nube caliente y fría usa la bandera de cirro, que marca nube alta y fría. Es una aproximación y
  hay que confirmarla.
- Si se quiere MOD09GA exacto, se puede agregar al catálogo del módulo 1 (`modis-09GA-061` en Planetary Computer).
  Queda como mejora.

## 1. Objetivos

- Mostrar y aplicar el **algoritmo de composición** del conjunto de imágenes y el preprocesamiento de la Figura 1.
- Guardar la reflectancia en **PostgreSQL**, con **una base por satélite**, junto con los conteos de la Tabla 1.
- Ejecutarlo **en segundo plano**, con avance, registro y cancelación.
- Generar las imágenes de cada conjunto, como la Figura 3: (a) las escenas que cubren el área y (b) la imagen recortada
  y filtrada. También un GeoTIFF con las 7 bandas y la clase.

## 2. Alcance

**Incluye:**
- Landsat 7 C2 L2 y MODIS MOD09A1/Q1.
- Periodos de composición: automático, día, mes y año.
- Vista previa de los conjuntos.
- Creación idempotente de las bases.
- Reprocesar reemplaza el conjunto.
- Exportación CSV.

**No incluye:**
- Irradiancia y estaciones.
- Modelos de regresión.
- Sentinel-2.
- Segunda pasada de ACCA.
- Interpolación de huecos.

## 3. Decisiones de diseño

| Decisión | Motivo |
|---|---|
| Mosaico por prioridad de nubosidad | Cada píxel toma el dato válido de la escena más despejada. Las nubes de una escena se rellenan con otra del mismo periodo. |
| Malla de 450 m alineada al shape | La resolución es la del artículo. Los puntos son los centros de las celdas dentro del polígono: unos 159 000 en Nariño. |
| Tablas `conjunto` y `reflectancia` en cada base | `conjunto` guarda la Tabla 1 y las escenas usadas. `reflectancia` guarda los puntos válidos con su fecha y su escena de origen. |
| Reemplazo por conjunto en una transacción | Reprocesar no duplica. Si se cancela, se conserva el conjunto anterior. |
| Credenciales solo en el contexto en memoria | Igual que en el sprint 6. Nunca se guardan en `params_json` ni en SQLite. |
| `reflectance_runner` con 1 hilo | No compite con las descargas ni con kriging. Esto importa en este equipo, que tiene poca RAM libre. |

## 4. Historias de usuario y criterios de aceptación

**HU-7.1 — Configurar PostgreSQL.**
- Sin `PG_USER`, la página lo indica.
- «Crear bases y tablas» funciona aunque se repita.
- Si una base no existe, se avisa sin mostrar errores técnicos.

**HU-7.2 — Componer y preprocesar.**
- Se exige un shape activo.
- «Ver conjuntos» muestra cómo se agrupan las escenas y en qué orden.
- El trabajo registra los conteos de cada escena y del compuesto.
- Una escena con error no detiene las demás.

**HU-7.3 — Ver la metodología y los resultados.**
- La página muestra el diagrama de la rama satelital de la Figura 1.
- Muestra la Tabla 1 por fuente.
- Por cada conjunto muestra las imágenes (a) y (b), las escenas, los conteos, la cobertura y los puntos válidos.

**HU-7.4 — Exportar.** CSV `x, y, band1…band7, n_datos` promediado por punto, con filtro de fechas.

## 5. Requisitos no funcionales

- **Seguridad:** `admin_required` y CSRF. Los nombres de base y de conjunto se validan, y el SQL usa parámetros.
  Las imágenes se sirven solo desde la carpeta del conjunto.
- **Rendimiento:** una escena Landsat real (unos 420 MB) se reproyecta, recorta y filtra en unos 4 s. La malla de
  Nariño tiene 544 × 579 celdas.
- **Memoria:** se procesa una escena a la vez. Los arreglos de la malla ocupan unos 20 MB por escena.

## 6. Modelo de datos (en cada base: `landsat` y `modis`)

```
conjunto(id, proyecto_id, nombre, producto, fecha_inicio, fecha_fin, escenas JSONB, resolucion_m,
         imagenes, datos_totales, nubes_calientes, nubes_frias, ambiguos, validos, nulos,
         puntos_malla, puntos_validos, cobertura_pct, validos_pct, creado)   UNIQUE(proyecto_id, nombre)
reflectancia(id, conjunto_id → conjunto ON DELETE CASCADE, proyecto_id, punto_id, x_3857, y_3857, lon, lat,
             fecha, escena, band1..band7)                                    UNIQUE(conjunto_id, punto_id)
vistas: reflectancia_mensual, reflectancia_anual
```

Archivos por conjunto, en `instance/projects/<id>/reflectance/<conjunto>/`: `escenas.png`, `compuesto.png` y
`compuesto.tif`.

## 7. Impacto en el código

**Nuevos:**
- `app/reflectance/`: `preprocess.py`, `quicklook.py`, `pgstore.py`, `job.py`
- `app/blueprints/reflectance.py`
- `app/templates/reflectance/reflectancia.html`
- `app/static/js/page_reflectancia.js`
- `tests/test_reflectance.py`, `tests/test_e2e_reflectance.py`

**Modificados:**
- `app/config.py` (`PG_*`, `RF_GRID_M`)
- `app/jobs/runner.py`, `app/extensions.py`, `app/jobs/tasks.py`
- `app/blueprints/__init__.py`, `app/templates/base.html`
- `requirements.txt` (`psycopg[binary]`), `.env.example`, `README.md`

## 8. Riesgos

| Riesgo | Mitigación |
|---|---|
| Diferencias con el texto original del artículo | Las adaptaciones están documentadas en §0. Los umbrales están en `ACCA`, en `preprocess.py`. |
| Separación caliente/fría en MODIS aproximada | Está documentada. Opción futura: usar MOD09GA, o la temperatura de MOD11. |
| Poca RAM en el servidor (0,4 GB libres el 14/12) | Un hilo y una escena a la vez. Las descargas grandes se hacen en el módulo 1. |
| El usuario de PostgreSQL no tiene CREATEDB | Mensaje claro. Las bases se pueden crear a mano. |

## 9. Plan de pruebas

- **Unitarias** (`tests/test_reflectance.py`, 20 pruebas):
  - escalas;
  - los 8 filtros de ACCA con píxeles conocidos;
  - banderas de MODIS;
  - malla alineada y recortada;
  - reproyección y recorte;
  - conteos de la Tabla 1;
  - agrupación y prioridad;
  - mosaico que rellena con la segunda órbita;
  - PNG y GeoTIFF;
  - con PostgreSQL de pruebas: trabajo completo (dos conjuntos, Tabla 1, imágenes, vistas, CSV, reemplazo sin
    duplicar), shape obligatorio, escenas ajenas y error de conexión.
- **E2E** (`tests/test_e2e_reflectance.py`, 3 pruebas):
  - diagrama, creación de bases y vista previa de conjuntos;
  - procesamiento, Tabla 1 y figuras (a)/(b);
  - CSV.
  - `RF_E2E_DATA` usa escenas reales. `CAPTURAS=1` guarda las capturas.
- **Real:** LE07 009/060 del 14/10/2002 sobre el shape de Nariño en malla de 450 m:
  - 14 711 datos y 12 782 válidos;
  - 68 nubes calientes, 423 nubes frías, 326 ambiguos y 1112 nulos;
  - 4 s de proceso.

## 10. Tareas ordenadas

1. Respaldo `AppLandsatCRISPDM_respaldo_sprint6`. ✔
2. Driver `psycopg[binary]` y variables `PG_*`. ✔
3. Preprocesamiento según la Figura 1: malla, reproyección, recorte, conversión, ACCA o Cloud Mask, nulos. ✔
4. Algoritmo de composición e imágenes del conjunto. ✔
5. PostgreSQL: `conjunto`, `reflectancia` y vistas. ✔
6. Trabajo, rutas, página con diagrama, Tabla 1 y figuras. ✔
7. Pruebas unitarias. ✔
8. **Hecho (14/12/2026):** 20 pruebas unitarias/PG + 3 e2e con escenas reales (capturas en `docs/capturas_sprint7/`), y zip. Prueba real del mosaico sobre Nariño (malla 450 m, 158 976 puntos):
   - Landsat 7, oct-2002, escenas 009/060 y 009/059: Tabla 1 = 2 imágenes, 53 019 datos, 204 nubes calientes, 1 623 frías, 1 205 ambiguos, 2 488 nulos, 47 499 válidos; compuesto con 41 195 puntos válidos (cobertura 28,9 %, la órbita 009 cubre solo el oriente).
   - MODIS MOD09A1/MYD09A1 h10v08, jul-2020 (3 escenas): 41 440 válidos de 476 928 datos; compuesto con 36 860 puntos válidos (cobertura 100 %, 23,2 % sin nube).
   Quedaron detenidas porque el equipo se quedó sin memoria.
9. **Pendiente:** cotejar §0 con el PDF del artículo y configurar el `.env` real (servidor 5432).

## 11. Definición de terminado

- Suite sin regresiones. Pruebas del sprint en verde, incluidas las de PostgreSQL y las e2e.
- La página muestra la metodología, compone, procesa en segundo plano, presenta la Tabla 1 y las figuras, y exporta.
- Las credenciales no aparecen en la base de la app, en los registros ni en `params_json`.
- README actualizado, `.env.example` actualizado y zip del sprint.
