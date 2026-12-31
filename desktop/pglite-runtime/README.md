<!-- SPDX-FileCopyrightText: 2026 D4MAG3_WIZ4RD and contributors -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->

# PGlite desktop runtime

The embedded PostgreSQL + pgvector runtime shipped inside the Tauri desktop
bundle. It keeps the standard PostgreSQL client protocol on loopback so the
packaged API/AI/worker services talk to it through the same `psycopg2`
driver they use against Docker PostgreSQL. Its authenticated loopback
control server supports backup and orderly shutdown for the desktop
supervisor.

```bash
npm ci
npm test
JOIDY_PGLITE_DATA_DIR="$HOME/.local/share/joidy-pglite" \
JOIDY_PGLITE_CONTROL_PORT=55433 \
JOIDY_PGLITE_CONTROL_TOKEN="$(openssl rand -hex 32)" \
JOIDY_PGLITE_PASSWORD="$(openssl rand -hex 32)" npm start
```

## Environment

| Variable | Required | Purpose |
|---|---|---|
| `JOIDY_PGLITE_DATA_DIR` | yes | Persistent PGlite data directory |
| `JOIDY_PGLITE_PORT` | no (55432) | Loopback TCP port for the wire gateway |
| `JOIDY_PGLITE_CONTROL_PORT` | yes | Loopback control-server port |
| `JOIDY_PGLITE_CONTROL_TOKEN` | yes (≥32 chars) | Bearer token for `POST /backup` and `POST /shutdown` |
| `JOIDY_PGLITE_PASSWORD` | yes (≥32 chars) | Password required by the wire gateway |
| `JOIDY_PGLITE_DEBUG` | no | `1` enables `pglite-socket` wire debug logging — dumps every query frame (may contain user content) into `pglite.log`. Debug-only; never set in production. |

## Wire-protocol authentication

PGlite is built with `initdb --auth=trust` and `@electric-sql/pglite-socket`
has no auth hook, so the raw PGlite endpoint accepts ANY credentials. This
server therefore never exposes the PGlite socket directly on TCP: the real
`PGLiteSocketServer` binds a private endpoint (a unix socket under a `0700`
temp dir on Linux/macOS, a randomly named pipe on Windows) and the public
`127.0.0.1` port is a small gateway that speaks the v3 startup handshake —
SSLRequest/GSSENC get `N`, the startup packet gets
`AuthenticationCleartextPassword`, and only a `JOIDY_PGLITE_PASSWORD` match
opens a bridge to the private endpoint. Clients see an ordinary
`28P01 password authentication failed` error otherwise.

The desktop supervisor generates the password randomly on every boot
(`desktop/src-tauri/src/runtime.rs`) and injects it into both this process's
environment and the `DATABASE_URL` handed to the bundled services — there is
no fixed well-known credential anywhere (#2316).

The control server requires a random bearer token for `POST /backup` and
`POST /shutdown`; `GET /health` is unauthenticated and returns no state.
`POST /backup` checkpoints the database and streams a gzipped PGDATA tarball
(chunked transfer). Never expose either port to a LAN. The tests cover the
protocol, pgvector distance operator, concurrent transactions, persistence,
wire auth, control authentication, backup archive output, and orderly
shutdown.

## Findings (from the original compatibility spike)

- PGlite 0.6.3 reports PostgreSQL 19.0, while Joidy's packaged server is
  PostgreSQL 16. The wire protocol and pgvector distance query used here
  work, but the major-version mismatch needs an explicit data-upgrade and
  migration policy.
- Joidy originally held its advisory lock on one database connection while
  Alembic opened another. That deadlocked PGlite's single-connection
  multiplexer. The API now passes the lock-owning connection into Alembic,
  retaining the lock and running migrations in the same PostgreSQL session.
- The normal `api.database.init_db()` path then applied the full Alembic
  history successfully against a fresh PGlite database with pgvector
  enabled. The Node tests also cover concurrent multi-statement
  transactions.

To reproduce the migration check, start the PGlite server above, then from an
environment with the API dependencies installed run this in `api/` (the
password is the `JOIDY_PGLITE_PASSWORD` value used at launch):

```bash
APP_ENV=test SECRET_KEY=desktop-test-secret \
INTERNAL_SECRET=desktop-test-internal-secret \
DATABASE_URL="postgresql+psycopg2://postgres:$JOIDY_PGLITE_PASSWORD@127.0.0.1:55432/postgres" \
PYTHONPATH=. python -c 'from database import init_db; init_db()'
```

This only verifies migrations and DB protocol operations; it does not yet
validate the API/AI request workload, upgrade of an existing PostgreSQL 16
data set, or packaged sidecar behavior. Those remain required production
gates. If PostgreSQL 19 compatibility or the serialized transaction workload
is unacceptable, package native PostgreSQL + pgvector sidecars instead.
