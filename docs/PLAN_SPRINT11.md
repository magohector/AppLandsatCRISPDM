# Plan del sprint 11: usabilidad de los módulos, catálogo gestionable y validación en el pipeline

Estado: terminado el 15/12/2026.

| Pedido | Resultado |
|---|---|
| Módulos en un submenú y de primeros | Menú **Módulos** (Satélite, Reflectancia, Distribuido, Armonización) al inicio de la barra |
| Tooltips en los campos | Icono «?» con un texto por campo; una prueba falla si un campo nuevo no lo tiene |
| Paginación en el servidor | Escenas (15 por página), trabajos (8), conjuntos de Reflectancia (3) y corridas de Distribuido |
| Satélite: solicitar el shape | Si el proyecto no tiene área, la página pide el shapefile y la llena |
| Satélite: escenas por satélite | Pestañas por satélite con su cantidad |
| Satélite: listas dependientes, gestionables y más nutridas | Proveedor → producto → satélite; ventana **Gestionar listas**; base de 4 proveedores y 53 productos |
| Reflectancia: escenas por satélite y paginación | Igual que en Satélite; la selección se conserva entre páginas |
| Reflectancia: fechas del CSV | Por defecto, la primera y la última fecha guardadas |
| Distribuido: CSV con la irradiancia | Se carga, se valida y reemplaza a la irradiancia sintética |
| Distribuido: gráfica por corrida | Al elegir una fila cambian las dos gráficas |
| Distribuido: significado de las columnas | Cuadro «Qué significa cada columna» |
| Validación: modelo y dataset como entradas | Nodo **Validación** en el pipeline y las mismas dos entradas en su página |

## Pruebas

| Grupo | Resultado |
|---|---|
| Suite sin navegador, con un PostgreSQL temporal | 479 pasan, 1 omitida |
| Navegador (Chrome) | 101 pasan; capturas en `docs/capturas_sprint11/` |
| Copia de la base real | 4 proyectos abren todas sus páginas; ninguna tabla anterior cambia |

No se ejecutaron las pruebas de aceptación. Cada combinación del catálogo se consultó en vivo, pero no se descargaron
escenas de todos los productos.
