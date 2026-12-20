# ARQUITECTURA SPRINT 7: composición, preprocesamiento y reflectancia en PostgreSQL (módulo 2)

## 0. Reglas y hallazgos

### 0.1 Reglas
- La entrada son las escenas `satellite_scene` del módulo 1. El módulo 2 no descarga nada.
- Sigue la rama satelital de la Figura 1 del artículo: conjunto de imágenes → *Reproject to EPSG:3857* → *Clipper* →
  *Convert to DN* → *Apply filter* → *Remove data null* → PostgreSQL. No incluye irradiancia ni regresión.
- Hay una base PostgreSQL por satélite (`PG_DB_LANDSAT`, `PG_DB_MODIS`). La conexión se toma solo de `.env`
  (`PG_*`), y las credenciales van solo en el `ctx` en memoria del trabajo.
- Las adaptaciones de producto (Landsat C2 L2 frente a L1; MOD09A1 frente a MOD09GA) están en `PLAN_SPRINT7.md` §0.

### 0.2 Hallazgos verificados en vivo (14/12/2026)

**Malla de 450 m sobre el shape de Nariño (proyecto 4):** 544 × 579 celdas, de las cuales 158 976 quedan dentro del
polígono.

**Landsat 7, octubre de 2002.** Hay 3 escenas que cubren Nariño, todas de la órbita 009 del 14/10:

| Escena | Nubes |
|---|---|
| filas 058 | 29 % |
| filas 059 | 10 % |
| filas 060 | 2 % |

Resultado de la escena 009/060 con ACCA:

| Métrica | Valor |
|---|---|
| Datos | 14 711 |
| Válidos | 12 782 |
| Nubes calientes | 68 |
| Nubes frías | 423 |
| Ambiguos | 326 |
| Nulos | 1112 |
| Tiempo | 4 s |

La prueba del mosaico completo se detuvo porque el sistema se quedó sin memoria (0,4 GB libres de 7,7 GB). Queda
pendiente repetirla.

**MODIS MOD09A1 h10v08:** una sola tesela cubre todo Nariño. El conjunto MODIS de un periodo se forma con varias
fechas.

**Pruebas de servidor:** usan un PostgreSQL 18 desechable en el puerto 55432. Los servidores reales (5432 y 5433) no
se tocaron.

## 1. Preprocesamiento (`app/reflectance/preprocess.py`)

```
make_grid(poly_3857, res=450) -> Grid(transform, width, height, res, inside)   # alineada a múltiplos de res
warp_to_grid(path, grid)      -> reproject (GDAL, nearest) a EPSG:3857 + máscara del polígono (Clipper)
convert(sat, col, dn)         -> Landsat SR/ST · MODIS sin escalar; fuera de rango = NaN
acca_classes(b2..b6)          -> ACCA pasada 1:
    F1 b3>0.08  F2 NDSI<0.7  F3 b6<300K           (si falla: no nube)
    F4 (1-b5)b6<225  F5 b4/b3<2  F6 b4/b2<2.16248  F7 b4/b5>1   (si falla: AMBIGUO)
    F8 (1-b5)b6>210 -> NUBE CALIENTE, si no NUBE FRÍA
modis_classes(state)          -> nublado+cirro≥2: FRÍA · nublado: CALIENTE · mixto/sombra/interna: AMBIGUO
process_scene(recipe, assets, grid) -> bands 7×H×W, cls, covered, counts (Tabla 1)
group_scenes(scenes, period)  -> {nombre: escenas ordenadas por nubosidad}; nombre = <sat>_<periodo>[_09q1]
compose_set(processed, grid)  -> mosaico por prioridad: bands, cls, source (escena de origen), first_cover,
                                 totals (suma de la Tabla 1), composite (puntos válidos, cobertura)
```

Clases: `0` nulo, `1` válido, `2` nube caliente, `3` nube fría, `4` ambiguo.

## 2. Imágenes (`app/reflectance/quicklook.py`)

- `escenas.png`: un color por escena, según la primera que cubre cada celda, con el contorno del shape. Corresponde a
  la Fig. 3a.
- `compuesto.png`: color real estirado al 2–98 % en las celdas válidas. Naranja = nube caliente, cian = nube fría,
  amarillo = ambiguo, gris = nulo. Corresponde a la Fig. 3b.
