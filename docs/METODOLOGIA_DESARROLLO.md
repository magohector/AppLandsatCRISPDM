# Metodología aplicada en el desarrollo de AppLandsatCRISPDM

15 de diciembre de 2026 · Héctor Mora

## 1. Introducción

AppLandsatCRISPDM se desarrolló en diez sprints incrementales, guiados por CRISP-DM y verificados con pruebas automáticas en cada entrega. La aplicación es una plataforma web en Flask que recorre las seis fases de CRISP-DM para estimar la irradiancia solar superficial en el departamento de Nariño a partir de imágenes satelitales Landsat y MODIS.

Este documento narra cómo se trabajó: cómo se definía cada sprint, cómo se elegían los métodos, cómo se verificaban los resultados y qué se entregaba. Cubre los sprints 1 a 10. Los sprints 6 a 10 se reconstruyen a partir de los registros de trabajo del 14 y 15 de diciembre de 2026; los sprints 1 a 5, a partir de los capítulos del TFM sobre la arquitectura y la aplicación, fechados el 7 de diciembre de 2026.

El código y la documentación de cada sprint están en `C:\CESMAG\2026B\Investigación\TFM-Luis\ConferenciUDENAR\AppLandsatCRISPDM`, con los planes en la carpeta `docs`.

## 2. Marco metodológico: CRISP-DM y desarrollo incremental por sprints

El desarrollo combinó dos marcos: CRISP-DM organiza el producto y los sprints organizan el trabajo. CRISP-DM (Chapman et al., 2000) define las seis fases que la aplicación ofrece al usuario: entendimiento del negocio, entendimiento de los datos, preparación, modelado, evaluación y despliegue. Cada funcionalidad nueva se ubicó en una de esas fases o en la cadena de datos que las alimenta.

El trabajo se organizó en sprints cortos, cada uno con un objetivo funcional cerrado y una entrega utilizable. Un sprint no empezaba hasta que el anterior quedaba cerrado con sus pruebas, su documentación y su paquete de entrega. Cuando un sprint quedaba incompleto, como ocurrió con el sprint 7 al agotarse la memoria del equipo, primero se cerraba y después se iniciaba el siguiente.

Los sprints 1 a 5 construyeron la plataforma base. Su arquitectura se derivó de dos fuentes: la revisión sistemática de la literatura, cuyas preguntas RQ1 a RQ6 se tradujeron en decisiones y componentes, y los cuadernos `Regressor.ipynb` y `Clasifier.ipynb`, que contenían la implementación experimental de los kernels, los modelos KSVR y KSVC, el kriging y la exportación de mapas. Los sprints 6 a 10 extendieron la plataforma hacia atrás, a la obtención y el procesamiento de las imágenes, y hacia adelante, a la validación del modelado y la armonización de fuentes.

## 3. Organización del trabajo y orquestación con asistentes de IA

El investigador definió qué construir y tomó las decisiones de método; la implementación la realizaron sesiones de Claude Code que trabajaban directamente sobre la carpeta del proyecto en su computador. La comunicación siguió un esquema de tres niveles:

1. **Investigador.** Formulaba cada pedido en lenguaje natural desde el chat del proyecto, adjuntaba los artículos de referencia y aprobaba o corregía las propuestas.
2. **Asistente coordinador.** Recibía el pedido, lo convertía en un encargo completo para la sesión de desarrollo, seguía su avance y le informaba al investigador los resultados, los bloqueos y las preguntas pendientes.
3. **Sesión de desarrollo.** Una sesión de Claude Code en el computador del investigador, con Windows, enlazada al chat mediante el modo de control remoto (`claude remote-control`). Leía y modificaba el código, ejecutaba las pruebas y generaba la documentación y los entregables.

La conexión se estableció el 14 de diciembre de 2026. Requirió instalar Claude Code, añadir su carpeta a la variable PATH e iniciar sesión con la cuenta de suscripción en lugar de una clave de API. Los sprints 6 a 9 se ejecutaron en una sesión llamada «Claude remote-control». Al reiniciarse el equipo el 15 de diciembre se creó una nueva, «Claude-remote-console», que ejecutó el sprint 10. Como cada sesión nueva parte sin memoria, el coordinador le reenvió el encargo completo, con el método ya aprobado y el esquema de entregables de los sprints anteriores.

