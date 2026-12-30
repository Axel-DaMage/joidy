<!--
SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# CI Pipeline Policy

How `.github/workflows/ci.yml` is structured and why. Written for #1464 —
the November 2026 outage where no `development` CI run completed for ~2
weeks (~119+ commits unverified).

## What was actually wrong (#1464 post-mortem)

Two separate problems were conflated as "every run gets cancelled":

1. **Superseded push runs** — fixed earlier by #1336: `cancel-in-progress`
   is now `true` only for `pull_request` events. Push runs on
   `main`/`development` **queue** instead of cancelling each other.
   Caveat to know when reading `gh run list`: GitHub keeps at most **one
   pending run per concurrency group**, so during a merge storm each new
   push cancels the *previously queued* run — those show as `cancelled`
   with short durations. That is expected and desirable: the latest
   commit is what gets verified.

2. **The Playwright job timed out** — the real killer. `workers: 1` in
   `playwright.config.ts` under `CI` ran ~230 tests across 15 spec files
   **serially** on one runner. The suite outgrew the job's
   `timeout-minutes: 30`; every push run's e2e leg died at ~30m30s and
   the run recorded `cancelled`. All other jobs finished in ~2 minutes.

## Current shape

| Job | Purpose | Typical |
|-----|---------|---------|
| `changes` | path gate — computes which areas the diff touches (#2010) | ~15 s |
| `api-lint` | compileall, ruff lint + format, pre-commit/requirements-dev/env-docs/postgres-image sync checks, quality baseline ratchet | ~1 min |
| `api-mypy` | mypy per service (api, ai-service, worker) | ~1 min |
| `api-tests` | alembic upgrade/downgrade round-trip, pytest + coverage (85% floor) on real Postgres/pgvector | ~2 min |
| `api-tests-populated-env` | full api suite re-run against a populated `.env` (hermeticity guard, #991) | ~2 min |
| `ai-service-test` | pytest + coverage (80% floor) | ~1 min |
| `worker-test` | `coverage run -m unittest discover` (60% floor) | ~1 min |
| `frontend-check` | icon-set freshness, i18n hygiene, `npm run check`, eslint, production build, vitest + coverage floor | ~2 min |
| `cli-tests` | CLI unit tests | <1 min |
| `docker-build` | build 4 images, boot stack, API health + CLI live smoke test | ~1.5 min |
| `e2e-plan` | decide e2e scope + shard count | ~15 s |
| `e2e-images` | single build of the dev images, exported as a workflow artifact for every shard leg (#2136) | ~1-4 min |
| `frontend-e2e` | Playwright, sharded matrix, one bounded `--last-failed` retry | ~5-10 min wall |
| `security` | bandit, pip-audit ×3, npm audit, trivy | ~1 min |
| `sbom` | source SBOM + license policy preview | <1 min |
| `version-consistency` | `release_bump.sh --check` — every versioned file matches root `VERSION` | <15 s |
| `docs-check` | broken doc links/paths, `.env.example` coverage, locale key parity, schema-doc warnings | <15 s |

`frontend-e2e` (plus its `e2e-images` build) is the critical path;
everything else is under ~2.5 min.

## e2e sharding policy

- **`e2e-plan`** computes the diff for the event and emits `run`,
  `specs`, `shards` (JSON matrix array).
- **Push to `main`/`development`**: the **full suite** unless docs-only — post-merge
  verification stays complete — split across `SHARD_COUNT` (default 1)
  parallel legs via `npx playwright test --shard=n/M`. Each shard boots
  its **own** docker stack + Postgres, so tests remain serial per shard
  (`workers: 1`, matching the config's CI posture) and fully isolated.
- **Pull requests**: smoke + route-scoped specs on **one leg**
  (`src/routes/<dir>/` → `e2e/<dir>.spec.ts`, same mapping as #1255),
  unless shared frontend code changed (`src/lib`, root layout, `e2e/`,
  playwright config, package files) **or** the workflows/actions
  themselves changed (`.github/workflows/`, `.github/actions/` — CI
  self-tests the full suite) — then the full sharded suite.
- **Docs/metadata-only diffs**: e2e is **skipped** — see
  [Docs-only changes](#docs-only-changes-2031).
- **Failed/empty diff** (e.g. a compare API error, or 300+ changed
  files, which the API truncates):
  the safe default is the **full suite** — an unknown diff is never
  scoped or skipped.
- The diff comes from the **compare API** (`/compare/{base}...{head}`),
  not `git diff`: a depth-1 checkout plus a depth-1 base fetch has no
  merge base, so the old inline `git diff origin/base...HEAD` failed
  silently and every PR quietly ran smoke-only (#1255's route scoping
  never actually engaged). GITHUB_TOKEN is enough — no user secrets.

### Tuning

Since #2011 the suite is a thin browser-only layer: 20 tests across 6
spec files (under a minute serially, measured locally) covering what
jsdom cannot — real
`DataTransfer` drag & drop, canvas, layout overflow, app shell wiring and a
few write paths. Modal state, filters, search and page structure belong in
vitest (`src/routes/**/page.test.ts`, helpers in `src/lib/testing/`). The
fixed setup per leg (image artifact download+load + stack boot — the
build itself runs once in `e2e-images`, #2136) outweighs the
tests themselves, hence a single shard — it was 12 before the migration.
If a shard leg starts approaching the step bound,
raise `SHARD_COUNT` in `e2e-plan` — do **not** raise Playwright
`workers`: tests share the shard's API + DB and are only guaranteed
serially safe.

Failure bounds (#1701, #2116): `maxFailures: 8` (CI only, counts a test
only after its retries are exhausted) stops a systematically-broken leg
early instead of running to the job cap. The job's `timeout-minutes: 30`
bounds the whole leg; the first-attempt step caps at `timeout-minutes: 15`,
and a failed attempt triggers exactly one bounded retry —
`npx playwright test --last-failed` under `timeout-minutes: 10` (#2116) —
after which a classify step tags the outcome: pass-on-retry = flaky
(green with a warning annotation), fail-twice = real failure (red).
Worst case ≈ setup (~4 min) + 15 + 10 ≈ 29 min, so the classify and
artifact-upload steps stay reachable when attempt 1 times out — a
job-killed leg would leave no traces at all. A runaway leg therefore
**fails** — artifacts upload, stack tears down — rather than being
**cancelled** with zero diagnostics.

Artifacts are per-shard (`playwright-report-<n>`) because
`upload-artifact` v4+ rejects duplicate names across parallel legs.

## Docs-only changes (#2031)

`.github/actions/detect-docs-only` decides whether a push or PR touches only
documentation or metadata: `docs/`, `*.md`, `LICENSE*`, `NOTICE*`, `CHANGELOG*`,
`CODEOWNERS`, `.gitignore`, `.gitattributes`, `.mailmap`, `.editorconfig`,
`.trivyignore`, `.pre-commit-config.yaml`, `REUSE.toml`, `.reuse/`, `aur/`.
Any other path keeps the normal gating. To change the list, edit `detect.sh`
there; `ci.yml` and `codeql.yml` both read it.

| On a docs-only change | Jobs |
|-----------------------|------|
| Always run | `docs-check`, `version-consistency`, `e2e-plan`, REUSE Lint |
| Run only if their own input changed | `API Tests (populated .env)` (`docs/api.md`), `api-lint` (`docs/configuration.md`, `.pre-commit-config.yaml`), `security` (`.trivyignore`), `sbom` (`REUSE.toml`, `LICENSES/`), `api-lint`/`api-mypy`/`security`/`cli-tests` for a README inside their directories |
| Skipped | Other API tests, ai-service tests, `frontend-check`, `docker-build`, `frontend-e2e`, CodeQL analysis |

- **CI changes are never docs-only.** Any file under `.github/workflows/` or
  `.github/actions/` counts as touching every `ci.yml` area, and CodeQL
  runs.
- **Pushes diff against the last green push run** of the same workflow on
  that branch, not against the previous tip. Queued push runs get superseded
  (see above), so a docs push may be the first run to see earlier code
  commits; it then runs in full. This also keeps the release gate honest: a
  docs commit on top of a red code commit cannot turn CI green by skipping.
- **Unknown means full CI**: API errors, 300+ files, no previous green run,
  or a non-fast-forward push. A rename counts both its old and new path.
- **The weekly CodeQL schedule always scans.**

### Required checks and skipping

The rulesets require 14 check contexts (listed in `AGENTS.md`, #1252). How a
job is skipped decides whether a PR can still merge:

| Skip mechanism | Required check result | Used |
|----------------|-----------------------|------|
| Workflow-level `paths` / `paths-ignore` | Never reported; stays pending and blocks the merge | No, only for non-required workflows (`dist-smoke.yml`) |
| Job-level `if` | Reported as skipped, which satisfies the rule | `ci.yml` jobs |
| Job-level `if` on a matrix job | Name is not expanded, so `Analyze (python)` is never reported and blocks the merge | No |
| Step-level `if` | Job succeeds under its normal name | `codeql.yml` |

`release.yml` also needs a completed `ci.yml` run for the released commit,
which `paths-ignore` would not create.

## e2e image sharing (#2136)

Each `frontend-e2e` leg used to run its own `build-joidy-images` BuildKit
build (~4 min cold, ~1 min on a `type=gha` cache hit). Since #2136 the
dev images are built once in `e2e-images`, exported as a raw `docker
save` tar (the `e2e-stack-images` artifact, gzip level 1 on upload), and
every shard leg `docker load`s it — a fixed ~1-min download+load per leg
instead of N cold builds. `docker-build` keeps its own build: it is
independent of the e2e chain (on pushes it runs alongside it; on PRs it
fills the gap when `frontend-e2e` is skipped), and the BuildKit
`type=gha` cache makes its rebuild a ~1-min hit. Pushing to a registry
instead would need `packages: write` credentials — not available to
fork-PR runs, which must stay secrets-free by policy. The composite
actions in `.github/actions/` (`build-joidy-images`, `boot-joidy-stack`)
keep the definitions shared so tags/env/health-checks can't drift between
jobs.

## Release gate

`release.yml` refuses to tag a commit whose CI is not green:

- Before computing the version, the release job polls the REST API for
  the latest CI run on `github.sha` (`actions/workflows/ci.yml/runs?
  head_sha=…`, requires `actions: read`).
- It waits up to 45 min for the run to complete, then requires
  `conclusion == success`. `failure`, `cancelled`, timed-out and missing
  runs all refuse the release.
- Because a push to `main` fires CI and Release simultaneously, the gate
  normally waits ~10 min for the in-flight CI run — this is what makes it
  work identically for merge, squash and direct commits (a "check the
  development run" lookup misses fresh merge commits).
- To release after a red CI: fix the failure, get a green CI run on the
  target commit, then re-push or re-dispatch — the gate re-evaluates the
  same commit.

This replaces relying on "CI happened to be green at merge time": with
queueing (not cancellation) for push runs, a completed green run on the
released commit is now actually attainable.

## Docs-drift prevention

The `docs-check` job runs `scripts/check_docs.py` (pure Python stdlib, no Docker)
and is also included in `make lint` (`scripts/lint.sh`) or standalone via
`make docs-check`. It performs four mechanical checks:

1. **Doc-code references & relative links** — scans `docs/**/*.md` and
   `AGENTS.md` (outside fenced code blocks) to verify relative Markdown links
   and repo/component/route path references exist on disk.
2. **Env-var coverage** — diffs `.env.example` variable names against
   `docs/configuration.md`. Intentionally-undocumented internals belong in
   `scripts/docs_env_allowlist.txt`.
3. **Locale-key parity** — asserts exact key parity between
   `frontend/src/locales/en/common.json` and `frontend/src/locales/es/common.json`.
4. **Schema-doc coverage (warn-only)** — compares `__tablename__` definitions
   in `api/models/` against `docs/database.md` and prints informational warnings
   without failing the job.

Pre-existing debt for checks 1 and 2 is pinned in `scripts/docs_baseline.txt`
using the same ratchet pattern as `scripts/check_quality_baselines.py`: CI fails
if new drift is introduced **or** if baselined debt is fixed without tightening
the baseline via `python3 scripts/check_docs.py --update`.

## Fork-safety

Repo policy runs workflows on fork PRs without approval. Therefore:

- No PR-triggered job uses secrets or write permissions; every job
  declares `permissions: contents: read`.
- The release gate's `actions: read` only exists in `release.yml`, which
  never triggers on PRs.
- Playwright shards use no secrets; each leg's stack is ephemeral.
