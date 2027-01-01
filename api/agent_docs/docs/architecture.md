<p align="center">
  <img src="assets/joidy-mark.svg" alt="Joidy" width="56">
</p>

# Joidy - Arquitectura del Sistema

## Metadata

```yaml
project: Joidy
type: Sistema de Gestión del Conocimiento con Gamificación
version: 2.5.1
framework: Monorepo Docker
services: 5 (+ postgres, backup opcional)
database: PostgreSQL 16 + pgvector
primary_language: Python (API, Worker, AI) + TypeScript (Frontend)
```

## 1. Resumen Ejecutivo

Joidy es un sistema personal de gestión del conocimiento (PKM) autoalojado que integra:
- **Gestión de notas** con sincronización bidireccional controlada con Obsidian
- **Grafo de conocimiento** basado en tags y co-ocurrencias precalculadas
- **Sistema de objetivos** con múltiples temporalidades, modos de fallo (rollover/snowball) y evaluación periódica
- **Ritual diario y modo Focus** con sesiones diarias, shortlist y seguimiento de distracciones
- **Rachas personales** con check-ins, modo snowball y freezes
- **Gamificación** con economía de XP (rendimientos decrecientes intra-día), niveles 1–100, logros y evolución de planta
- **Calendario e integraciones** (GitHub, Google Calendar/Tasks/Gmail/Contacts, Strava, Spotify, Telegram, Web Push)
- **IA multiproveedor** para embeddings, clasificación, búsqueda semántica (RAG), chat, clustering y sugerencias de planificación

