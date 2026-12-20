# PLAN · Sprint 2: inicio de sesión con JWT y rediseño institucional UNIR

Autor: agente planificador (Opus). Siguiente paso: Sonnet (arquitecto y diseñador) → Haiku (programador).
Línea base verificada el 2026-12-07: `cd app_web && python3 -m pytest -q` da **74 passed**. Documentos previos: `PLAN.md` y `ARQUITECTURA.md`. Referencia visual: `docs/referencia/`.

## 1. Objetivo del sprint
1. Sustituir Google OAuth y el login de desarrollo por un **inicio de sesión sencillo con correo y contraseña** que emite un **JWT HS256** en cookie HttpOnly, con un endpoint Bearer para clientes de API.
2. Rediseñar la interfaz para que **se parezca a colombia.unir.net**: aspecto institucional, texto negro, fuente universitaria (Plus Jakarta Sans), paleta más nutrida y el **logo oficial en SVG**.
3. No romper nada: el flujo CRISP-DM, los mapas públicos `/p/<slug>` y la escala científica del kriging no cambian.

## 2. Historias de usuario y criterios de aceptación

**HU-S2-01. Inicio de sesión con correo y contraseña (JWT).** Como administrador quiero entrar con mi correo y mi contraseña para trabajar sin depender de Google.
- CA1: `GET /auth/login` muestra un formulario (correo, contraseña y CSRF anónimo) sobre un hero azul institucional. Ya no aparece ningún botón de Google ni de login de desarrollo.
- CA2: si las credenciales son válidas, `POST /auth/login` emite el JWT, lo guarda en la cookie `access_token` (HttpOnly, SameSite=Lax, `Secure` = `COOKIE_SECURE`, Path=/, Max-Age = expiración) y redirige a `next` (solo si es una ruta relativa interna) o a `/`.
- CA3: si las credenciales no son válidas, el formulario se vuelve a mostrar con el mensaje genérico "Correo o contraseña incorrectos" y estado 401. El mensaje no revela si el correo existe.
- CA4: con 5 fallos en 15 minutos para el mismo correo e IP, se responde 429 con "Demasiados intentos; espere N minutos", aunque la contraseña sea correcta. Un inicio de sesión correcto limpia el contador.
- CA5: `POST /auth/logout` (con CSRF) revoca el `jti`, borra la cookie y redirige a `/auth/login`.
- CA6: un token vencido, alterado, revocado, con algoritmo distinto de HS256 o de un usuario inactivo o borrado equivale a no estar autenticado: la página redirige a login y la API responde 401 JSON.
- CA7: `POST /api/auth/token` con JSON `{email, password}` devuelve `{ok, access_token, token_type:"Bearer", expires_in}`. Con `Authorization: Bearer <jwt>` la API funciona sin cookie y sin CSRF. Aplica el mismo límite de intentos.
- CA8: la Flask `session` ya no guarda identidad (ni `user_email`). Solo puede guardar el CSRF anónimo del formulario de login y los mensajes flash.

**HU-S2-02. Gestión de administradores.** Como responsable técnico quiero crear administradores y cambiar contraseñas sin tocar la base a mano.
- CA1: `flask --app wsgi crear-admin --email x@unir.net [--nombre "..."]` pide la contraseña de forma oculta y con confirmación (o la toma de `--password` para scripts). Crea el usuario o, si ya existe, le asigna la contraseña nueva y lo reactiva. Exige al menos 10 caracteres.
- CA2: siembra inicial: al arrancar, si no hay ningún usuario con `password_hash` y están definidos `ADMIN_EMAIL` y `ADMIN_PASSWORD`, se crea ese administrador y queda en el log "administrador inicial creado" (sin la contraseña).
- CA3: `GET/POST /auth/password` (autenticado) pide la contraseña actual, la nueva y su confirmación. Al cambiarla se incrementa `token_version`, lo que invalida todos los JWT anteriores. Después se emite un JWT nuevo y se muestra un flash de éxito.
- CA4: la cabecera muestra el nombre o correo del usuario con un menú que lleva a "Cambiar contraseña" y "Salir".

