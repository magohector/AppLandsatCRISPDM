# PLAN · Sprint 12: serie 2020-2025, laboratorio de kernels, SVM/MLP y búsqueda de hiperparámetros

**Estado: aprobado el 15/12/2026.** D1 a D8 como se recomendaron, con un cambio: **la serie va de 2020 a 2025**, no de 2014 a
2026. La carga completa se confirmó después del piloto y terminó el 16/12/2026 (§2.6). Las cifras marcadas
como *medido* salen de consultas a Planetary Computer, de las tablas actuales de PostgreSQL y de los 434 puntos de
`landsat_model.csv`.

**Encargo**
1. Cargar en PostgreSQL las escenas Landsat y MODIS disponibles de 2020 a 2025 (el encargo inicial decía 2014 a 2026).
2. Módulo para componer funciones kernel, con las tradicionales y las propuestas, que ayude a comprender las KKT.
3. Modelado: escoger SVM o MLP y configurar sus hiperparámetros más representativos.
4. Búsqueda de hiperparámetros aleatoria, genética o bayesiana.

Restricciones: 1 hilo, memoria acotada (785 MB libres al medir), sin escribir credenciales, sin descarga masiva hasta
confirmar el alcance.

## 1. Decisiones aprobadas

| # | Decisión | Recomendación | Alternativa |
|---|---|---|---|
| D1 | Qué se guarda de cada escena | Metadatos de **todas**; píxeles útiles en la malla de 450 m; **sin conservar los archivos** | Conservar los GeoTIFF: no caben (§2.2) |
| D2 | Nubes por escena en Landsat | Hasta **60 %** (306 escenas); ampliable después a 80 % sin repetir lo hecho | 40 % (136) u 80 % (624) |
| D3 | Sensores Landsat | **7, 8 y 9** | Solo Landsat 7: 89 escenas y casi nada desde 2024 |
| D4 | Producto MODIS | **MOD09A1 y MYD09A1** (8 días, 500 m, 7 bandas) | Añadir MOD09Q1 (250 m, solo 2 bandas) |
| D5 | Qué kernels son «los ya propuestos» | Los seis de regresión de la app: triangle, radial_basic, rquadratic, canberra, truncated e hyperbolic | Los que usted indique |
| D6 | Kernels que no son semidefinidos positivos | **Permitirlos con aviso**, para poder comparar con el TFM | Bloquearlos |
| D7 | Librería de búsqueda | **Optuna** para las tres, con el mismo espacio y presupuesto | Algoritmo genético propio |
| D8 | Validación durante la búsqueda | **Bloques espaciales de 20 km**, 5 pliegues; la aleatoria, opcional | La aleatoria actual por omisión |

## 2. Escenas 2020-2025

### 2.1 Cuántas hay (medido)

Intersección con el shape de Nariño (32 194 km²; 158 976 puntos de 450 m).

| Fuente | Escenas |
|---|---|
| Landsat 7 C2 L2 | 480 |
| Landsat 8 C2 L2 | 779 |
| Landsat 9 C2 L2 | 524 |
| **Landsat, total** | **1 783** (1 066 de nivel T1 y 717 de T2) |
| MOD09A1 + MYD09A1, tesela h10v08 | 504, sin versiones repetidas (2025 trae solo 56 de unas 92) |

De las 1 783, 595 cubren menos del 2 % del área y quedan solo como metadatos. Con las **1 188** restantes:

| Nubes hasta | Escenas (L7 / L8 / L9) | Meses con datos, de 72 | Área despejada esperada* |
|---|---|---|---|
| 40 % | 136 (38 / 57 / 41) | 52 | 25 veces el shape |
| **60 %** | **306 (89 / 128 / 89)** | **70** | **53 veces** |
| 80 % | 624 (165 / 264 / 195) | 72 | 87 veces |
| 100 % | 1 188 (316 / 519 / 353) | 72 | 102 veces |

\* Solape × (1 − nubosidad de la escena). Es una aproximación: las nubes no se reparten por igual.

Se cargan T1 y T2, con el nivel en una columna para poder excluir T2.

### 2.2 Cuánto ocupan

Las bandas necesarias de una escena pesan de 163 a 311 MB en Landsat 7, de 689 a 765 MB en Landsat 8 y unos 83 MB en MODIS
(medido). Guardar los archivos hasta 60 % de nubes serían unos 180 GB de Landsat y 43 GB de MODIS, y hay 81 GB libres: por eso
solo se guardan los puntos. La tabla actual gasta 234 bytes por fila en Landsat y 243 en MODIS; la nueva, menos (§2.6).

