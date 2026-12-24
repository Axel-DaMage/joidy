<!-- SPDX-FileCopyrightText: 2026 D4MAG3_WIZ4RD and contributors -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->

# PGlite compatibility spike

This prototype tests whether PGlite can replace the Docker PostgreSQL runtime
for a single-user desktop install while keeping the existing PostgreSQL client
protocol and pgvector semantics. Its authenticated loopback control server
supports backup and orderly shutdown for the desktop supervisor.

```bash
npm ci
npm test
JOIDY_PGLITE_DATA_DIR="$HOME/.local/share/joidy-pglite-spike" \
JOIDY_PGLITE_CONTROL_PORT=55433 \
JOIDY_PGLITE_CONTROL_TOKEN="$(openssl rand -hex 32)" npm start
```

The PostgreSQL wire-protocol and control servers bind only to `127.0.0.1`.
The control server requires a random bearer token for `POST /backup` and
`POST /shutdown`; `GET /health` is unauthenticated and returns no state. Never
expose either port to a LAN. The tests cover the protocol, pgvector distance
operator, concurrent transactions, persistence, control authentication, backup
archive output, and orderly shutdown. Passing them does not establish
compatibility with Joidy's full Alembic history or request workload.

## Findings

- PGlite 0.6.3 reports PostgreSQL 19.0, while Joidy's packaged server is
  PostgreSQL 16. The wire protocol and pgvector distance query used in this
  spike work, but the major-version mismatch needs an explicit data-upgrade
  and migration policy.
- Joidy originally held its advisory lock on one database connection while
  Alembic opened another. That deadlocked PGlite's single-connection
  multiplexer. The API now passes the lock-owning connection into Alembic,
  retaining the lock and running migrations in the same PostgreSQL session.
- The normal `api.database.init_db()` path then applied the full Alembic
  history successfully against a fresh PGlite database with pgvector enabled.
  The Node tests also cover concurrent multi-statement transactions.

To reproduce the migration check, start the PGlite server above, then from an
environment with the API dependencies installed run this in `api/`:

```bash
APP_ENV=test SECRET_KEY=desktop-spike-test-secret \
INTERNAL_SECRET=desktop-spike-internal-secret \
DATABASE_URL=postgresql+psycopg2://postgres:postgres@127.0.0.1:55432/postgres \
PYTHONPATH=. python -c 'from database import init_db; init_db()'
```

This only verifies migrations and DB protocol operations; it does not yet
validate the API/AI request workload, upgrade of an existing PostgreSQL 16 data
set, or packaged sidecar behavior. Those remain required production gates. If
PostgreSQL 19 compatibility or the serialized transaction workload is
unacceptable, package native PostgreSQL + pgvector sidecars instead.
