# joidy — terminal client

Interactive terminal client and **agent-native interface** for the Joidy API
(Python + Typer). One binary, two operating modes:

- **Interactive** — bare `joidy` on a TTY opens a guided picker with colors,
  spinners, and prompts.
- **Script/agent** — every command accepts flags for all inputs, supports
  `--json` / `--output json|table|plain` / `--jq`, emits JSON by default when
  piped, writes structured JSON errors to stderr when in JSON mode, and never
  blocks on prompts when stdin/stdout is not a TTY. `joidy commands --json`
  (or `joidy --commands-json`) dynamically introspects the live command tree —
  the CLI equivalent of MCP tool discovery.

## Install

```bash
# from the repo (editable)
pipx install ./cli

# from GitHub once merged
pipx install 'git+https://github.com/Axel-DaMage/joidy#subdirectory=cli'

joidy --version
joidy --help
```

> The Python `joidy` entry point coexists with the bash stack CLI
> (`scripts/joidy.sh`): whichever comes first on `PATH` wins for `joidy`,
> and the lifecycle commands `up/update/down/restart/sleep/wake/status/logs/
> pull/backup/restore/idle/doctor` forward to `scripts/joidy.sh`, so no
> functionality is lost either way.

## Auth

```bash
joidy auth login                              # prompts for the API password
printf 'pw' | joidy auth login --password -   # non-interactive
joidy auth status                             # API URL, token source, reachability
joidy auth token                              # print active bearer token (exit 3 if none)
joidy auth refresh                            # rotate the stored refresh token, store the new pair
joidy auth logout                             # revoke the server session, then clear local tokens
joidy auth passwd --current-password - --new-password -   # change your password (two stdin lines)
joidy auth sessions                           # list your login sessions (token families)
joidy auth sessions revoke <family-id> --yes  # revoke one session, rotated tokens included
```

Login stores both the access token and the refresh token in
`~/.config/joidy/config.toml` (mode `0600`). `auth refresh` exchanges the
stored refresh token for a rotated pair (exit `3` when none is stored) and
`auth logout` revokes the server-side session — best-effort, so an
unreachable API never blocks local logout — before clearing the file.
Environment variables override the file — this is how agents target any
instance:

```bash
export JOIDY_API_URL=http://localhost:8000   # or a remote instance
export JOIDY_TOKEN=<jwt>
```

## Command groups

