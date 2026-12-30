---
pack: obsidian-vault
version: 1
release: 2.5.1
description: Joidy/Obsidian vault conventions — note candidates, frontmatter, managed sections and folders, write-path confinement, wikilinks, vault doctor.
sources: docs/vault-format.md, api/services/joidy_vault_writer.py, api/services/vault_paths.py, api/services/vault_provision.py, worker/watchers/vault_watcher.py, api/routers/vault.py, api/routers/folders.py
claims: JOIDY_VAULT_PATH, VAULT_OBJECTIVES_FOLDER, DAILY_NOTES_FOLDER, VAULT_SKILLS_FOLDER, vault_inbox_folder, joidy_generated, joidy_managed, resolve_confined_source_path, open_confined_vault_file, normalize_source_path, validate_managed_folder, write_goal_file, write_daily, restore_goals_from_vault
---
<!--
SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Skill pack: obsidian-vault

How Joidy reads and writes the Obsidian vault. Normative reference:
`docs/vault-format.md` (v1, #2496). An agent writing vault files MUST honor
every rule below — the same rules are enforced by the writers and by
`vault doctor`.

## 1. What a Joidy vault is

- A directory tree of UTF-8 `*.md` files. No manifest, no required layout —
  a Joidy vault **is** a valid Obsidian vault and vice versa.
- Vault root comes from `JOIDY_VAULT_PATH` (host path in `.env`, deprecated
  alias `OBSIDIAN_VAULT_PATH`); inside
  containers it is mounted at `/vault`. Since #2491 it is optional: unset →
  `joidy up` provisions `$JOIDY_DATA_DIR/vault` and the API seeds a managed
  skeleton on first boot (`api/services/vault_provision.py`,
  `POST /vault/provision`).

## 2. Traversal rules — what counts as a note

The watcher (`worker/watchers/vault_watcher.py`) imports a file iff:

- filename ends in `.md` (case-sensitive);
- realpath stays under the vault root;
- **no path segment is hidden** — anything starting with `.` (`.obsidian/`,
  `.git/`, `.trash/`, dotfiles) is ignored at any depth, which is also what
  keeps Obsidian deletes from re-importing as duplicates;
- regular file, not a symlink/special file;
- size ≤ `max_note_file_size` (default 5 MiB).

Files are read UTF-8 `errors="replace"`. Non-`.md` files are never imported.
The same hidden-segment denylist governs the folders API and **all** vault
writes.

## 3. Frontmatter conventions

- Flat, line-oriented block: `---` fence on line 1, `key: value` lines,
  closing `---`. The parser is a naive per-line `key.partition(":")` split —
  NOT full YAML. Keep every value a single-line scalar.
- Reserved keys:

  | Key | Meaning |
  |-----|---------|
  | `joidy_generated: true` | Machine-owned file. The watcher never imports it; Joidy regenerates it wholesale inside managed sections. Daily notes + skills overview are producers. |
  | `joidy_managed: true` | Joidy-managed **but user-editable** (goal files). Imported and two-way synced. |
  | `goal_id` | Integer PK a `joidy_managed` file represents; required by `POST /vault/restore-goals`. |
  | `title` | Display title preferred over filename on import. |
  | `date` | ISO `YYYY-MM-DD` on generated daily notes. |
  | `tags` | Comma-separated, optionally bracketed; merged with inline `#tags`. |

- Goal files additionally carry `temporality`, `context`,
  `measurement_type`, `target_value`, `current_value`, `state`,
  `fail_config`, `fail_emoji`, `color`, `theme`, `note_id`, `tag_id`,
  `parent_id`, `max_assignment_days`, `is_completed`, `completed_at`.
- Unknown keys are preserved verbatim across regenerations — Joidy rewrites
  only keys it owns.
- Frontmatter is untrusted input: FK refs are re-validated on restore, enum
  values accept `DAILY` and legacy `GoalTemporality.DAILY` spellings, and
  keys/values are sanitized on write (#1332).

## 4. Managed sections

Generated files delimit machine-owned regions:

```markdown
<!-- joidy:begin id=<section-id> -->
…machine-owned content…
<!-- joidy:end -->
```

- `section-id` matches `[a-z0-9_-]+`; current ids: `plan`, `progress`,
  `activity`, `result` (daily notes), `skills` (skill tree overview).
- Only content *between* markers is machine-owned. On regeneration user
  text outside markers is carried forward verbatim; edits inside are
  overwritten by design.
- A generated write never clobbers a user file: targets without a
  `joidy_generated`/`joidy_managed` marker are skipped with a warning.
- Writes are atomic (`mkstemp` + `os.replace`).

## 5. Managed folders — the only places Joidy writes

Joidy writes **only inside its configured managed folders** (#1811). Four
exist, each vault-relative and independently configurable:

| Folder | Purpose | Setting | Default |
|--------|---------|---------|---------|
| Inbox | Quick captures → unified inbox | `vault_inbox_folder` (`system_config`, runtime via `POST /config`) | `0 - Inbox` |
| Objectives | `joidy_managed` goal files | `VAULT_OBJECTIVES_FOLDER` (.env) | `Objetivos` |
| Daily | `joidy_generated` daily notes | `DAILY_NOTES_FOLDER` (.env) | `Diario` |
| Skills | `joidy_generated` skill overview | `VAULT_SKILLS_FOLDER` (.env) | `Habilidades` |

- Validation (`validate_managed_folder`): vault-relative only; every
  segment non-empty, not `.`/`..`, not hidden, ≤255 chars, free of
  `\/:*?"<>|`. An invalid configured value **falls back to the default** —
  never reaches the filesystem (#2481).
- Folders are created on demand and never emptied/deleted. Renaming the
  inbox renames on disk and rewrites stored `source_path` first.
- Filenames: goals `<objectives>/<goal_id>_<slug>.md`; daily notes
  `<daily>/<preset>.md` where the preset is `daily_notes_date_format`
  (one of `YYYY-MM-DD`, `DD-MM-YYYY`, `MM-DD-YYYY`, `DD/MM/YYYY`,
  `YYYYMMDD` — never raw strftime, #2482); skills `<skills>/skills.md`;
  inbox `<inbox>/<slug(title)>[-N].md`.

## 6. `source_path` domain and confinement

- `notes.source_path` canonically stores `{vault_root}/<rel>` in the
  **container** domain — `/vault/<rel>` (#1099). Goal rows store the
  vault-relative path.
- `normalize_source_path` rewrites host-domain paths onto the container
  domain; `resolve_confined_source_path` (`api/services/vault_paths.py`)
  is the single confinement boundary every vault read/write crosses:
  realpath + `commonpath`, hidden-segment and traversal rejection, `.md`
  enforcement.
- `open_confined_vault_file` closes the symlink TOCTOU window with
  `dir_fd` traversal + `O_NOFOLLOW` (#2148). Never `open()` a vault path
  directly in new code.

## 7. Read vs. write ownership

| Area | Joidy reads | Joidy writes |
|------|-------------|--------------|
| Any non-hidden `*.md` | ✅ imported/synced (except `joidy_generated`) | ❌ never |
| `joidy_managed` files | ✅ two-way sync | ✅ full-file rewrite on goal changes |
| `joidy_generated` files | ⚠️ watched, never imported | ✅ inside section markers only |
| Dot-dirs | ❌ | ❌ (exception: git sync writes `.git/` and vault-root `.gitignore`, #768) |
| Managed folders | — | create-only; never emptied/deleted |

An agent must never write user notes outside these rules: goal edits go
through the goals API / `write_goal_file`, generated content through the
vault writers (`POST /vault/write-daily`, `/write-objectives`,
`/write-skills`).

## 8. Links, tags, attachments

- **WikiLinks** `[[Title]]` / `[[Title|Alias]]` are extracted on note write
  into `note_links`, matched **by title, case-insensitive** (not by path);
  capped at 500 targets/note. Backlinks: `GET /notes/{id}/backlinks`.
- Standard Markdown links are opaque text — not resolved.
- Inline `#tag` is indexed like frontmatter `tags`.
- Attachments (non-`.md`) are vault-native but not imported as notes
  (#2495): keep them outside dot-dirs, reference with relative links.

## 9. Conformance — `vault doctor`

`GET /vault/doctor` / `joidy vault doctor` validate a directory read-only.
`status` is `ok | warn | no_vault`; issue codes include
`invalid_folder_setting`, `duplicate_managed_folder`,
`unmarked_managed_sections`, `unbalanced_managed_sections`,
`generated_without_sections`, `marker_outside_managed_folder`.

## 10. Writer entry points

`api/services/joidy_vault_writer.py`: `write_daily` (daily note),
`write_objectives`/`write_goal_file` (goal files),
`write_skills` (skill tree overview), `restore_goals_from_vault`
(`POST /vault/restore-goals`), `read_goal_file`/`update_goal_file`/
`delete_goal_file`, `slugify`, `get_objectives_dir`/`get_daily_dir`/
`get_skills_dir`. Managed inbox writes go through
`api/services/inbox_service.py`.