Este esquema permitió que el investigador pidiera avances desde cualquier lugar («¿Cómo va el sprint 7?») y recibiera un resumen verificado, sin abrir el código. Las decisiones que solo él podía tomar, como aprobar un método o autorizar un permiso en su equipo, volvían siempre a él antes de continuar.

## 4. Definición de cada sprint a partir de los artículos y los pedidos del investigador

Cada sprint nació de una necesidad concreta del investigador, expresada en un pedido breve y, cuando existía, respaldada por un documento académico. El asistente no definió el alcance por su cuenta, salvo en el sprint 9, en el que el investigador le dio libertad expresa.

- **Sprints 1 a 5.** Construyeron la plataforma base que recorre las seis fases de CRISP-DM. Su arquitectura se derivó de las preguntas de investigación RQ1 a RQ6 de la revisión sistemática de literatura y de los cuadernos de referencia del investigador (Regressor.ipynb y Clasifier.ipynb).
- **Sprint 6.** Surgió de una nota del investigador en su calendario, en el evento «Proyecto maestria», que describía dos módulos: el primero para descargar imágenes de Landsat 7, MODIS o Sentinel, con descargas paralelas en segundo plano según los recursos del servidor, y el segundo para su preprocesamiento. El investigador indicó «Empecemos el módulo 1» y pidió «Organizar como si fuera otro sprint».
- **Sprint 7.** Implementó el módulo 2 siguiendo el diagrama de bloques (Figura 1) del artículo de Cabrera, Champutiz, Calderón y Pantoja (2016) sobre procesamiento de imágenes Landsat y MODIS en Nariño. El investigador delimitó el alcance a la etapa de procesamiento y limpieza de datos, sin el cálculo de irradiancia, y solo para Landsat y MODIS.
- **Sprint 8.** Implementó el procesamiento distribuido descrito en el trabajo de fin de máster del investigador (UNIR, 2019), sección 4.1.3, ecuaciones 25 a 30. Pidió hacerlo «orquestado de igual forma a cómo se hizo en los primeros sprints» y con datos sintéticos similares a la variable objetivo de landsat\_model.csv.
- **Sprint 9.** El investigador escribió: «Cuando termines te doy libertad para el siguiente sprint, confío en tus capacidades». La sesión de desarrollo eligió la validación espacial comparada entre Landsat y MODIS y justificó la elección en su plan.
- **Sprint 10.** El investigador pidió «una funcionalidad que permita unir dos dataset provenientes de satelitales diferentes (armonizar). Para producir uno nuevo» y exigió primero «encontrar un método bien documentado» e informárselo «antes de codificar».

Con el pedido definido, la sesión de desarrollo redactaba un plan del sprint (`docs/PLAN_SPRINTn.md`) antes de modificar el código. En los planes revisados de los sprints 8 y 9, ese documento contiene la elección y su justificación, los objetivos, el alcance incluido y excluido, una tabla de decisiones de diseño con su motivo, las historias de usuario con criterios de aceptación, el impacto en el código, el plan de pruebas, las tareas y los siguientes pasos.

## 5. Selección de métodos

La regla general fue que los métodos provinieran de una fuente documentada: los artículos y el trabajo de fin de máster del investigador, su conocimiento práctico o la literatura publicada. Cuando la elección no estaba dada, la decisión volvió al investigador antes de escribir código.

**Fuentes propias del investigador.** El módulo de preprocesamiento (sprint 7) reproduce el flujo de Cabrera et al. (2016). El procesamiento distribuido (sprint 8) aplica las ecuaciones 25 a 30 de su trabajo de fin de máster. Como el repositorio de la UNIR rechazó la descarga automática del documento, el investigador lo subió al chat para que la sesión trabajara sobre el texto original.

