# Worker Service

Python asyncio background worker for Joidy. Runs four supervised tasks:
Vault syncing (e.g. an Obsidian vault), daily generated-file triggers, periodic Google
Calendar sync, and vault Git sync (`git_sync`, #768 — auto-commit/push/pull
against a linked GitHub repo; a no-op unless `GIT_SYNC_ENABLED=true`). The
worker uses an HTTP-only model against the `api` service
(no direct database access; `/vault` is mounted read-write `:rw` since #768 so
`git_sync` can pull and check out remote changes — all *content* writes still
go through the API). Serves `/metrics` and `/health` on **port 8001** —
internal compose network only, no host port is published (#1277).

## Tech Stack

- **Python 3.12**, asyncio
- `watchfiles` (`watchfiles.awatch`) for filesystem events
- `httpx` for outbound HTTP calls to the `api` service (HTTP-only client — no direct DB access, vault mounted `:rw` for git sync, #768)
- `pydantic-settings` for environment-driven configuration
- `prometheus-client` + stdlib `http.server` serving `/metrics` and `/health` on internal **port 8001**

## Prerequisites

- Docker + Docker Compose (recommended)
- Or Python 3.12 with `requirements-dev.txt` for local dev (`requirements.txt` is runtime-only; the dev file adds pytest/ruff/mypy for tests and lint)
- `JOIDY_VAULT_PATH` pointing to a host vault (mounted read-write at `/vault` since #768 — vault git sync writes `.git`, checkouts and `.gitignore` into it)
- The `api` service must be reachable at `API_URL` (default `http://api:8000`)

## Development

Start the full stack with hot reload from the repo root:

```bash
make dev          # all services, hot reload (Ctrl+C to stop)
make logs-worker  # tail worker logs only
```

To run the worker container alone:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up worker
```

## Environment Variables

Key variables consumed by this service (see root [`.env.example`](../.env.example)
and [`docs/worker.md`](../docs/worker.md) for the full list — do not duplicate here):

- `API_URL` — base URL of the `api` service (default `http://api:8000`)
- `INTERNAL_API_TOKEN` — dedicated service token for worker → API auth
  (`Authorization: Bearer`; required when `APP_ENV=production`)
- `JOIDY_VAULT_PATH` — host path to the vault (supports `~`, expanded by `joidy up`;
  mounted read-write `:rw` at `/vault` inside the container since #768, read/watched by the worker via `VAULT_PATH`;
  `OBSIDIAN_VAULT_PATH` is the deprecated pre-#2492 name, still read as fallback)
- `CALENDAR_SYNC_INTERVAL` — seconds between Google Calendar sync triggers (default `900`)
- `USER_TIMEZONE` / `RITUAL_DAY_CUTOFF_HOUR` — user-local timezone (default `UTC`) and
  rollover hour (default `4`) for scheduling daily generated-file triggers
- `GIT_SYNC_ENABLED` + `GIT_SYNC_*` — opt-in vault Git sync (#768): auto-commit
  spacing (`GIT_SYNC_COMMIT_INTERVAL`), push (`GIT_SYNC_AUTO_PUSH` /
  `GIT_SYNC_PUSH_INTERVAL`), pull (`GIT_SYNC_PULL_INTERVAL`,
  `GIT_SYNC_PULL_ON_STARTUP`, `GIT_SYNC_MERGE_STRATEGY`, `GIT_SYNC_BRANCH`),
  remote allowlist (`GIT_SYNC_ALLOWED_HOSTS`) and commit identity
  (`GIT_SYNC_AUTHOR_NAME`/`GIT_SYNC_AUTHOR_EMAIL`)
- `WORKER_BIND_ADDR` / `WORKER_PORT` — bind address and port for the `/metrics` + `/health`
  HTTP server (default `127.0.0.1:8001`; docker-compose sets `0.0.0.0` so compose-network
  peers like Prometheus can reach it — the port is not published to the host)

## Testing

Canonical runner — mirrors the `Worker Unit Tests` CI job
(`coverage run -m unittest discover -s tests` + `--fail-under=60`):

```bash
make test-worker   # from the repo root
```

Equivalent direct runner (skips the coverage floor):

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml run --rm worker pytest
```

## Tasks

The worker runs four supervised concurrent asyncio tasks from `main.py`
(with restart-on-crash exponential backoff up to 5 consecutive restarts and
two-phase graceful shutdown):

- **`vault_watcher` (`watch_vault()`)** — watches `/vault` recursively for `.md`
  changes using `watchfiles.awatch` (2s debounce, batched with bounded
  concurrency, content-fingerprint rename detection, and a SQLite
  `PersistentEventLog` for crash recovery) and syncs creates, updates, deletes,
  and renames to the API over HTTP (`/notes/`).
- **`daily_writer` (`schedule_daily_writes()`)** — runs once on startup and
  then at each user-local ritual-day cutoff (`RITUAL_DAY_CUTOFF_HOUR` in
  `USER_TIMEZONE`), triggering the API (`POST /vault/write-daily`,
  `/vault/write-objectives`, `/vault/write-skills`) so the API writes the
  generated vault files. The worker never writes note *content* to `/vault` —
  the only direct vault writes come from `git_sync` (`.git`, checkouts,
  `.gitignore`, #768).
- **`calendar_sync` (`calendar_sync_loop()`)** — triggers
  `POST /integrations/google/calendar/sync` every `CALENDAR_SYNC_INTERVAL`
  seconds (default `900`, with bounded retry on transient errors) to keep the
  local Google Calendar event cache fresh (#1134).
- **`git_sync` (`watch_git_sync()`)** — opt-in vault Git sync (#768): links the
  vault to a GitHub repo via the API's `/vault/git/*` endpoints, auto-commits
  vault changes (spaced by `GIT_SYNC_COMMIT_INTERVAL`, honoring `.gitignore`),
  pushes (`GIT_SYNC_AUTO_PUSH` / `GIT_SYNC_PUSH_INTERVAL`) and pulls
  (`GIT_SYNC_PULL_INTERVAL`, `GIT_SYNC_PULL_ON_STARTUP`), pausing auto-commits
  while a pull conflict is open. Exits cleanly when `GIT_SYNC_ENABLED=false`.

The `:8001` HTTP server (`metrics_server.py`) exposes `/metrics` (Prometheus)
and `/health` (`200 ok` / `503 degraded` reflecting task liveness from
`task_status.py`) for the Docker healthcheck and Prometheus scraping. It is
reachable only on the internal compose network — Docker Compose does not
publish it to the host (#1277).

## Project Structure

```
worker/
├── main.py                 Entrypoint: supervisor, signals, asyncio.gather (4 tasks)
├── config.py               Pydantic Settings (env-driven)
├── auth.py                 Shared single-flight service token helper (INTERNAL_API_TOKEN)
├── metrics_server.py       Internal :8001 HTTP server (/metrics, /health)
├── task_status.py          Thread-safe task liveness registry for /health
├── logging_config.py       JSON/dev logging, correlation IDs, file rotation
├── tasks/                  Scheduled / long-running tasks
│   ├── joidy_daily_writer.py   Startup + ritual-day cutoff vault-write trigger
│   └── calendar_sync.py        Periodic Google Calendar sync trigger (#1134)
├── watchers/               Filesystem watchers
│   ├── vault_watcher.py        Vault watcher (watchfiles.awatch + PersistentEventLog)
│   └── git_sync_watcher.py     Vault Git Sync watcher (#768)
├── services/                 Git sync internals
│   ├── git_service.py          Git ops on the vault (clone/pull/push/adopt_existing)
│   └── git_conditions.py       Per-vault sync conditions engine (/vault/git/conditions)
└── tests/                  Test suite
```

## See Also

- [Worker Documentation](../docs/worker.md) — detailed architecture, supervision, and env vars
- [Architecture](../docs/architecture.md) — system overview and data flow
- [AGENTS.md](../AGENTS.md) — agent instructions, commands, known issues
- [docs/](../docs/) — architecture decision records and guides
