<!--
SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# `api/agent_docs/` — GENERATED bundle. Do not edit.

Everything here except this README is produced by:

```bash
python3 scripts/check_agent_skills.py --update
```

from the canonical sources (`ai-service/skills/packs/*.md`, `docs/**/*.md`,
`AGENTS.md`). The docs-check CI job runs the same script without `--update`
and fails if this directory drifts from the sources — so always edit the
sources, then regenerate.

Served at runtime by `api/routers/agent_docs.py` (`GET /agent/docs`,
`GET /agent/docs/{id}`, `GET /agent/skills`). See `docs/agent-skills.md`.
