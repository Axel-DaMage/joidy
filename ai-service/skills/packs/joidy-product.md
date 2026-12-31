---
pack: joidy-product
version: 1
release: 2.5.1
description: Joidy product surface — services and ports, app routes, settings sections, CLI surface and agent flags, auth model, conventions an agent must respect.
sources: AGENTS.md, docs/architecture.md, docs/api.md, cli/joidy_cli/main.py, cli/joidy_cli/options.py, scripts/joidy.sh, frontend/src/routes/settings/+page.svelte, frontend/src/lib/components/SettingsPanel.svelte
claims: INTERNAL_SECRET, INTERNAL_API_TOKEN, get_current_user, get_current_user_or_internal, DynamicIcon, liquidGlass, joidy-dev-mode, focusTrap, POWER_MANAGEMENT_ENABLED, BIND_ADDR
---
<!--
SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Skill pack: joidy-product

The user-facing and operator-facing surface of Joidy — what exists, where
it lives, and the conventions an agent must respect when acting on it.

## 1. Services and ports

| Service | Dir | Stack | Port |
|---------|-----|-------|------|
| frontend | `frontend/` | SvelteKit + Vite + TS | 3000 |
| api | `api/` | FastAPI (Python 3.12) | 8000 |
| ai-service | `ai-service/` | FastAPI + 6 AI providers | 8002 (internal only) |
| worker | `worker/` | Python asyncio | 8001 (internal only) |
| yjs | `yjs/` | Node + Yjs WebSocket (collab) | 8003 |

DB: PostgreSQL 16 + pgvector (`postgres` container). ai-service and worker
have **no host port** (#1277) — reachable only on the internal compose
network; api→ai-service calls authenticate with `X-Internal-Secret`
(`INTERNAL_SECRET` env). Published ports bind to `BIND_ADDR` (default
`127.0.0.1`).

## 2. App surfaces (frontend routes)

`frontend/src/routes/`: `notes`, `goals`, `graph`, `skills`, `streaks`,
`today`, `analytics`, `calendar`, `focus`, `timers`, `gmail`, `spotify`,
`strava`, `contactos`, `ai` (chat, dev-gated), `offline`, `settings`,
`shared` (collab). Pages under development show "En Construcción" unless
Dev Mode is on (localStorage `joidy-dev-mode`, toggled in Settings).

## 3. Settings sections

`SettingsPanel.svelte` section ids (deep-linkable as `/settings#<id>`):
`appearance`, `advanced`, `editor`, `vault`, `git-sync`, `integrations`,
`session`, `services`, `developer`; gated: `ai` (devOnly), `app`
(installOnly), `desktop` (desktopOnly).

## 4. CLI surface

Two CLI layers, both agent-friendly:

- **`joidy` (Typer app, `cli/joidy_cli/`)** — machine-first: JSON on stdout
  by default when piped, structured errors on stderr. Global flags:
  `--json`, `--output json|table|plain`, `--jq <jmespath>`, `--yes`
  (skip confirmations), `--commands-json` (full command manifest).
  Command groups: `auth notes goals streaks tags skills ai config sync
  gamification integrations vault inbox ritual focus calendar planning
  mood folders upload analytics export import system`.
- **`joidy` stack script (`scripts/joidy.sh`)** — manages the Docker
  stack: `up update down sleep wake restart status pull logs idle backup
  restore doctor`. `joidy doctor` checks the local install health;
  `joidy backup`/`restore` wrap `pg_dump`/`pg_restore`.

API parity rule (#1825): every new user-facing capability must be
reachable from the CLI too.

## 5. Auth model (what an agent can use)

- User endpoints: `Authorization: Bearer <JWT>` (`get_current_user`).
- Internal endpoints: `Bearer <INTERNAL_API_TOKEN>`
  (`get_current_user_or_internal` — e.g. `/agent/docs`, vault writes from
  the worker). ai-service↔api agent traffic should use this credential.
- `/ws` authenticates via the `bearer` WebSocket subprotocol (#1285).
- ai-service itself trusts only `X-Internal-Secret` on the compose network.

## 6. Conventions an agent must respect

- **Icons**: always import from `$lib/icons` (pack-reactive wrappers),
  never `lucide-svelte` directly; dynamic names via `<DynamicIcon>`.
- **Panels**: `border: 1px solid var(--border); border-radius: var(--r)`
  on `var(--surface)` — enforced by eslint rules.
- **Motion**: use `lib/utils/motion.ts` transitions/CSS utilities;
  entrances only, respect reduced-motion (automatic).
- **i18n**: en/es locale key parity is CI-enforced.
- **Language**: product copy is bilingual (ES-first content);
  code/PRs/issues in English.
- **Vault writes**: only inside managed folders, only through the vault
  writers — see `obsidian-vault` pack.
- **Gamification**: never fabricate XP — all awards flow through
  `process_event()` (see `joidy-domain` pack).
- **`POWER_MANAGEMENT_ENABLED`** gates `/system/power` routes; the stack
  script `sleep`/`wake`/`idle` mirrors them.

## 7. Key endpoints map

| Area | Prefix |
|------|--------|
| Notes CRUD/search/backlinks | `/notes` |
| Goals/objectives | `/goals` |
| Personal streaks | `/personal-streaks` |
| Gamification (XP, streak, freeze) | `/gamification` |
| Daily ritual | `/ritual` |
| Vault ops + doctor + git sync | `/vault` |
| Folders tree | `/folders` |
| Inbox triage | `/inbox` |
| Skills tree | `/skills` |
| Tags | `/tags` |
| Config (system_config, env) | `/config` |
| Agent docs (this corpus) | `/agent/docs` |
| AI chat/status | `/ai` |
| Integrations | `/integrations/*` |
| Vault change webhook (Obsidian) | `/webhook/vault` |
| System/power (opt-in) | `/system` |

Full generated index: `docs/api.md` (`make api-docs`, #1999).
