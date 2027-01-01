# Joidy - Configuración

## Metadata

```yaml
config_files:
  - .env (root; en instalaciones de sistema: ~/.config/joidy/.env)
  - .env.example (fuente canónica de variables)
  - api/config.py
  - ai-service/config.py
  - worker/config.py
config_method: Environment variables + Pydantic Settings
```

---

## 1. Archivo `.env`

### 1.1 Ubicación

En un checkout de git, el archivo `.env` reside en la raíz del repositorio:

```
joidy/
├── .env              # ← Archivo local (ignorado por git)
├── .env.example      # ← Plantilla canónica
├── api/
├── ai-service/
├── worker/
├── frontend/
└── docker-compose.yml
```

En instalaciones de sistema (AUR / Homebrew), `joidy` guarda el `.env` en `~/.config/joidy/.env` y lo monta en los contenedores mediante `JOIDY_ENV_FILE`.

### 1.2 Generación

```bash
# Linux/macOS (checkout git)
make setup

# Instalaciones con la CLI
joidy up

# Windows
powershell -ExecutionPolicy Bypass -File scripts/start.ps1
```

Esto copia `.env.example` a `.env` y genera automáticamente los secretos internos necesarios (`SECRET_KEY`, `INTERNAL_SECRET`, `INTERNAL_API_TOKEN`, `POSTGRES_PASSWORD`).

### 1.3 Inicio rápido mínimo

Para arrancar Joidy en local basta con configurar las variables esenciales en `.env` (el resto tiene valores por defecto seguros):

```env
JOIDY_VAULT_PATH=~/Documentos/notas/mi-vault
POSTGRES_USER=joidy
POSTGRES_PASSWORD=        # generar con: openssl rand -hex 24
POSTGRES_DB=joidy
SECRET_KEY=               # generar con: openssl rand -hex 32
APP_ENV=development
GEMINI_API_KEY=           # opcional; sin proveedor de IA la app funciona igual
```

Consulta la **Sección 2** para la referencia completa de todas las variables presentes en `.env.example`.

---

## 2. Referencia de Variables

Todas las variables definidas en `.env.example` (activas y opcionales comentadas) se documentan a continuación, agrupadas por dominio funcional. La sincronización entre `.env.example` y este documento se verifica automáticamente con `scripts/check_env_docs_sync.sh` (`make lint` y CI).

---

### 2.1 Requeridas y Base de Datos