### 2.3 Cómo se cargan

1. **Catálogo**: tabla `escena` en cada base con todas las escenas (identificador, fecha, satélite, órbita, nubes, nivel,
   solape, estado). Son unas 2 300 filas.
2. **Píxeles**: de cada escena que pase el filtro se lee solo la ventana del shape, banda por banda, se remuestrea a la
   malla, se quitan nubes y nulos y se guarda. El archivo remoto **no se conserva**. Trabajo con 1 hilo, por escena, en
   una transacción: se puede cancelar y reanudar.
3. **Tabla compacta** `reflectancia_escena` (escena, punto, 7 bandas en precisión simple), particionada por año. Las
   coordenadas van una sola vez en la tabla `punto`. **Cambio al programarlo**: en vez de ampliar las vistas
   actuales, que Distribuido no lee, se crearon `serie_mensual` y `serie_anual`, y Distribuido permite elegir la serie como origen.
4. **Freno de disco**: se detiene si quedan menos de 15 GB libres.

**Tráfico y tiempo**: se midieron con un **piloto de 24 escenas** (4 por sensor Landsat y 12 MODIS). Con esas cifras se
confirmó la carga completa (§2.6).

### 2.4 Puntos de método

- **Landsat 8 y 9 no tienen hoy receta en la app.** Cambian el número de banda (azul es B2, no B1) y el filtro de nubes
  ACCA se diseñó para Landsat 7. Se usará la banda de calidad `QA_PIXEL` (nube, sombra, cirro, nieve) en los tres.
- **Landsat 7** tiene franjas sin datos desde 2003 (SLC-off) y su órbita se desvió desde 2022.
- Entre ETM+ y OLI hay diferencias radiométricas pequeñas. Se guardan los datos **sin ajustar**, con su sensor; el ajuste
  de Roy et al. (2016) sería una opción de consulta, no un cambio de los datos.
- La irradiancia de esos años **no existe** en el proyecto: esta carga amplía las variables de entrada, no el objetivo.

### 2.5 Credenciales

- **Planetary Computer: ninguna.** Sirve Landsat y MODIS sin cuenta.
- **Earthdata: no hace falta** para este alcance. Solo se necesitaría `EARTHDATA_TOKEN` si se quieren completar las fechas
  MODIS que faltan en 2025; lo pondría usted en `.env`.
- **PostgreSQL**: usa los `PG_*` que ya están en `.env`.

### 2.6 Piloto y carga completa (medido)

**Piloto, 15/12/2026.** Las mismas 12 escenas Landsat se leyeron a 30 m y a 120 m. MODIS no depende de esa elección.

| | Landsat a 30 m | Landsat a 120 m | MODIS |
|---|---|---|---|
| Escenas | 12 | 12 | 12 |
| Tráfico | 1 186 MB | 140 MB | 117 MB |
| Tiempo de lectura | 14 min | 2 min 51 s | 2 min 2 s |
| Puntos guardados | 165 872 | 167 689 | 195 711 |

Estimación para todo el periodo: unos 8 GB y 2 h 30 min con Landsat a 120 m, o unos 34 GB y 7 h 15 min a 30 m. **Se eligió
120 m**: la malla final es de 450 m en ambos casos. A cambio, cada punto promedia menos píxeles y se pierde algo de la variación
fina.

**Carga completa, 15/12/2026 23:08 a 16/12/2026 1:52**, con 1 hilo:

| | Landsat (120 m) | MODIS | Total |
|---|---|---|---|
| Escenas procesadas | 294 | 492 | 786 |
| Con puntos guardados | 281 | 492 | 773 |
| Sin puntos despejados | 12 | 0 | 12 |
| Con error | 1 | 0 | 1 |
| Tráfico | 3,48 GB | 4,77 GB | **8,25 GB** |
| Tiempo de lectura | 1 h 21 min | 1 h 22 min | 2 h 43 min |

La duración total fue de **2 h 44 min**, con el catálogo incluido. Las bases crecieron **1,02 GB** (0,32 la de Landsat y 0,70 la
de MODIS).

**Contenido final de la serie**, con el piloto incluido:

