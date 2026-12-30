# Joidy - AI Service

## Metadata

```yaml
framework: FastAPI
version: 0.2.0
port: 8002
language: Python 3.12
providers: Gemini, OpenAI, Anthropic, Cohere, Ollama, OpenRouter
vector_store: pgvector (PostgreSQL compartido)
```

---

## 1. Resumen

El AI Service expone las capacidades de IA de Joidy sobre una fábrica
multi-proveedor (`clients/`). No es un servicio Gemini-only: soporta 6
proveedores seleccionables vía `LLM_MODEL` / `EMBEDDING_MODEL` (formato
`provider:model`), con failover automático entre proveedores configurados.

Funciones:

- Embeddings de notas (persistidos en `note_embeddings` / pgvector)
- Clasificación automática de notas (sugerencias de tags)
- RAG: respuestas grounded en las notas del usuario (pgvector cosine similarity)
- Chat con contexto personal + RAG (SSE streaming opcional)
- Resumen diario (`/daily-recap`) y sugerencias de planificación (`/plan-suggest`)
- Clustering local de notas por embeddings (DBSCAN, sin llamadas a proveedor)
- Rate limiting por pacing compartido, circuit breakers, response cache,
  retry con backoff, y cost tracking persistido en DB

El servicio **no publica puerto al host** (#1277): solo es alcanzable en la
red interna de Compose, donde `api` lo llama con el header `X-Internal-Secret`.

---

## 2. Estructura

```
ai-service/
├── main.py               # FastAPI app: 11 endpoints + middlewares
├── config.py             # Settings (pydantic-settings), ~40 vars
├── clients/
│   ├── base.py           # BaseLLMClient / EmbeddingClient (ABC)
│   ├── factory.py        # ClientFactory: parse provider:model + failover chains
│   ├── fallback.py       # FallbackLLMClient / FallbackEmbeddingClient
│   ├── retry.py          # call_with_retry: backoff exponencial + full jitter
│   ├── gemini.py         # google-genai SDK
│   ├── openai.py         # openai SDK (+ OPENAI_BASE_URL para compatibles)
│   ├── anthropic.py      # anthropic SDK
│   ├── cohere.py         # cohere SDK (LLM + embeddings)
│   ├── ollama.py         # aiohttp contra Ollama local (LLM + embeddings)
│   ├── openrouter.py     # aiohttp contra OpenRouter (LLM)
│   ├── httpx_utils.py    # transports httpx trust_env=False / proxy explícito
│   └── prompts.py        # CLASSIFY_PROMPT, RAG_PROMPT, CHAT_SYSTEM_PROMPT, PLAN_SUGGEST_PROMPT
├── plan_suggest.py       # prompt + parsing defensivo de /plan-suggest
├── circuit_breaker.py    # llm_circuit_breaker / emb_circuit_breaker
├── rate_limiter.py       # RateLimiter por pacing compartido
├── response_cache.py     # TTLCache en-proceso (SHA-256 keys)
├── cost_tracker.py       # record_usage / get_monthly_stats (tabla api_usage)
├── database.py           # SQLAlchemy engine Postgres (psycopg2)
├── logging_config.py     # JSON/console logging + X-Request-ID correlation
└── tests/
```

---

## 3. Autenticación interna (`InternalAuthMiddleware`, #1277)

Todos los endpoints excepto `GET /health` y `GET /metrics` pasan por el
middleware de secreto interno:

| Estado de `INTERNAL_SECRET` | Comportamiento |
|-----------------------------|----------------|
| Configurado | Request sin `X-Internal-Secret` válido → **403** `{"detail": "Forbidden: invalid internal secret"}` |
| No configurado + `APP_ENV=production` | Fail-closed: todo request no-/health → **503** `{"detail": "Service misconfigured: INTERNAL_SECRET is not set"}` |
| No configurado + no-production | Permisivo (dev); warning en startup |

La comparación usa `hmac.compare_digest` (timing-safe, #1288). El secreto lo
genera `make setup` / `joidy` (`openssl rand -hex 32`).

`GET /providers` aplica además su propio check (`_internal_secret_valid`): sin
secreto configurado responde **403** aunque el middleware esté permisivo —
la metadata privilegiada falla cerrada (#1291).

CORS: `CORS_ALLOWED_ORIGINS` (CSV); en no-production sin orígenes configurados
se permite `*`. Middleware de correlación propaga `X-Request-ID`.

---

## 4. Endpoints (11)

Los endpoints que llaman a proveedores (`/embed`, `/classify`, `/rag`,
`/chat`, `/daily-recap`, `/cluster`) devuelven `status: "disabled"` (200)
cuando `is_ai_enabled` es falso — i.e. cuando el proveedor configurado en
`LLM_MODEL` o `EMBEDDING_MODEL` no tiene credenciales — y
`status: "circuit_open"` (200) cuando el circuit breaker está abierto.
`/plan-suggest` solo requiere `is_llm_configured` (el provider de
`LLM_MODEL` disponible) y reporta indisponibilidad vía `available: false`
+ `reason`. Los
errores inesperados del proveedor responden **500**; violaciones de
contrato o límites de input responden **422**.

### 4.1 POST /embed

Genera el embedding de una nota y (por defecto) lo persiste en
`note_embeddings`.

**Request:**
```json
{
  "note_id": 42,
  "content": "Contenido de la nota...",
  "include_vector": false,
  "persist": true
}
```

| Campo | Tipo | Default | Límite |
|-------|------|---------|--------|
| `note_id` | int | requerido | — |
| `content` | str | requerido | `MAX_EMBED_CONTENT_CHARS` (100 000) |
| `include_vector` | bool | `false` | — |
| `persist` | bool | `true` | — |

**Response:**
```json
{
  "status": "success",
  "note_id": 42,
  "provider": "gemini"
}
```
Con `include_vector=true` se añade `"embedding": [...]`.

**Detalles:**
- `persist=true` escribe `note_embeddings` vía upsert
  (`ON CONFLICT (note_id) DO UPDATE`); `note_embeddings.note_id` es FK real a
  `notes.id`, así que **`note_id` debe ser el id de una nota existente**.
- `persist=true` con `note_id <= 0` → **422**
  (`"persist=true requires a positive note_id of an existing note"`).
- `persist=false` (p.ej. semantic search del API con `note_id` sintético) solo
  devuelve el vector, sin tocar la DB.
- La respuesta usa `include_vector` como opt-in: sin él no se serializan los
  ~3K floats (#1541).
- Cachea por `(embedding_model, content)` en el response cache.

### 4.2 POST /classify

Sugiere tags para una nota (delegado en `BaseLLMClient.classify` +
`parse_classification`).

**Request:**
```json
{
  "note_id": 42,
  "content": "Contenido de la nota...",
  "existing_tags": ["python", "data"]
}
```

| Campo | Tipo | Default | Límite |
|-------|------|---------|--------|
| `note_id` | int | requerido | — |
| `content` | str | requerido | `MAX_CLASSIFY_CONTENT_CHARS` (10 000) |
| `existing_tags` | list[str] | `[]` | ≤ `MAX_CLASSIFY_TAG_ITEMS` (100) items, cada tag ≤ `MAX_TAG_CHARS` (100) |

**Response:**
```json
{
  "status": "success",
  "note_id": 42,
  "suggestions": [
    {"tag": "machine-learning", "confidence": 0.92, "is_new": true},
    {"tag": "python", "confidence": 0.78, "is_new": false}
  ],
  "provider": "gemini"
}
```

Los `status` posibles son `success` / `disabled` / `circuit_open` — no
`completed`. Las sugerencias no se persisten; el API solo guarda el tag si el
usuario lo acepta. Cachea por `(llm_model, content, *sorted(existing_tags))`.

### 4.3 POST /rag

Respuesta a una pregunta grounded en las notas del usuario. **No** devuelve
una lista de resultados con scores: embed la pregunta, recupera los chunks más
similares por cosine distance de pgvector (`embedding <=>`, top
`min(top_k, 5)`, snippets de ≤ 2000 chars) y genera una respuesta con el LLM
(`RAG_PROMPT`, `temperature=0.2`, `max_tokens=512`).

**Request:**
```json
{
  "question": "¿Qué escribí sobre optimización de modelos?",
  "top_k": 5
}
```

| Campo | Tipo | Default | Límite |
|-------|------|---------|--------|
| `question` | str | requerido | `MAX_RAG_QUESTION_CHARS` (1 000) |
| `top_k` | int | `5` | `1..MAX_RAG_TOP_K` (20) |

**Response:**
```json
{
  "status": "success",
  "answer": "Tus notas mencionan...",
  "provider": "gemini"
}
```

Consume **weight=2** del rate limiter compartido (embed + generate, #1539).

### 4.4 POST /chat

Chat con el asistente, con contexto personal (metas, rachas, XP, tags, notas
recientes) y RAG best-effort sobre las notas (los títulos recuperados se
devuelven como `sources`). Cada mensaje se envuelve en
`<chat_message role="...">` para marcarlo como dato no confiable (#1330).

**Request:**
```json
{
  "messages": [
    {"role": "user", "content": "¿Cómo voy con mis metas?"}
  ],
  "context": {
    "goals": [{"title": "...", "progress_pct": 40, "state": "ACTIVE"}],
    "streaks": [{"name": "...", "current_streak": 5}],
    "xp": 1200,
    "top_tags": ["python"],
    "recent_notes": ["Nota 1"]
  },
  "stream": false
}
```

| Campo | Tipo | Default | Límite |
|-------|------|---------|--------|
| `messages` | list | requerido | `1..MAX_CHAT_MESSAGES` (50); `role` ≤ 20 chars, `content` ≤ `MAX_CHAT_MESSAGE_CHARS` (20 000) |
| `messages[-1].role` | str | — | debe ser `"user"` (422 si no) |
| `context` | obj \| null | `null` | cada lista ≤ `MAX_CHAT_CONTEXT_ITEMS` (50); items de texto ≤ `MAX_CHAT_CONTEXT_ITEM_CHARS` (500); `xp` ≥ 0 |
| `stream` | bool | `false` | — |

**Response (stream=false):**
```json
{
  "status": "success",
  "response": "Vas al 40% en...",
  "suggestions": ["¿Cómo voy con mis metas activas?", "..."],
  "sources": ["Nota 1"],
  "provider": "gemini"
}
```

**Response (stream=true):** `text/event-stream` (SSE,
`Cache-Control: no-cache`, `X-Accel-Buffering: no`). Secuencia de frames:

```
event: meta   → {"status","provider","sources"}
event: token  → {"text": "..."}   (un frame por chunk)
event: done   → {"suggestions": [...]}
event: error  → {"status":"circuit_open"|"error","message","provider","error_class"?}
```

Consume **weight=2** del limiter compartido (retrieval embed + generate).

### 4.5 POST /daily-recap

Genera un resumen diario en lenguaje natural a partir de datos estructurados
de actividad (#354).

**Request:**
```json
{
  "date": "2026-03-01",
  "notes_created": 3,
  "notes_edited": 1,
  "xp_gained": 40,
  "streak_maintained": true,
  "goals_completed": 0,
  "focus_time_minutes": 25,
  "note_titles": ["Ideas de proyecto"]
}
```

| Campo | Tipo | Default | Límite |
|-------|------|---------|--------|
| `date` | str | requerido | patrón `YYYY-MM-DD` |
| `notes_created`, `notes_edited`, `xp_gained`, `goals_completed`, `focus_time_minutes` | int | `0` | ≥ 0 |
| `streak_maintained` | bool | `false` | — |
| `note_titles` | list[str] | `[]` | ≤ `MAX_RECAP_NOTE_TITLES` (50), cada título ≤ `MAX_RECAP_TITLE_CHARS` (200) |

**Response:**
```json
{
  "status": "success",
  "recap": "Hoy avanzaste en...",
  "suggestions": ["Mañana podrías..."],
  "provider": "gemini"
}
```

Si la respuesta del modelo no es JSON parseable, `recap` lleva el texto crudo
y `suggestions` queda `[]`. Incrementa los contadores
`ai_daily_recap_requests_total` / `ai_daily_recap_errors_total`.

### 4.6 POST /plan-suggest

Propone slots horarios para tareas abiertas alrededor de los busy blocks del
calendario (#1237). Siempre responde 200: cuando no hay proveedor o falla,
devuelve `available: false` con `reason`.

**Request:**
```json
{
  "tasks": [{"id": 7, "title": "Preparar demo", "priority": "HIGH", "duration_minutes": 45}],
  "busy_blocks": [{"start": "2026-03-02T09:00:00", "end": "2026-03-02T10:00:00"}],
  "week_start": "2026-03-02",
  "week_end": "2026-03-08",
  "timezone": "America/Mexico_City",
  "context_hint": null
}
```

| Campo | Tipo | Default | Límite |
|-------|------|---------|--------|
| `tasks` | list | `[]` | ≤ 200; `title` ≤ 500, `priority` ≤ 20, `duration_minutes` `1..1440` o null (→ 30 min) |
| `busy_blocks` | list | `[]` | ≤ 500; `start`/`end` strings ISO ≤ 64 |
| `week_start` / `week_end` | str | requerido | ≤ 10 chars (`YYYY-MM-DD`) |
| `timezone` | str | `"UTC"` | ≤ 64 (IANA; zona inválida → UTC) |
| `context_hint` | str \| null | `null` | ≤ 1 000 |

**Response:**
```json
{
  "suggestions": [
    {"task_id": 7, "date": "2026-03-02", "start_time": "10:00", "end_time": "10:45", "rationale": "..."}
  ],
  "available": true,
  "provider": "gemini"
}
```

`reason` ∈ `no_provider` / `circuit_open` / `provider_error` cuando
`available=false`. `plan_suggest.parse_plan_response` valida cada sugerencia:
task_id del request, fecha dentro del rango, sin solape con busy blocks ni
con sugerencias ya aceptadas — lo inválido se descarta.

### 4.7 POST /cluster

Clustering **local** de notas por similitud de embeddings con DBSCAN
(`metric="cosine"`, scikit-learn). No hace llamadas a proveedor: lee
`note_embeddings` + `notes` y usa un bucket de rate limit propio
(`get_local_limiter`) para no convoyar el budget de proveedor (#1539).

**Parámetros (query, no body):**

| Param | Tipo | Default | Límite |
|-------|------|---------|--------|
| `eps` | float | `0.3` | `0 < eps ≤ 2.0` |
| `min_samples` | int | `3` | `1..MAX_CLUSTER_MIN_SAMPLES` (200) |
| `max_notes` | int | `500` | `1..MAX_CLUSTER_NOTES` (2 000) |

**Response:**
```json
{
  "clusters": [
    {
      "cluster_id": 0,
      "note_ids": [15, 23, 31],
      "note_count": 3,
      "representative_title": "Optimización de Modelos",
      "titles": ["Optimización de Modelos", "Hyperparameter Tuning"]
    }
  ],
  "total_notes": 120,
  "noise_count": 7
}
```

Ordenado por `note_count` descendente; label `-1` (ruido) se excluye de
`clusters` y se cuenta en `noise_count`. Si `total_notes < min_samples`
devuelve `{"clusters": [], "total_notes": N}`. Filas de embedding malformadas
o con dimensión inconsistente → **422** con los `note_id` afectados (#1330).

### 4.8 GET /usage

Uso y costo estimado del mes en curso, leído de la tabla `api_usage` (DB,
no en memoria).

**Response:**
```json
{
  "ai_enabled": true,
  "available_providers": ["gemini", "ollama"],
  "month": "2026-03",
  "total_input_tokens": 152340,
  "total_output_tokens": 0,
  "total_api_calls": 412,
  "estimated_cost_usd": 0.0114
}
```

### 4.9 GET /health

Health check público (sin secreto). Devuelve el estado *observado* por el
tráfico real (circuit breaker + failover wrapper) más el último probe cacheado
cuando aplica — no hace llamadas a proveedores en el path público (#1538, #1628).

**Response mínima:**
```json
{
  "status": "ok",
  "service": "joidy-ai",
  "ai_enabled": true,
  "embedding_available": true,
  "llm_available": true
}
```

`status`: `ok` (primario LLM sano y embeddings servidos), `degraded`
(fallback sirviendo, embeddings caídos o IA no configurada), `unavailable`
(ningún LLM alcanzable).

Con `X-Internal-Secret` válido se añaden `provider` (inventario
llm/embedding + `available`), `fallback_enabled` y `reachability`
(por proveedor, marcado `"observed": true` cuando viene de tráfico y no de
probe). `GET /health?probe=1` con secreto ejecuta un probe real — billable —
contra toda la cadena, cacheado 45 s (`_HEALTH_PROBE_TTL_SECONDS`), timeout
8 s por provider.

### 4.10 GET /metrics

Métricas Prometheus en texto (`prometheus_client.generate_latest`). Público
para scraping (#406). Counters propios: `ai_daily_recap_requests_total`,
`ai_daily_recap_errors_total`, `ai_plan_requests_total`,
`ai_plan_errors_total`, label `provider`.

### 4.11 GET /providers

Inventario de proveedores — solo callers internos (#1291). Requiere
`X-Internal-Secret` válido; sin secreto configurado falla cerrada (403).

**Response:**
```json
{
  "available": ["gemini", "ollama"],
  "configured": {"gemini": true, "ollama": true},
  "llm_model": "gemini:gemini-2.0-flash",
  "embedding_model": "gemini:models/text-embedding-004"
}
```

---

## 5. Fábrica de clientes (multi-proveedor)

### 5.1 Selección de proveedor

`LLM_MODEL` / `EMBEDDING_MODEL` usan el formato `"provider:model"`; sin
prefijo se asume `gemini`. Un proveedor solo es usable si está *configurado*
(su API key/base URL presente en `provider_config`):

| Proveedor | Requisito | LLM | Embeddings |
|-----------|-----------|-----|------------|
| `gemini` | `GEMINI_API_KEY` | sí | sí |
| `openai` | `OPENAI_API_KEY` (+`OPENAI_BASE_URL` opcional para compatibles: LiteLLM, vLLM, StandardCompute) | sí | sí |
| `anthropic` | `ANTHROPIC_API_KEY` | sí | no* |
| `cohere` | `COHERE_API_KEY` | sí | sí |
| `ollama` | `OLLAMA_BASE_URL` (default `http://localhost:11434`) | sí | sí |
| `openrouter` | `OPENROUTER_API_KEY` | sí | no* |

\* Anthropic y OpenRouter no tienen endpoint de embeddings propio: la fábrica
usa Ollama (`nomic-embed-text`) como fallback, y falla si Ollama no está
configurado.

Defaults: `LLM_MODEL=gemini:gemini-2.0-flash`,
`EMBEDDING_MODEL=gemini:models/text-embedding-004`.

### 5.2 Failover chain (`clients/fallback.py`, #568/#1460)

- **LLM:** cuando hay >1 proveedor configurado, `get_llm_client()` envuelve
  la cadena en `FallbackLLMClient`: primario = proveedor de `LLM_MODEL`,
  después el resto de proveedores *configurados* en el orden
  `gemini → openai → anthropic → openrouter → cohere → ollama` (Ollama último
  — único proveedor local sin API key). Los modelos de fallback por proveedor:
  `gemini-2.0-flash`, `gpt-4o-mini`, `claude-3-haiku-20240307`,
  `openai/gpt-4o-mini`, `command-r`, `llama3`.
- **Embeddings:** cadena de dos — primario → Ollama — porque vectores de
  proveedores distintos tienen dimensiones incompatibles y corromperían
  `note_embeddings`.
- Failover *sticky* (#1538): un proveedor que falla se salta durante 60 s
  (`_PROVIDER_COOLDOWN_SECONDS`); al expirar, un solo request lo prueba
  (half-open, single-flight lease). Solo los errores de salud del proveedor
  (timeouts, conexión, 408/429, 5xx) arman el cooldown — un 4xx de input no
  enfría al proveedor (#1628).

### 5.3 Retry (`clients/retry.py`, #1540)

`call_with_retry` envuelve cada llamada a proveedor: backoff exponencial con
*full jitter* (`AI_RETRY_MAX_ATTEMPTS=5`, base `AI_RETRY_BASE_DELAY_SECONDS=1.0`,
techo `AI_RETRY_MAX_DELAY_SECONDS=30.0`). Reintentables: timeouts, errores de
conexión, 429 y 5xx — las llamadas generate/embed son lecturas idempotentes.

### 5.4 Contrato de cliente (`clients/base.py`)

- `BaseLLMClient`: `provider_name`, `embed_text`, `generate(prompt,
  temperature, max_tokens, system_prompt)`, `generate_stream` (default:
  un solo chunk vía `generate()`), `classify` (prompt + `parse_classification`),
  `health_check` (generate "ping"), `close`.
- `EmbeddingClient`: `provider_name`, `embed`, `health_check`, `close`.
- `ClientFactory` cachea las instancias; `aclose_clients()` cierra las
  sesiones aiohttp/httpx en el shutdown del lifespan (#998).

---

## 6. Rate limiting (pacing, no 429)

`ai-service/rate_limiter.py` implementa un **pacing limiter** async: reserva
slots separados `interval = 60 / MAX_REQUESTS_PER_MINUTE` (default 12 RPM)
segundos. `acquire(weight)` reserva `weight` slots bajo lock y espera fuera —
**nunca lanza HTTP 429**: los requests excedentes se encolan y esperan su
turno.

- `get_limiter()`: un único schedule compartido para **todos** los endpoints
  que llaman a proveedor (`/embed`, `/classify`, `/rag`, `/chat`,
  `/plan-suggest`) — el rate agregado, no el por-endpoint, cabe en el budget
  (#1539). `/rag` y `/chat` consumen `weight=2` porque hacen dos llamadas a
  proveedor por request.
- `get_local_limiter()`: buckets por nombre fuera del schedule compartido —
  lo usa `/cluster` (trabajo local CPU-bound) para no consumir slots de
  proveedor ni ser convoyado por tráfico provider-bound.

---

## 7. Circuit breakers

`ai-service/circuit_breaker.py`: dos instancias globales que envuelven toda
llamada a proveedor — `llm_circuit_breaker` y `emb_circuit_breaker`
(`failure_threshold=3`, `recovery_timeout=60 s`, reloj monotonic #1628).

Estados: `CLOSED` → `OPEN` (fail-fast, `CircuitBreakerError`) →
`HALF_OPEN` tras el timeout → `CLOSED` en éxito. Un éxito resetea el contador
en cualquier estado. Los endpoints capturan `CircuitBreakerError` y devuelven
`status: "circuit_open"` (200) en lugar de un 5xx.

---

## 8. Response cache

`ai-service/response_cache.py`: `TTLCache` en-proceso (OrderedDict + Lock),
`CACHE_TTL_SECONDS=3600`, `CACHE_MAX_SIZE=2048`, evicción LRU al llenarse.
Claves SHA-256 con prefijo de longitud por parte (anti-colisión #1330); el
modelo va dentro de la clave, así que cambiar de modelo invalida
automáticamente. La usan `/embed` y `/classify`.

---

## 9. Cost tracking

`ai-service/cost_tracker.py` persiste cada llamada en la tabla `api_usage`
(Postgres compartida): `record_usage(operation, input_tokens, output_tokens)`
es no-bloqueante (warning en log ante fallo, nunca rompe el request) y corre
en `asyncio.to_thread` porque psycopg2 es síncrono (#1533). Los tokens se
estiman a ~4 chars/token (`_estimate_tokens`).

`get_monthly_stats()` agrega el mes en curso; el costo se estima con precios
de Gemini 2.0 Flash (`$0.075/1M` input, `$0.30/1M` output) — es una
aproximación para transparencia, no billing real.

---

## 10. Base de Datos

### 10.1 Engine

```python
# ai-service/database.py
engine = create_engine(
    settings.database_url,      # postgresql+psycopg2://...
    pool_pre_ping=True,
    pool_recycle=3600,
    pool_size=10,               # solo Postgres (no SQLite de tests)
    max_overflow=10,
)
```

Todas las llamadas psycopg2 se ejecutan vía `asyncio.to_thread` para no
bloquear el event loop (#1533); el pool es el techo de concurrencia (#1584).

### 10.2 Tablas usadas

| Tabla | Acceso | Propósito |
|-------|--------|-----------|
| `note_embeddings` | Read/Write | `store_embedding` (upsert), similarity search, clustering |
| `notes` | Read | JOIN para títulos/snippets (`find_similar_note_chunks`, cluster) |
| `api_usage` | Write/Read | cost tracking + `GET /usage` |

El similarity search usa el operador pgvector `<=>` (cosine distance) con un
solo round-trip que trae `note_id`, `title` y `left(content, 2000)` (#1541).

---

## 11. Configuración

### 11.1 Variables de entorno (`ai-service/config.py`)

| Variable | Default | Descripción |
|----------|---------|-------------|
| `DATABASE_URL` | `postgresql+psycopg2://joidy:joidy@postgres:5432/joidy` | Postgres compartido |
| `APP_ENV` | `development` | `production` activa fail-closed de `INTERNAL_SECRET` y CORS restrictivo |
| `LOG_DIR` | `/data/logs` | Directorio de file logging |
| `INTERNAL_SECRET` | `""` | Secreto compartido `X-Internal-Secret` (§3) |
| `CORS_ALLOWED_ORIGINS` | `""` | CSV de orígenes; vacío → `*` en no-production |
| `GEMINI_API_KEY` | `""` | Habilita provider `gemini` |
| `OPENAI_API_KEY` | `""` | Habilita provider `openai` |
| `OPENAI_BASE_URL` | `""` | Base URL custom para compatibles OpenAI |
| `ANTHROPIC_API_KEY` | `""` | Habilita provider `anthropic` |
| `OPENROUTER_API_KEY` | `""` | Habilita provider `openrouter` |
| `COHERE_API_KEY` | `""` | Habilita provider `cohere` |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Habilita provider `ollama` |
| `ALLOW_INSECURE_BASE_URLS` | `false` | Opt-out de la política de base URLs (§11.2) |
| `PROVIDER_PROXY_URL` | `""` | Proxy explícito de egreso; ambient `HTTP(S)_PROXY`/`ALL_PROXY` se ignoran (`trust_env=False`) |
| `LLM_MODEL` | `gemini:gemini-2.0-flash` | `provider:model` del LLM primario |
| `EMBEDDING_MODEL` | `gemini:models/text-embedding-004` | `provider:model` del embedding primario |
| `LLM_MAX_TOKENS` | `0` | Piso de `max_tokens` para routers con reasoning oculto (0 = default del endpoint) |
| `MAX_REQUESTS_PER_MINUTE` | `12` | Budget del pacing limiter compartido |
| `AI_RETRY_MAX_ATTEMPTS` | `5` | Reintentos por llamada a proveedor |
| `AI_RETRY_BASE_DELAY_SECONDS` | `1.0` | Backoff base |
| `AI_RETRY_MAX_DELAY_SECONDS` | `30.0` | Techo del backoff |
| `EMBED_TIMEOUT` | `30.0` | Timeout por llamada de embeddings (s) |
| `LLM_TIMEOUT` | `60.0` | Timeout por llamada LLM (s) |
| `CONNECT_TIMEOUT` | `5.0` | Timeout de conexión TCP (s) |
| `CACHE_TTL_SECONDS` | `3600.0` | TTL del response cache |
| `CACHE_MAX_SIZE` | `2048` | Entradas máximas del cache |
| `MAX_EMBED_CONTENT_CHARS` | `100000` | Límite `content` de `/embed` |
| `MAX_CLASSIFY_CONTENT_CHARS` | `10000` | Límite `content` de `/classify` |
| `MAX_CLASSIFY_TAG_ITEMS` | `100` | Máx. `existing_tags` en `/classify` |
| `MAX_TAG_CHARS` | `100` | Límite por tag (`/classify`, `top_tags` de `/chat`) |
| `MAX_RAG_QUESTION_CHARS` | `1000` | Límite `question` de `/rag` |
| `MAX_RAG_TOP_K` | `20` | Máx. `top_k` de `/rag` |
| `MAX_CHAT_MESSAGES` | `50` | Máx. `messages` de `/chat` |
| `MAX_CHAT_MESSAGE_CHARS` | `20000` | Límite por mensaje de `/chat` |
| `MAX_CHAT_CONTEXT_ITEMS` | `50` | Máx. items por lista de `context` en `/chat` |
| `MAX_CHAT_CONTEXT_ITEM_CHARS` | `500` | Límite por item de texto de `context` en `/chat` |
| `MAX_RECAP_NOTE_TITLES` | `50` | Máx. `note_titles` de `/daily-recap` |
| `MAX_RECAP_TITLE_CHARS` | `200` | Límite por título de `/daily-recap` |
| `MAX_CLUSTER_NOTES` | `2000` | Máx. `max_notes` de `/cluster` |
| `MAX_CLUSTER_MIN_SAMPLES` | `200` | Máx. `min_samples` de `/cluster` |

Variables adicionales que recibe el contenedor pero no consume directamente:
`AI_SERVICE_ENABLED` / `AI_SERVICE_URL` (los usa el API, no ai-service).

### 11.2 Política de base URLs (#1330)

`config.py` valida `OPENAI_BASE_URL` y `OLLAMA_BASE_URL` en el arranque:
`https://` obligatorio para hosts remotos; `http://` solo para loopback
(`localhost`, `*.localhost`, `127.0.0.0/8`, `::1`, `host.docker.internal`,
`host.containers.internal`). Un valor inválido aborta el startup salvo
`ALLOW_INSECURE_BASE_URLS=true`, que lo degrada a warning (p.ej. Ollama en un
contenedor vecino `http://ollama:11434`).

### 11.3 Docker Compose

```yaml
ai-service:
  profiles: ["ai"]            # opt-in en producción; en dev arranca siempre (#1486)
  # sin puerto publicado al host (#1277)
  volumes:
    - ${JOIDY_DATA_DIR:-./data}/db:/data/db
    - ${JOIDY_ENV_FILE:-./.env}:/app/.env:ro
  environment:
    - DATABASE_URL=postgresql+psycopg2://...@postgres:5432/...
    - APP_ENV=${APP_ENV:-production}
    - INTERNAL_SECRET=${INTERNAL_SECRET:?required}
  healthcheck: python -c "urllib.request.urlopen('http://localhost:8002/health')"
```

El `docker-compose.dev.yml` compila `joidy-ai-service:dev` con
`INSTALL_DEV=true` (pytest in-container, #999) y corre
`uvicorn main:app --host 0.0.0.0 --port 8002 --reload`.

---

## 12. Errores y estados

| Status/Código | Causa | Solución |
|---------------|-------|----------|
| `status: "disabled"` | `LLM_MODEL`/`EMBEDDING_MODEL` apuntan a un proveedor sin credenciales | Configurar la API key/base URL o cambiar el modelo a un provider disponible |
| `status: "circuit_open"` | ≥3 fallos consecutivos del proveedor | El breaker reintenta solo tras 60 s; revisar conectividad/quota |
| HTTP 403 | `X-Internal-Secret` ausente o inválido | Usar el `INTERNAL_SECRET` de `.env` |
| HTTP 422 | Campo excede un límite `MAX_*`, `persist=true` con `note_id<=0`, último mensaje de `/chat` no es `user`, embeddings malformados en `/cluster` | Corregir el request |
| HTTP 500 | Fallo inesperado del proveedor | Ver logs (`make logs-ai`); el detalle de `/chat` incluye provider + clase de error |
| HTTP 503 | `INTERNAL_SECRET` no configurado con `APP_ENV=production` | `openssl rand -hex 32` → `.env` |

Nota: el rate limiter **no** produce 429 — el exceso de tráfico espera su slot.

---

## 13. Desarrollo

### 13.1 Logs y shell

```bash
make logs-ai
docker compose exec ai-service bash
```

### 13.2 Tests

```bash
make test-ai        # suite pytest de ai-service/tests/
```

### 13.3 Test manual

El servicio no publica puerto al host — llamarlo desde la red interna de
Compose. `note_id` debe ser el `id` de una nota existente cuando
`persist=true` (FK `note_embeddings.note_id → notes.id`); para probar sin
persistir, usar `persist=false`:

```bash
docker compose exec api curl -X POST http://ai-service:8002/embed \
  -H "Content-Type: application/json" \
  -H "X-Internal-Secret: $INTERNAL_SECRET" \
  -d '{"note_id": 1, "content": "Hello world"}'

# Solo obtener el vector (sin escribir note_embeddings):
docker compose exec api curl -X POST http://ai-service:8002/embed \
  -H "Content-Type: application/json" \
  -H "X-Internal-Secret: $INTERNAL_SECRET" \
  -d '{"note_id": 0, "content": "Hello world", "persist": false, "include_vector": true}'
```

---

## 14. Consideraciones

### 14.1 Privacidad

- El contenido de notas se envía al proveedor configurado en `LLM_MODEL` /
  `EMBEDDING_MODEL` — revisar qué provider está activo antes de guardar datos
  sensibles (Ollama es 100% local).
- Los prompts envuelven contenido del usuario en delimitadores explícitos
  (`<note_content>`, `<chat_message>`, `<retrieved_notes>`, `<note_titles>`)
  para separar datos de instrucciones (#1330).
- `httpx`/`aiohttp` se construyen con `trust_env=False`: proxies ambiente no
  aplican; usar `PROVIDER_PROXY_URL` si el egress debe pasar por proxy.

### 14.2 Costos

- `/usage` muestra la estimación del mes (precios Gemini 2.0 Flash).
- El response cache evita re-llamar al proveedor con inputs idénticos;
  el retry con jitter y el pacing compartido mantienen el consumo dentro
  del free tier típico (~15 RPM).

### 14.3 Degradación

- LLM caído → failover automático al siguiente proveedor configurado
  (`/health` reporta `degraded` con `fallback_enabled`).
- Circuit breaker abierto → respuestas `status: "circuit_open"`, no 5xx.
- `/chat` degrada a contexto personal sin notas si el retrieval RAG falla.
- `/plan-suggest` devuelve `available: false` + `reason` en vez de error.