**HU-S2-03. Rediseño institucional.** Como usuario quiero una web con la identidad de UNIR, sobria y legible.
- CA1: la estructura de `base.html` es: cabecera blanca con logo SVG y nombre de la app; franja azul #0098CD con el usuario o "ACCESO ADMINISTRADORES" a la derecha; barra negra #121212 con enlaces (Proyectos y fases del proyecto) y botón CTA coral "NUEVO PROYECTO"; contenido; pie negro con logo blanco, enlaces, aviso de Highcharts y "© UNIR - Universidad Internacional de La Rioja".
- CA2: hay un hero azul con degradado (#0098CD → #0068B3) en el listado de proyectos (`/`) y en el login, con titular blanco de 40–56 px y peso 700.
- CA3: los títulos van en #121212 (peso 600–700) y el cuerpo en #1F1F1F, nunca en gris salvo los textos secundarios (#606060). La fuente es Plus Jakarta Sans 400–800, con Arial como alternativa. Source Serif 4 se usa solo en subtítulos o citas (`.font-academic`).
- CA4: los botones son rectangulares (radio 2 px), en MAYÚSCULAS, con peso 700, 12–13 px y `letter-spacing: .04em`. Las listas de contenido llevan viñetas cuadradas azules (`ul.list-unir`) y las secciones alternan fondo blanco y #F4F4F4.
- CA5: la paleta (§6) está en variables CSS, los componentes de Bootstrap (botones, alertas, pestañas, insignias, formularios) usan sus tonos y Highcharts usa la paleta categórica nueva.
- CA6: el mapa de kriging conserva exactamente su escala de colores (`app/geo/colors.py` y la leyenda no se tocan).
- CA7: el diseño es responsivo: en menos de 768 px la barra negra se colapsa en un menú hamburguesa y el hero se apila.

**HU-S2-04. Logo oficial.** Como institución quiero que se vea nuestro logo nítido.
- CA1: se copian `docs/referencia/logo-unir.svg` y `logo-unir-blanco.svg` a `app/static/img/`, se usan en la cabecera (color) y en el pie y el mapa público (blanco), con `alt="UNIR - La Universidad en Internet"` y altura de 40–48 px en la cabecera. Se elimina `logo.svg`.
- CA2: favicon derivado del SVG (`favicon.svg`, la "u" de UNIR o el logo recortado).

## 3. Decisiones de diseño de la autenticación (para el arquitecto)
- Nuevo módulo **`app/auth_jwt.py`** (o `app/security.py` ampliado) con:
  - `hash_password` y `check_password`, con `werkzeug.security` (`scrypt`, que es el valor por defecto de Werkzeug 3; `pbkdf2:sha256` si scrypt no está disponible).
  - `issue_token(user) -> (jwt, claims)` y `decode_token(raw) -> claims | None`.
  - `load_current_user()` como `before_request`: deja `g.user` y `g.claims`.
  - `admin_required` reescrito sobre `g.user`.
  - `current_email()`, que sustituye a todos los `session.get("user_email")`.
  - `csrf_token()` (el claim `csrf` si hay JWT; si no, el CSRF anónimo de la sesión).
  - `csrf_protect()`.
- **Claims:** `sub` (email), `name`, `role="admin"`, `jti` (uuid4 hex), `iat`, `nbf`, `exp` (`JWT_EXPIRES_HOURS`, 8 por defecto), `csrf` (`secrets.token_urlsafe(32)`), `ver` (`user.token_version`) e `iss="landsat-unir"`.
- **Decodificación:** `jwt.decode(raw, key, algorithms=["HS256"], issuer="landsat-unir", options={"require": ["exp","iat","sub","jti","csrf","ver"]}, leeway=30)`. Después se comprueba que el usuario exista y esté activo, que `ver == user.token_version`, que `role == "admin"` y que `jti` no esté en `RevokedToken`.
- **Origen del token:** si hay `Authorization: Bearer`, se usa **exclusivamente** ese token (se ignora la cookie) y la petición queda exenta de CSRF. Si no, se usa la cookie `access_token`. **Nunca** se acepta un token en la URL (query string).
- **CSRF:** se mantiene el doble envío que ya existe: el formulario manda el campo `csrf_token` y el fetch manda la cabecera `X-CSRF-Token` (`common.js` no cambia, porque lee `window.APP.csrf`). Se compara con `hmac.compare_digest` contra `g.claims["csrf"]`. El `POST /auth/login` anónimo valida el CSRF de la sesión. `POST /api/auth/token` está exento, pero exige `Content-Type: application/json`.
- **Autorización:** desaparece `ADMIN_EMAILS`. Es administrador todo `User` con `is_active` y `role == "admin"`. La respuesta 403 se conserva para tokens válidos con un rol distinto de admin.
- **Expiración fija** de 8 h, sin refresco silencioso (fuera de alcance). Al vencer, el usuario va a login con `next`.
- **Límite de intentos:** tabla `LoginAttempt(id, email, ip, created_at)` (funciona con varios workers de gunicorn, que no comparten memoria). Se cuentan los fallos de (email normalizado, IP) en una ventana de `LOGIN_WINDOW_MIN` (15) y el máximo es `LOGIN_MAX_ATTEMPTS` (5). La IP sale de `request.remote_addr`; `ProxyFix` se activa solo si `TRUST_PROXY=true`. Se purgan los registros con más de 24 h al hacer login.
- **Revocación:** tabla `RevokedToken(jti PK, expires_at)`. Al hacer logout se inserta el jti. Los registros vencidos se purgan al hacer login o logout.

## 4. Requisitos de seguridad JWT: amenazas y mitigaciones
| # | Amenaza | Mitigación |
|---|---|---|
| S1 | `alg: none` o confusión de algoritmo | `algorithms=["HS256"]` fijo al decodificar; nunca se lee el `alg` de la cabecera. |
| S2 | Secreto débil o por defecto (fuerza bruta offline del HMAC) | `JWT_SECRET` (o `SECRET_KEY` si no se define) de ≥ 32 bytes; fuera de DEBUG/TESTING la app **no arranca** si falta o es corto o igual al de `.env.example`. |
| S3 | Token alterado o falsificado | Verificación de firma; cualquier `InvalidTokenError` cuenta como anónimo y se registra en el log como aviso, sin el token. |
| S4 | Token robado y reutilizado indefinidamente | `exp` de 8 h obligatorio, `nbf`/`iat` y `leeway` de 30 s. |
| S5 | Robo por XSS | Cookie HttpOnly; Jinja con autoescape; sin `|safe` sobre datos de usuario; el JWT nunca se expone a JS (solo el claim csrf); cabeceras `X-Content-Type-Options`, `Referrer-Policy: same-origin` y `X-Frame-Options: DENY` (salvo `/p/<slug>` si se incrusta: SAMEORIGIN). |
| S6 | CSRF con la cookie | SameSite=Lax más doble envío con un token ligado al JWT; GET sin efectos secundarios. |
| S7 | Login CSRF o fijación de sesión | El formulario de login exige el CSRF anónimo de la sesión; en cada login se emite un jti y un csrf nuevos. |
| S8 | Reutilización tras el logout | Lista de revocación por `jti`, más el borrado de la cookie (`Max-Age=0`). |
| S9 | Token vigente tras cambiar la contraseña o desactivar al usuario | Claim `ver` frente a `user.token_version`; `is_active` se comprueba en cada petición. |
| S10 | Fuerza bruta en línea o relleno de credenciales | 5 fallos en 15 min por correo e IP → 429, también en `/api/auth/token`. |
| S11 | Enumeración de usuarios | Mensaje genérico; si el correo no existe se verifica contra un hash ficticio para igualar tiempos. |
| S12 | Hashes débiles | scrypt o pbkdf2 de werkzeug con sal; mínimo de 10 caracteres; la contraseña nunca va al log ni al JWT. |
| S13 | Redirección abierta con `next` | Solo se aceptan rutas que empiecen por `/` y no por `//` ni contengan esquema. |
| S14 | Fuga por transporte o en URLs | `COOKIE_SECURE=true` en producción (por defecto `not DEBUG`); token nunca en la query string ni en logs; HTTPS documentado en el despliegue. |
| S15 | Información sensible en el payload (JWT legible) | Solo email, nombre, rol e ids; nada de hash, permisos ampliados ni datos del proyecto. |

## 5. Alcance y fuera de alcance
**Dentro:** lo descrito en HU-S2-01 a 04; la actualización de `.env.example`, `README` o la guía de instalación (sección "Crear administrador") y `ARQUITECTURA.md` (secciones de autenticación y estilos); pruebas.
**Fuera:**
- Refresh tokens y "recordarme".
- Recuperación de contraseña por correo.
- Roles distintos de admin y registro público.
- 2FA.
- Gestión de usuarios desde la web (más allá de cambiar la propia contraseña).
- Alembic.
- Cambios en la lógica CRISP-DM, ML o kriging.
- Escala de colores del mapa.
- Fotografías de stock en el hero: se usa un degradado y, como mucho, un icono o ilustración SVG propia; no se copian imágenes de unir.net.

## 6. Paleta y tipografía (tokens en `app.css`)
- **Marca:** `--unir-blue #0098CD`, `--unir-blue-dark #006C8F`, `--unir-blue-logo #1868AF`, `--unir-black #121212`, `--ink #1F1F1F`, `--muted #606060`, `--bg-alt #F4F4F4`, `--line #E9E9E9`, `--line-strong #D3D3D3`, `--coral #EE6946` (hover #D9532F), `--green #48B283`, `--gold #B6A760`, y `--hero-grad: linear-gradient(120deg,#0098CD 0%,#0068B3 100%)`.
- **Estados (fondo / borde / texto):**
  - éxito: #F0FFF8 / #48B283 / #1E6E4B
  - aviso: #FFF7E6 / #F2A33A / #7A4F00
  - error: #FDECEA / #D93025 / #A1231B
  - info: #E6F5FB / #0098CD / #005A78
- **Accesibilidad:**
  - Los enlaces sobre blanco van en #006C8F (contraste ≥ 4.5:1). El blanco sobre #0098CD da unos 3:1, así que solo se usa en botones con texto en negrita y MAYÚSCULAS, igual que en UNIR. Se documenta como excepción y la alternativa AA es el fondo #006C8F.
  - Foco visible: `outline 2px #1868AF`.
- **Highcharts** (`charts.js`, `Highcharts.setOptions`): `colors: ["#0098CD","#EE6946","#48B283","#1868AF","#B6A760","#121212","#606060","#7FCBE6"]`, con la fuente Plus Jakarta Sans y títulos en #121212.
- **Fuentes:** `<link rel="preconnect">` más Google Fonts `Plus+Jakarta+Sans:wght@400;500;600;700;800` y `Source+Serif+4:ital,wght@0,400;0,600;1,400`, con `display=swap`. Font Awesome 6, Bootstrap 5.3, Highcharts y Google Maps se mantienen.

## 7. Impacto sobre el código existente
**Eliminar:**
- `app/templates/auth/dev_login.html`
- `app/static/img/logo.svg`
- en `auth.py`, las rutas `/auth/google`, `/auth/callback` y `/auth/dev-login`
- el objeto `oauth` y `oauth.register` en `extensions.py`
- `DEV_LOGIN_ACTIVE`, `GOOGLE_CLIENT_ID/SECRET`, `ADMIN_EMAILS` y el banner de desarrollo de `base.html`
- `login_user_session` en `security.py`

**Modificar:**
| Archivo | Cambio |
|---|---|
| `app/config.py` | Añadir `JWT_SECRET`, `JWT_EXPIRES_HOURS=8`, `COOKIE_SECURE` (por defecto `not DEBUG`), `LOGIN_MAX_ATTEMPTS=5`, `LOGIN_WINDOW_MIN=15`, `ADMIN_EMAIL`, `ADMIN_PASSWORD` y `TRUST_PROXY`. Quitar OAuth y `ADMIN_EMAILS`. En `TestConfig`, `JWT_SECRET="x"*40` y `COOKIE_SECURE=False`. |
| `app/__init__.py` | Validar el secreto (S2); `before_request(load_current_user)` antes de `csrf_protect`; el context processor pasa `current_user` (en lugar de `user_email`) y quita `DEV_LOGIN_ACTIVE`; añadir cabeceras de seguridad; `ensure_schema()` y la siembra del administrador tras `create_all`; registrar el comando CLI. |
| `app/extensions.py` | Solo `db` y `job_runner`. |
| `app/security.py` | Reescribir `admin_required`, `csrf_token` y `csrf_protect` (o delegar en `auth_jwt.py`). Se conservan `new_slug`, `safe_name` y `allowed_file`. |
| `app/models.py` | `User`: añadir `password_hash String(255)`, `role String(20) default "admin"`, `is_active Boolean default True` y `token_version Integer default 0`. Nuevas tablas `RevokedToken` y `LoginAttempt`. |
| `app/blueprints/auth.py` | `login` (GET/POST), `logout` y `password` (GET/POST). |
| `app/blueprints/api.py` | `POST /api/auth/token`. |
| `projects.py`, `data.py`, `model.py`, `prep.py`, `evaluation.py` y `deploy.py` | Cambiar `session.get("user_email")` por `current_email()`. Son 10 usos. |
| `templates/base.html` | Estructura institucional completa (cabecera, franja, barra negra, pie) y menú de usuario. |
| `auth/login.html` | Hero y formulario. |
| `projects/index.html` | Hero y tarjetas. |
| `public/map.html` | Cabecera blanca con logo y pie negro; el mapa no cambia. |
| `error.html` y `_macros.html` | Estilo del stepper con la paleta nueva; el CSRF no cambia. |
| `app/static/css/app.css` | Reescritura con los tokens de §6 y las sobrescrituras de Bootstrap. |
| `app/static/js/charts.js` | Solo la paleta y la fuente. |
| `.env.example`, `requirements.txt`, `ARQUITECTURA.md` y el README | Documentación. |
| `tests/test_routes.py` | Adaptar las fixtures (§10). |

**Crear:**
- `app/auth_jwt.py`
- `app/cli.py` (`crear-admin`)
- `app/templates/auth/password.html`
- `app/static/img/logo-unir.svg`, `logo-unir-blanco.svg` y `favicon.svg`
- `tests/test_auth_jwt.py`
- `tests/test_pages_smoke.py`

## 8. Dependencias
- **Quitar** `Authlib>=1.3` y `requests>=2.31`: verificado que ningún módulo importa `requests`.
- **Añadir** `PyJWT>=2.8,<3` (ya instalado: 2.10.1).
- `werkzeug.security` y `click` vienen con Flask; no se añade nada más (sin Flask-Login, Flask-JWT-Extended ni Flask-Limiter, para mantener la app simple).

## 9. Migración de datos (SQLite sin Alembic)
1. `db.create_all()` crea las tablas nuevas (`revoked_token` y `login_attempt`), pero **no** altera la tabla `user` existente.
2. `ensure_schema()`, que es idempotente y se ejecuta al arrancar:
   - Con `inspect(db.engine).get_columns("user")`, si falta una columna ejecuta `ALTER TABLE user ADD COLUMN ...` (con comillas, porque `user` es palabra reservada):
     - `password_hash VARCHAR(255)`
     - `role VARCHAR(20) NOT NULL DEFAULT 'admin'`
     - `is_active BOOLEAN NOT NULL DEFAULT 1`
     - `token_version INTEGER NOT NULL DEFAULT 0`
   - Todo va dentro de una transacción y queda registrado en el log.
   - En PostgreSQL vale el mismo SQL (`ADD COLUMN IF NOT EXISTS`).
3. Los usuarios existentes (creados por OAuth) quedan con `password_hash NULL` y **no pueden entrar** hasta que se ejecute `flask crear-admin --email <su correo>`, que conserva su `id` y, con él, el `owner_id` de sus proyectos. La siembra desde `.env` también reutiliza la fila si el correo ya existe.
4. La columna `picture` se conserva (sin uso) para no reescribir la tabla.
5. **Copia de seguridad:** el README indica copiar `instance/app.db` antes de actualizar.
6. **Prueba:** crear una base con el esquema del sprint 1, arrancar la app y comprobar que las columnas existen y que los datos se conservan.

## 10. Plan de pruebas
**Adaptación de lo existente (`tests/test_routes.py`):**
- La fixture `admin` crea un `User` con contraseña e inicia sesión con `POST /auth/login`, o emite el token con `issue_token`, y hace `client.set_cookie("access_token", tok)`.
- El helper `_csrf()` usa el claim `csrf` real (lo expone la fixture) en lugar de `"t"`.
- `test_non_admin_gets_403`: token válido de un usuario con `role="viewer"` → 403.
- Los dos tests `dev_login_*` se **sustituyen** por `test_dev_login_removed` (404 en `/auth/dev-login`, `/auth/google` y `/auth/callback`) y `test_login_page_renders`.
- El total sigue siendo ≥ 74, todas en verde.

**Nuevas pruebas `tests/test_auth_jwt.py`** (cada una independiente, con `tmp_path`):

| Prueba | Qué comprueba |
|---|---|
| login ok | 302, cookie `access_token` con `HttpOnly` y `SameSite=Lax` y claims correctos (`sub`, `role`, `jti`, `exp - iat == 8h`, `csrf`, `ver`) |
| login fallido | Contraseña errónea y correo inexistente → 401, mismo mensaje, sin cookie |
| usuario inactivo | Credenciales correctas de un usuario inactivo → 401 |
| next seguro | `next=//evil.com` y `next=https://evil.com` → redirige a `/` |
| expiración | Token con `exp` pasado (o reloj simulado) → 302 a login en una página y 401 en la API |
| firma alterada | Payload modificado, firma con otra clave, `alg:none` y token HS512 → anónimo |
| claims obligatorios | Sin `jti` o sin `exp` → anónimo |
| revocación | Logout → el mismo token (reinyectado en la cookie o como Bearer) da 401; la cookie queda borrada |
| cambio de contraseña | `token_version` sube, el token viejo da 401 y el nuevo funciona; contraseña actual errónea → error |
| CSRF | POST autenticado sin token → 400; con token de otro JWT → 400; con `X-CSRF-Token` correcto → OK; login anónimo sin CSRF → 400 |
| Bearer | `POST /api/auth/token` correcto → 200 con token; `GET /api/jobs/<id>` con Bearer sin cookie ni CSRF → no 401; POST API con Bearer sin CSRF → aceptado; Bearer inválido más cookie válida → 401 (no recurre a la cookie) |
| límite de intentos | 5 fallos → el 6.º intento (aun correcto) da 429; otro IP u otro correo no queda bloqueado; pasada la ventana (`created_at` manipulado) vuelve a permitir; también en `/api/auth/token` |
| CLI | `app.test_cli_runner().invoke(args=["crear-admin","--email","a@b.co","--password","x"*12])` crea el usuario; una contraseña corta falla; volver a ejecutarlo actualiza el hash |
| siembra | `ADMIN_EMAIL`/`ADMIN_PASSWORD` en config con la base vacía → el usuario existe; con usuarios previos no hace nada |
| migración | Base SQLite con la tabla `user` antigua → `create_app` añade las columnas sin perder filas |
| secreto | `DEBUG=False` con un `JWT_SECRET` corto → `RuntimeError` |
| sesión limpia | Tras el login, la Flask `session` no contiene `user_email` |

**Pruebas de humo `tests/test_pages_smoke.py`** (parametrizadas):
- Como administrador, `GET` a `/`, `/projects/new`, `/projects/<id>`, cada fase 2–6 de un proyecto vacío, `/auth/password` y un 404 → 200 o 404 esperado, sin trazas.
- Anónimo: `/auth/login` → 200 y un `/p/<slug>` publicado → 200 sin cookie.
- Cada página HTML contiene `logo-unir.svg` y `Plus Jakarta Sans`, y **no** contiene `logo.svg"`, `Google` (en el login) ni `dev-login`.

**Revisión visual:**
- Arrancar la app (`DEBUG=true`, administrador sembrado) y tomar capturas con Playwright o Chromium headless a 1440×900 y a 390×844 de:
  - login
  - listado de proyectos
  - fase 1
  - fase 4 (gráficos)
  - fase 6 (mapa)
  - `/p/<slug>`
  - página de error
- Guardarlas en `docs/capturas_sprint2/` y compararlas con `unir_web_1..3.jpg`.
- Lista de verificación:
  - texto negro
  - fuente cargada
  - logo nítido
  - franja azul, barra negra, CTA coral y pie negro
  - botones en mayúsculas
  - escala del kriging sin cambios
  - sin desbordes en móvil
- El orquestador revisa las capturas antes de cerrar.

**Comando final:** `cd app_web && python3 -m pytest -q`, con todo en verde y sin avisos nuevos de PyJWT ni de SQLAlchemy.

## 11. Definición de terminado
- [ ] Las 74 pruebas originales pasan, adaptadas a JWT; las dos de dev-login se sustituyen por equivalentes. Las pruebas nuevas de §10 pasan. Total ≥ 100.
- [ ] No queda ninguna referencia a Authlib, OAuth, Google login, `dev_login`, `DEV_LOGIN_ACTIVE`, `ADMIN_EMAILS` ni `session["user_email"]` (`grep -rniE "authlib|oauth|dev_login|ADMIN_EMAILS|user_email\"\]" app` vacío). La columna `AuditLog.user_email` sigue siendo válida.
- [ ] `requirements.txt` sin Authlib ni requests y con PyJWT; `.env.example` con las variables nuevas y valores de ejemplo seguros.
- [ ] `flask crear-admin` y la siembra desde `.env` funcionan, documentados en el README.
- [ ] Una base del sprint 1 se migra al arrancar sin pérdida de datos.
- [ ] Se cumplen las mitigaciones S1–S15 y cada una se puede trazar a una prueba o a una línea de código.
- [ ] Aplicado el diseño institucional de HU-S2-03 y el logo SVG oficial en la cabecera, el pie y el mapa público. Las capturas están revisadas y aprobadas por el orquestador.
- [ ] La escala de colores del kriging y los mapas públicos `/p/<slug>` funcionan igual que en el sprint 1.
- [ ] `ARQUITECTURA.md` está actualizado con las secciones de autenticación, modelo de datos y estilos.
