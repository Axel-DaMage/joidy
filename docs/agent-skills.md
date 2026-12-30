<!--
SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Agent Skill Packs & Docs Corpus (#2550, epic #2548)

Persistent, always-on domain knowledge for the Joidy agent, plus on-demand
retrieval of the repository documentation — designed so the agent tool loop
(#2549) can wire it in with a single call.

## Components

| Piece | Location | Purpose |
|-------|----------|---------|
| Skill packs | `ai-service/skills/packs/*.md` | Canonical, versioned knowledge packs (in the ai-service image) |
| Loader/registry | `ai-service/skills/loader.py` | Parse, list, and render packs for prompt injection |
| Served corpus | `api/agent_docs/` (generated) | Packs + `docs/**/*.md` + `AGENTS.md` bundled into the api image |
| Retrieval endpoint | `api/routers/agent_docs.py` | `GET /agent/docs`, `GET /agent/docs/{id}`, `GET /agent/skills` |
| Drift gate | `scripts/check_agent_skills.py` | CI check: pack metadata, source refs, claims, path mentions, bundle sync |

## Pack format

One markdown file per pack, named after the pack (`<name>.md`), with a
line-oriented frontmatter block on line 1 — same convention as vault notes
(no YAML engine):

```markdown
---
pack: obsidian-vault
version: 1
release: 2.5.1
description: one-line summary
sources: docs/vault-format.md, api/services/joidy_vault_writer.py
claims: OBSIDIAN_VAULT_PATH, resolve_confined_source_path
---

# Skill pack: obsidian-vault
…
```

| Key | Meaning |
|-----|---------|
| `pack` | Unique name — must equal the filename stem (`[a-z0-9-]+`). |
| `version` | Integer ≥1; bump when the pack's content changes. |
| `release` | Semver stamp of the release the pack describes (e.g. `2.5.1`). |
| `description` | One-line summary for indexes/tooling. |
| `sources` | Comma-separated repo paths the pack is grounded in — the gate fails if any stops existing. |
| `claims` | Comma-separated identifiers the pack asserts exist in the codebase (settings keys, functions, env vars) — the gate fails if one disappears. |

Backticked repo paths inside the body (`api/...`, `docs/...`, `AGENTS.md`,
`docker-compose*.yml`, …) are also verified to exist — globs like
`docs/*.md` must match at least one file. Do not backtick invented paths;
use plain quotes or prose for hypothetical examples.

Initial packs:

- **obsidian-vault** — note candidates, frontmatter/managed sections,
  managed folders, write-path confinement, wikilinks, `vault doctor`.
- **joidy-domain** — goals/objectives state machine, XP economy, levels
  and plant, global + personal streaks, daily ritual, integrations.
- **joidy-product** — services/ports, app routes, settings sections, CLI
  surface and agent flags, auth model, conventions.

## Loader API (`ai-service/skills/loader.py`)

```python
from skills.loader import (
    list_packs,                  # -> [SkillPack], sorted by name
    get_pack,                    # (name) -> SkillPack, KeyError on unknown
    render_system_prompt_block,  # (names=None) -> <joidy_skills>…</joidy_skills>
    reload_packs,                # drop the parse cache (tests/hot-edit)
)
```

The module is stdlib-only and import-safe — importing it never touches the
network, the DB, or provider clients.

## Retrieval endpoint (`api/routers/agent_docs.py`)

Registered with `get_current_user_or_internal` — the agent reaches it with
`Authorization: Bearer <INTERNAL_API_TOKEN>` like the worker does.

- `GET /agent/docs` — manifest index (`id`, `kind`, `path`, `source`,
  `sha256`, `bytes`); `?kind=skill|doc|adr|root` filters.
- `GET /agent/docs/{id}` — one document as JSON (metadata + `content`).
  `?format=raw` returns `text/markdown` for prompt-injection call sites.
  The manifest is the allowlist — no arbitrary path ever reaches the
  filesystem. Ids are manifest-relative paths without the `.md` suffix
  (a trailing `.md` is also accepted):

  ```text
  GET /agent/docs/skills/obsidian-vault
  GET /agent/docs/docs/vault-format
  GET /agent/docs/adr/0003-jwt-authentication
  GET /agent/docs/AGENTS
  ```
- `GET /agent/skills` — skill packs only.

## Drift gate (`scripts/check_agent_skills.py`)

Runs inside the `docs-check` CI job (and `make docs-check` /
`scripts/lint.sh`). Pure stdlib — no Docker, no pip install.

```bash
python3 scripts/check_agent_skills.py            # verify (CI)
python3 scripts/check_agent_skills.py --update   # regenerate api/agent_docs/
```

Checks: pack frontmatter validity (via the canonical parser in
`ai-service/skills/loader.py`), `sources:` existence, `claims:` presence in
the codebase, backticked path mentions, and byte-identical bundle sync.

**Workflow**: edit `ai-service/skills/packs/*.md` (or `docs/`, `AGENTS.md`),
run `--update`, commit both. The gate fails if the bundle is stale, a source
path vanishes, or a claim stops existing — silent drift is not possible.

## Post-#2549 integration

The agent tool loop being built in #2549 owns `ai-service/clients/*`,
`ai-service/main.py` and the `/chat` prompt assembly — this subsystem does
not touch them. Two intended wiring points, both additive:

1. **Prompt injection**: `render_system_prompt_block()` returns a
   `<joidy_skills>` block of *trusted* system content — append it to the
   system prompt, never inside `<personal_context>`/`<retrieved_notes>`
   (explicitly untrusted user data in `clients/prompts.py`).
2. **Lazy retrieval**: expose `GET /agent/docs` as a tool so the agent
   fetches docs on demand instead of paying prompt cost up front.