- `compuesto.tif`: float32 con 8 bandas (band1..band7 y clase), en EPSG:3857 y con compresión deflate.

## 3. Almacenamiento (`app/reflectance/pgstore.py`)

- `ensure_databases`:
  1. `CREATE DATABASE … TEMPLATE template0` si la base falta, con AUTOCOMMIT contra `PG_ADMIN_DB`.
  2. Crea las tablas `conjunto` y `reflectancia` (con FK `ON DELETE CASCADE`), el índice, el comentario y las
     vistas.
- `save_set`: en una transacción ejecuta `DELETE conjunto` (las filas se borran en cascada) e `INSERT conjunto …
  RETURNING id`. Después inserta las filas en lotes de 5000 y revisa la cancelación entre lotes; si se cancela, se
  hace rollback.
- `status`: lista `pg_database` y devuelve, por satélite: `exists`, `ready`, conjuntos, filas, periodo y la Tabla 1
  acumulada.
- `list_sets`: conjuntos del proyecto en ambas bases.
- `export_mean`: promedio por punto en el periodo.

## 4. Trabajo (`app/reflectance/job.py` y `task_reflectance`)

```
polígono del shape activo -> make_grid(RF_GRID_M) -> centros, lon/lat
group_scenes(escenas elegidas, periodo) -> ensure_databases(satélites presentes)
por conjunto:
   por escena (orden de prioridad): cancel? -> progress -> process_scene -> log con los conteos de la Tabla 1
   compose_set -> escenas.png, compuesto.png, compuesto.tif
   save_set(meta = Tabla 1 + compuesto + escenas, filas = celdas válidas con fecha y escena de origen)
```

Se ejecuta en `reflectance_runner` (hilos, 1 trabajador). Una escena con error se registra y el conjunto sigue con
las demás.

## 5. API (`/projects/<pid>/reflectancia`, todas con `admin_required`)

| Ruta | Descripción |
|---|---|
| `GET ""` | Página. |
| `POST /plan` | `{scene_ids, period}` → conjuntos y orden de las escenas. No procesa nada. |
| `POST /run` | Valida PG, shape y escenas (procesables y del proyecto). Crea el `Job` con `params_json = {scene_ids, period, res_m}` y responde 202. |
| `POST /init-db` | Crea las bases. |
| `GET /status` | `scenes` (con el conjunto al que pertenece cada una), `sets`, `jobs`, `pg` y `running`. |
| `GET /conjuntos/<nombre>/<escenas.png\|compuesto.png\|compuesto.tif>` | Nombre validado con una expresión regular y lista cerrada de archivos. |
| `GET /export.csv?satellite&date_from&date_to` | CSV del promedio por punto. |

La cancelación usa la ruta existente `/api/jobs/<id>/cancel`.

## 6. Interfaz

Menú «Reflectancia». La página tiene estas tarjetas:

1. **Metodología:** bloques de la Figura 1 (rama satelital) y detalle de los filtros y las adaptaciones.
2. **PostgreSQL y Tabla 1:** estado por base y tabla de datos procesados por fuente.
3. **Nuevo preprocesamiento:** periodo, selección, «Ver conjuntos» y «Procesar».
4. **Trabajos.**
5. **Conjuntos procesados:** (a) y (b), escenas con su color, Tabla 1 del conjunto, puntos válidos y cobertura.
6. **Exportar.**

## 7. Configuración

```
PG_HOST=localhost
PG_PORT=5432
PG_USER=
PG_PASSWORD=
PG_ADMIN_DB=postgres
PG_DB_LANDSAT=landsat
PG_DB_MODIS=modis
RF_GRID_M=450
```

## 8. Diagramas

```mermaid
flowchart LR
  S[Escenas del módulo 1] --> G[1. Conjunto de imágenes: agrupar por periodo y ordenar por nubes]
  G --> R[2. Reproject EPSG:3857, malla 450 m] --> C[3. Clipper: shape Nariño] --> D[4. Convert to DN]
  D --> F[5. Apply filter: ACCA o MODIS Cloud Mask] --> N[6. Remove data null] --> M[Mosaico por prioridad]
  M --> Q[escenas.png / compuesto.png / compuesto.tif]
  M --> L[(BD landsat: conjunto + reflectancia)]
  M --> O[(BD modis: conjunto + reflectancia)]
```