**Conocimiento tácito.** En el sprint 8 el investigador aportó un criterio que no estaba en el artículo: «yo para hacer esa funcionalidad colocaba a cada consulta… en un proceso de Postgres separado», y pidió buscar el límite de procesos «acorde a los recursos y configuración de postgres». Aclaró que esto «es complementario a la fragmentación». La sesión lo incorporó abriendo una conexión independiente por partición, verificando que cada una corriera en un proceso distinto del servidor, y añadió un modo automático que mide el tiempo con 1, 2, 3, 4, 6, 8 y 12 procesos y elige el menor número que queda dentro del 5 % del más rápido. Para verificar la exactitud, compara el resultado contra un cálculo de control directo (diferencia menor que 10⁻⁶).

**Elección argumentada por la sesión.** En el sprint 9, con libertad para elegir, la sesión diseñó una comparación controlada entre Landsat y MODIS: el mismo modelo SVR (kernel rbf, C = 10, γ = 0,6158, normalización min-max), los mismos pliegues y validación cruzada de k = 5 con semilla 2025, primero aleatoria y luego por bloques espaciales cuyo tamaño se fijó con el alcance del variograma (178,6 km). La diferencia entre satélites se contrastó con la prueba pareada de Wilcoxon.

**Método aprobado antes de codificar.** En el sprint 10 el coordinador buscó un método publicado para armonizar datos de dos sensores y propuso el de los productos Harmonized Landsat Sentinel-2 de la NASA (Claverie et al., 2018), con tres pasos: (1) llevar ambos sensores a una malla común, (2) ajustar cada banda con una regresión lineal de ganancia y desplazamiento y (3), opcionalmente, corregir el efecto BRDF, validando con píxeles reservados antes y después del ajuste. El investigador respondió «Usa los pasos 1 y 2», y solo entonces comenzó la implementación.

## 6. Verificación, pruebas y control de calidad

Ningún sprint se dio por terminado solo porque el código compilara. La verificación combinó cinco prácticas.

1. **Pruebas automatizadas unitarias y de rutas** con pytest, ejecutadas sobre la suite completa al cierre de cada sprint para detectar regresiones. La suite creció de 185 pruebas al cierre del tercer sprint a 378 en el sprint 6, 425 en el sprint 7 (con 11 omitidas) y 441 en el sprint 10.
2. **Pruebas de extremo a extremo en el navegador** con Playwright, que recorren las pantallas como lo haría un usuario y dejan capturas en `docs/capturas_sprintN/`. En el sprint 10 pasaron 88.
3. **Reproducción de resultados de referencia.** La plataforma debía reproducir los resultados de los cuadernos del investigador. Con landsat\_model.csv (434 muestras, partición 80/20 con semilla 2025, normalización min-max, kernel triangular con γ = 78,476 y C = 7742,64) se obtuvo R² = 0,9154, MAE = 3,45 y RMSE = 5,03, y en clasificación exactitudes de 0,8276, 0,8161 y 0,7011. A esto se sumaron 10 pruebas de aceptación.
4. **Pruebas con datos reales.** Los módulos satelitales se probaron con descargas reales de escenas de Nariño, no solo con datos simulados. Cuando se usaron datos sintéticos, como la irradiancia del sprint 8, quedaron identificados como tales.
5. **Revisión independiente del código.** En los sprints 8 y 9 un subagente revisó el código en modo de solo lectura antes del cierre. En el sprint 9 encontró 11 observaciones: 9 se corrigieron y 2 quedaron documentadas.

Los informes de cierre declararon también lo que no se verificó. En el sprint 10, por ejemplo, se informó que 14 pruebas de PostgreSQL, una que requería la librería fontTools y las pruebas de aceptación no se ejecutaron en esa ronda, y que la mejora en la estimación de irradiancia aún no se había medido. En el sprint 8 quedó registrado que cancelar un trabajo no detiene una consulta SQL que ya está en curso.

## 7. Gestión de los recursos del equipo

El desarrollo se hizo en un computador portátil con procesador Intel Core i3-1305U y 7,7 GB de memoria RAM, de la cual solían quedar libres entre 0,4 y 0,7 GB. Esa limitación influyó en el diseño y en la forma de probar.