| Sensor | Elegidas | Con puntos | Vacías | Error | Filas |
|---|---|---|---|---|---|
| Landsat 7 | 89 | 82 | 6 | 1 | 1 242 441 |
| Landsat 8 | 128 | 125 | 3 | 0 | 2 238 004 |
| Landsat 9 | 89 | 86 | 3 | 0 | 1 429 676 |
| MODIS Terra | 250 | 250 | 0 | 0 | 8 442 287 |
| MODIS Aqua | 254 | 254 | 0 | 0 | 1 976 919 |
| **Total** | **810** | **797** | **12** | **1** | **15 329 327** |

- Las tablas de la serie ocupan 1,05 GB, unos 69 bytes por fila. Las tablas anteriores no cambiaron.
- Meses con datos, de 72: 70 en Landsat y 68 en MODIS.
- **Falta una escena**: `LE07_L2SP_010059_20220318_02_T1` (Landsat 7, 18/03/2022). El archivo remoto no se pudo abrir como
  GeoTIFF en dos intentos.
- **Al usar la página**: la serie quedó a 120 m. Elija «Reducida» en la lectura de Landsat; con «Resolución completa», esas escenas
  aparecen como pendientes.

## 3. Laboratorio de kernels y condiciones KKT

Página nueva **Módulos → Kernels**.

### 3.1 Catálogo (estado comprobado con sus datos)

Se calculó el menor valor propio de la matriz de Gram con 434 puntos, dos escaladores y tres valores de gamma.

| Kernel | Grupo | ¿Semidefinido positivo? |
|---|---|---|
| linear, poly (coef0 ≥ 0), rbf, cosine | Tradicional | Sí |
| laplacian | Tradicional | Sí |
| sigmoid / hyperbolic (tanh) | Tradicional / TFM | **No en general** (hasta −0,24 relativo en los datos) |
| radial_basic, (Σ exp)^d | TFM | Sí, con d entero |
| rquadratic, c/(r²+c) | TFM | Sí, con coef0 > 0 |
| truncated, media de triángulos 1-D | TFM | Sí |
| canberra | TFM | Sí con gamma ≤ 1 y datos ≥ 0; **no con gamma = 10** (−1,8) |
| triangle, 1 − r/γ truncado | TFM | Solo garantizado con 1 variable; **con 7 falla** (−0,003 con γ = 1) |
| mrbf, exp(−γ Σ\|d\|^p) | App | Sí con 0 < p ≤ 2; **no garantizado con p = 3** |
| chi2 | App | Sí, con datos ≥ 0 |
| chisq | App | Solo condicionalmente; admisible en SVM con término independiente |

Se añaden Matérn 3/2 y 5/2, y Wendland (la versión del triángulo que sí es válida con varias variables).

**Hallazgos en la app anterior**, atendidos en este sprint:
- `rquadratic` con coef0 = 0, el valor por omisión del estimador, produce la matriz identidad: el modelo no generaliza.
- Las rejillas prueban canberra con gamma hasta 10 000 y mrbf con p = 3, fuera de la zona garantizada.

Ahora `rquadratic` exige coef0 > 0, y la búsqueda nueva limita canberra a γ ≤ 1 y mrbf a p ≤ 2. **Las rejillas del TFM conservan
sus rangos**, para poder reproducir los resultados anteriores. No se recalculan los modelos ya guardados.

### 3.2 Composición

Constructor visual en árbol, de hasta 4 kernels y 3 niveles:

| Operación | Condición para conservar la propiedad |
|---|---|
| Suma ponderada Σ wᵢKᵢ | wᵢ ≥ 0 |
| Producto K₁·K₂ (elemento a elemento) | Ninguna (teorema de Schur) |
| Escalado a·K y desplazamiento K + c | a ≥ 0, c ≥ 0 |
| Potencia Kᵈ | d entero ≥ 1 |
| Exponencial exp(K) | Ninguna |
| Normalización K(x,y)/√(K(x,x)K(y,y)) | Diagonal positiva |
| Por grupos de variables (p. ej. rbf en bandas + lineal en coordenadas) | Cada parte la cumple |

Se guarda con nombre como JSON de operaciones permitidas, **sin ejecutar texto como código**, y aparece en Modelado.

### 3.3 Verificación de Mercer

1. **Por reglas**: el árbol se declara válido si sus partes y operaciones lo garantizan. Es la única prueba general.
2. **Numérica**: simetría y menor valor propio de la Gram centrada y sin centrar, con hasta 600 filas (3 MB).
   Tolerancia: λmín ≥ −n·ε·λmáx. Que salga bien con una muestra **no demuestra** la propiedad; que salga mal sí la refuta.