| Group | Commands |
|-------|----------|
| `auth` | `login`, `status`, `token`, `refresh`, `logout`, `passwd`, `sessions` (`ls`/`revoke`) |
| `users` | `ls` (`list`), `new` (`create`), `me`, `edit` (`update`, `<id>` or `--me`), `rm` (`delete`), `revoke-sessions` |
| `notes` | `ls` (`list`), `get`, `new` (`create`), `edit`, `rm` (`delete`, or `--path`), `search`, `backlinks`, `similar`, `collaborators`, `shares`, `share`, `share-update`, `unshare`, `rebuild-derived`, `bulk-delete`, `bulk-tag`, `bulk-untag`, `accept-tag`, `source-paths`, `embeddings` (`retry-failed`/`dead-letters`/`reset`/`purge`) |
| `goals` | `ls` (`list`), `get`, `new` (`create`), `edit`, `done` (`complete`), `fail`, `pause`, `resume`, `streak`, `queue`, `checkin` (`check-in`), `uncheckin`, `day-checks`, `rm` (`delete`), `sort`, `resolve-removal`, `review` (`status`/`settings`/`decision`/`complete`), `content` (`get`/`set`) |
| `streaks` | `ls` (`list`), `get`, `new` (`create`), `edit`, `checkin` (`check-in`), `uncheckin`, `freeze`, `fail`, `history`, `stats`, `categories`, `rm` (`delete`) |
| `tags` | `ls` (`list`), `new` (`create`), `set-parent`, `tree`, `graph` |
| `skills` | `ls` (`list`), `tree`, `sync` |
| `learn` | `paths` (`ls`/`create`/`edit`/`rm`), `show <path>`, `tree <path>`, `graph [path]`, `next`, `open <concept>`, `items <concept>`, `check <concept> <index>`, `done` (`master`), `reset`, `forget`, `concepts` (`add`/`edit`/`rm`), `requires` (`add`) — Learning Paths surface; `<concept>`/`<path>` accept a slug or numeric id, `--path` scopes slug lookups |
| `ai` | `chat`, `history`, `clear-history`, `classify`, `cluster`, `daily-recap`, `usage` (`status`) |
| `agent` | `chat` (`--session-id`), `tools`, `settings` (`--enable`/`--disable`/`--auto-confirm`/`--no-auto-confirm`), `actions` (`--status`, `--limit`), `confirm <id>...`, `reject <id>` — the `/agent-tools` tool-calling surface (pending write approvals) |
| `config` | `list` (`ls`), `get`, `set`, `keys`, `gamification` (pass `--user` for `/user-settings`), `setup-status`, `setup` |
| `sync` | `status`, `conflicts`, `resolve`, `trigger` |
| `gamification` | `status` (`stats`), `xp`, `history`, `ping`, `pomodoro`, `freeze`, `achievements`, `unlock` |
| `integrations` | `list` (`ls`), `status [provider]`, `connect <provider>`, `disconnect <provider>` + data-plane sub-groups: `gmail` (accounts, account-edit, account-rm, labels, ls, get, send, attachment, archive, trash, untrash, mark-read, mark-unread, star, unstar, watch start/status/stop, history), `github` (user, repos, repo, orgs, org, org-repos, branches, issues, pulls, activity, repo-issues, issue, issue-new, issue-edit, issue-close, comments, comment, repo-pulls, commits, track, tracked, untrack, items, link-goal, unlink-goal, events, sync, init-repo, oauth-poll, scopes), `contacts` (groups, ls, get, new, edit, rm), `strava` (activities, activity, streams, athlete, stats, routes, sync), `spotify` (now, recent, top-artists, top-tracks, playlists, playlist, play, pause, next, previous) |
| `vault` | `status`, `link`, `unlink`, `pull`, `push`, `commit`, `init-repo`, `conditions` (`get`/`set`/`reset`), `gitignore` (`get`/`set`), `write-daily`, `write-objectives`, `write-skills`, `restore-goals`, `provision` |
| `inbox` | `ls` (`list`), `triage` |
| `ritual` | `today`, `shortlist`, `step`, `complete`, `plan`, `skip`, `close` |
| `focus` | `ls` (`list`), `start`, `event`, `finish`, `stats`, `rules` |
| `calendar` | `ls` (`list`), `queue`, `new` (`create`), `edit`, `done`, `rm` (`delete`), `metrics` |
| `planning` | `get`, `set` |
| `mood` | `today`, `log` (`set`), `history`, `stats` |
| `folders` | `ls` (`list`), `new` (`create`), `mv` (`rename`), `rm` (`delete`) |
| `upload` | `image <file>`, `file <file>` (`--target uploads\|vault`, default `vault` → vault attachments dir) |
| `push` | `vapid-key`, `subscribe` (`--endpoint/--p256dh/--auth` or `--file` with PushSubscription JSON), `unsubscribe`, `test --title --body` |
| `metrics` | Prometheus exposition (`--output plain` for raw text; JSON mode wraps it as a string) |
| `analytics` | `dashboard`, `overview`, `usage`, `stats`, `activity` |
| `export` | `notes` (`--format markdown\|html\|zip`) |
| `share-tunnel` | `status` (share-only public ingress state: enabled flag, live `*.trycloudflare.com` URL, active — #2572) |
| `system` / top-level | `up`, `update`, `down`, `restart`, `sleep`, `wake`, `status`, `logs`, `pull`, `backup`, `restore`, `idle`, `doctor` + `system power` (`status`, `sleep`, `wake`, `shutdown` — the `/system/power` API, distinct from the `sleep`/`wake` stack passthroughs) |
| meta | `commands`, `completion <bash\|zsh\|fish>`, `--commands-json` |

## Examples

### Humans

```bash
joidy                              # interactive picker
joidy notes ls
joidy notes search "spaced repetition"
joidy notes new --title "Idea" --content "try X" --tag ideas
joidy goals new --title "Read 30m" --temporality DAILY --target 30
joidy goals ls --state ACTIVE      # ACTIVE = current period instances
joidy goals done 12                # completes the current period instance
joidy streaks checkin 3 --mood 4
joidy gamification status
```

### Agents / scripts

```bash
# discovery — dynamically introspected JSON schema, no scraping needed
joidy --commands-json | jq '.commands[].command'
joidy commands --json | jq '.commands[].path'

# capture a note from a file (content "-" = stdin)
cat daily.md | joidy notes new --title "Daily" --content - --json

# output modes: json, table, or plain (tab-separated)
joidy goals ls --output plain
joidy goals ls --output table --no-color

# client-side field selection (JMESPath, like `gh --jq`/`aws --query`)
joidy goals ls --json --jq '[?state==`ACTIVE`].id'
joidy streaks ls --jq '[].{id: id, name: name, streak: current_streak}'

# fully non-interactive mutation
joidy notes rm 7 --yes

# completion (dynamically generated from the command tree)
joidy completion bash > ~/.local/share/bash-completion/completions/joidy
```

## Conventions (stable contract)

- **Output**: `--json` (shorthand for `--output json`) on every command; JSON
  is also the default whenever stdout is not a TTY. `--output table` renders a
  terminal-width-aware table; `--output plain` emits tab-separated lines.
  `--jq <expr>` applies a JMESPath filter. `--no-color` and `NO_COLOR` disable
  ANSI colors.
- **Prompts**: skipped when non-interactive; required values error out with
  exit `2` instead of blocking. Destructive ops (`rm`, `unlink`, `disconnect`,
  `clear-history`) require `--yes` when stdin is not a TTY.
- **Errors**: written to stderr only so stdout stays parseable. When `--json`,
  `--output json`, or `--jq` is active, stderr emits a structured JSON object:
  `{"error": {"code": "...", "exit_code": N, "message": "...", "hint": "..."}}`.
- **Exit codes**:

  | code | meaning |
  |------|---------|
  | 0 | success |
  | 1 | generic error |
  | 2 | usage error (bad args, API 400/422) |
  | 3 | authentication required or rejected (401/403) |
  | 4 | resource not found (404) |
  | 5 | server error or API unreachable |

- **Temporality goals**: each DAILY/WEEKLY/MONTHLY/ANNUAL goal row *is* a
  period instance — `goals done <id>` completes the current one; the API
  spawns the next instance for ROLLOVER/SNOWBALL goals.

## Stack management

`joidy up|update|down|restart|sleep|wake|status|logs|pull|backup|restore|idle|doctor`
(also under `joidy system`) forwards to `scripts/joidy.sh`, resolved via
`$JOIDY_STACK_CLI`, `$JOIDY_DIR`, `~/.config/joidy/path`, `/etc/joidy/path`,
`/usr/share/joidy`, or a shell `joidy` on `PATH`. `joidy status --json` (or
piped) emits `docker compose ps` as a JSON array.

Global flags are mapped to stack equivalents, never forwarded verbatim:

- `--json` / `--output json` works on commands with a JSON envelope —
  `status` (JSON array) and `doctor` (object with a `checks` array). On every
  other stack command it fails with exit `2` rather than being silently
  ignored.
- `--no-color` exports `NO_COLOR=1` for the delegated process; `joidy.sh`
  also suppresses ANSI on its own whenever stdout is not a TTY or `NO_COLOR`
  is set.
- `--yes` / `-y` exports `JOIDY_YES=1`, auto-accepting the `up`/`restart`
  image-pull prompt and the `restore` overwrite guard (same as `--force`).
- `--jq`, `--api-url`, `--token`, and `--output table|plain` have no stack
  equivalent and fail with exit `2`. Usage errors from `joidy.sh` itself
  (unknown commands/options, unexpected arguments) also exit `2`.

## Development

```bash
pipx install --editable './cli[test]'     # or: pip install -e './cli[test]'
pytest cli/tests -v                       # unit tests (httpx.MockTransport)
JOIDY_SMOKE_API_URL=http://localhost:8000 JOIDY_SMOKE_PASSWORD=<pw> \
    pytest cli/tests/test_smoke.py -v     # live smoke test
```