- **Descargas satelitales (sprint 6).** El gestor de descargas decide cuántas ejecutar en paralelo según la CPU, la memoria y el disco disponibles. Con unos 0,7 GB libres, el sistema permitió una sola descarga a la vez.
- **Pruebas del sprint 7.** La ejecución se detuvo una vez por agotamiento de memoria y se reanudó. En el sprint 10 la suite se ejecutó con un solo hilo por la misma razón.
- **Procesamiento distribuido (sprint 8).** Como el número óptimo de procesos depende del equipo, se midió empíricamente con 1,9 millones de filas y PostgreSQL 18.4 con su configuración por defecto. Las medianas fueron 3,42 s con 1 proceso, 2,68 s con 2, 1,94 s con 3, 2,23 s con 4, 2,57 s con 6, 2,47 s con 8 y 2,56 s con 12. Con 3 procesos el cálculo fue 1,76 veces más rápido que con 1 y 2,2 veces más rápido que la consulta directa (4,36 s). Aumentar work\_mem a 32 MB aceleró todos los casos, pero 3 procesos siguió siendo lo mejor. Usar tablas UNLOGGED en un esquema temporal bajó la mediana con 3 procesos de 3,19 s a 1,94 s. Con solo 41 000 filas la consulta directa resultó más rápida, y así quedó documentado.
- **Protección de los datos reales.** Las pruebas de base de datos usaron una instancia desechable de PostgreSQL 18 en el puerto 55432; las bases reales de los puertos 5432 y 5433 no se tocaron. La base de la aplicación (`app.db`) se mantuvo sin cambios y se verificó al cierre del sprint 10.

## 8. Entregables y trazabilidad

A partir del sprint 6 cada sprint siguió la misma secuencia de entrega, que deja rastro de qué se hizo y permite volver atrás:

1. **Copia de respaldo previa.** Antes de modificar el código se copiaba la carpeta del proyecto como `AppLandsatCRISPDM_respaldo_sprintN`, con el estado del sprint anterior. Esa copia sirvió en el sprint 7: el primer comprimido incluyó por error código del sprint 8 y se reconstruyó desde el respaldo.
2. **Plan del sprint** (`docs/PLAN_SPRINTn.md`), escrito antes de programar, como describe la sección 4.
3. **Arquitectura del sprint** (`docs/ARQUITECTURA_SPRINTn.md`), con los cambios en las capas de la aplicación. El módulo 1 de descarga satelital (sprint 6) tuvo además un documento propio.
4. **Sección en el README** que explica la nueva funcionalidad y cómo usarla.
5. **Capturas de pantalla** en `docs/capturas_sprintN/`, generadas por las pruebas de navegador.
6. **Archivo comprimido** `AppLandsatCRISPDM_sprintN.zip` con el código entregable, sin el archivo `.env` de credenciales ni el entorno virtual de Python. El del sprint 6, por ejemplo, ocupó 2,3 MB.
7. **Informe de cierre** al investigador en el chat, con los resultados medidos, las pruebas que pasaron, lo que no se pudo verificar y los siguientes pasos.

Para los sprints 1 a 5, la documentación de referencia son los dos capítulos sobre la plataforma guardados en Google Drive (arquitectura y aplicación), que corresponden a la entrega del tercer sprint.

## 9. Recorrido por sprints