Resultado: «válido por construcción», «sin contraejemplo en sus datos» o «no es semidefinido positivo», con la gráfica del
espectro. Si no lo es: el dual deja de ser convexo, LIBSVM puede parar en un punto estacionario y las KKT son necesarias
pero no suficientes.

### 3.4 Qué se muestra de KKT

Con datos de ejemplo (1-D y 2-D) o con el dataset del proyecto, para ε-SVR y SVC, y moviendo C, ε y gamma:

- Problema primal, lagrangiano y dual, con cada condición junto a su valor numérico.
- **Estacionariedad**: Σ(αᵢ − αᵢ*) = 0 y f(x) = Σ(αᵢ − αᵢ*)K(xᵢ,x) + b.
- **Factibilidad** primal y dual: 0 ≤ α ≤ C, ξ ≥ 0.
- **Holgura complementaria**, punto por punto:

| Grupo | Multiplicador | Residuo |
|---|---|---|
| Dentro del tubo | 0 | \|r\| ≤ ε |
| Vector de soporte libre | entre 0 y C | \|r\| = ε |
| Vector de soporte acotado | C | \|r\| ≥ ε, ξ = \|r\| − ε |

- Violación máxima de cada condición y **brecha de dualidad** (cercana a 0 en el óptimo de un problema convexo).
- Gráficas: tubo o margen con los tres grupos de color; multiplicador frente a residuo; número de vectores de soporte al
  variar C; mapa de calor de la Gram.

## 4. Modelado: SVM o MLP

Selector **Algoritmo** en Modelado y en el nodo del pipeline. Regresión y clasificación, con las métricas actuales.

| Algoritmo | Hiperparámetros visibles | Por omisión |
|---|---|---|
| **SVM** (SVR/SVC) | kernel (tradicional, propuesto o compuesto), C, gamma, ε (regresión), grado, coef0, peso de clases | Los actuales |
| **MLP** (scikit-learn) | capas y neuronas, activación (relu, tanh, logistic), solver (lbfgs, adam), α (L2), tasa de aprendizaje, lote, épocas máximas, parada temprana, semilla | (32), relu, lbfgs, α = 10⁻³, 1 000 iteraciones |

- `lbfgs` por omisión: con pocos cientos de filas suele converger mejor que `adam`. Con él se ocultan tasa, lote y parada
  temprana, que no usa.
- En MLP se escalan siempre las entradas y, en regresión, también el objetivo (se deshace al predecir).
- El MLP depende de la semilla: se informa la media y la desviación con 5 semillas, además del modelo guardado.
- Sin PyTorch ni TensorFlow, por la memoria. Kriging, Despliegue y Validación aceptan ambos algoritmos.
- KKT y vectores de soporte solo se muestran en SVM: el MLP no es un problema convexo.

## 5. Búsqueda de hiperparámetros

### 5.1 Métodos

| Método | Implementación en Optuna | Ajustes |
|---|---|---|
| Aleatoria | `RandomSampler` | La de referencia |
| Genética | `NSGAIISampler` con un objetivo | Población 12, 5 generaciones, cruce uniforme 0,9, mutación 1/n.º de parámetros |
| Bayesiana | `TPESampler` | 15 evaluaciones iniciales al azar |

Optuna es una dependencia nueva. Antes de programar se comprueba que funcione con sus versiones (NumPy 2.5 y scikit-learn
1.9). Si no, la genética se implementaría a mano y la bayesiana con un proceso gaussiano de scikit-learn. La búsqueda actual
con rejillas se conserva como «Rejillas del TFM», para reproducir los resultados anteriores.

### 5.2 Espacio de búsqueda

| Parámetro | Rango | Escala |
|---|---|---|
| C | 10⁻¹ a 10⁴ | log |
| gamma (rbf, laplacian, radial_basic, mrbf, chi2) | 10⁻³ a 10² | log |
| gamma (canberra) | 10⁻² a 1 | log |
| gamma (triangle, truncated): anchura | 10⁻¹ a 10 | log |
| coef0 (rquadratic) | 10⁻³ a 10² | log |
| ε (SVR) | 10⁻³ a 1, por la desviación típica del objetivo | log |
| Escalador | minmax, standard | — |
| Pesos de un kernel compuesto | 0 a 1 | lineal |
| MLP: capas / neuronas | 1 a 2 / 8 a 128 | entero log |
| MLP: α / tasa inicial | 10⁻⁶ a 10 / 10⁻⁴ a 10⁻¹ | log |
| MLP: activación, solver | listas de la sección 4 | — |