## 2. Diagrama de Arquitectura

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                               JOIDY SYSTEM                                   │
├──────────────────────────────────────────────────────────────────────────────┤
│                                                                              │
│  Host (BIND_ADDR=127.0.0.1)                      Red interna Docker          │
│  ┌──────────────┐  HTTP / WS  ┌──────────────┐  X-Internal-Secret  ┌──────────────┐
│  │   FRONTEND   │◀───────────▶│     API      │◀───────────────────▶│  AI SERVICE  │
│  │  SvelteKit   │             │   FastAPI    │  (perfil `ai`)      │   FastAPI    │
│  │  :3000       │             │   :8000      │                     │   :8002      │
│  └─────┬────────┘             └──┬────┬───▲──┘                     └──────┬───────┘
│        │ WS y-websocket         │    │   │                               │
│        │          SQLAlchemy     │    │   │ INTERNAL_API_TOKEN            │ SQLAlchemy
│        ▼ colaborativa            ▼    │   │ (HTTP -> api:8000)            ▼
│  ┌──────────────┐                │    │   │                               │
│  │    YJS       │                │    │   │                               │
│  │  Node + Yjs  │───▶ api:8000   │    │   │                               │
│  │   :8003      │                │    │   │                               │
│  └──────────────┘                │    │   │                               │
│    X-Internal-Secret -> /internal/collab (auth + persistencia CRDT)      │
│  ┌───────────────────────────────┴────┼───┼───────────────────────────────┴──┐
│  │                 DATABASE — PostgreSQL 16 + pgvector                       │
│  │                     (contenedor `postgres`, :5432)                        │
│  └───────────────────────────────┬────┼───┼──────────────────────────────────┘
│                                  │    │   │
│          (perfil `backup`)       ▼    │   │
│                           ┌───────────┐   │   ┌──────────────┐
│                           │  BACKUP   │   └───│    WORKER    │
│                           │ pg_dump   │       │   asyncio    │
│                           └───────────┘       │ :8001 (int.) │
│                                       │       └──────┬───────┘
│       /vault (rw, carpetas            │              │ /vault:rw
│               gestionadas)            ▼              ▼ (git sync #768)
│                               ┌──────────────────────────────┐
│                               │        OBSIDIAN VAULT        │
│                               │            (Mount)           │
│                               └──────────────────────────────┘
└──────────────────────────────────────────────────────────────────────────────┘
```

## 3. Servicios

### 3.1 Frontend

| Atributo | Valor |
|----------|-------|
| Puerto host | `${BIND_ADDR:-127.0.0.1}:${FRONTEND_PORT:-3000}` → `:3000` |
| Framework | SvelteKit + Vite + TypeScript (`@sveltejs/adapter-node` en producción) |
| Puerto interno | 3000 |
| Dependencias | `api` (`condition: service_started`) |
| Health check | `node -e "fetch('http://localhost:3000')..."` (cada 10s) |

**Responsabilidades:**
- Renderizado de la interfaz de usuario (SPA/SSR con `@sveltejs/adapter-node`)
- Gestión de estado con Svelte stores (`frontend/src/lib/stores/`)
- Comunicación REST y WebSocket (`/ws`) con la API
- Soporte offline / PWA (`manifest.json`, `offline/`)

**Rutas definidas (`frontend/src/routes/`):**
```
frontend/src/routes/
├── +layout.svelte              # Shell global, sidebar, header, auth gate
├── +page.svelte                # Dashboard principal
├── layout.css                  # Estilos base del layout
├── ai/+page.svelte             # Chat IA (dev-gated)
├── analytics/+page.svelte      # Analíticas de actividad, XP y hábitos
├── calendar/+page.svelte       # Calendario y tareas (sincronización Google Calendar)
├── contactos/+page.svelte      # Contactos de Google (dev-gated)
├── focus/+page.svelte          # Modo Focus v2 y sesiones de concentración
├── gmail/+page.svelte          # Cliente Gmail integrado
├── goals/
│   ├── +page.svelte            # Listado de objetivos (cola de ejecución vía
│   │                           # appHeaderTabs + GET /goals/execution-queue)
│   ├── [id]/+page.svelte       # Detalle y edición de objetivo
│   └── review/+page.svelte     # Revisión periódica de objetivos
├── graph/+page.svelte          # Grafo de conocimiento (co-ocurrencia de tags)
├── manifest.json/+server.ts    # Manifiesto PWA dinámico
├── notes/+page.svelte          # Listado y editor TipTap de notas
├── offline/+page.svelte        # Vista de respaldo sin conexión
├── settings/+page.svelte       # Configuración, integraciones y servicios
├── shared/[token]/+page.svelte # Nota compartida por enlace público
├── skills/+page.svelte         # Árbol de habilidades
├── spotify/+page.svelte        # Integración Spotify (dev-gated)
├── strava/+page.svelte         # Integración Strava (dev-gated)
├── streaks/+page.svelte        # Rachas personales y check-ins
├── timers/+page.svelte         # Temporizadores / Pomodoro
└── today/+page.svelte          # Ritual diario y vista de hoy
```

**Volúmenes de desarrollo (`docker-compose.dev.yml`):**
```yaml
volumes:
  - ./frontend:/app            # Hot reload (Vite dev)
  - /app/node_modules          # Dependencias aisladas en contenedor
```

---

### 3.2 API

| Atributo | Valor |
|----------|-------|
| Puerto host | `${BIND_ADDR:-127.0.0.1}:${API_PORT:-8000}` → `:8000` |
| Framework | FastAPI (Python 3.12, Uvicorn) |
| Puerto interno | 8000 |
| Dependencias | `postgres` (`condition: service_healthy`) |
| Health check | `curl -f http://localhost:8000/health/ready` (cada 10s, `start_period: 20s`); liveness en `GET /health` |

**Responsabilidades:**
- API REST completa y canal WebSocket en tiempo real (`/ws`)
- Autenticación JWT (acceso + refresh rotatorio) y autenticación servicio-a-servicio
- Lógica de negocio y acceso a PostgreSQL + `pgvector`
- Integración con `ai-service`, `worker` y servicios externos (OAuth y webhooks)
- Escritura de carpetas gestionadas del vault (`joidy_vault_writer`, `inbox_service`)
- Evaluación periódica de objetivos activos en segundo plano (`_goal_evaluation_loop`, cada 60s)
- Servicio seguro de archivos subidos (`/uploads` mediante `SafeStaticFiles`)

**Stack de middlewares (`api/main.py`, de exterior a interior):**
1. `SecurityHeadersMiddleware` — cabeceras de seguridad en todas las respuestas (incluyendo preflights CORS, 429 y 500)
2. `RequestIdMiddleware` — asignación/propagación de `X-Request-Id`
3. `CorsSafetyMiddleware` — garantiza cabeceras CORS en rutas de error no capturadas
4. `CORSMiddleware` — orígenes controlados por `CORS_ALLOWED_ORIGINS` (fallback `*` solo fuera de producción)
5. `MetricsMiddleware` — métricas Prometheus envolviendo al rate limiter para contabilizar también los 429
6. `RateLimitMiddleware` — limitación por ventana deslizante y bloqueo progresivo de login
7. `RequestTimingMiddleware` — cabecera `X-Process-Time` y alerta de peticiones lentas (`>= 500ms`)
8. `GZipMiddleware` — compresión para respuestas `>= 1024` bytes

**Excepciones de dominio y traducción HTTP (`api/services/exceptions.py`, `api/main.py`, #2049):**

La capa de servicios lanza excepciones de dominio agnósticas al transporte (subclases de `DomainError` en `api/services/exceptions.py`) en lugar de `fastapi.HTTPException`, permitiendo reutilizar la lógica de negocio fuera de FastAPI (worker, CLI, pruebas unitarias). `api/main.py` registra un manejador global (`domain_error_exception_handler`) que traduce cada `DomainError` a `JSONResponse({"detail": exc.detail}, status_code=..., headers=exc.headers)` consultando `DOMAIN_EXCEPTION_STATUS_MAP` a lo largo del MRO de la excepción, manteniendo intactos los routers y los contratos HTTP:

| Excepción (`api/services/exceptions.py`) | Código HTTP | Uso / Semántica |
|------------------------------------------|-------------|-----------------|
| `GoalNotFound` | `404` | El objetivo referenciado no existe (`api/services/goal_service.py`) |
| `GoalSelfParentError` | `400` | Un objetivo no puede ser su propio padre (`api/services/goal_service.py`) |
| `GoalParentCycleError` | `400` | La asignación de padre introduciría un ciclo (`api/services/goal_service.py`) |
| `GoalParentNotFoundError` | `400` | El objetivo padre indicado no existe (`api/services/goal_service.py`) |
| `InvalidGoalParent` | `400` | Base para errores de jerarquía de objetivos |
| `ResourceNotFoundError` | `404` | Base semántica reutilizable: recurso inexistente |
| `ValidationError` | `400` | Base semántica reutilizable: invariante o entrada inválida |
| `ConflictError` | `409` | Base semántica reutilizable: conflicto de estado |
| `UnprocessableDomainError` | `422` | Base semántica reutilizable: operación de dominio no procesable |
| `AuthenticationError` | `401` | Base semántica reutilizable: sin autenticación o credencial inválida |
| `ForbiddenError` | `403` | Base semántica reutilizable: autenticado sin permisos |
| `DomainError` (sin mapeo) | `500` | Fallback defensivo si una subclase no hereda de ninguna base mapeada |

Migración incremental (#2049): `api/services/goal_service.py` es el módulo de referencia migrado; quedan pendientes para PRs de seguimiento `api/services/ritual_service.py`, `api/services/oauth_flow.py` y `api/services/auth_service.py`.

**Inventario completo de routers registrados (`api/main.py`):**

La API registra **49 módulos de routers** (42 en `api/routers/` + 7 en `api/routers/integrations/`), lo que equivale a **58 sitios de llamada `app.include_router(...)`** (57 activos en tiempo de ejecución; la bifurcación `system.router` / `system.disabled_router` es mutuamente excluyente según `POWER_MANAGEMENT_ENABLED`, y `vault_webhook` registra además el alias deprecado `deprecated_router` desde #2492).

| Módulo | Prefijo | Autenticación | Propósito |
|--------|---------|---------------|-----------|
| `auth` | `/auth` | Pública / JWT según ruta | Login, refresh rotatorio, logout y estado de sesión |
| `sessions` (`router` + `admin_router`) | `/auth/sessions`, `/users/{user_id}/sessions` | JWT en `router`; `admin_router` con chequeo de rol por endpoint | Listado y revocación de sesiones propias (familias de refresh tokens); revocación admin de todas las sesiones de un usuario (#2588) |
| `pairing` | `/auth/pair` | JWT en `/start` y `/status`; `/redeem` público con rate limit estricto y lockout por fallos | Vinculación de la app móvil por QR: código de un solo uso de 10 min que se canjea por una sesión JWT etiquetada con `device_name` (#2741) |
| `config` | `/config` | JWT en lectura/escritura; `/setup-status` y `/setup` públicas | Configuración del sistema y asistente inicial |
| `notes` | `/notes` | `get_current_user_or_internal` | CRUD de notas, WikiLinks, tags y embeddings |
| `collaboration` (`shared_router` + `router` + `internal_router`) | `/notes/shared`, `/notes`, `/internal/collab` | `get_current_user` en `router`; `shared_router` público por token de enlace; `internal_router` por `X-Internal-Secret`/token interno | Edición colaborativa Yjs: shares de notas, autorización WS y persistencia CRDT (#771) |
| `internal_tools` | `/internal/agent-tools` | `X-Internal-Secret` por ruta (como `/internal/collab`) | Ejecución de herramientas del agente IA (solo lectura) desde ai-service (#2549) |
| `agent_tools` | `/agent-tools` | `get_current_user` | Cara user-facing del agente (#2552): catálogo/settings de tools, acciones pendientes (confirmar/rechazar escrituras) y chat con tool loop |
| `share_tunnel` (`router` + `internal_router`) | `/share-tunnel`, `/internal/share-tunnel` | `get_current_user` en `router`; `internal_router` por `X-Internal-Secret`/token interno | Ingress público share-only: registro/desregistro de la URL efímera `*.trycloudflare.com` del túnel cloudflared y estado para Settings/CLI (#2572) |
| `vault` | `/vault` | `get_current_user_or_internal` | Estado y sincronización del vault Obsidian |
| `folders` | `/folders` | `get_current_user` | Carpetas del vault |
| `tags` | `/tags` | `get_current_user` | Gestión de tags y grafo de co-ocurrencias |
| `skills` | `/skills` | `get_current_user` | Árbol de habilidades derivado de tags |
| `goals` | `/goals` | `get_current_user` | Objetivos temporales, rollover/snowball y cola de ejecución |
| `inbox` | `/inbox` | `get_current_user` | Bandeja de entrada unificada y carpeta inbox gestionada |
| `gamification` | `/gamification` | `get_current_user` | XP, niveles, rachas y evolución de planta |
| `achievements` | `/achievements` | `get_current_user` | Logros y desbloqueos |
| `personal_streaks` | `/personal-streaks` | `get_current_user` | Rachas personales, check-ins y freezes |
| `mood` | `/mood` | `get_current_user` | Registro diario de estado de ánimo |
| `planning` | `/planning` | `get_current_user` | Planificación y asignaciones de objetivos |
| `calendar_tasks` | `/calendar` | `get_current_user` | Tareas de calendario, recurrencias y sincronización |
| `ritual` | `/ritual` | `get_current_user` | Ritual diario (startup, cierre del día) |
| `shortlist` | `/ritual` | `get_current_user` | Shortlist diaria bajo el prefijo `/ritual` |
| `focus` | `/focus` | `get_current_user` | Sesiones y reglas de Modo Focus v2 |
| `ai` | `/ai` | `get_current_user` | Proxy autenticado hacia `ai-service` (chat, RAG, clasificación) |
| `agent_memories` | `/ai/memories` | `get_current_user` | CRUD y controles de privacidad de la memoria del agente (listar, crear, editar, olvidar, exportar, toggles por categoría, destilación opt-in desde notas) (#2551) |
| `analytics` | `/analytics` | `get_current_user` | Analíticas agregadas |
| `stats` | `/stats` | `get_current_user` | Estadísticas generales |
| `metrics` | `/metrics` | `get_current_user` | Métricas Prometheus de la API |
| `export` | `/export` | `get_current_user` | Exportación de datos |
| `sync` | `/sync` | `get_current_user` | Sincronización cliente/offline |
| `push` | `/push` | `get_current_user` | Suscripciones y envíos Web Push (VAPID) |
| `upload` | `/upload` | `get_current_user` | Subida validada de imágenes y archivos |
| `user_settings` | `/user-settings` | `get_current_user` | Preferencias del usuario |
| `diagnostics` | `/diagnostics` | `get_current_user` | Logs de servicios, bundle de diagnósticos redactado, contexto de agente y nivel de log (#2553) |
| `users` | `/users` | `get_current_user` global; `require_admin` en CRUD administrativo, `require_user` en `/users/me` | CRUD de usuarios solo-admin, perfil self-service y cambio de contraseña (#2587) |
| `system` | `/system/power` | `get_current_user` | Gestión de energía de contenedores (`router` si `POWER_MANAGEMENT_ENABLED=true`, si no `disabled_router`) |
| `websocket` | `/ws` | Subprotocolo `Sec-WebSocket-Protocol` (`["bearer", token]`) | Eventos en tiempo real |
| `vault_webhook` | `/webhook/vault` (alias deprecado `/webhook/obsidian`) | `VAULT_WEBHOOK_SECRET` o JWT | Webhooks de cambios del vault (p. ej. desde Obsidian) |
| `telegram` | `/telegram` | `/webhook` por `X-Telegram-Bot-Api-Secret-Token`; gestión con JWT | Bot de captura rápida y notificaciones |
| `integrations.github` (`webhook_router` + `router`) | `/integrations/github` | `/webhook` por HMAC `X-Hub-Signature-256`; resto con JWT | OAuth, repos, issues/PRs y webhooks de GitHub |
| `integrations.google` | `/integrations/google` | Por ruta (`/callback` público; resto con JWT) | OAuth Google, Calendar y Tasks |
| `integrations.gmail` (`callback_router` + `router`) | `/integrations/gmail` | `/accounts/callback` público con estado HMAC; resto con JWT | Cliente Gmail, envío y watch Pub/Sub |
| `integrations.contacts` | `/integrations/contacts` | `get_current_user` | Lectura de Google Contacts (People API) |
| `integrations.strava` | `/integrations/strava` | Por ruta (`/callback` y `/webhook` públicos; resto con JWT) | OAuth, actividades, XP y webhooks de Strava |
| `integrations.spotify` | `/integrations/spotify` | Por ruta (`/callback` público; resto con JWT) | OAuth, reproducción, playlists y top tracks |
| `integrations.health` | `/integrations/health` | Por ruta (`GET` con JWT; `POST /check` acepta JWT o token interno) | Snapshot de salud de integraciones: probes, latch de notificación y broadcast WS (#2515) |

Además, `api/main.py` define directamente: `GET /`, `GET /health`, `GET /health/ready`, `GET /health/cache` (JWT), `GET /debug` (JWT; devuelve 404 en producción) y el montaje `GET /uploads/*` (`SafeStaticFiles`, requiere JWT).

**Estructura de directorios (`api/`):**
```
api/
├── main.py                      # App FastAPI, lifespan, middlewares, routers
├── config.py                    # Pydantic Settings (.env / JOIDY_ENV_FILE)
├── database.py                  # Motor SQLAlchemy + pgvector + Alembic
├── encryption.py                # Cifrado en reposo de secretos/tokens
├── logging_config.py            # Configuración de logs estructurados
├── repositories.py              # Repositorios de acceso a datos
├── middleware/                  # Middlewares HTTP
│   ├── correlation_id.py
│   ├── metrics.py
│   ├── rate_limit.py
│   ├── request_id.py
│   └── security_headers.py
├── routers/                     # 42 routers + 7 de integraciones
│   ├── achievements.py, agent_docs.py, agent_tools.py, ai.py, analytics.py, auth.py,
│   ├── calendar_tasks.py, collaboration.py, config.py, export.py, focus.py, folders.py,
│   ├── gamification.py, goals.py, internal_tools.py, diagnostics.py,
│   ├── inbox.py, metrics.py, mood.py, notes.py, pairing.py, vault_webhook.py,
│   ├── personal_streaks.py, planning.py, push.py, ritual.py, sessions.py,
│   ├── share_tunnel.py, shortlist.py,
│   ├── skills.py, stats.py, sync.py, system.py, tags.py, telegram.py,
│   ├── upload.py, user_settings.py, users.py, vault.py, websocket.py
│   └── integrations/
│       ├── contacts.py
│       ├── github.py
│       ├── gmail.py
│       ├── google.py
│       ├── health.py
│       ├── spotify.py
│       └── strava.py
├── services/                    # 68 módulos de lógica de negocio + email_providers/
│   ├── agent_tools.py, auth_service.py, gamification_engine.py, xp_curve.py, goal_service.py,
│   ├── note_service.py, personal_streak_service.py, ritual_service.py,
│   ├── focus_service.py, tag_graph.py, skill_tree.py, embedding_service.py,
│   ├── embedding_retry.py, response_cache.py, joidy_vault_writer.py,
│   ├── sync_service.py, sanitizer.py, http_client.py, diagnostics_service.py, ...
│   └── email_providers/         # base.py, gmail.py
├── models/                      # 32 módulos SQLAlchemy ORM (50 tablas)
├── alembic/
│   ├── env.py
│   └── versions/                # Migraciones de esquema (make migrate)
└── tests/                       # Suite pytest
```

**Volúmenes (`docker-compose.yml` y `docker-compose.dev.yml`):**
```yaml
# Producción (docker-compose.yml)
volumes:
  - ${JOIDY_DATA_DIR:-./data}/db:/data/db
  - ${JOIDY_DATA_DIR:-./data}/uploads:/data/uploads
  - ${JOIDY_ENV_FILE:-./.env}:/app/.env          # Lectura/escritura (routers/config.py)
  - ${JOIDY_VAULT_PATH:-${OBSIDIAN_VAULT_PATH:-./data/vault}}:/vault  # Lectura/escritura (carpetas gestionadas)

# Desarrollo (docker-compose.dev.yml añade)
  - ./api:/app                                   # Hot reload con uvicorn --reload
```

**Configuración por defecto (`api/config.py`):**
```python
database_url: str = "postgresql+psycopg2://joidy:joidy@postgres:5432/joidy"
ai_service_url: str = "http://ai-service:8002"
ai_service_enabled: bool = True  # En docker-compose.yml (prod) por defecto false
worker_url: str = "http://worker:8001"
secret_key: str = ""  # Obligatoria en producción (no placeholder)
internal_secret: str = ""  # API -> ai-service (X-Internal-Secret)
internal_api_token: str = ""  # Worker -> API (Bearer)
app_env: str = "development"  # En docker-compose.yml (prod) por defecto production
cors_allowed_origins: str = ""
trusted_proxies: str = ""
power_management_enabled: bool = False
embedding_retry_max_attempts: int = 8
embedding_retry_base_seconds: int = 60
upload_dir: str = "data/uploads"
upload_max_image_bytes: int = 10 * 1024 * 1024  # 10 MB
upload_max_file_bytes: int = 50 * 1024 * 1024  # 50 MB
log_dir: str = "data/logs"
auth_password: str = ""  # Hash bcrypt; obligatoria en producción
access_token_expire_minutes: int = 720  # 12h
refresh_token_expire_days: int = 7
vault_path: str = "/vault"
daily_notes_folder: str = "Diario"
vault_objectives_folder: str = "Objetivos"
vault_skills_folder: str = "Habilidades"
user_timezone: str = "UTC"
ritual_day_cutoff_hour: int = 4
```

---

### 3.3 AI Service

| Atributo | Valor |
|----------|-------|
| Puerto | 8002 (solo red interna Docker; sin puerto publicado en el host) |
| Perfil Compose | `profiles: ["ai"]` (opt-in en producción con `--profile ai`; activo en `make dev`) |
| Framework | FastAPI (Python 3.12) |
| Dependencias | `postgres` (`condition: service_healthy`) |
| Health check | `GET http://localhost:8002/health` (cada 10s, `start_period: 15s`) |

**Responsabilidades:**
- Generación de embeddings vectoriales y clasificación automática de notas
- Búsqueda semántica (RAG), chat contextual, resúmenes diarios, sugerencias de planificación y clustering
- Factoría multiproveedor (`clients/`) con soporte para **6 proveedores**: Gemini, OpenAI (y compatibles vía `OPENAI_BASE_URL`), Anthropic, Cohere, Ollama y OpenRouter
- Fallback entre proveedores, reintentos, circuit breaker, caché de respuestas, rate limiting y seguimiento de costos

**Middlewares (`ai-service/main.py`):**
- `InternalAuthMiddleware`: exige `X-Internal-Secret` en todos los endpoints excepto `/health` y `/metrics` (fail-closed con `503` en producción si falta `INTERNAL_SECRET`)
- `CORSMiddleware`: orígenes configurados por `CORS_ALLOWED_ORIGINS`
- `CorrelationMiddleware`: propaga `X-Request-ID`

**Endpoints:**
```
GET  /health         # Health check (público en red interna)
GET  /metrics        # Métricas Prometheus (público en red interna)
GET  /providers      # Proveedores disponibles y estado de configuración
GET  /usage          # Estadísticas mensuales de uso y costos
POST /embed          # Generar embedding vectorial
POST /classify       # Clasificar nota / sugerir tags
POST /rag            # Búsqueda semántica (RAG)
POST /daily-recap    # Resumen diario generado por IA
POST /plan-suggest   # Sugerencias de planificación
POST /cluster        # Agrupación semántica de notas
POST /chat           # Chat conversacional con contexto
```

**Estructura (`ai-service/`):**
```
ai-service/
├── main.py              # App FastAPI, middlewares y endpoints
├── config.py            # Settings (claves de proveedores, límites, timeouts)
├── database.py          # Acceso SQLAlchemy a PostgreSQL/pgvector
├── clients/             # Factoría multiproveedor
│   ├── factory.py       # Selección y pooling de clientes
│   ├── fallback.py      # Cadena de respaldo
│   ├── base.py          # Interfaz base y parseo
│   ├── gemini.py        # Google Gemini
│   ├── openai.py        # OpenAI / endpoints compatibles
│   ├── anthropic.py     # Anthropic Claude
│   ├── cohere.py        # Cohere
│   ├── ollama.py        # Ollama (modelos locales)
│   ├── openrouter.py    # OpenRouter
│   ├── prompts.py       # Prompts del sistema
│   ├── retry.py         # Política de reintentos
│   └── httpx_utils.py   # Validación de URLs base y proxy
├── circuit_breaker.py   # Circuit breaker para LLM y embeddings
├── rate_limiter.py      # Rate limiting por proveedor/local
├── response_cache.py    # Caché TTL de respuestas
├── cost_tracker.py      # Registro de uso y costos
├── plan_suggest.py      # Construcción y parseo de prompts de planificación
├── logging_config.py    # Logs y correlation ID
└── tests/               # Suite pytest
```

---

### 3.4 Worker

| Atributo | Valor |
|----------|-------|
| Puerto | 8001 (solo red interna Docker; sin puerto publicado en el host) |
| Framework | Python `asyncio` + servidor HTTP ligero (`metrics_server.py`) |
| Dependencias | `postgres` (`condition: service_healthy`) |
| Health check | `curl -f http://localhost:8001/health` (cada 10s, `start_period: 15s`) |

**Responsabilidades:**
- Supervisión de 4 tareas concurrentes en `worker/main.py` (`_supervise`, reinicio con backoff exponencial hasta 5 intentos consecutivos):
  1. `vault_watcher`: observa `/vault` (montado `/vault:rw` desde #768) e importa cambios `.md` hacia la API
  2. `daily_writer`: dispara la generación diaria de archivos del vault al corte del día ritual (`RITUAL_DAY_CUTOFF_HOUR`)
  3. `calendar_sync`: dispara la sincronización periódica con Google Calendar
  4. `git_sync`: sincronización Git del vault contra un repo enlazado (`GIT_SYNC_ENABLED`, auto-commit/push/pull, #768)
- Exposición de `GET /health` (estado por tarea) y `GET /metrics` (Prometheus) en `:8001` (`WORKER_BIND_ADDR=0.0.0.0` en Docker)
- El worker **no conecta directamente a PostgreSQL** (`DATABASE_URL` no se inyecta); toda persistencia y escritura de *contenido* al vault pasa por la API vía HTTP (`API_URL=http://api:8000`) autenticada con `INTERNAL_API_TOKEN`. La única escritura directa del worker al vault es la de `git_sync` (`.git`, checkouts, `.gitignore`, #768)

**Estructura (`worker/`):**
```
worker/
├── main.py                      # Entry point, supervisor y apagado en dos fases
├── config.py                    # Settings (API_URL, VAULT_PATH, intervalos)
├── auth.py                      # Cabeceras de autenticación (INTERNAL_API_TOKEN)
├── logging_config.py            # Logs rotados en /data/logs/worker.log
├── metrics_server.py            # Servidor HTTP :8001 (/health y /metrics)
├── task_status.py               # Registro de liveness/heartbeat por tarea
├── watchers/
│   ├── __init__.py
│   ├── vault_watcher.py         # Watchdog, debounce 2s, PersistentEventLog
│   └── git_sync_watcher.py      # Vault Git Sync: commit/push/pull automáticos (#768)
├── services/
│   ├── __init__.py
│   ├── git_service.py           # Operaciones git sobre el vault (clone/pull/push/adopt)
│   └── git_conditions.py        # Motor de condiciones por vault (/vault/git/conditions)
├── tasks/
│   ├── __init__.py
│   ├── joidy_daily_writer.py    # Disparo diario de archivos generados
│   └── calendar_sync.py         # Ciclo de sincronización Google Calendar
└── tests/                       # Suite pytest
```

**Comportamiento del Vault Watcher:**
- Observa `/vault` (mount `:rw` de `JOIDY_VAULT_PATH` desde #768; las únicas escrituras del worker son las de `git_sync`)
- Filtro: archivos `.md`, debounce de 2 segundos y detección de cambios por hash
- `PersistentEventLog` en `/data/db` para recuperación ante reinicios y locks por archivo
- Apagado ordenado en dos fases (`shutdown_event` + drenaje de tareas en vuelo)

---

### 3.5 Yjs (colaboración en tiempo real)

| Atributo | Valor |
|----------|-------|
| Puerto host | `${BIND_ADDR:-127.0.0.1}:${YJS_PORT:-8003}` → `:8003` |
| Framework | Node.js + `yjs`/`ws` (protocolo binario y-websocket sync + awareness) |
| Imagen | `${DOCKER_REGISTRY:-d4mag3}/joidy-yjs` (build `./yjs`) |
| Dependencias | `api` (`condition: service_healthy`) |
| Health check | `node -e "fetch('http://localhost:8003/health')..."` (cada 10s, `start_period: 10s`) |

**Responsabilidades:**
- Servidor WebSocket de edición colaborativa en tiempo real sobre notas (#771)
- Autentica clientes y persiste estado CRDT binario + Markdown derivado a través de las rutas internas de la API (`/internal/collab`, router `collaboration.internal_router`) con `X-Internal-Secret`
- `PUBLIC_YJS_URL` permite exponerlo tras proxy inverso/TLS; sin ella el navegador usa `YJS_PORT` en el host actual

---

### 3.6 Backup Sidecar (Opcional)

Definido en `docker-compose.yml` bajo `profiles: ["backup"]` (`joidy up` lo activa salvo que `BACKUP_ENABLED=false`). Ejecuta `scripts/db_backup_loop.sh` (`pg_dump -Fc`) según `BACKUP_SCHEDULE` (por defecto `0 3 * * *` en `USER_TIMEZONE`), aplica retención diaria y semanal (`BACKUP_RETENTION_DAYS`, `BACKUP_RETENTION_WEEKS`) y cifra opcionalmente los dumps con AES-256-CBC cuando `BACKUP_ENCRYPTION_KEY` está definida.

## 4. Flujo de Datos

### 4.1 Sincronización de Notas (Obsidian → Joidy)

```
┌──────────────┐   /vault:rw    ┌──────────────┐  Bearer (internal)  ┌──────────────┐    ┌──────────────┐
│  Obsidian    │───────────────▶│    Worker    │────────────────────▶│     API      │───▶│ PostgreSQL   │
│  Vault       │                │ vault_watcher│   HTTP -> api:8000  │ /notes,/vault│    │ + pgvector   │
│  (.md files) │                │ (debounce 2s)│                     │              │    │              │
└──────────────┘                └──────────────┘                     └──────────────┘    └──────────────┘
```

1. Edición de archivo `.md` en el vault de Obsidian
2. El worker detecta el cambio en `/vault` (mount `:rw` desde #768), aplica debounce de 2s y valida hash
3. El worker envía la nota a la API usando `INTERNAL_API_TOKEN`
4. La API guarda en PostgreSQL, actualiza co-ocurrencias de tags, solicita embeddings a `ai-service` (si está activo), procesa gamificación y emite eventos por WebSocket (`/ws`)

### 4.2 Gamificación

```
┌──────────────┐    ┌──────────────┐    ┌────────────────────────┐    ┌──────────────┐
│   Frontend   │───▶│     API      │───▶│ gamification_engine +  │───▶│ PostgreSQL   │
│  (acción)    │    │  (endpoint)  │    │ xp_curve (lvl 1–100)   │    │ (xp_events,  │
│              │    │              │    │                        │    │  user_stats) │
└──────────────┘    └──────────────┘    └───────────┬────────────┘    └──────────────┘
        ▲                                           │
        └───────────── WebSocket / respuesta ───────┴──▶ Nivel, racha y etapa de planta
```

La economía de XP (`api/services/gamification_engine.py` + `api/services/xp_curve.py`) aplica rendimientos decrecientes intra-día (`×0.65` por repetición del mismo evento en el día), piso de sustancia para contenido mínimo, período de gracia en rachas y freezes.

## 5. Base de Datos

### 5.1 Configuración

- **Motor:** PostgreSQL 16 con extensión `pgvector` (`pgvector/pgvector:0.8.7-pg16`, imagen fijada por digest en `docker-compose.yml`)
- **Contenedor:** `postgres` (volumen `postgres_data`)
- **Inicialización (`api/database.py` — `init_db()`):**
  - Ejecuta `CREATE EXTENSION IF NOT EXISTS vector`
  - Aplica migraciones Alembic automáticamente (`make migrate` para ejecución manual)

### 5.2 Tablas (`api/models/`)

| Dominio | Tablas |
|---------|--------|
| **Notas y conocimiento** | `notes`, `note_embeddings`, `tags`, `note_tags`, `note_links`, `tag_cooccurrences`, `embedding_failures`, `skills` |
| **Objetivos y planificación** | `goals`, `planning_assignments`, `calendar_tasks`, `daily_sessions`, `focus_sessions`, `focus_rulesets` |
| **Gamificación y hábitos** | `xp_events`, `streak_records`, `user_stats`, `achievements`, `personal_streaks`, `streak_checkins`, `mood_entries` |
| **Chat e IA** | `chat_sessions`, `usage_events` |
| **Integraciones** | `github_repos`, `github_items`, `github_events`, `google_tokens`, `google_calendar_events`, `google_calendar_sync_state`, `email_accounts`, `integration_tokens`, `telegram_events` |
| **Sistema y auth** | `system_config`, `refresh_tokens`, `push_subscriptions`, `sync_state` |

## 6. Comunicación entre Servicios

| Origen | Destino | Protocolo | Dirección | Autenticación |
|--------|---------|-----------|-----------|---------------|
| Frontend (navegador) | API | HTTP REST / WebSocket | `http://localhost:${API_PORT:-8000}` (o `PUBLIC_API_URL`) | JWT Bearer / `Sec-WebSocket-Protocol` |
| Frontend (SSR dev) | API | HTTP REST | `http://api:8000` (`VITE_INTERNAL_API_URL`) | JWT Bearer |
| Frontend (navegador) | Yjs | WebSocket (y-websocket) | `ws(s)://<host>:${YJS_PORT:-8003}` (o `PUBLIC_YJS_URL`) | Autorización vía API `/internal/collab` |
| Yjs | API | HTTP REST | `http://api:8000` (`API_URL`, rutas `/internal/collab`) | `X-Internal-Secret` (`INTERNAL_SECRET`) |
| API | AI Service | HTTP REST | `http://ai-service:8002` | `X-Internal-Secret` (`INTERNAL_SECRET`) |
| API | Worker | HTTP REST | `http://worker:8001` | Red interna Compose |
| Worker | API | HTTP REST | `http://api:8000` | Bearer `INTERNAL_API_TOKEN` |
| API | PostgreSQL | TCP / SQLAlchemy | `postgres:5432` | `DATABASE_URL` |
| AI Service | PostgreSQL | TCP / SQLAlchemy | `postgres:5432` | `DATABASE_URL` |
| Worker | Vault | Sistema de archivos | `/vault:rw` (git sync escribe `.git`/checkouts, #768) | Mount de volumen |
| API | Vault | Sistema de archivos | `/vault` (lectura/escritura en carpetas gestionadas) | Mount de volumen |

## 7. Volúmenes Docker

| Volumen / Bind mount | Servicio(s) | Modo | Propósito |
|----------------------|-------------|------|-----------|
| `postgres_data:/var/lib/postgresql/data` | `postgres` | rw | Datos persistentes de PostgreSQL |
| `${JOIDY_DATA_DIR:-./data}/db:/data/db` | `api`, `ai-service`, `worker` | rw | Estado auxiliar y `PersistentEventLog` del worker |
| `${JOIDY_DATA_DIR:-./data}/uploads:/data/uploads` | `api` | rw | Archivos e imágenes subidas |
| `${JOIDY_DATA_DIR:-./data}/logs:/data/logs` | `worker` | rw | Logs rotados del worker (`worker.log`) |
| `${JOIDY_ENV_FILE:-./.env}:/app/.env` | `api` (rw), `ai-service` (ro), `worker` (ro) | rw / ro | Configuración (solo la API escribe en `.env`) |
| `${JOIDY_VAULT_PATH:-${OBSIDIAN_VAULT_PATH:-./data/vault}}:/vault` | `api` (rw), `worker` (rw) | rw | Vault de notas (worker `:rw` desde #768 para git sync) |
| `${JOIDY_BACKUP_DIR:-./data/backups}:/backups` | `backup` | rw | Dumps de `pg_dump` (perfil `backup`) |
| `./{frontend,api,ai-service,worker,yjs}:/app` | Respectivo (solo `docker-compose.dev.yml`) | rw | Hot reload en desarrollo |

## 8. Health Checks y Arranque

| Servicio | Health check | Intervalo | Dependencias (`depends_on`) |
|----------|--------------|-----------|-----------------------------|
| `postgres` | `pg_isready -U $POSTGRES_USER -d $POSTGRES_DB` | 5s | — |
| `api` | `curl -f http://localhost:8000/health/ready` | 10s (`start_period: 20s`) | `postgres` (`service_healthy`) |
| `ai-service` | `urllib.request.urlopen('http://localhost:8002/health')` | 10s (`start_period: 15s`) | `postgres` (`service_healthy`) |
| `worker` | `curl -f http://localhost:8001/health` | 10s (`start_period: 15s`) | `postgres` (`service_healthy`) |
| `frontend` | `node -e "fetch('http://localhost:3000')..."` | 10s (`start_period: 15s`, `30s` en dev) | `api` (`service_started`) |
| `yjs` | `node -e "fetch('http://localhost:8003/health')..."` | 10s (`start_period: 10s`) | `api` (`service_healthy`) |

## 9. Entornos

### Development (`docker-compose.yml` + `docker-compose.dev.yml`, vía `make dev`)
- Imágenes locales etiquetadas `joidy-*:dev` (no sobrescriben `:latest` de producción)
- Hot reload activo (`vite dev`, `uvicorn --reload`, `watchfiles`)
- Contenedores ejecutados con `UID:GID` del host para evitar archivos propiedad de `root`
- `APP_ENV=development`, `AI_SERVICE_ENABLED=true`, perfil `ai` habilitado por el `Makefile`

### Production (`docker-compose.yml`, vía `joidy up`)
- Imágenes precompiladas (`d4mag3/joidy-*:latest` o fijadas por `IMAGE_TAG` / `docker-compose.release.yml`)
- Sin bind mounts de código fuente; frontend servido con `node build` (`--target production`)
- `APP_ENV=production`, `AI_SERVICE_ENABLED=false` por defecto (`ai-service` detrás de `profiles: ["ai"]`)
- Overlays opcionales: `docker-compose.power.yml` (gestión de energía vía socket Docker/Podman), `docker-compose.monitoring.yml` (Prometheus/Grafana) y perfil `backup`

## 10. Dependencias Externas

| Servicio | Proveedor | Propósito |
|----------|-----------|-----------|
| Proveedores de IA | Google Gemini, OpenAI, Anthropic, Cohere, Ollama, OpenRouter | Embeddings, clasificación, RAG, chat, resúmenes y planificación |
| Obsidian Vault | Sistema de archivos local | Sincronización de notas y carpetas gestionadas |
| GitHub API | `github.com` | OAuth (Device/Web Flow), repos, issues/PRs y webhooks |
| Google APIs | Google Cloud | OAuth para Calendar, Tasks, Gmail (incl. Pub/Sub watch) y Contacts |
| Strava API | `strava.com` | OAuth, actividades, XP y webhooks |
| Spotify API | `spotify.com` | OAuth, estado de reproducción, playlists y top tracks |
| Telegram Bot API | Telegram | Captura rápida vía webhook y notificaciones |
| Web Push (VAPID) | Push services de navegadores | Notificaciones push |

## 11. Stack Tecnológico

| Capa | Tecnología |
|------|------------|
| Frontend | SvelteKit, TypeScript, Vite, TipTap, CSS Variables |
| API | FastAPI, Pydantic v2 (`pydantic-settings`), SQLAlchemy 2, Alembic, PyJWT, bcrypt |
| AI Service | FastAPI, httpx/aiohttp, clientes multiproveedor (Gemini/OpenAI/Anthropic/Cohere/Ollama/OpenRouter) |
| DB | PostgreSQL 16 + `pgvector` |
| Worker | Python `asyncio`, `watchfiles`, `prometheus_client` |
| DevOps / CLI | Docker Compose, Make, `joidy` CLI (`scripts/joidy.sh`), Prometheus/Grafana opcional |

## 12. Variables de Entorno

Referencia verificada contra `.env.example` y `api/config.py`:

```bash
# Base de datos (obligatoria en docker-compose.yml)
POSTGRES_USER=joidy
POSTGRES_PASSWORD=              # Requerida (openssl rand -hex 24)
POSTGRES_DB=joidy

# Seguridad y secretos internos
SECRET_KEY=                     # Firma JWT (openssl rand -hex 32; obligatoria en producción)
AUTH_PASSWORD=                  # Hash bcrypt (generado por el asistente /config/setup; obligatoria en prod)
INTERNAL_SECRET=                # API -> ai-service (X-Internal-Secret; requerida en docker-compose.yml)
INTERNAL_API_TOKEN=             # Worker -> API (Bearer)
APP_ENV=development             # development | production

# IA (al menos un proveedor para habilitar funciones IA)
AI_SERVICE_ENABLED=true         # false por defecto en docker-compose.yml (prod)
GEMINI_API_KEY=                 # También: OPENAI_API_KEY, ANTHROPIC_API_KEY, COHERE_API_KEY,
                                # OPENROUTER_API_KEY, OLLAMA_BASE_URL, OPENAI_BASE_URL
LLM_MODEL=gemini:gemini-2.0-flash
EMBEDDING_MODEL=gemini:models/text-embedding-004

# Vault de notas
JOIDY_VAULT_PATH=               # Ruta en el host al vault (montada en /vault)
VAULT_WEBHOOK_SECRET=           # Opcional para /webhook/vault
# Nombres deprecados (siguen funcionando como fallback, #2492):
# OBSIDIAN_VAULT_PATH=, OBSIDIAN_WEBHOOK_SECRET=

# Red y despliegue
BIND_ADDR=127.0.0.1             # Usar 0.0.0.0 para acceso en LAN
FRONTEND_PORT=3000
API_PORT=8000
PUBLIC_API_URL=                 # Opcional detrás de reverse proxy / TLS
CORS_ALLOWED_ORIGINS=           # Lista separada por comas en producción
TRUSTED_PROXIES=                # IPs/CIDRs de proxies confiables para X-Forwarded-For
POWER_MANAGEMENT_ENABLED=false  # Opt-in con overlay docker-compose.power.yml

# Zona horaria y ritual
USER_TIMEZONE=UTC
RITUAL_DAY_CUTOFF_HOUR=4

# Integraciones opcionales
GITHUB_CLIENT_ID=               # + GITHUB_CLIENT_SECRET, GITHUB_WEBHOOK_SECRET, GITHUB_TOKEN
GOOGLE_CLIENT_ID=               # + GOOGLE_CLIENT_SECRET, GOOGLE_REDIRECT_URI, GOOGLE_GMAIL_PUBSUB_TOPIC
STRAVA_CLIENT_ID=               # + STRAVA_CLIENT_SECRET, STRAVA_REDIRECT_URI, STRAVA_WEBHOOK_VERIFY_TOKEN
SPOTIFY_CLIENT_ID=              # + SPOTIFY_CLIENT_SECRET, SPOTIFY_REDIRECT_URI
TELEGRAM_BOT_TOKEN=             # + TELEGRAM_ALLOWED_USER_ID, TELEGRAM_WEBHOOK_SECRET
VAPID_PUBLIC_KEY=               # + VAPID_PRIVATE_KEY, VAPID_CLAIM_EMAIL
```

## 13. Autenticación y Seguridad

### 13.1 Modelo de Autenticación JWT
- **Aplicación global:** Todos los endpoints de datos y mutación exigen JWT válido (`Depends(get_current_user)` o `Depends(get_current_user_or_internal)`).
- **Tokens:** JWT firmados con `HS256` (`iss="joidy-api"`, `aud="joidy-app"`). Access tokens de corta duración (`ACCESS_TOKEN_EXPIRE_MINUTES=720`, 12h) renovados silenciosamente vía `POST /auth/refresh` con refresh tokens rotatorios (`REFRESH_TOKEN_EXPIRE_DAYS=7`, tabla `refresh_tokens`).
- **Contraseña única:** `AUTH_PASSWORD` almacenada como hash `bcrypt` (coste por defecto `12`, configurable vía `BCRYPT_ROUNDS`), generada en el asistente inicial (`POST /config/setup`).
- **Excepciones públicas y autenticación específica:**
  - `/auth/*`, `/config/setup-status`, `/config/setup`, `/health`, `/health/ready`, `/`
  - `/ws`: autenticado mediante subprotocolo `Sec-WebSocket-Protocol` (`["bearer", token]`); los tokens en query string (`?token=`) son rechazados
  - `/uploads/*`: servido por `SafeStaticFiles`, requiere JWT de una cuenta activa (header Bearer o `?token=` para `<img>`/`<a>` en notas); las cuentas desactivadas/eliminadas son rechazadas como en `get_current_user` (#2674), fuerza `X-Content-Type-Options: nosniff` y `Content-Disposition: attachment` para extensiones no-imagen
  - Webhooks y callbacks OAuth: validados por firma/secreto propio (HMAC `X-Hub-Signature-256` en GitHub, estado HMAC en Gmail/Google/Strava/Spotify, `X-Telegram-Bot-Api-Secret-Token` en Telegram, `VAULT_WEBHOOK_SECRET` en el webhook del vault)
- **Guardias de arranque (`APP_ENV=production`):** la API rechaza iniciar (`RuntimeError`) si `AUTH_PASSWORD` está vacía o si `SECRET_KEY` es un placeholder. Fuera de producción, si `AUTH_PASSWORD` no está configurada, el bypass de desarrollo solo acepta clientes loopback (`127.0.0.0/8`, `::1`).
- **Documentación OpenAPI y `/debug`:** `/docs`, `/redoc`, `/openapi.json` y `/debug` se deshabilitan en producción (`APP_ENV=production`).

### 13.2 Autenticación Interna y Aislamiento de Red
- **API → AI Service:** cabecera `X-Internal-Secret` verificada con `hmac.compare_digest` en `InternalAuthMiddleware` (fail-closed en producción).
- **Worker → API:** Bearer `INTERNAL_API_TOKEN` aceptado por `get_current_user_or_internal` en `/notes` y `/vault`.
- **Puertos y sockets:** solo `frontend`, `api` y `yjs` publican puertos en el host (`3000`, `8000` y `8003` por defecto; sobreescribibles con `FRONTEND_PORT`, `API_PORT` e `YJS_PORT`), enlazados por defecto a `127.0.0.1` (`BIND_ADDR`). `ai-service` (`:8002`) y `worker` (`:8001`) existen únicamente en la red interna de Compose. El socket del motor de contenedores nunca se monta en la configuración base (`docker-compose.power.yml` es opt-in).

### 13.3 Protecciones HTTP y de Datos
- **Rate Limiting (`RateLimitMiddleware`):** ventana deslizante de 60s con límites diferenciados — 60 req/min sin autenticar, 5000 req/min autenticados, 30 req/min en rutas estrictas (`/auth/login`, `/auth/refresh`, `/config/setup`, `/webhook/*`) — más bloqueo exponencial tras 5 intentos fallidos de login. `X-Forwarded-For` solo se respeta para IPs/CIDRs declarados en `TRUSTED_PROXIES`.
- **CORS:** controlado por `CORS_ALLOWED_ORIGINS` (`[]` por defecto en producción; `*` solo como fallback en desarrollo).
- **Cabeceras de seguridad:** inyectadas en la capa más externa por `SecurityHeadersMiddleware`.
- **Cifrado y sanitización:** secretos/tokens de integraciones cifrados en reposo (`api/encryption.py`), sanitización de entradas (`api/services/sanitizer.py`), `.env` fuera de git con permisos `0600`.

## 14. Escalado y Mejoras Futuras

- **Caché y rate limiting distribuidos:** migrar `response_cache` y `RateLimitMiddleware` (actualmente en memoria para despliegue single-node) a Redis si se requieren múltiples réplicas de la API
- **Cola de tareas asíncronas:** externalizar tareas pesadas (embeddings en lote, sincronizaciones externas) a una cola dedicada si el volumen supera la capacidad del worker `asyncio`
- **Multiusuario:** el modelo actual es single-user (`AUTH_PASSWORD`, `UserStats` singleton); escalar a múltiples cuentas requeriría particionado por `user_id` y RBAC