| Sprint | Objetivo | Resultado principal |
| --- | --- | --- |
| 1 a 5 | Plataforma base con las seis fases de CRISP-DM | Aplicación web en cinco capas con modelos KSVR y KSVC, kriging y exportación GeoTIFF, KMZ y PNG; reproduce los resultados de los cuadernos (R² = 0,9154) |
| 6 (14 dic.) | Módulo 1: descarga de imágenes satelitales | Página «Satélite» por proyecto; Landsat 7, MODIS y Sentinel-2 desde Planetary Computer sin credenciales; cola de descargas según recursos; 378 pruebas (24 nuevas) y 81 de navegador |
| 7 | Módulo 2: preprocesamiento según Cabrera et al. (2016) | Base PostgreSQL por satélite con tabla de reflectancias; Landsat (oct. 2002): 41 195 puntos válidos que cubren el 28,9 % del departamento; MODIS (jul. 2020): 36 860 puntos en todo Nariño |
| 8 | Procesamiento distribuido del TFM (ec. 25 a 30) | Una conexión y un proceso de PostgreSQL por partición; óptimo medido en 3 procesos (1,94 s, 2,2 veces más rápido que la consulta directa); el conjunto resultante quedó disponible para entrenar el SVR |
| 9 | Validación espacial Landsat frente a MODIS | Con bloques de 179 km, RMSE 9,35 (Landsat) frente a 11,51 (MODIS), R² 0,703 frente a 0,549, p = 0,0002; la validación aleatoria subestima el error en 40,9 % (Landsat) y 28,4 % (MODIS); 424 estaciones comunes |
| 10 (15 dic.) | Armonización de dos satélites, pasos 1 y 2 de HLS | Malla común de 500 m sobre el proyecto: 32 035 celdas y 14 bandas; correlación 0,83 a 0,92 en las seis bandas comunes; el ajuste solo mejoró NIR (error −31 %) y SWIR1 (−21 %); 441 pruebas y 88 de navegador |

En el sprint 10 la corrección de cada banda se conserva solo si reduce el error en las celdas reservadas para validación; en las demás bandas los datos quedan como estaban. Ese criterio aplica el paso de validación antes y después que propone el método HLS.

## 10. Limitaciones y consideraciones

- **Fuentes de esta reconstrucción.** Los sprints 6 a 10 se narran a partir del registro del chat del proyecto y de las sesiones de desarrollo. Los sprints 1 a 5 se describen solo con los dos capítulos de la plataforma guardados en Drive, porque en las conversaciones revisadas no hay registro de ese periodo; los planes `PLAN_SPRINT1` a `PLAN_SPRINT7` no se leyeron para este documento.
- **Recursos limitados.** Las mediciones de rendimiento del sprint 8 valen para el equipo descrito en la sección 7 y la configuración por defecto de PostgreSQL. En otro servidor el número óptimo de procesos puede ser distinto, y por eso la aplicación lo vuelve a medir.
- **Datos sintéticos.** La irradiancia del sprint 8 es sintética, generada para parecerse a la variable objetivo de landsat\_model.csv. Sirve para probar el flujo, no para extraer conclusiones físicas.
- **Validación del sprint 9.** Los hiperparámetros del SVR provienen de una búsqueda hecha con todos los datos; los resultados se comparan en igualdad de condiciones entre satélites, pero esa búsqueda no se repitió dentro de cada pliegue.
- **Armonización del sprint 10.** Hay una sola fecha de Landsat (14 de octubre de 2002), lo que limita la estimación de los coeficientes. La función cubre solo Landsat 4 a 7 y MODIS de 500 m. Las 445 estaciones de modis\_model.csv tienen nubes, y aún no se ha medido si la armonización mejora la estimación de irradiancia.
- **Pendientes técnicos.** Cancelar un trabajo de procesamiento distribuido no detiene una consulta SQL que ya está en curso. La conexión con NASA Earthdata y Copernicus quedó como opción, sin probarse con cuentas reales.

## Referencias

- Cabrera, O., Champutiz, B., Calderón, A. y Pantoja, A. (2016). Landsat and MODIS satellite image processing for solar irradiance estimation in the department of Nariño-Colombia. IEEE.
- Chapman, P., Clinton, J., Kerber, R., Khabaza, T., Reinartz, T., Shearer, C. y Wirth, R. (2000). *CRISP-DM 1.0: Step-by-step data mining guide*. SPSS.
- Claverie, M., Ju, J., Masek, J. G., Dungan, J. L., Vermote, E. F., Roger, J.-C., Skakun, S. V. y Justice, C. (2018). The Harmonized Landsat and Sentinel-2 surface reflectance data set. *Remote Sensing of Environment, 219*, 145–161.
- Mora, H. (2019). *Trabajo de fin de máster*. Universidad Internacional de La Rioja (UNIR).
