# Arquitectura del sprint 11

## Catálogo de satélites

- Tablas nuevas `sat_provider`, `sat_product` y `sat_satellite` (`app/models.py`). Se crean y se llenan en el primer
  arranque con `SEED` de `app/satellite/catalog.py`. Si ya tienen datos no se tocan: lo que se borra no vuelve solo.
- **Restaurar base por defecto** agrega lo que falte y respeta lo editado.
- Rutas en `blueprints/satellite.py`: `GET /catalogo`, `POST /catalogo/<nivel>`, `PUT` y `DELETE /catalogo/<nivel>/<id>`
  y `POST /catalogo/restaurar`. Los niveles son `provider`, `product` y `satellite`.
- Las URL deben ser `https` y de un dominio público. Un proveedor con credenciales solo admite su servidor oficial, para
  que un token no salga hacia otro sitio.
- La búsqueda envía la plataforma en mayúsculas y minúsculas, porque los catálogos STAC mezclan ambas.

## Paginación

`blueprints/_common.py` reúne `page_arg`, `paginate`, `slice_page` y `jobs_state`. Cada respuesta trae un `meta` con
`page`, `pages`, `total`, `first` y `last`, que dibuja `renderPager` (`static/js/common.js`). `/status` de Satélite ya no
incluye las escenas: se piden a `/escenas?satellite=&page=`.

## Ayudas

`static/js/help.js` tiene un texto por identificador de campo y pone el icono junto a la etiqueta. Las propiedades del
pipeline usan la clave `pl.<nodo>.<propiedad>`. Lo exige `tests/test_help.py`.

## Irradiancia desde CSV

`app/distributed/csv_input.py` detecta separador, columnas y coordenadas (EPSG:4326 o 3857). Exige 10 estaciones y valores
no negativos. Cada estación pasa a la celda que la contiene; si varias comparten celda, se promedian. Las que quedan
fuera de la reflectancia se descartan y se informan. El dataset R3 lleva `IRRADIANCIA_CSV` en su nombre.

## Nodo Validación

- Es una rama lateral (`SIDE_KEYS` en `services/pipeline_graph.py`): no interrumpe la cadena hacia Kriging.
- Entradas: `modelo` (de KSVR, Búsqueda o Evaluación) y `dataset` (de Fuente de datos). Faltar una es un error de
  compilación.
- Al ejecutarse valida el modelo con sus hiperparámetros y variables, por partición aleatoria y por bloques espaciales.
  Crea un trabajo de validación que también se abre en la página **Validación**.
- Solo regresión.
