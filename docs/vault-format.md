<!--
SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Joidy Vault Format Specification

**Status:** current — v1 (#2496)
**Audience:** Joidy contributors, third-party tooling, agent/CLI consumers.

This document defines what makes a directory a *Joidy vault*. It is
descriptive, not aspirational: every rule below is enforced today by the
implementation cited in each section — primarily
`api/services/joidy_vault_writer.py` (writes),
`worker/watchers/vault_watcher.py` (import pipeline),
`api/services/vault_paths.py` (confinement boundary) and
`api/services/inbox_service.py` (managed inbox folder).

## 1. Definition

A **Joidy vault** is a directory tree containing UTF-8 Markdown files
(`*.md`). That is the entire definition — there are no required Joidy-only
files, no manifest, and no mandatory directory layout.

**Backward compatibility:** a Joidy vault *is* a valid Obsidian vault and
vice versa. Pointing Joidy at an existing Obsidian vault requires no
conversion, and removing Joidy leaves a plain Markdown vault behind. All
Joidy-specific semantics are additive markers inside ordinary `.md` files
(frontmatter keys and HTML comments), which Obsidian and every other
Markdown tool parse harmlessly.

The vault path is configured via `JOIDY_VAULT_PATH` (host path in `.env`,
deprecated alias `OBSIDIAN_VAULT_PATH`,
mounted inside the containers at `/vault`).

## 2. Traversal rules — what counts as a note candidate

The watcher (`worker/watchers/vault_watcher.py::_is_valid_vault_path`,
`initial_scan`) considers a file a *note candidate* iff:

- the filename ends in `.md` (case-sensitive — `NOTE.MD` is not a candidate);
- its resolved (symlink-expanded) path stays under the vault root;
- **no path segment is hidden** — any directory or filename starting with
  `.` is ignored at any depth. This covers `.obsidian/`, `.git/`,
  `.trash/`, plugin internals and dotfiles (#2303). Deleting a note in
  Obsidian moves it to `.trash/`, so ignoring dot-dirs is also what keeps
  deletes from re-importing as duplicates;
- it is a regular file, not a symlink or a special file (FIFO, socket…);
- its size does not exceed `max_note_file_size` (default 5 MiB,
  `worker/config.py`) — oversized files are skipped with a warning.

Files are read as UTF-8 (`errors="replace"`). Non-`.md` files are never
imported (see §8 for attachments). Directory symlinks are never traversed.

The same hidden-segment denylist governs the folders API
(`api/routers/folders.py::_is_hidden_or_internal`) and all vault writes:
no Joidy code path may read or write under a dot-dir.

## 3. Frontmatter conventions

Joidy reads and writes a **flat, line-oriented frontmatter block**: a `---`
fence on the first line, `key: value` lines, closing `---`. The parser is a
naive per-line `key.partition(":")` split — *not* a full YAML engine —
so conforming writers must keep values single-line scalars
(`api/services/joidy_vault_writer.py::_split_frontmatter`).

Reserved keys:

| Key | Meaning |
|-----|---------|
| `joidy_generated: true` | Machine-owned file. The watcher **never imports** it (`_is_generated_file`); Joidy regenerates it wholesale inside managed sections (see §4). Written by the daily-note, skills and learning-notes writers. |
| `joidy_managed: true` | Joidy-managed **but user-editable** file. Imported and synced like any note — **except** inside the objectives folder (Goal-owned, excluded from the notes domain entirely via `is_objectives_vault_path`) and when combined with `joidy_generated` (learning notes, see below), where the generated marker wins and the file is never imported. |
| `joidy_generated` **+** `joidy_managed` | **Learning-path notes** carry both markers (#2717): `joidy_generated` keeps the watcher from importing them as notes (no note-count/XP inflation), `joidy_managed` documents that the user may edit outside the managed sections — Joidy owns the sections, the user owns the rest. |
| `goal_id` | Integer primary key of the goal a `joidy_managed` file represents; required by `/vault/restore-goals`. |
| `concept_id` | Integer primary key of the learning-path concept a managed learning note belongs to (#2717). |
| `path` / `path_id` | Learning-path slug / id of a learning note or per-path `_index.md` (#2717). |
| `state` / `progress_pct` | State snapshot (`locked`/`available`/`mastered`) and checklist percentage on learning notes; regenerated on every sync. |
| `title` | Optional display title; the importer prefers it over the filename-derived title. |
| `date` | ISO date (`YYYY-MM-DD`) on generated daily notes; independent of the configurable filename pattern. |
| `tags` | Comma-separated list, optionally bracketed (`tags: [a, b]` or `tags: a, b`); merged with inline `#tags` on import. |

Everything else is domain data. Goal files additionally carry `temporality`,
`context`, `measurement_type`, `target_value`, `current_value`, `state`,
`fail_config`, `fail_emoji`, `color`, `theme`, `note_id`, `tag_id`,
`parent_id`, `max_assignment_days`, `is_completed`, `completed_at`. Unknown
keys are preserved verbatim across regenerations — Joidy only rewrites the
keys it owns (plus `joidy_generated`, `joidy_managed`, `date`).

Frontmatter is **untrusted input**: FK references (`note_id`, `tag_id`,
`parent_id`) are re-validated against existing rows on restore, enum values
normalize both `DAILY` and legacy `GoalTemporality.DAILY` spellings, and
keys/values that would break the line-oriented format are sanitized on
write (#1332).

## 4. Managed sections

Generated documents delimit Joidy-owned regions with HTML comments:

```markdown
<!-- joidy:begin id=<section-id> -->
…machine-owned content…
<!-- joidy:end -->
```

- `section-id` matches `[a-z0-9_-]+`. Current producers emit `plan`,
  `progress`, `activity`, `result` (daily notes), `skills` (skill tree),
  `overview`, `checklist`, `progress` (learning concept notes) and
  `concepts` (learning-path `_index.md`).
- Only the content *between* the markers is machine-owned. On
  regeneration, user text outside the markers is carried forward verbatim,
  unknown frontmatter keys are preserved, and edits *inside* the markers
  are overwritten by design
  (`_render_generated_document` / `_extract_user_chunks`).
- A generated write never clobbers a user file: if the target exists
  without a `joidy_generated`/`joidy_managed` marker it is skipped with a
  warning (collision-safe `_write_generated_note`).
- Writes are atomic (`mkstemp` + `os.replace`), so readers never observe a
  partially written note.
- Sections in a file *without* a managed marker are inert but anomalous —
  `vault doctor` flags them (`unmarked_managed_sections`).

## 5. Managed folders

Joidy writes **only inside its configured managed folders** (#1811). Five
exist today; every name is a vault-relative path and independently
configurable:

| Folder | Purpose | Setting (store) | Default |
|--------|---------|-----------------|---------|
| Inbox | Quick captures surface in the unified inbox | `vault_inbox_folder` (`system_config` DB key, runtime-editable via `POST /config`) | `0 - Inbox` |
| Objectives | `joidy_managed` goal files | `VAULT_OBJECTIVES_FOLDER` (.env) | `Objetivos` |
| Daily | `joidy_generated` daily notes | `DAILY_NOTES_FOLDER` (.env) | `Diario` |
| Skills | `joidy_generated` skill overview | `VAULT_SKILLS_FOLDER` (.env) | `Habilidades` |
| Learning | `joidy_generated`+`joidy_managed` learning-path concept notes + `_index.md` (#2717) | `vault_learn_folder` (`system_config` DB key, runtime-editable via `POST /config`) | `Aprendizaje` |

Folder-name validation (`validate_managed_folder` /
`_validate_rel_folder`, mirrored by the frontend `isValidFolderPath`):

- vault-relative only — no leading `/` or `~`, no `C:\`-style absolute;
- every segment non-empty, not `.`/`..`, not hidden (no leading `.`),
  ≤ 255 chars, free of `\/:*?"<>|`;
- an invalid configured value **falls back to the default** with a logged
  warning — it never reaches the filesystem (#2481).

Folders are created on demand (`mkdir -p`, `exist_ok`) and never emptied or
deleted by Joidy. Renaming the inbox folder renames it on disk and rewrites
stored `source_path` values first so notes keep id/XP/history; when the new
name already exists it is *adopted* — never merged (#1811).

Filenames produced by Joidy:

- goals: `<objectives>/<goal_id>_<slug(title)>.md`
- daily notes: `<daily>/<strftime-preset>.md` — the preset comes from
  `daily_notes_date_format` (`YYYY-MM-DD` default; one of
  `YYYY-MM-DD`, `DD-MM-YYYY`, `MM-DD-YYYY`, `DD/MM/YYYY`, `YYYYMMDD` —
  never raw strftime input, #2482)
- skills overview: `<skills>/skills.md`
- inbox captures: `<inbox>/<slug(title)>[-N].md`
- learning notes: `<learn>/<path-slug>/<ancestor-slugs>/<concept-slug>.md`
  — the `<ancestor-slugs>` chain is derived from the concept's
  *primary parent* (its prerequisite with the lowest `sort_order`, then
  lowest id): a concept's folder is its primary parent's folder plus one
  level, and root concepts (no prerequisites) sit at the path root
  (#2717). The chain is re-derived on every sync, so an edge change or a
  `vault_learn_folder` rename relocates the file (user edits travel with
  it — the user never renames anything by hand)
- learning index: `<learn>/<path-slug>/_index.md` — per-path concept
  index regenerated on every progress mutation

## 6. `source_path` domain

Note rows store `source_path` as `{JOIDY_VAULT_PATH}/<vault-relative>`
in the *container* domain — canonically `/vault/<rel>` (#1099). The frontend
file tree assumes that domain. `normalize_source_path`
(`api/services/vault_paths.py`) rewrites host-domain paths (the raw `.env`
value, e.g. `/home/user/ObsidianVault/x.md`) onto the container domain, and
`resolve_confined_source_path` is the single confinement boundary every
vault read/write crosses: realpath + `commonpath`, hidden-segment and
traversal rejection, `.md` enforcement for file targets.

Goal rows store the **vault-relative** path (`Objetivos/1_read.md`,
`goal_file_source_path`). Learning progress rows store the same
vault-relative domain in `concept_progress.note_path`
(`Aprendizaje/<path>/<concept>.md`, #2717).

## 7. Read vs. write ownership

| Area | Joidy reads | Joidy writes |
|------|-------------|--------------|
| Any non-hidden `*.md` | ✅ imported/synced (except `joidy_generated` and the objectives folder) | ❌ never |
| `joidy_managed` files (goals, objectives folder) | ⚠️ Goal-domain only — never imported as notes | ✅ full-file rewrite on goal changes |
| `joidy_generated` files (daily, skills) | ⚠️ watched but never imported | ✅ regenerated inside section markers only |
| `joidy_generated`+`joidy_managed` files (learning notes) | ⚠️ watched but never imported | ✅ regenerated inside section markers on progress mutations |
| Dot-dirs (`.obsidian`, `.git`, `.trash`, …) | ❌ | ❌ (exception: git sync writes `.git/` internals and vault-root `.gitignore`, #768) |
| Managed folders themselves | — | create-only; never emptied/deleted |

## 8. Links and attachments

- **WikiLinks** — `[[Title]]` and `[[Title|Alias]]` are extracted on note
  write (`_extract_wikilink_titles`, `api/services/note_service.py`) into
  `note_links`, matching targets **by note title, case-insensitively**
  (not by path); capped at 500 distinct targets per note. Backlinks are
  served at `GET /notes/{id}/backlinks`.
- **Standard Markdown links** — stored as opaque text; not resolved.
- **Inline tags** — `#tag` anywhere in content is indexed alongside
  frontmatter `tags`.
- **Attachments (PROVISIONAL, pending #2495)** — non-Markdown files
  (images, PDFs…) are currently ignored: not imported, not managed, not
  indexed. Until the attachments issue lands, keep them anywhere outside
  dot-dirs and reference them with ordinary relative Markdown links; Joidy
  will never touch them. Any future convention must remain
  Obsidian-compatible.

## 9. Git sync internals

With `GIT_SYNC_ENABLED`, the vault may be a git repository: the worker
creates/commits inside `.git/` (invisible to the import pipeline per §2)
and manages the vault-root `.gitignore`. The seeded ignore list covers
`.obsidian/workspace*`, `.trash/`, `_joidy/` (legacy, #1821) and
`.DS_Store` (`worker/services/git_service.py::DEFAULT_GITIGNORE`).

## 10. No manifest

A Joidy vault carries **no `.joidy/` manifest, no `_joidy/` dir, no config
file** — the #1821 decision to drop `_joidy/` stands. All configuration
lives in `.env` and the `system_config` table. If a concrete manifest need
emerges (e.g. multi-vault provisioning), revisit in a dedicated issue; do
not smuggle one in.

## 11. Conformance — `vault doctor`

`GET /vault/doctor` (API) and `joidy vault doctor` (CLI, same payload)
validate a directory against this spec, read-only. Report shape:

```json
{
  "status": "ok | warn | no_vault",
  "vault_path": "/vault",
  "folders": [{"name": "inbox", "setting": "...", "configured": "...|null",
               "resolved": "0 - Inbox", "valid": true, "exists": true}],
  "files": {"markdown_total": 0, "watcher_importable": 0,
            "skipped_hidden": 0, "skipped_symlink": 0,
            "skipped_non_regular": 0, "skipped_oversized": 0,
            "skipped_generated": 0, "managed": 0, "unreadable": 0},
  "issues": [{"severity": "warn", "code": "...", "path": "...", "detail": "..."}],
  "issue_count": 0,
  "issues_truncated": false
}
```

Issue codes:

| Code | Meaning |
|------|---------|
| `invalid_folder_setting` | A configured folder name failed validation; the default is in effect. |
| `duplicate_managed_folder` | Two managed folders resolve to the same vault path. |
| `unmarked_managed_sections` | `joidy:begin/end` sections in a file with no `joidy_managed`/`joidy_generated` marker. |
| `unbalanced_managed_sections` | `joidy:begin`/`joidy:end` marker counts differ. |
| `generated_without_sections` | `joidy_generated` file with no managed sections. |
| `marker_outside_managed_folder` | A `joidy_managed`/`joidy_generated` file outside every resolved managed folder — Joidy never writes there, so the marker is orphaned. |

`status` is `no_vault` when `JOIDY_VAULT_PATH` is unset or not a
directory, `warn` when `issue_count > 0`, else `ok`. The CLI exits 0 only
on `ok`.

## References

- Writers: `api/services/joidy_vault_writer.py`,
  `api/services/inbox_service.py`, `api/services/vault_doctor.py`,
  `api/services/learn_vault_service.py` (#2717)
- Watcher: `worker/watchers/vault_watcher.py`, `worker/config.py`
- API: `api/routers/vault.py`, `api/routers/folders.py`,
  `api/routers/vault_webhook.py` (external webhook)
- CLI: `cli/joidy_cli/commands/vault.py`
- Related issues: #1811 (managed folders), #1821 (`_joidy/` removal),
  #2303 (dot-dir ignore), #768 (git sync), #1099 (`source_path` domain),
  #1332 (frontmatter sanitization), #2495 (attachments, provisional),
  #2496 (this spec), #2717 (learning-path managed notes).