### 5.3 Validación y presupuesto

- **Partición de prueba** (20 %) fuera de la búsqueda: se usa una vez, con el modelo elegido.
- **Dentro de la búsqueda**: 5 pliegues por bloques de 20 km, con el escalado ajustado en cada pliegue. La validación
  aleatoria resulta optimista con estaciones vecinas, como se midió en el sprint 9.
- **Métrica**: RMSE en regresión; exactitud balanceada en clasificación.
- **Evaluaciones**: 60 por búsqueda (300 ajustes), **iguales para los tres métodos**; configurable de 20 a 200. Tope de
  tiempo opcional. Combinaciones repetidas no se reevalúan.
- **Comparación de métodos**: misma semilla y mismos pliegues; opción de repetir con 5 semillas, porque una sola corrida no
  permite decir cuál es mejor. Curva del mejor valor por evaluación e importancia de cada parámetro.
- 1 hilo, una búsqueda a la vez, cancelable. La Gram se limita a 5 000 filas (200 MB); con más se toma una muestra y se
  avisa.

## 6. Impacto en el código

- `app/series/` (catálogo, lectura por ventanas, carga) y receta Landsat 8-9 en `app/reflectance/`.
- `app/ml/`: `compose.py`, `mercer.py`, `kkt.py`, `mlp.py` y `tuning.py`. `KSVR` y `KSVC` aceptan un kernel compuesto.
- Página `kernels` y cambios en Modelado, el pipeline, Validación y la predicción.
- Base de la app: tabla `kernel_spec` y columna `algorithm` en `model_run` («svm» en los modelos existentes).
- PostgreSQL: tablas nuevas; las actuales no se modifican.

## 7. Criterios de aceptación y pruebas

- **Serie**: repetir la carga no duplica; una escena cortada se rehace entera; ninguna nube marcada en la calidad se guarda;
  con Landsat 7, el resultado coincide con el módulo Reflectancia en una escena de control.
- **Kernels**: cada operación coincide con su cálculo escalar; los casos no válidos de 3.1 se detectan; un árbol mal formado
  se rechaza.
- **KKT**: violaciones menores que la tolerancia del solver y brecha de dualidad cercana a 0 en problemas convexos; se
  compara con un caso resuelto a mano.
- **MLP**: entrena, guarda, predice en la malla y pasa por Validación y Despliegue.
- **Búsqueda**: igual presupuesto, misma semilla igual resultado, cancelable, la prueba no interviene.
- pytest (PostgreSQL temporal incluido), navegador con capturas en `docs/capturas_sprint12/` y copia de la base real.

## 8. Tareas

1. Visto bueno de D1 a D8 (dado el 15/12/2026).
2. Respaldo `AppLandsatCRISPDM_respaldo_sprint11`. Comprobar Optuna en un entorno aparte.
3. Kernels, Mercer y KKT.
4. SVM/MLP y búsqueda.
5. Serie: código y **piloto de 24 escenas**, con tráfico, tiempo y disco medidos.
6. **Confirmación de la carga completa** y ejecución en segundo plano (terminada el 16/12/2026, §2.6).
7. Pruebas, capturas, arquitectura, README y zip `AppLandsatCRISPDM_sprint12.zip` (sin `.env` ni entorno virtual).

## 9. Riesgos

- El catálogo crece cada día: los conteos corresponden al 15/12/2026. La carga es incremental.
- Planetary Computer limita las peticiones: se reintenta con espera.
- Con 785 MB libres, la carga y una búsqueda no deben correr a la vez: comparten un turno.
- Con 434 estaciones, las diferencias entre métodos pueden no ser significativas. Se informará así.

## Referencias

- Bergstra y Bengio (2012), búsqueda aleatoria; Bergstra et al. (2011), TPE; Deb et al. (2002), NSGA-II.
- Haasdonk (2005) y Lin y Lin (2003), SVM con kernels no semidefinidos positivos.
- Roy et al. (2016), diferencias entre Landsat 7 y 8.
- Schölkopf y Smola (2002), kernels, dual y KKT; Wendland (1995), funciones de soporte compacto.
