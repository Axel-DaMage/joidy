# Joidy - Worker

## Metadata

```yaml
framework: Python asyncio
port: 8001 (solo red interna de compose; sin puerto publicado al host, #1277)
language: Python 3.12
tasks: vault_watcher, daily_writer, calendar_sync, git_sync
deps: watchfiles, httpx, pydantic-settings, prometheus-client
```

---

## 1. Resumen

El Worker es un servicio Python asíncrono que ejecuta cuatro tareas supervisadas en
background:

1. **`vault_watcher`** — observa `/vault` con `watchfiles` y sincroniza las notas
   `.md` del usuario con la API (import/update/delete/rename).
2. **`daily_writer`** — dispara en la API la escritura de los archivos generados
   (daily note, objectives, skills) al arrancar y en cada corte del día ritual.
3. **`calendar_sync`** — dispara el sync de Google Calendar en la API cada
   `CALENDAR_SYNC_INTERVAL` segundos (#1134).
4. **`git_sync`** — sincroniza el vault con un repositorio Git enlazado
   (auto-commit/push/pull, #768); sale limpiamente cuando
   `GIT_SYNC_ENABLED=false`.

El worker **no toca la base de datos ni escribe contenido en el vault**: toda
persistencia y toda escritura de archivos generados pasa por la API vía HTTP
(`API_URL`, `joidy_vault_writer`, #1300). La única excepción es `git_sync`
(#768): el vault se monta read-write (`:rw`) porque la sincronización Git
escribe `.git`, checkouts y `.gitignore` dentro del propio vault. Con
`GIT_SYNC_ENABLED=false` el worker no ejecuta ninguna escritura en el vault.
Un HTTP server mínimo en el puerto 8001 expone `/metrics` y `/health` solo dentro
de la red interna de compose.

---

## 2. Estructura

```
worker/
├── main.py                  # Entry point: supervisor, señales, asyncio.gather
├── config.py                # pydantic-settings (env + /app/.env montado)
├── auth.py                  # Credencial de servicio compartida, single-flight (#1302)
├── metrics_server.py        # HTTP server :8001 — /metrics + /health
├── task_status.py           # Registry thread-safe de liveness de tareas (#644)
├── logging_config.py        # JSON logs, correlation IDs, RotatingFileHandler
├── watchers/
│   ├── vault_watcher.py     # awatch + debounce + batching + PersistentEventLog
│   └── git_sync_watcher.py  # Vault Git Sync: commit/push/pull automáticos (#768)
├── services/
│   ├── git_service.py       # Operaciones git sobre el vault (clone/pull/push/adopt)
│   └── git_conditions.py    # Motor de condiciones por vault (/vault/git/conditions)
├── tasks/
│   ├── joidy_daily_writer.py  # Disparador de archivos generados
│   └── calendar_sync.py       # Disparador de Google Calendar sync (#1134)
└── tests/                   # Suite unittest (pytest-compatible)
```

---

## 3. Entry point y modelo de supervisión

### 3.1 main.py

`main()` ejecuta `setup_logging()`, arranca el metrics server y lanza las cuatro
tareas envueltas en `_supervise()` bajo un `asyncio.gather` **sin**
`return_exceptions` — los crashes los captura el supervisor y los expone vía
`/health` en lugar de tragarlos silenciosamente (#644):

```python
tasks = [
    asyncio.create_task(_supervise("vault_watcher", watch_vault)),
    asyncio.create_task(_supervise("daily_writer", schedule_daily_writes)),
    asyncio.create_task(_supervise("calendar_sync", calendar_sync_loop)),
    asyncio.create_task(_supervise("git_sync", watch_git_sync)),
]
await asyncio.gather(*tasks)
```

### 3.2 Supervisor `_supervise()` (#815)

Cada tarea corre con restart-on-crash:

- Un crash se loguea en WARNING con **solo el tipo de excepción** —
  `str(exc)`/tracebacks pueden embeber URLs y paths del vault (#1299) — y la
  tarea se reinicia con backoff exponencial: `INITIAL_BACKOFF=1.0s` duplicándose
  hasta `MAX_BACKOFF=60s`, hasta `MAX_RESTARTS=5` reinicios consecutivos.
- Tras 5 crashes seguidos la tarea se marca `crashed` y queda muerta pero
  visible: `/health` responde 503 `degraded`. Un restart infinito ocultaría un
  task permanentemente roto.
- Durante la ventana de backoff la tarea NO se marca crashed — el healthcheck de
  Docker (intervalo 10s) no debe capturar un 503 transitorio mientras se está
  recuperando.
- Salida limpia → no hay restart. `CancelledError` → `mark_stopped()` y
  propaga (shutdown graceful).
- `_heartbeat()` refresca `record_activity()` cada `HEARTBEAT_INTERVAL=30s`.

### 3.3 Graceful shutdown en dos fases (#371)

SIGTERM/SIGINT (o `request_shutdown()` interno) ejecuta `shutdown()`:

1. **Fase 1** — `shutdown_event.set()`: el watcher deja de aceptar eventos
   nuevos del `awatch` para drenar su cola. Las otras tareas (`daily_writer`,
   `calendar_sync`, `git_sync`) se cancelan directamente — no tienen cola que
   drenar.
2. **Fase 2** — el consumer del watcher termina los writes en vuelo
   (`asyncio.shield` protege las llamadas a la API); si no acaba en
   `SHUTDOWN_TIMEOUT=15s` se cancela a la fuerza. Al final, `main()` espera a
   cualquier tarea restante hasta `SHUTDOWN_TIMEOUT` antes de cancelar.

---

## 4. Vault Watcher

### 4.1 Propósito

Detecta cambios en archivos `.md` del vault de Obsidian y los
importa/actualiza/elimina/renombra en la API. Es la única vía de ingreso
vault → DB.

### 4.2 Motor de eventos: watchfiles

`watchfiles.awatch(str(vault_path))` produce batches `(Change, path)`
(`added`/`modified`/`deleted`). El loop de `awatch` reintenta hasta 5 veces ante
errores del propio watcher, con backoff 1s→2s→…→60s (se resetea en cada batch
exitoso).

### 4.3 Orden de arranque (`watch_vault()`)

1. `PersistentEventLog(settings.event_log_path)` — SQLite local (§4.8).
2. `_bind_event_log()` — siembra `_fingerprints` con los hashes persistidos.
3. `get_auth_token()` — en `APP_ENV=production` sin `INTERNAL_API_TOKEN` aborta
   el sync del vault.
4. `_replay_pending_events()` → `_process_batch()` — replay de eventos que
   quedaron pendientes tras un crash, con la misma validación que eventos en
   vivo (#1294) y ANTES del scan: un par delete+add que cruza un restart se
   reconcilia como rename (#1302).
5. `initial_scan()` — importa todos los `.md` del vault (§4.6).
6. Consumer `_consume_vault_events()` + loop `awatch` con
   `asyncio.Queue(maxsize=1000)`.

### 4.4 Batching y debounce

`_consume_vault_events()` toma el primer evento de la cola, drena eventos
adicionales en una ventana de `QUEUE_FLUSH_INTERVAL=0.5s`, espera
`DEBOUNCE_SECONDS=2.0` (evita leer archivos mientras Obsidian aún escribe) y
procesa el batch deduplicado por path (last write wins).

`_process_batch()`:

- **Rename detection (#364)** — un `deleted` cuya fingerprint (sha256 +
  `st_size`) coincide con un `added` del mismo batch se trata como move:
  `rename_note_path()` hace `PUT /notes/{id}` con el nuevo `source_path` y la
  nota conserva id/XP/history. El gate por `st_size` descarta candidatos con un
  `stat()` barato antes de leer contenido (#1537).
- **Concurrencia acotada** — `asyncio.Semaphore(BATCH_CONCURRENCY=4)`: un
  `git pull` o sync masivo no puede disparar cientos de requests paralelos y
  agotar el pool de httpx (#1536).
- **Per-file locks** — `_file_locks` serializa imports concurrentes del mismo
  archivo (#364).
- **Shield** — cada llamada a la API va dentro de `asyncio.shield` para que el
  shutdown no interrumpa un write a mitad.
- **`Change.deleted` sobre un archivo que reapareció** → se reclasifica como
  `modified` y se re-sincroniza en lugar de borrar (#1302).
- **Resultado** — evento OK → `event_log.remove(path)`; fallo tras reintentos →
  el evento queda pendiente para el próximo arranque (#1534). Las remociones se
  comitean una sola vez por batch (`event_log.commit()`).

### 4.5 Endpoints de la API que consume

| Operación | Endpoint |
|-----------|----------|
| Lookup por path | `GET /notes/?source_path=` |
| Crear nota | `POST /notes/` |
| Actualizar nota | `PUT /notes/{id}` |
| Eliminar por path (etag) | `DELETE /notes/by-path?source_path=…&expected_updated_at=…` |
| Paths conocidos por la API | `GET /notes/source-paths` |
| Rebuild de datos derivados tras el scan | `POST /notes/rebuild-derived` |

Payload de nota: `title` (frontmatter `title:` o
stem normalizado), `content` completo, `tags` (frontmatter `tags:` + `#tags`
inline), `source: "obsidian"`, `source_path`. Headers de mutación:
`Authorization: Bearer`, `X-Request-ID`, `X-From-Vault: 1` (+ `X-Bulk-Import: 1`
en el scan inicial).

### 4.6 `initial_scan`

Al arrancar, `vault_path.rglob("*.md")` filtrado por `_is_valid_vault_path`.
Short-circuit de archivos sin cambios (#1535): se omite el sync solo cuando se
cumple TODO — existe fingerprint persistida, `GET /notes/source-paths` confirma
que la API aún tiene la nota (la store sobrevive `dev-reset` y restores; un
fingerprint solo no prueba nada), el path no tiene evento pendiente, y el hash
del contenido actual coincide. Si el lookup falla → se re-sincroniza todo:
nunca se salta sobre estado no verificado. Al terminar, `POST
/notes/rebuild-derived`.

### 4.7 Validación y seguridad de paths (#1293, #1294, #1298, #1301)

`_is_valid_vault_path()` se aplica a eventos en vivo Y a filas del event log —
la SQLite vive en un volumen host-mounted sin chequeo de integridad, y una fila
inyectada como `/app/.env` sería leída y exfiltrada a una nota en el próximo
arranque:

- Sufijo `.md` obligatorio.
- Containment bajo `vault_root` tras `resolve()` (anti symlink-escape).
- Para eventos que leen el archivo: no symlink, regular file (los `deleted`
  omiten los checks de existencia — el archivo ya no existe por definición).

`_read_vault_file()` añade un gate `stat().st_size > max_note_file_size`
(default 5 MiB): archivos más grandes se rechazan con un warning único por path
(el contenedor tiene límite de 512M, #1298). Las lecturas van por
`asyncio.to_thread` para no bloquear el loop (#1537).

Logging seguro: `_log_name()` devuelve `repr(Path.name)` — solo el basename,
escapado contra newlines/ANSI que forjarían líneas de log — y los errores
sensibles registran solo `type(exc).__name__` (#1299, #1301).

`_is_generated_file()`: frontmatter `joidy_generated: true` → skip (los archivos
machine-owned no se importan como notas ni otorgan XP ni disparan embeddings,
#1821). `joidy_managed` sigue siendo editable por el usuario.

### 4.8 `PersistentEventLog` — crash recovery (#371, #1302)

SQLite en `EVENT_LOG_PATH` (default `/data/db/vault_events.db`, volumen
`./data/db`):

- **`pending_events(path, change_type)`** — cada evento se registra antes de
  procesarse y se borra tras el éxito. Un crash (kill -9, OOM) deja el trabajo
  pendiente intacto → replay en el próximo arranque.
- **`fingerprints(path, fingerprint, size)`** — sha256 + tamaño del último
  contenido sincronizado: sustenta el rename detection a través de restarts y
  el short-circuit del `initial_scan`.
- WAL + `synchronous=NORMAL` para el commit por batch; `add()` y
  `set_fingerprint()` pasan por `_write_durable()`, que sube a
  `synchronous=FULL` solo para esa escritura (#1536): perder un `deleted` no
  procesado dejaría la nota huérfana para siempre — `initial_scan` nunca podría
  redescubrirla.
- Si el filesystem rechaza WAL, cae al journal por defecto (FULL). Si la DB no
  abre, recovery desactivado con un warning y el watcher sigue en memory-only.

---

## 5. Daily Writer

### 5.1 Propósito real

**No escribe markdown ni compone resúmenes.** Solo dispara endpoints de la API —
`api/services/joidy_vault_writer.py` hace el trabajo de escritura en el vault:

```python
await asyncio.gather(
    client.post(f"{settings.api_url}/vault/write-daily", headers=headers),
    client.post(f"{settings.api_url}/vault/write-objectives", headers=headers),
    client.post(f"{settings.api_url}/vault/write-skills", headers=headers),
    return_exceptions=True,
)
```

### 5.2 Scheduling (#1814)

`schedule_daily_writes()`:

1. Ejecuta `write_generated_files()` **inmediatamente al arrancar** — fallback
   para los writes event-driven perdidos mientras el stack estuvo caído.
2. Duerme hasta el próximo **corte del día ritual en hora local del usuario**:
   `RITUAL_DAY_CUTOFF_HOUR` (default 4, clamp 0–23) evaluado en `USER_TIMEZONE`
   (default UTC vía `ZoneInfo`; zona inválida → UTC).
3. Repite indefinidamente.

No es un cron a hora fija: sigue la configuración ritual del usuario, la misma
que usa la API para las fronteras del día lógico.

---

## 6. Calendar Sync (#1134)

`calendar_sync_loop()` en `tasks/calendar_sync.py`: cada
`CALENDAR_SYNC_INTERVAL` segundos (default 900 = 15 min; la primera ejecución
ocurre tras un intervalo completo) POSTea
`/integrations/google/calendar/sync` (timeout 60s) para mantener fresco el caché
local de eventos aunque el frontend esté cerrado. Las llamadas reales a Google
(tokens OAuth, sync tokens, upserts) viven en la API — el worker solo dispara.

- 401 → re-fetch de la credencial y un único retry; un segundo 401 →
  "Google no está conectado" → skip.
- `_run_sync_with_retry`: hasta `SYNC_MAX_ATTEMPTS=3` con backoff exponencial
  `2s, 4s`, solo para errores transitorios (429, 5xx, `httpx.HTTPError`,
  `OSError`) (#2048). Errores no transitorios → log y se espera al próximo
  intervalo.

---

## 7. Vault Git Sync (#768)

`watch_git_sync()` en `watchers/git_sync_watcher.py` corre como cuarta tarea
supervisada. Es **opt-in**: con `GIT_SYNC_ENABLED=false` la tarea sale
limpiamente y el worker no ejecuta ninguna operación git. Cuando está activa y
el vault está enlazado a un repo de GitHub (tabla `vault_git_link`, gestionada
por los endpoints `/vault/git/*` de la API):

- **Arranque** — `git pull` si el vault ya es un repo (`GIT_SYNC_PULL_ON_STARTUP`);
  si no lo es, clona o adopta el repo enlazado (`GitService.adopt_existing` —
  los vaults no vacíos conservan sus archivos).
- **Auto-commit** — los eventos de archivos del vault (reenviados por
  `vault_watcher`) disparan un commit tras el espaciado mínimo de
  `GIT_SYNC_COMMIT_INTERVAL` más un debounce de asentamiento, honrando
  `.gitignore`.
- **Push** — inmediatamente tras cada commit si `GIT_SYNC_AUTO_PUSH=true`, o en
  el timer de `GIT_SYNC_PUSH_INTERVAL` (ambos pueden coexistir).
- **Pull periódico** — según `GIT_SYNC_PULL_INTERVAL` o el `autoPullInterval`
  de obsidian-git, cuando está configurado.
- **Conflictos** — pausa los auto-commits mientras haya un conflicto de pull
  abierto y reporta cada cambio de estado a la API, que lo persiste y emite el
  evento WebSocket `vault.git.status`.

Todas las operaciones git se serializan tras un único lock compartido con los
disparadores manuales de pull/push/commit por HTTP, de modo que nunca se
entrelazan. La lógica vive en `services/git_service.py` (`GitService`,
`GitError`) y `services/git_conditions.py` (`GitConditionEngine`,
`resolve_conditions` — condiciones por vault vía `/vault/git/conditions`, #772).

Variables de entorno `GIT_SYNC_*` (ver §10.1 y `docs/configuration.md`):
`GIT_SYNC_ENABLED`, `GIT_SYNC_AUTO_PUSH`, `GIT_SYNC_PULL_ON_STARTUP`,
`GIT_SYNC_COMMIT_INTERVAL`, `GIT_SYNC_PUSH_INTERVAL`, `GIT_SYNC_PULL_INTERVAL`,
`GIT_SYNC_LINK_POLL_INTERVAL`, `GIT_SYNC_BRANCH`, `GIT_SYNC_MERGE_STRATEGY`,
`GIT_SYNC_ALLOWED_HOSTS`, `GIT_SYNC_AUTHOR_NAME`, `GIT_SYNC_AUTHOR_EMAIL` —
más `IGNORE_OBSIDIAN_GIT_CONFIG` para ignorar los overrides de obsidian-git.

**Adjuntos del vault (#2495):** las imágenes y archivos pegados o arrastrados
al editor se guardan dentro del vault en `VAULT_ATTACHMENTS_FOLDER` (default
`attachments/`), así que el auto-commit/push los sincroniza como cualquier
otro archivo del repo — una nota que embebe `attachments/x.png` se ve completa
tras un pull en otra máquina. Consideraciones de tamaño: los adjuntos son
binarios y git los versiona íntegros en cada push (límite de subida del API:
`UPLOAD_MAX_IMAGE_BYTES`/`UPLOAD_MAX_FILE_BYTES`). Para vaults con muchos
adjuntos grandes conviene Git LFS en el repo enlazado (git-sync respeta el
`.gitattributes`/`filter.lfs` ya configurado — no lo instala ni lo gestiona),
o mantenerlos fuera del sync añadiendo la carpeta al `.gitignore` del vault
(editable desde Settings → Git Sync).

---

## 8. Autenticación worker → API (#1275, #1302)

`worker/auth.py` expone `get_auth_token(client, force=False)`, compartido por
las cuatro tareas:

- La credencial es el `INTERNAL_API_TOKEN` estático (nunca `AUTH_PASSWORD`),
  auto-generado por `joidy up` / `make setup` cuando está vacío.
- **Single-flight**: un `asyncio.Lock` + `_token_cache` +
  `_refresh_generation` — N 401s concurrentes producen exactamente UN fetch;
  los callers que esperaban en el lock reutilizan el resultado del refresh en
  vuelo en lugar de provocar una estampida de refreshes.
- `force=True` lo usan los retry paths de 401: el caller registra la generación
  antes de tomar el lock; si otra tarea ya refrescó mientras esperaba
  (`_refresh_generation != seen`), reutiliza.

---

## 9. HTTP server :8001 — `/metrics` + `/health` (#406, #644, #1277)

`metrics_server.py` arranca un `http.server.HTTPServer` en un daemon thread —
el worker no es FastAPI y no puede reutilizar el router de métricas de la API:

- `GET /metrics` → `prometheus_client.generate_latest()` (registry default).
- `GET /health` → `{"status", "service": "joidy-worker", "tasks": {name:
  {state, last_activity, error}}}`; 200 si `overall_status() == "ok"`, 503 si
  `degraded`. Todo lo demás → 404.

`task_status.py` es el registry thread-safe (lock; lo escribe el supervisor en
el loop asyncio y lo lee el thread HTTP). Estados: `running`, `stopped`,
`crashed`. El campo `error` solo guarda el nombre del tipo de excepción —
`/health` no es autenticado y `str(exc)` puede llevar URLs y paths (#1299).

`WORKER_BIND_ADDR` default `127.0.0.1`; compose lo pone a `0.0.0.0` porque el
puerto no se publica al host pero debe ser alcanzable en la red interna
(healthcheck in-container, Prometheus). Docker healthcheck:
`curl -f http://localhost:8001/health`, intervalo 10s, 5 retries,
`start_period` 15s.

---

## 10. Configuración

### 10.1 Variables de entorno (`worker/config.py`)

| Variable | Default | Uso |
|----------|---------|-----|
| `API_URL` | `http://api:8000` | Base URL de la API |
| `AI_SERVICE_URL` | `http://ai-service:8002` | Definida; ningún task la usa actualmente |
| `VAULT_PATH` | `/vault` | Raíz del vault montado (`:rw` desde #768) |
| `APP_ENV` | `development` | `production` → JSON logs + `INTERNAL_API_TOKEN` obligatorio |
| `LOG_DIR` | `/data/logs` | `worker.log` rotado (5 × 5 MB) |
| `INTERNAL_API_TOKEN` | — | Credencial de servicio worker → API |
| `INTERNAL_SECRET` | `""` | Secreto que la API presenta en llamadas API → worker (`X-Internal-Secret`); vacío = la red interna de compose es el límite de confianza (#1277) |
| `EVENT_LOG_PATH` | `/data/db/vault_events.db` | SQLite del crash-recovery log |
| `MAX_NOTE_FILE_SIZE` | `5242880` (5 MiB) | Cap de lectura por archivo |
| `CALENDAR_SYNC_INTERVAL` | `900` | Segundos entre calendar syncs |
| `WORKER_BIND_ADDR` | `127.0.0.1` | Bind del HTTP server de métricas |
| `WORKER_PORT` | `8001` | Puerto del HTTP server |
| `USER_TIMEZONE` | `UTC` | Zona del cutoff ritual |
| `RITUAL_DAY_CUTOFF_HOUR` | `4` | Hora local del corte del día ritual |
| `GIT_SYNC_ENABLED` | `false` | Activa la tarea `git_sync` (vault ↔ repo Git enlazado, #768) |
| `GIT_SYNC_AUTO_PUSH` | `false` | Push automático tras cada commit |
| `GIT_SYNC_PULL_ON_STARTUP` | `true` | `git pull` al arrancar si el vault ya está enlazado |
| `GIT_SYNC_COMMIT_INTERVAL` | `900` | Espaciado mínimo entre auto-commits (s) |
| `GIT_SYNC_PUSH_INTERVAL` | `3600` | Espaciado mínimo entre pushes por timer (s) |
| `GIT_SYNC_PULL_INTERVAL` | `0` | Pulls periódicos (s; `0` = desactivado) |
| `IGNORE_OBSIDIAN_GIT_CONFIG` | `false` | Ignora los overrides de `.obsidian/plugins/obsidian-git/data.json` (#772) |
| `GIT_SYNC_LINK_POLL_INTERVAL` | `60` | Espera entre consultas a la API por un vault git link mientras no hay repo enlazado (s) |
| `GIT_SYNC_BRANCH` | `""` | Rama a sincronizar; vacío = rama por defecto del repo |
| `GIT_SYNC_MERGE_STRATEGY` | `merge` | Estrategia de pull (`merge` o `rebase`) |
| `GIT_SYNC_ALLOWED_HOSTS` | `github.com` | Hosts remotos permitidos (anti-exfiltración) |
| `GIT_SYNC_AUTHOR_NAME` / `GIT_SYNC_AUTHOR_EMAIL` | `joidy-bot` / `bot@joidy.local` | Identidad de autor en commits de sync |

`Settings` lee las env vars y el `.env` montado en `/app/.env` —
`USER_TIMEZONE`/`RITUAL_DAY_CUTOFF_HOUR` llegan por ese archivo, no por la
sección `environment:` del compose.

El worker no consume ninguna variable de base de datos: habla únicamente HTTP
con la API (#1542).

### 10.2 Docker Compose (`docker-compose.yml`)

```yaml
worker:
  image: ${DOCKER_REGISTRY:-d4mag3}/joidy-worker:${IMAGE_TAG:-latest}
  volumes:
    - ${JOIDY_DATA_DIR:-./data}/db:/data/db            # event log SQLite
    - ${JOIDY_DATA_DIR:-./data}/logs:/data/logs        # worker.log
    - ${JOIDY_ENV_FILE:-./.env}:/app/.env:ro
    - ${JOIDY_VAULT_PATH:-${OBSIDIAN_VAULT_PATH:-./data/vault}}:/vault:rw   # rw desde #768 (git sync)
  environment:
    - API_URL=http://api:8000
    - VAULT_PATH=/vault
    - APP_ENV=${APP_ENV:-production}
    - WORKER_BIND_ADDR=${WORKER_BIND_ADDR:-0.0.0.0}
    - PYTHONUNBUFFERED=1
  depends_on:
    postgres: {condition: service_healthy}
  healthcheck: curl -f http://localhost:8001/health   # 10s, 5 retries, start 15s
  deploy: {resources: {limits: {cpus: '0.5', memory: 512M}}}
  restart: unless-stopped
```

- Sin `ports:` — 8001 solo existe en la red interna de compose (#1277).
- `depends_on: postgres` se mantiene para no empujar eventos a una API cuya DB
  aún no está lista.
- El vault es `:rw` desde #768 — `git_sync` escribe `.git`, checkouts y
  `.gitignore` dentro del vault. Con `GIT_SYNC_ENABLED=false` el worker sigue
  sin escribir nada: las escrituras de contenido las hace la API
  (`joidy_vault_writer`, #1300).

---

## 11. Logging y observabilidad

`logging_config.py`:

- `APP_ENV=production` → `JSONFormatter` (timestamp, level, logger, message,
  `service: "worker"`, module, function, line, exception, `request_id`,
  `file_path`, `note_id`, `change_type`).
- Dev → `DevFormatter` coloreado con `request_id` truncado a 8 chars.
- `RotatingFileHandler` → `/data/logs/worker.log` (5 MB × 5 backups);
  best-effort — un log dir no escribible nunca impide el arranque.
- Correlation IDs por `ContextVar` (`set_correlation_id`/`get_correlation_id`);
  se propagan a la API como `X-Request-ID` con prefijos `worker-…`, `writer-…`,
  `cal-sync-…`.
- `httpx` y `watchfiles` silenciados a WARNING.

---

## 12. Errores comunes

| Error | Causa | Solución |
|-------|-------|----------|
| `Vault path … does not exist` | `JOIDY_VAULT_PATH` inválido | Corregir la ruta en `.env` y reiniciar |
| `Persistent event log unavailable` | `/data/db` no escribible (volumen root-owned) | `make fix-permissions`; el recovery queda off pero el watcher funciona |
| `/health` → 503 `degraded` | Un task superó `MAX_RESTARTS` | `make logs-worker` — el campo `error` indica el tipo de excepción |
| `Skipping oversized file` | `.md` > `MAX_NOTE_FILE_SIZE` | Reducir el archivo o subir el cap |
| `INTERNAL_API_TOKEN is not configured` | Falta el token (solo aborta en production) | `joidy up` / `make setup` lo generan |
| `Google no está conectado` | Sin OAuth de Google | Conectar en Settings → Integrations |
| `[git-sync] Repo setup failed` | `GitError` al clonar/adoptar el repo enlazado (host fuera de `GIT_SYNC_ALLOWED_HOSTS`, auth, red) | `make logs-worker` — la tarea sigue viva y reintenta en el próximo ciclo |
| `[git-sync] Pull stopped on conflicts` | Un pull dejó conflictos abiertos | Resolver el conflicto en el vault; auto-commit y push se pausan hasta resolverlo (estado vía WS `vault.git.status`) |
| `[git-sync] Pull/Commit/Push failed` | `GitError` transitorio en la operación | Se loguea el detalle (`exc.detail`) y se reintenta según los timers de `GIT_SYNC_*` |
| `[git-sync] obsidian-git data.json unreadable` | `.obsidian/plugins/obsidian-git/data.json` ilegible o corrupto | Se aplican los defaults `GIT_SYNC_*` del env; `IGNORE_OBSIDIAN_GIT_CONFIG=true` los ignora siempre |
| `[git-sync] Link fetch failed` | API inalcanzable al consultar el vault git link | Transitorio: se reintenta cada `GIT_SYNC_LINK_POLL_INTERVAL` s |

---

## 13. Desarrollo

```bash
make logs-worker       # tail de logs del worker
make shell-worker      # shell dentro del contenedor
make dev-reset         # reset completo (volumes incluidos — borra el event log)

# Tests (suite unittest en worker/tests/; gate canónico = job `Worker Unit Tests` de CI):
make test-worker     # coverage run -m unittest discover -s tests + --fail-under=60

# Runner equivalente (sin el coverage floor):
docker compose -f docker-compose.yml -f docker-compose.dev.yml run --rm worker pytest
```

Tests relevantes: `test_vault_watcher.py`, `test_supervisor.py`,
`test_calendar_sync.py`, `test_git_sync_watcher.py`, `test_git_service.py`,
`test_git_conditions.py`, `test_security.py`, `test_vault_sync_integration.py`.

---

## 14. Consideraciones

- Solo procesa `.md`; archivos con `joidy_generated: true` se ignoran.
- Los deletes sí se detectan (`Change.deleted`), y un par delete+add con el
  mismo contenido se reconcilia como rename.
- El worker es un cliente de la API: si la API falla, los eventos quedan en el
  event log y se reintentan en el próximo arranque — no se pierden.
- Límite de recursos del contenedor: 512M / 0.5 CPU — el cap de 5 MiB por
  archivo existe precisamente para no OOMearlo (#1298).