| Variable | Requerido | Default | Descripción e implicaciones de seguridad |
|----------|-----------|---------|------------------------------------------|
| `JOIDY_VAULT_PATH` | No | `~/Documentos/notas/mi-vault` | Ruta en el host hacia una bóveda/carpeta existente que quieras sincronizar. El nombre antiguo `OBSIDIAN_VAULT_PATH` sigue funcionando como fallback deprecado (#2492). Sin configurar (o con el placeholder) Joidy usa su vault integrado: `joidy up` lo crea bajo `JOIDY_DATA_DIR/vault` con la propiedad del usuario y la API siembra la estructura inicial en el primer arranque (#2491). `joidy up` expande `~`; con `docker compose` directo usa una ruta absoluta. El worker necesita permisos de lectura (y escritura en carpetas gestionadas). |
| `POSTGRES_USER` | Sí | `joidy` | Usuario de PostgreSQL usado por el contenedor `postgres` y para construir `DATABASE_URL`. |
| `POSTGRES_PASSWORD` | Sí | *(vacío)* | Contraseña de PostgreSQL. Genera un valor fuerte (`openssl rand -hex 24`). Solo se aplica en la inicialización del volumen (`initdb`); cambiarla después exige actualizar el usuario en PostgreSQL. |
| `POSTGRES_DB` | Sí | `joidy` | Nombre de la base de datos compartida por los servicios que tienen `DATABASE_URL` (`api`, `ai-service`). El `worker` no toca Postgres: se comunica con el API por HTTP (#1542). |
| `DATABASE_URL` | No | *(derivado de `POSTGRES_*`)* | URL SQLAlchemy completa (p. ej. `postgresql+psycopg2://joidy:CHANGE_ME@your-db-host:5432/joidy`). **No la definas** en una instalación estándar con Docker Compose; úsala solo para apuntar a un PostgreSQL externo. |
| `APP_ENV` | No | `development` | Entorno de ejecución (`development`, `production`, `test` o `desktop`). En `production` exige `AUTH_PASSWORD` e `INTERNAL_SECRET` configurados, y deshabilita el fallback permisivo de CORS. `desktop` (#2315) es el entorno de los sidecars empaquetados por la app Tauri: postura endurecida como `production` (sin CORS `*`, sin `/docs` ni `/debug`, auth interna fail-closed) pero conserva el bypass de auth de usuario por loopback — el bundle es monousuario y no define `AUTH_PASSWORD`. |

**Ejemplos de `JOIDY_VAULT_PATH`:**

| OS | Ejemplo |
|----|---------|
| Linux | `/home/username/Documents/Obsidian` |
| macOS | `/Users/username/Documents/Obsidian` |
| Windows | `C:\Users\username\Documents\Obsidian` |

---

### 2.2 Seguridad, Autenticación y Red

| Variable | Requerido | Default | Descripción e implicaciones de seguridad |
|----------|-----------|---------|------------------------------------------|
| `SECRET_KEY` | Sí | *(auto-generado en setup)* | Clave para firmar JWT y derivar la clave Fernet que cifra campos sensibles en BD (`api/encryption.py`, ver `SECURITY.md`). Generar con `openssl rand -hex 32`. Los placeholders de `.env.example` (`change_this_to_a_random_secret_key`, `changeme`, `secret`, …) se rechazan en tiempo de ejecución (#1393). **Rotarla invalida todos los campos cifrados (incluidos tokens OAuth).** |
| `AUTH_PASSWORD` | En prod | *(vacío)* | Contraseña de acceso de usuario único. Se recomienda dejarla vacía para que el asistente inicial (*Ajustes → Setup*) escriba el hash bcrypt. Si escribes un hash bcrypt manualmente, escapa cada `$` como `$$` (`$$2b$$12$$...`) para Docker Compose (#1456, #1490). Valores en texto plano están deprecados y registran una advertencia crítica (#1265). Obligatoria cuando `APP_ENV=production`. |
| `BCRYPT_ROUNDS` | No | `12` | Factor de coste bcrypt al hashear `AUTH_PASSWORD`. Valores más altos ralentizan fuerza bruta; no lo reduzcas en producción. |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | No | `720` | Tiempo de vida en minutos de los access tokens JWT (12 h por defecto, renovados silenciosamente mediante `/auth/refresh`, #1285). |
| `REFRESH_TOKEN_EXPIRE_DAYS` | No | `7` | Ventana de validez en días de los refresh tokens (rotan en cada llamada a `POST /auth/refresh`, #1285). |
| `INTERNAL_SECRET` | En prod | *(auto-generado en setup)* | Secreto compartido para autenticar llamadas internas `api → ai-service` mediante la cabecera `X-Internal-Secret` (#1277). Con `APP_ENV=production`, `ai-service` rechaza todas las peticiones (salvo `/health`) si falta. También protege los endpoints `/internal/*` del servidor yjs, que ahora responden 401 cuando el secreto no está configurado (fail-closed, #2313). |
| `INTERNAL_API_TOKEN` | Sí (interno) | *(auto-generado en setup)* | Credencial dedicada para llamadas `worker → api` (#1275). **Nunca reutilices `AUTH_PASSWORD`.** Los placeholders conocidos se rechazan en tiempo de ejecución (#1393). |
| `CORS_ALLOWED_ORIGINS` | En prod | *(vacío)* | Lista separada por comas de orígenes permitidos (p. ej. `http://localhost:3000,https://joidy.app`). En `development`, dejarla vacía permite cualquier origen **sin** credenciales; en `production` debes listar explícitamente tus orígenes públicos. |
| `TRUSTED_PROXIES` | No | *(vacío)* | Lista separada por comas de IPs/CIDRs de proxies inversos de confianza (p. ej. `127.0.0.1,10.0.0.0/8`). La API solo confía en `X-Forwarded-For` para rate limiting cuando el peer directo coincide con esta lista (#1276). **Déjala vacía** si no hay proxy inverso para evitar spoofing de `X-Forwarded-For`. |
| `BIND_ADDR` | No | `127.0.0.1` | Dirección de enlace en el host para los puertos publicados (`frontend` y `api`). El valor por defecto restringe el acceso a localhost (#1277). Cámbialo a `0.0.0.0` solo si quieres exponer Joidy en la LAN (termina TLS en un proxy inverso si sale de localhost; ver `SECURITY.md`). |
| `FRONTEND_PORT` | No | `3000` | Puerto publicado en el host para el frontend SvelteKit. |
| `API_PORT` | No | `8000` | Puerto publicado en el host para la API FastAPI. |
| `YJS_PORT` | No | `8003` | Puerto publicado en el host para el servidor WebSocket de colaboración en tiempo real Yjs (#771). |
| `YJS_MAX_PAYLOAD_BYTES` | No | `4194304` | Tamaño máximo (bytes) de cada mensaje WebSocket Yjs; los superiores se rechazan con close 1009 (#2313). |
| `YJS_MAX_MESSAGES_PER_SECOND` | No | `50` | Tope sostenido de mensajes por segundo por conexión Yjs (token bucket — ver `YJS_MAX_MESSAGE_BURST`); agotado el presupuesto de ráfaga, la conexión se cierra con código 4429 (#2313). |
| `YJS_MAX_MESSAGE_BURST` | No | `500` | Presupuesto de ráfaga del tope anterior (por defecto 10 × `YJS_MAX_MESSAGES_PER_SECOND`): mensajes extra permitidos antes del cierre 4429; se recarga a razón del tope sostenido. Tolera ráfagas legítimas de edición — cada tecla emite un update del documento + un mensaje de awareness del caret (~2 msg/tecla) — sin debilitar el límite ante una inundación sostenida (#2313). |
| `YJS_MAX_ROOMS` | No | `1000` | Número máximo de salas de colaboración (`Y.Doc`) simultáneas; los upgrades que lo superan se cierran con código 1013 (#2313). |
| `YJS_MAX_UPGRADES_PER_MINUTE` | No | `60` | Presupuesto de upgrades WebSocket por minuto y por IP de origen; el exceso recibe HTTP 429 (#2313). |
| `YJS_AUTHORIZE_TIMEOUT_MS` | No | `5000` | Timeout del fetch `authorize()` del servidor yjs → api durante el upgrade (#2313). |
| `YJS_ALLOW_QUERY_TOKEN` | No | `1` | Fallback de transición: acepta el JWT en `?token=` (deprecado — las credenciales en URLs quedan en logs de proxies e historial del navegador; el transporte primario es `Sec-WebSocket-Protocol: bearer`, #2488/#2313). Pon `0` para rechazarlo. `?share_token=` sigue en la query: los invitados por enlace no tienen JWT y ese token está limitado a una sola nota. |
| `PUBLIC_API_URL` | No | *(vacío)* | URL pública completa de la API para despliegues tras proxy inverso/TLS (p. ej. `https://api.example.com` o `https://example.com/api`, #1582). Cuando se define, tiene prioridad sobre la resolución por puerto; déjala vacía en instalaciones directas. |
| `PUBLIC_YJS_URL` | No | *(vacío)* | URL pública completa del servidor WebSocket Yjs para despliegues tras proxy inverso/TLS (p. ej. `wss://collab.example.com`, #771). Cuando está vacía, el navegador usa `YJS_PORT` en el host actual — y los invitados por enlace de nota usan la URL WS derivada del ajuste `public_url`. Defínela cuando Yjs viva en un host/puerto distinto de `public_url` (dominio de colaboración separado): el CSP del frontend también la necesita para autorizar el origen WS (`hooks.server.ts`). |
| `public_url` | No | *(vacío)* | Ajuste en **Ajustes → Avanzado** (persistido en `system_config`, no en `.env`): URL base públicamente alcanzable del frontend (p. ej. `https://notes.example.com`). Con ella los enlaces de notas compartidas se generan absolutos (`<public_url>/shared/<token>`) y el endpoint de nota compartida devuelve `collab_ws_url = ws(s)://<host de public_url>[:puerto]/yjs` para que invitados remotos alcancen el servidor Yjs del propietario. Sin `public_url`, los enlaces usan el origen del navegador y los invitados asumen `YJS_PORT` en su propio host. Cuando el share tunnel (#2572) está activo, el supervisor escribe aquí la URL efímera `*.trycloudflare.com` — no la edites a mano mientras el túnel corra. |
| `SHARE_TUNNEL_ENABLED` | No | `false` | **Deprecado (#2641).** Ingress público **solo-para-compartir** (#2572): el túnel se alterna en runtime desde **Ajustes → Servicios** o `joidy share-tunnel enable|disable` (flag en `system_config`); los sidecars `share-proxy` + `share-tunnel` siempre forman parte del stack — un nginx whitelist que expone únicamente las páginas `/shared/<token>`, sus assets estáticos y el WebSocket `/yjs` en una URL efímera `https://*.trycloudflare.com` (outbound-only, sin cuenta). La URL se escribe en `public_url` automáticamente, cambia en cada reinicio y los enlaces de sesiones anteriores dejan de funcionar. Compatibilidad: `true` aquí solo actúa como *seed* mientras el flag DB nunca se haya escrito. Ver `docs/share-tunnel.md`. |

> **Aislamiento de red (#1277):** `ai-service` (8002) y `worker` (8001) no publican ningún puerto en el host; solo son accesibles desde la red interna de Docker Compose.

Generación manual de `SECRET_KEY`:

```bash
# Linux/macOS
openssl rand -hex 32

# Python
python3 -c "import secrets; print(secrets.token_hex(32))"
```

---

### 2.3 Gestión de Energía (`docker.sock`, opt-in)

El panel **Ajustes → Servicios** (`/system/power/*`) permite listar, hibernar, despertar y apagar servicios de la stack. **Está desactivado por defecto** como límite de seguridad documentado en [`SECURITY.md`](../SECURITY.md#gestión-de-energía-dockersock--función-opt-in-1278).

| Variable | Requerido | Default | Descripción e implicaciones de seguridad |
|----------|-----------|---------|------------------------------------------|
| `POWER_MANAGEMENT_ENABLED` | No | `false` | Activa la gestión de energía desde la UI (#1278). Cuando es `false`, el socket del motor de contenedores **no se monta** y las rutas de mutación (`/system/power/sleep\|wake\|shutdown`) no se registran. **Riesgo residual al ponerla en `true`:** montar el socket Docker equivale a privilegios de **root en el host**; lee `SECURITY.md` antes de activarla. Con `true`, `joidy up` añade `docker-compose.power.yml` automáticamente (manualmente: `docker compose -f docker-compose.yml -f docker-compose.power.yml up -d`). |
| `DOCKER_SOCK_PATH` | No | `/var/run/docker.sock` | Ruta en el host al socket del motor de contenedores (solo se usa cuando `POWER_MANAGEMENT_ENABLED=true`). En Podman rootless suele ser `/run/user/$(id -u)/podman/podman.sock` (limita el radio de explosión al usuario en lugar de root). `joidy up` lo detecta automáticamente. |
| `DOCKER_GID` | Con Docker + `POWER_MANAGEMENT_ENABLED=true` | *(vacío)* | GID numérico del grupo propietario del socket Docker en Linux (`getent group docker \| cut -d: -f3`). El overlay `docker-compose.power.yml` exige un GID real (`${DOCKER_GID:?}`) y falla si está vacío para no caer nunca al grupo `0` (root). `joidy up` lo detecta automáticamente; no es necesario en Podman rootless. |

---

### 2.4 Proveedores de IA y Tuning (`ai-service`)

Sin ningún proveedor configurado (o con `AI_SERVICE_ENABLED=false`), las funciones de IA (embeddings, chat, clasificación, búsqueda semántica) quedan desactivadas, pero el resto de Joidy funciona con normalidad.

#### Proveedores, modelos y red

| Variable | Requerido | Default | Descripción e implicaciones de seguridad |
|----------|-----------|---------|------------------------------------------|
| `AI_SERVICE_ENABLED` | No | `true` (dev) / `false` (prod) | Habilita o deshabilita todas las llamadas de la API hacia `ai-service`. En producción (`docker-compose.yml`) es `false` por defecto; para activarla en producción arranca también el perfil `ai` (`docker compose --profile ai up -d`). |
| `GEMINI_API_KEY` | No* | *(vacío)* | API key de [Google AI Studio](https://aistudio.google.com/app/apikey). Proveedor por defecto de `LLM_MODEL` y `EMBEDDING_MODEL`. |
| `OPENAI_API_KEY` | No* | *(vacío)* | API key de [OpenAI](https://platform.openai.com/api-keys) (o de un router compatible con OpenAI si usas `OPENAI_BASE_URL`). |
| `OPENAI_BASE_URL` | No | *(vacío)* | URL base personalizada para proveedores compatibles con OpenAI (StandardCompute, LiteLLM, vLLM, etc., p. ej. `https://api.stdcmpt.com/v1`). Debe usar `https://` para hosts remotos (#1330). |
| `ANTHROPIC_API_KEY` | No* | *(vacío)* | API key de [Anthropic](https://console.anthropic.com/) (modelos Claude). |
| `OPENROUTER_API_KEY` | No* | *(vacío)* | API key de [OpenRouter](https://openrouter.ai/settings). |
| `COHERE_API_KEY` | No* | *(vacío)* | API key de [Cohere](https://dashboard.cohere.com/api-keys). |
| `OLLAMA_BASE_URL` | No | `http://host.docker.internal:11434` (compose) / `http://localhost:11434` (`config.py`) | URL de una instancia local de Ollama. `http://` solo se acepta para destinos loopback (`localhost`, `127.0.0.0/8`, `::1`, `host.docker.internal`, `host.containers.internal`); hosts remotos exigen `https://` o `ai-service` rechaza arrancar (#1330). |
| `ALLOW_INSECURE_BASE_URLS` | No | `false` | Opt-out de la política de URL base anterior (#1330): rebaja el rechazo de arranque a una advertencia. **Implicación de seguridad:** enviar `http://` fuera de loopback expone el contenido de tus notas y claves API en texto plano; actívalo solo en redes privadas aisladas (p. ej. Ollama en un contenedor hermano `http://ollama:11434`). |
| `PROVIDER_PROXY_URL` | No | *(vacío)* | Proxy HTTP/HTTPS explícito para los clientes salientes de `ai-service`. Las variables de entorno ambiente `HTTP(S)_PROXY` / `ALL_PROXY` se ignoran a propósito (`trust_env=False`) para evitar desvío silencioso de tráfico; define esta variable solo si los proveedores deben salir a Internet a través de un proxy controlado. |
| `LLM_MODEL` | No | `gemini:gemini-2.0-flash` | Modelo LLM en formato `proveedor:modelo` (p. ej. `gemini:gemini-2.0-flash`, `openai:gpt-4`, `anthropic:claude-3-opus-20240229`, `ollama:llama3`, `openrouter:anthropic/claude-3-opus`). |
| `EMBEDDING_MODEL` | No | `gemini:models/text-embedding-004` | Modelo de embeddings en formato `proveedor:modelo`. |
| `LLM_MAX_TOKENS` | No | `0` | Suelo mínimo para `max_tokens` en llamadas LLM (`0` = usar el valor por defecto del endpoint). Útil con routers de razonamiento (p. ej. StandardCompute) que consumen `max_tokens` en razonamiento oculto antes de emitir contenido. |

*\*Al menos un proveedor configurado es necesario si deseas usar funciones de IA.*

#### Timeouts, reintentos, caché y rate limit

| Variable | Default | Descripción |
|----------|---------|-------------|
| `EMBED_TIMEOUT` | `30` | Timeout en segundos para peticiones de embeddings a proveedores externos. |
| `LLM_TIMEOUT` | `60` | Timeout en segundos para generación LLM. |
| `CONNECT_TIMEOUT` | `5` | Timeout en segundos para establecer la conexión TCP con el proveedor. |
| `MAX_REQUESTS_PER_MINUTE` | `12` | Límite propio de peticiones por minuto de `ai-service` (ajustado al free tier de 15 RPM). |
| `AI_RETRY_MAX_ATTEMPTS` | `5` | Número máximo de reintentos ante errores transitorios del proveedor. |
| `AI_RETRY_BASE_DELAY_SECONDS` | `1.0` | Espera inicial (segundos) del backoff exponencial entre reintentos. |
| `AI_RETRY_MAX_DELAY_SECONDS` | `30.0` | Techo máximo (segundos) del backoff entre reintentos. |
| `CACHE_TTL_SECONDS` | `3600` | TTL en segundos de la caché de respuestas de `ai-service`. |
| `CACHE_MAX_SIZE` | `2048` | Número máximo de entradas en la caché de respuestas de `ai-service`. |

#### Capa de herramientas del agente (`ai-service`, #2549)

Límites duros del bucle de agente (`POST /agent`) y de las llamadas de vuelta al API interna (`/internal/agent-tools`, autenticadas con `X-Internal-Secret`):

| Variable | Default | Descripción |
|----------|---------|-------------|
| `API_BASE_URL` | `http://api:8000` | URL interna con la que `ai-service` alcanza el API para ejecutar herramientas de solo lectura. Solo sobrescribir fuera de Docker Compose. |
| `AGENT_MAX_ITERATIONS` | `8` | Techo absoluto de turnos del proveedor por ejecución del agente; las peticiones solo pueden bajarlo. |
| `AGENT_MAX_TOOL_CALLS_PER_TURN` | `4` | Máximo de llamadas a herramientas ejecutadas por turno del modelo; las excedentes se rechazan y se auditan. |
| `AGENT_TIMEOUT_SECONDS` | `60.0` | Presupuesto total (segundos) de una ejecución del agente, incluyendo proveedor y herramientas. |
| `AGENT_TOOL_TIMEOUT_SECONDS` | `15.0` | Timeout por ejecución individual de herramienta contra el API. |
| `AGENT_TOOL_RESULT_MAX_CHARS` | `8000` | Tamaño máximo del resultado de herramienta que entra al contexto del modelo. |

#### Límites de tamaño de petición (`ai-service`, #1324)

Estos límites evitan que una sola petición agote la cuota de proveedores de pago, consuma memoria excesiva o bloquee el event loop:

| Variable | Default | Descripción |
|----------|---------|-------------|
| `MAX_EMBED_CONTENT_CHARS` | `100000` | Máximo de caracteres por texto enviado a `/embed`. |
| `MAX_CLASSIFY_CONTENT_CHARS` | `10000` | Máximo de caracteres por texto enviado a `/classify`. |
| `MAX_CLASSIFY_TAG_ITEMS` | `100` | Máximo de etiquetas candidatas en `/classify`. |
| `MAX_TAG_CHARS` | `100` | Longitud máxima de cada etiqueta en `/classify`. |
| `MAX_CHAT_MESSAGES` | `50` | Máximo de mensajes por petición de chat. |
| `MAX_CHAT_MESSAGE_CHARS` | `20000` | Longitud máxima de cada mensaje de chat. |
| `MAX_CHAT_CONTEXT_ITEMS` | `50` | Máximo de elementos de contexto adjuntos al chat. |
| `MAX_CHAT_CONTEXT_ITEM_CHARS` | `500` | Longitud máxima de cada elemento de contexto de chat. |
| `MAX_RAG_QUESTION_CHARS` | `1000` | Longitud máxima de la pregunta en `/rag`. |
| `MAX_RAG_TOP_K` | `20` | Límite superior de documentos recuperados (`top_k`) en `/rag`. |
| `MAX_RECAP_NOTE_TITLES` | `50` | Máximo de títulos de nota incluidos en un recap. |
| `MAX_RECAP_TITLE_CHARS` | `200` | Longitud máxima de cada título en un recap. |
| `MAX_CLUSTER_NOTES` | `2000` | Máximo de notas procesadas en `/cluster`. |
| `MAX_CLUSTER_MIN_SAMPLES` | `200` | Valor máximo permitido para `min_samples` en `/cluster`. |

---

### 2.5 Obsidian Vault

| Variable | Requerido | Default | Descripción e implicaciones de seguridad |
|----------|-----------|---------|------------------------------------------|
| `JOIDY_VAULT_PATH` | No | `~/Documentos/notas/mi-vault` | Ruta en el host a un vault existente (ver Sección 2.1). Vacío/placeholder = vault integrado de Joidy, auto-provisionado (#2491). Fallback deprecado: `OBSIDIAN_VAULT_PATH` (#2492). |
| `DAILY_NOTES_FOLDER` | No | `Diario` | Carpeta relativa al vault donde se generan notas diarias. |
| `DAILY_NOTES_DATE_FORMAT` | No | `YYYY-MM-DD` | Preset de formato de fecha para el nombre de archivo y el título de las notas diarias: `YYYY-MM-DD`, `DD-MM-YYYY`, `MM-DD-YYYY`, `DD/MM/YYYY` o `YYYYMMDD`. |
| `VAULT_OBJECTIVES_FOLDER` | No | `Objetivos` | Carpeta relativa al vault para los archivos gestionados de objetivos. |
| `VAULT_SKILLS_FOLDER` | No | `Habilidades` | Carpeta relativa al vault para el resumen generado de habilidades. |
| `VAULT_ATTACHMENTS_FOLDER` | No | `attachments` | Carpeta relativa al vault donde se guardan los adjuntos de notas (imágenes/archivos pegados o arrastrados, #2495). Viajan con la sincronización git del vault. |
| `VAULT_WEBHOOK_SECRET` | No | *(vacío)* | Secreto opcional para validar llamadas a `/webhook/vault` (header `X-Webhook-Secret`). Recomendado si expones la API fuera de localhost. Fallback deprecado: `OBSIDIAN_WEBHOOK_SECRET` (#2492). |

#### Sincronización Git del Vault (`worker`, #768)

Operaciones git del lado del worker sobre el vault (clonado/pull al arrancar, commit con debounce y push periódico). El enlace con el repositorio se gestiona vía `POST /vault/git/link`; estas variables actúan como valores por defecto cuando no existe `.obsidian/plugins/obsidian-git/data.json` (que las sobrescribe si está presente):

| Variable | Requerido | Default | Descripción e implicaciones de seguridad |
|----------|-----------|---------|------------------------------------------|
| `GIT_SYNC_ENABLED` | No | `false` | Activa la tarea de sincronización git en el worker. Desactivada por defecto (el worker no ejecuta ninguna operación git). |
| `GIT_SYNC_AUTO_PUSH` | No | `false` | Habilita el push automático periódico hacia el remoto configurado. |
| `GIT_SYNC_PULL_ON_STARTUP` | No | `true` | Ejecuta `git pull` al arrancar el worker si el vault ya está enlazado. |
| `GIT_SYNC_COMMIT_INTERVAL` | No | `900` | Intervalo mínimo en segundos entre commits automáticos (15 min por defecto; configurable por vault vía `/vault/git/conditions`, #772). |
| `GIT_SYNC_PUSH_INTERVAL` | No | `3600` | Intervalo mínimo en segundos entre pushes automáticos (60 min por defecto; configurable por vault vía `/vault/git/conditions`, #772). |
| `GIT_SYNC_PULL_INTERVAL` | No | `0` | Intervalo en segundos para pulls periódicos (`0` los desactiva; el pull al arranque y los disparadores manuales siguen activos). |
| `IGNORE_OBSIDIAN_GIT_CONFIG` | No | `false` | Si es `true`, ignora los valores de `.obsidian/plugins/obsidian-git/data.json` y usa solo las condiciones almacenadas y los valores por defecto (#772). |
| `GIT_SYNC_BRANCH` | No | *(vacío)* | Rama a sincronizar; vacía usa la rama por defecto del repositorio enlazado. |
| `GIT_SYNC_MERGE_STRATEGY` | No | `merge` | Estrategia al hacer pull (`merge` o `rebase`). |
| `GIT_SYNC_ALLOWED_HOSTS` | No | `github.com` | Lista separada por comas de hosts remotos permitidos (una entrada base también coincide con sus subdominios). **Implicación de seguridad:** fijada a `github.com` por defecto y verificada tanto al enlazar como antes de cada `clone`/`pull`/`push` para impedir que una `repo_url` maliciosa filtre `GITHUB_TOKEN` o el contenido del vault hacia un host atacante. |
| `GIT_SYNC_AUTHOR_NAME` | No | `joidy-bot` | Nombre de autor usado en commits, merges y rebases de sincronización. |
| `GIT_SYNC_AUTHOR_EMAIL` | No | `bot@joidy.local` | Correo de autor usado en commits, merges y rebases de sincronización. |

---

### 2.6 Integraciones

#### GitHub

| Variable | Requerido | Default | Descripción e implicaciones de seguridad |
|----------|-----------|---------|------------------------------------------|
| `GITHUB_CLIENT_ID` | No | *(vacío)* | Client ID de la OAuth App de GitHub (Device Flow y Web Flow). |
| `GITHUB_CLIENT_SECRET` | No | *(vacío)* | Client Secret de la OAuth App de GitHub. **Secreto sensible.** |
| `GITHUB_OAUTH_WEB_URL` | No | *(vacío)* | URL de redirección para el fallback de OAuth Web Flow. |
| `GITHUB_TOKEN` | No | *(vacío)* | Personal Access Token con scope `repo` (método legacy; prefiere OAuth). **Secreto sensible.** |
| `GITHUB_USERNAME` | No | *(vacío)* | Nombre de usuario de GitHub (usado junto al PAT legacy). |
| `GITHUB_WEBHOOK_URL` | No | *(vacío)* | URL pública de callback donde GitHub entregará los webhooks. |
| `GITHUB_WEBHOOK_SECRET` | No | *(vacío)* | Secreto compartido con el que GitHub firma cada entrega (`X-Hub-Signature-256`). Los secretos por repositorio creados durante el alta de webhook tienen prioridad; si no hay ninguno configurado, el endpoint falla cerrado (`fail-closed`, #1318). |

**Obtención de OAuth:**
1. Ir a GitHub Settings → Developer settings → OAuth Apps → New OAuth App
2. Homepage URL: `http://localhost:3000`
3. Authorization callback URL: `http://localhost:8000/integrations/github/callback`
4. Device authorization callback URL: `http://localhost:8000/integrations/github/device`

#### Google (Calendar, Tasks, Gmail, Contacts)

| Variable | Requerido | Default | Descripción e implicaciones de seguridad |
|----------|-----------|---------|------------------------------------------|
| `GOOGLE_CLIENT_ID` | No | *(vacío)* | Client ID del cliente OAuth (Web application) en Google Cloud Console. |
| `GOOGLE_CLIENT_SECRET` | No | *(vacío)* | Client Secret del cliente OAuth de Google. **Secreto sensible.** |
| `GOOGLE_REDIRECT_URI` | No | `http://localhost:8000/integrations/google/callback` | URL de callback registrada en *Authorized redirect URIs*. |
| `GOOGLE_GMAIL_PUBSUB_TOPIC` | No | *(vacío)* | Recurso completo del topic de GCP Pub/Sub para notificaciones push de Gmail (`projects/<project>/topics/<topic>`, #42). Requiere permisos de publicación para `gmail-api-push@system.gserviceaccount.com`. Si está vacía, `POST /integrations/gmail/watch` devuelve 503 pero el polling (`GET /integrations/gmail/messages?since=…`, `/history`) sigue funcionando. |

**Obtención y verificación de Google OAuth:**
1. Ir a [Google Cloud Console → Credentials](https://console.cloud.google.com/apis/credentials) y crear un OAuth client ID (*Web application*).
2. Añadir `GOOGLE_REDIRECT_URI` a *Authorized redirect URIs* y habilitar las APIs Calendar, Tasks, Gmail y People (Contacts).
3. Un cliente en modo *Testing* solo funciona para usuarios de prueba registrados; para producción Google exige verificación de pantalla de consentimiento con URL pública de política de privacidad (ver [`PRIVACY.md`](../PRIVACY.md)).

#### Strava

| Variable | Requerido | Default | Descripción e implicaciones de seguridad |
|----------|-----------|---------|------------------------------------------|
| `STRAVA_CLIENT_ID` | No | *(vacío)* | Client ID de tu app en [Strava API Settings](https://www.strava.com/settings/api). |
| `STRAVA_CLIENT_SECRET` | No | *(vacío)* | Client Secret de tu app de Strava. **Secreto sensible.** |
| `STRAVA_REDIRECT_URI` | No | `http://localhost:8000/integrations/strava/callback` | URL de callback OAuth registrada en Strava. |
| `STRAVA_WEBHOOK_VERIFY_TOKEN` | No | *(vacío)* | Token aleatorio para el handshake de suscripción de webhooks de Strava (#44). Mientras esté vacío, `GET/POST /integrations/strava/webhook` permanecen deshabilitados (404). |

#### Spotify

| Variable | Requerido | Default | Descripción e implicaciones de seguridad |
|----------|-----------|---------|------------------------------------------|
| `SPOTIFY_CLIENT_ID` | No | *(vacío)* | Client ID de tu app en [Spotify Developer Dashboard](https://developer.spotify.com/dashboard). |
| `SPOTIFY_CLIENT_SECRET` | No | *(vacío)* | Client Secret de tu app de Spotify. **Secreto sensible.** |
| `SPOTIFY_REDIRECT_URI` | No | `http://localhost:8000/integrations/spotify/callback` | URL de callback OAuth registrada en Spotify. |

#### Telegram Bot

| Variable | Requerido | Default | Descripción e implicaciones de seguridad |
|----------|-----------|---------|------------------------------------------|
| `TELEGRAM_BOT_TOKEN` | No | *(vacío)* | Token del bot obtenido con `@BotFather`. Déjalo vacío para desactivar la integración. **Secreto sensible.** |
| `TELEGRAM_ALLOWED_USER_ID` | No | *(vacío)* | ID numérico de tu usuario de Telegram (obtenido con `@userinfobot`). Restringe quién puede interactuar con el bot; **altamente recomendado** si activas el bot. |
| `TELEGRAM_WEBHOOK_SECRET` | No | *(vacío)* | Secreto compartido que Telegram envía en `X-Telegram-Bot-Api-Secret-Token` en cada webhook. Opcional pero **recomendado** para impedir peticiones falsificadas a `POST /telegram/webhook`. |

El API expone `POST /telegram/webhook` con los comandos `/note`, `/goal`, `/checkin`, `/ask` y `/status` (ver README → Telegram Bot). Regístralo con `PUT /telegram/webhook` (con JWT) pasando `secret_token=TELEGRAM_WEBHOOK_SECRET`.

#### Web Push (VAPID)

Genera el par de claves con `npx web-push generate-vapid-keys`:

| Variable | Requerido | Default | Descripción e implicaciones de seguridad |
|----------|-----------|---------|------------------------------------------|
| `VAPID_PUBLIC_KEY` | No | *(vacío)* | Clave pública VAPID entregada al navegador para suscribirse a notificaciones push. |
| `VAPID_PRIVATE_KEY` | No | *(vacío)* | Clave privada VAPID usada por la API para firmar envíos Web Push. **Secreto sensible.** |
| `VAPID_CLAIM_EMAIL` | No | `contacto@joidy.dev` | Correo de contacto incluido en el claim `mailto:` de VAPID requerido por los servicios push del navegador. |

---

### 2.7 Copias de Seguridad (Backups)

`joidy up` arranca un sidecar `backup` (perfil `backup` de Compose) que ejecuta `pg_dump -Fc` periódicamente con poda por retención. `docker compose up` plano y `make dev` no lo inician a menos que actives `--profile backup`.

| Variable | Requerido | Default | Descripción e implicaciones de seguridad |
|----------|-----------|---------|------------------------------------------|
| `BACKUP_ENABLED` | No | `true` | Ponlo en `false` para que `joidy up` no inicie el sidecar de copias automáticas. |
| `BACKUP_SCHEDULE` | No | `0 3 * * *` | Expresión cron (`M H DOM MON DOW`) o `@hourly`/`@daily`/`@weekly`/`@monthly`, evaluada en `USER_TIMEZONE`. Por defecto todos los días a las 03:00. |
| `BACKUP_RETENTION_DAYS` | No | `14` | Número de días durante los que se conservan todos los volcados diarios. |
| `BACKUP_RETENTION_WEEKS` | No | `4` | Número de semanas durante las que se conserva el volcado semanal correspondiente a `BACKUP_WEEKLY_DAY`. |
| `BACKUP_WEEKLY_DAY` | No | `0` | Día de la semana elegido para la retención semanal (`0` = domingo … `6` = sábado). |
| `JOIDY_BACKUP_DIR` | No | `<data dir>/backups` | Directorio en el host donde se almacenan los volcados. |
| `BACKUP_ON_START` | No | `false` | Si es `true`, toma una copia inmediatamente al arrancar el sidecar (útil para verificar la configuración). |
| `BACKUP_ENCRYPTION_KEY` | No | *(vacío)* | Frase de paso opcional para cifrar volcados en streaming con AES-256-CBC/PBKDF2 (`*.dump.enc`) antes de tocar disco. **Implicación de seguridad:** sin esta clave los volcados contienen toda la BD en texto plano en disco (permisos `0600`, ver [`SECURITY.md`](../SECURITY.md#copias-de-seguridad)). **Perder la clave hace los volcados cifrados irrecuperables.** |

---

### 2.8 Zona Horaria, Ritual Diario e Idle Watchdog

| Variable | Requerido | Default | Descripción |
|----------|-----------|---------|-------------|
| `USER_TIMEZONE` | No | `UTC` | Zona horaria IANA usada para límites de día (rachas, gamificación, estado de ánimo, cron de backups; p. ej. `America/Santiago`, `Europe/Madrid`, #650). |
| `RITUAL_DAY_CUTOFF_HOUR` | No | `4` | Hora local (`0`–`23`, en `USER_TIMEZONE`) a la que cambia el «día de ritual» (#1808). Antes de esa hora, el Startup sigue perteneciendo al día anterior. |
| `JOIDY_IDLE_TIMEOUT` | No | `15` | Minutos de inactividad (sin conexiones HTTP, sesiones activas en BD ni cambios en el vault) tras los cuales `joidy idle` duerme la stack. Activa el watcher con `joidy idle enable`. |
| `JOIDY_IDLE_POLL_SECONDS` | No | `60` | Intervalo de sondeo en segundos del watcher de inactividad. |

---

### 2.9 Monitorización (Grafana)

| Variable | Requerido | Default | Descripción e implicaciones de seguridad |
|----------|-----------|---------|------------------------------------------|
| `GRAFANA_ADMIN_PASSWORD` | Solo con `docker-compose.monitoring.yml` | *(vacío)* | Contraseña del usuario administrador de Grafana. Genera un valor fuerte (`openssl rand -hex 24`) si activas el stack de monitorización. |

---

### 2.10 Imágenes Docker, Internos Avanzados y Desarrollo

#### Imágenes Docker

| Variable | Default | Descripción e implicaciones de seguridad |
|----------|---------|------------------------------------------|
| `DOCKER_REGISTRY` | `d4mag3` | Namespace/registro de origen para las imágenes `joidy-*` (útil para forks o mirrors privados). |
| `IMAGE_TAG` | `latest` | Etiqueta de imagen. `latest` es mutable; para despliegues reproducibles fíjala a una release (p. ej. `1.1.0-beta.8`), usa `docker-compose.release.yml` o fija por digest `sha256` (ver `SECURITY.md`). |
| `POSTGRES_IMAGE` | `pgvector/pgvector:1.0.0-pg16` | Imagen de PostgreSQL+pgvector. `docker-compose.yml` fija además el digest multi-arch (#1555); sobrescríbela solo si deseas cambiar de versión de forma explícita. |

#### Internos avanzados del API (valores seguros — raramente modificados)

| Variable | Default | Descripción |
|----------|---------|-------------|
| `AI_SERVICE_URL` | `http://ai-service:8002` | URL interna con la que la API alcanza `ai-service`. Solo sobrescribir fuera de Docker Compose. |
| `WORKER_URL` | `http://worker:8001` | URL interna con la que la API alcanza `worker`. Solo sobrescribir fuera de Docker Compose. |
| `YJS_URL` | `http://yjs:8003` | URL interna con la que la API alcanza el servidor WebSocket `yjs` (#771). Solo sobrescribir fuera de Docker Compose. |
| `UPLOAD_DIR` | `data/uploads` | Directorio donde la API guarda archivos subidos. |
| `UPLOAD_MAX_IMAGE_BYTES` | `10485760` (10 MB) | Tamaño máximo en bytes permitido para subidas de imágenes. |
| `UPLOAD_MAX_FILE_BYTES` | `52428800` (50 MB) | Tamaño máximo en bytes permitido para subidas de archivos generales. |
| `LOG_DIR` | `data/logs` | Directorio de logs de aplicación dentro del contenedor `api`. |
| `LOG_LEVEL` | `INFO` | Verbosidad del log del backend (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`). También ajustable en caliente desde Settings → Developer (#2553). |
| `XP_TABLE_JSON` | *(tabla interna)* | Objeto JSON que sobrescribe premios de XP por evento (p. ej. `{"note_created":10,"note_edited":5,"daily_activity":15,"goal_completed":50}`); se fusiona sobre `DEFAULT_XP_TABLE` en `api/services/gamification_engine.py`. |
| `EMBEDDING_RETRY_MAX_ATTEMPTS` | `8` | Reintentos máximos del pipeline de embeddings antes de mover un fallo a dead-letter. |
| `EMBEDDING_RETRY_BASE_SECONDS` | `60` | Espera base en segundos entre reintentos de embeddings. |

> Las variables internas exclusivas del servicio `worker` (`API_URL`, `VAULT_PATH`, `EVENT_LOG_PATH`, `MAX_NOTE_FILE_SIZE`, `CALENDAR_SYNC_INTERVAL`, `WORKER_BIND_ADDR`) son cableado interno de `docker-compose.yml` y no se listan como configuración de operador en `.env.example`.

#### Desarrollo (`docker-compose.dev.yml`)

| Variable | Default | Descripción |
|----------|---------|-------------|
| `ESBUILD_WORKERS` | `2` | Limita el paralelismo de esbuild/Vite (`GOMAXPROCS`) en el contenedor de desarrollo del frontend para evitar bucles OOM bajo límites de memoria cgroup. |

---

## 3. Archivos de Configuración del Código

Cada servicio Python carga su configuración mediante `pydantic_settings.BaseSettings` (`extra="ignore"`), leyendo el archivo `.env` (o `JOIDY_ENV_FILE` en `api/config.py`, #991):

- **`api/config.py`**: base de datos, URLs internas, secretos (`SECRET_KEY`, `INTERNAL_SECRET`, `INTERNAL_API_TOKEN`), CORS/proxies (`CORS_ALLOWED_ORIGINS`, `TRUSTED_PROXIES`), gestión de energía, autenticación JWT/bcrypt, vault, integraciones OAuth/webhooks, Web Push, zona horaria y ritual diario.
- **`ai-service/config.py`**: claves y URLs de los 6 proveedores de IA, validación estricta de `OPENAI_BASE_URL` / `OLLAMA_BASE_URL` (#1330), proxy explícito, selección de modelos, timeouts, reintentos, caché y límites de petición (#1324).
- **`worker/config.py`**: URLs internas, ruta del vault, `INTERNAL_API_TOKEN`, registro persistente de eventos SQLite, tamaño máximo de nota, intervalo de sincronización de Google Calendar, zona horaria y hora de corte del ritual.

---

## 4. Configuración desde la Web

### 4.1 Panel de Settings

Accesible mediante el ícono de engranaje en el header:

1. **Apariencia**: tema (oscuro/claro), formato de hora (12h/24h), colores de acento, paquete de iconos (Lucide/Phosphor).
2. **Vault**: directorio del vault, carpeta Joidy, escritura en vault nativo.
3. **Integraciones**: GitHub, Google, Strava, Spotify y Telegram Bot.
4. **IA**: proveedor y clave API.
5. **Servicios**: estado y control de energía (cuando `POWER_MANAGEMENT_ENABLED=true`).

### 4.2 API Endpoints

```bash
# Obtener configuración
GET /config/

# Actualizar configuración
POST /config/

# Lista de claves disponibles
GET /config/keys
```

---

## 5. Docker Compose

Los contenedores reciben sus variables desde `.env` (o `${JOIDY_ENV_FILE:-./.env}` en instalaciones de sistema). El archivo `.env` se monta dentro del contenedor `api` como `/app/.env` para permitir actualizaciones desde el panel de Ajustes, y los datos persistentes se montan en `${JOIDY_DATA_DIR:-./data}`.

Overlays opcionales:
- `docker-compose.dev.yml`: desarrollo con hot reload (`make dev`).
- `docker-compose.power.yml`: monta el socket del motor de contenedores cuando `POWER_MANAGEMENT_ENABLED=true`.
- `docker-compose.monitoring.yml`: stack de monitorización (Prometheus + Grafana).
- `docker-compose.release.yml`: imágenes fijadas a una release específica.

---

## 6. Desarrollo vs Producción

### 6.1 Development (`APP_ENV=development`)

- Hot reload activo y volúmenes montados para código (`make dev`).
- `AI_SERVICE_ENABLED=true` por defecto en `docker-compose.dev.yml`.
- Si `CORS_ALLOWED_ORIGINS` está vacía, se permiten orígenes sin credenciales.

### 6.2 Production (`APP_ENV=production`)

- Imágenes optimizadas sin mounts de código (`joidy up` / `docker-compose.yml`).
- `AUTH_PASSWORD` e `INTERNAL_SECRET` son obligatorios.
- `AI_SERVICE_ENABLED=false` por defecto (activar con `--profile ai`).
- Define explícitamente `CORS_ALLOWED_ORIGINS` y, si estás detrás de un proxy inverso con TLS, configura `TRUSTED_PROXIES` y `PUBLIC_API_URL`.

---

## 7. Seguridad

### 7.1 No commitear `.env`

`.env` y `data/` están ignorados en `.gitignore`. Nunca subas secretos al repositorio.

### 7.2 Variables sensibles

Trata las siguientes variables como secretos (no las compartas ni las registres en logs):

- **Núcleo y BD:** `SECRET_KEY`, `AUTH_PASSWORD`, `INTERNAL_SECRET`, `INTERNAL_API_TOKEN`, `POSTGRES_PASSWORD`, `DATABASE_URL`
- **Backups y monitorización:** `BACKUP_ENCRYPTION_KEY`, `GRAFANA_ADMIN_PASSWORD`
- **Proveedores de IA:** `GEMINI_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`, `COHERE_API_KEY`
- **Integraciones y webhooks:** `GITHUB_CLIENT_SECRET`, `GITHUB_TOKEN`, `GITHUB_WEBHOOK_SECRET`, `GOOGLE_CLIENT_SECRET`, `STRAVA_CLIENT_SECRET`, `STRAVA_WEBHOOK_VERIFY_TOKEN`, `SPOTIFY_CLIENT_SECRET`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, `VAULT_WEBHOOK_SECRET`, `VAPID_PRIVATE_KEY`

Para detalles sobre cifrado en reposo, política de divulgación, `docker.sock` y seguridad de copias de seguridad, consulta [`SECURITY.md`](../SECURITY.md).

---

## 8. Troubleshooting

### 8.1 Vault Path no existe

```
Error: Vault path does not exist
```

**Solución:** Verifica que `JOIDY_VAULT_PATH` existe en el host y es una ruta absoluta (o usa `joidy up` para expandir `~`).

### 8.2 API Key inválida o proveedor rechazado al arrancar

```
Error: Invalid API key
```

**Solución:** Verifica la clave en el panel del proveedor correspondiente y confirma que `LLM_MODEL` / `EMBEDDING_MODEL` coinciden con un proveedor configurado. Si `ai-service` rechaza arrancar por `OPENAI_BASE_URL` u `OLLAMA_BASE_URL`, asegúrate de usar `https://` para hosts remotos (o evalúa `ALLOW_INSECURE_BASE_URLS=true` solo en una red privada aislada).

### 8.3 Puerto en uso

```
Error: Port already in use
```

**Solución:** Cambia `FRONTEND_PORT` o `API_PORT` en `.env`.
