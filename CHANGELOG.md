# Changelog

All notable changes to Joidy are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- _Nothing yet_

### Changed

- _Nothing yet_

### Fixed

- _Nothing yet_

## [2.7.0] - 2027-01-01

Minor release: Learning Paths, multi-user tenancy, the Joidy agent
(memory + tool-calling + skill packs), 12-locale i18n, share-tunnel public
ingress, and a major editor upgrade.

### Added

- **Learning Paths** — structured curricula modeled as concept DAGs with
  per-user progress: deterministic seed curricula with CI DAG validation,
  API endpoints and a mastery-unlock engine, managed vault notes per concept,
  evidence-scaled mastery XP and achievements, a global view plus per-path
  DAG canvas, a study session panel (managed note, focus timer, checklist),
  and `joidy learn` CLI parity (#2715–#2721, #2723, #2726, #2727, #2732,
  #2740, #2744, #2746, #2749)
- **Multi-user tenancy** — users table with roles and login migration,
  per-user scoping across the notes domain, goals/planning/calendar tasks,
  gamification/streaks/skills, integrations and KV settings; sessions API
  (list/revoke per user), admin user management, self-service profile page,
  and CLI `users`/`sessions` parity commands (#2586–#2595, #2607, #2621,
  #2623, #2624, #2629)
- **Joidy agent** — structured long-term memory store with recall (#2551),
  a tool-calling layer in ai-service (tool registry, provider adapters,
  agent loop) (#2549, #2611), agent actions with per-user isolation (#2552),
  versioned knowledge-pack skills served at `/agent/docs` (#2550, #2608),
  and CLI agent-tools parity (#2552)
- **Internationalization** — locale infrastructure (dynamic catalogs,
  registry, region variants, synced UI locale pref) (#2613), wave-1 catalogs
  (pt, fr, de, it, nl) (#2569, #2628) and wave-2 catalogs (ja, zh, ko, pl, ru)
  (#2570, #2625) for 12 locales total, backend and generated-content
  localization via synced UI locale (#2571), `ai.memory.*` catalog blocks
  (#2551, #2665), and a translation-progress reporter script (#2656)
- **Share tunnel: share-only public ingress** — opt-in ephemeral Cloudflare
  quick tunnel that publishes ONLY the anonymous shared-note surface
  (`/shared/<token>` pages, static assets and the `/yjs` collab WebSocket) on
  an `https://*.trycloudflare.com` URL; everything else is a bare 404 behind
  the `share-proxy` nginx whitelist. The assigned URL auto-configures
  `public_url` so new share links work immediately; it changes on every
  restart and links from previous sessions stop working. Status in
  Settings → Servicios or `joidy share-tunnel status` (#2572)
- **Share tunnel runtime toggle** — the tunnel no longer needs
  `.env` + `joidy up`: both sidecars always run and a DB-backed flag
  (Settings → Servicios, `POST /share-tunnel/enable|disable`, or
  `joidy share-tunnel enable|disable`) gates cloudflared at runtime.
  `SHARE_TUNNEL_ENABLED` is deprecated and only seeds installs that never
  touched the toggle (#2641). The share modal offers a one-click "make
  links publicly reachable" action when the tunnel is off (#2643, partial)
- **Editor upgrades** — wikilink autocomplete, slash commands and vim mode in
  the WYSIWYG editor (#2633), command palette entries plus customizable
  keybindings (#2627), Obsidian-style task lists and `==highlight==` (#2619),
  `> [!type]` callouts (#2542), frontmatter properties panel (#2560), and a
  synced editor preferences pack (#2610)
- **Vault** — zero-config vault provisioning on first run (#2491, #2564),
  Notion import (exporter core + UI + zip upload) (#2527, #2574, #2583),
  vault-native note attachments (#2495, #2561), note templates with
  folder config and palette insert (#2481, #2482, #2517, #2530, #2559),
  real vault folder rename with managed-folder config sync (#2702), the
  Joidy Vault format spec plus `vault doctor` validation (#2496, #2541), and
  a managed-folder picker for vault settings (#2517)
- **Ritual & Today** — day-state machine with draining panels and a ritual
  card (#2519, #2577), startup `plan_mode` "decide later" escape valve
  (#2510, #2546), ritual steps for goals review, daily note and emails
  (#2512, #2513, #2581, #2582), a dynamic Today tab that hides once the day
  is resolved (#2520, #2580), and a sticky-note preview chip when minimized
  (#2498, #2537)
- **Desktop & PWA** — system tray with opt-in close-to-tray (#2507, #2544)
  and installed-state indicator in Settings → App (#2533, #2539)
- **Integrations** — proactive connection-health notifications (#2515, #2545),
  GitHub device-auth connect dialog with instant connected badge (#2504,
  #2540), and a guided Gmail Pub/Sub setup stepper (#2534)
- **CLI** — command domains for push, upload, metrics, system power and the
  integrations data plane (#2616), users & sessions parity (#2590, #2629),
  and agent-tools parity (#2552)

### Changed

- **Per-user tenancy is now the data boundary** — notes, goals, planning,
  gamification, streaks, skills, integrations and KV settings are all scoped
  per user. Existing single-user installs are unaffected (everything
  resolves to the bootstrap user); multi-user deployments get full isolation
  (#2591–#2595)
- Share-link collaborators can now pick their own display identity (#2575)
- Vault git linking gaps closed — repo linking covers the remaining flows
  (#2505, #2538)

### Fixed

- Auth: session dates corrected and revoke-all-others endpoint (#2730, #2731)
- Frontend polish sweep: timers launcher/dial/chip scale (#2704–#2711,
  #2724), Today grid vertical centering (#2708), notes toolbar and
  recent-notes rows (#2705), GithubWidget header (#2703), settings editor
  live-preview placement and dev-nav grouping (#2712), share-modal public
  CTA (#2700), ritual actions header hover (#2697), segmented-button
  standardization (#2701)
- Vault: robust goal title extraction and dedupe of corrupt goal files on
  restore (#2694); goal files kept out of the notes domain (#2707)
- Editor: `[[wikilinks]]`/`![[embeds]]` round-trip restored on WYSIWYG save
  with suggest-popup polish (#2687)
- App shell: integration health and Google session watches gated on
  authentication (#2686); DevLogViewer guarded against stale log responses
  (#2684); ritual step pointers accept route-scoped values (#2683)
- Dozens of additional fixes across api, ai-service, worker, cli, yjs and
  desktop — see the compare view for the full list

### Security

- Per-user isolation for agent actions and tool callbacks (#2552)
- Yjs: fail-closed internal auth, websocket error handling, payload/rate
  bounds, token transport hardening (#2597)
- Release pipeline fails on missing updater signing key; CSP added;
  `APP_ENV=desktop` for bundled sidecars (#2662)
- Bootstrap-only GitHub env credential; scoped Telegram ask/status (#2594)

## [2.5.0] - 2026-12-28

Minor release: real-time collaborative editing, Google OAuth hardening, vault
git automation, the agent-native `joidy` CLI, and a full legacy-code purge.

### Added

- **Real-time collaborative editing** — Yjs CRDT + TipTap: concurrent edits,
  presence avatars, share links with viewer/editor roles, and internal CRDT
  persistence endpoints (#771, #2164)
- **Google OAuth public-client mode with PKCE** — zero-config sign-in for
  testers; shared client id baked in, one-click reconnect banner when a grant
  expires (#2236, #2238)
- **Per-account Gmail** — multiple mailboxes with scoped credentials, watch
  state and sync cursors per account (#1659)
- **Vault git automation** — one-click GitHub repo/org linking (Vercel-style
  picker), automated clone/pull/commit/push with configurable conditions
  (#768–#772, #2161, #2163, #2166)
- **`joidy` CLI** — agent-native command surface across the public API domains
  with `joidy doctor` and self-healing config (#1825, #2214, #2191)
- **GitHub Organizations access** — org scopes, endpoints and repo browsing
  (#766, #2009)
- **Onboarding tour** — guided, interactive walkthrough constrained to real
  targets (#2223, #2224)
- **Legal & community docs** — Terms of Service, updated Privacy Policy,
  Sponsors/Contributors sections, EN/ES README split (#2239–#2245)

### Changed

- **Rendered markdown is the default editing surface** across note and goal
  editors
- **Gmail UI** restructured to mail-client ergonomics; HTML bodies render in a
  sandboxed frame with sender `<style>` blocks preserved (#2090, #2104, #2228)
- **Time Hub** — unified timer/clock primitives and header consistency (#2092)
- **Performance** — virtualized goal/Gmail lists, single-flight cache
  coalescing, sync DB work offloaded to worker threads, hot query-pattern
  fixes (#2050, #2160, #2162, #2178)

### Removed

- **All legacy/deprecated code paths** (#2246): `POST /webhook/obsidian/legacy`
  and the `?secret=` fallback, `X-Google-Token`/`X-Strava-Token` header
  overrides, `POST /integrations/google/connect`, the non-PKCE OAuth state
  fallback, the shared `google_tokens` Gmail path, `AUTH_PASSWORD` plaintext
  fallback (bcrypt-only now), dead `_joidy/` vault migration, stale
  localStorage migration reads and the `/goals/ejecucion` route

### Fixed

- **`POST /config` 500** on bind-mounted `.env` + console warnings (#2234)
- **API error hygiene** — exception text redacted from responses, tracebacks
  logged server-side (#2044)
- **OAuth tokens** persisted server-side only, never exposed to the browser
  (#2144)
- Unique-constraint races return proper errors instead of 500s (#2139)
- Security hardening: repo-wide action pinning, Pydantic validation on webhook
  and Gmail models, vault TOCTOU fixes (#2106, #2047, #2177)
- Hardcoded hex colors in component styles now use the theme tokens, and text on
  accent backgrounds stays readable with light custom accents (#2051)

## [2.3.0] - 2026-12-19

Minor release: notification center, manual streak-day control, integrations
UX overhaul, and the fix for a long-standing `/streaks` browser crash.

### Added

- **Notification center** — persistent bell panel in the app header collecting
  every app notification (WS events, XP/level-ups, streak updates, vault sync,
  reminders) with unread badge, click-through navigation to internal/external
  targets, and a 100-entry localStorage-backed history that survives reloads
  (#1900, #1903)
- **Manual per-day streak fail** — reject a pending day so reminders stop
  nagging without counting a check-in; reversible, idempotent, with UI action
  and `joidy streaks fail` CLI parity (#1901, #1905)
- **Palette preset preview** — live-preview any palette across the whole app
  from Settings without persisting; confirm/cancel/Escape flow (#1891, #1895)
- **Gmail Pub/Sub topic configurable from Settings** — no more manual `.env`
  editing; inline input with guidance in the push notifications row (#1897, #1902)
- `joidy integrations status` CLI command (#1888)

### Fixed

- **`/streaks` browser crash** — root-caused two independent loops: an unbounded
  `replaceState` loop in the `?streak=` deep-link effect (SvelteKit 3 never
  rewrites `page.url`) and self-invalidating reactive `SvelteMap`/`SvelteDate`
  in the heatmap derived re-rendering the grids on every tick (#1901, #1905)
- **Google/Gmail status honesty** — status endpoints no longer report
  "connected" for dead or expired OAuth grants (#1887, #1888)
- **OAuth popup** — callback window now self-closes (~700ms) and the settings
  panel refreshes instantly via postMessage instead of 3s polling (#1897, #1902)
- **Unified integrations rows** — single-line GitHub-style rows across all
  integrations; duplicate Gmail header removed; consistent mailbox rows
  (#1897, #1902)
- **Pomodoro personalization** — focus mode no longer clobbers persisted
  durations; `/timers` presets honor configured work/break minutes (#1890, #1894)
- **Streak visual themes** — theme switching no longer reflows layout; radii
  normalized to standard tokens (#1892, #1893)
- **Weekly review layout** — action buttons never wrap to two lines; goal
  accent colors preserved; calendar centered on the screen axis (#1898, #1899)

## [2.2.0] - 2026-12-14

Minor release: the daily-ritual system, weekly goal review, palette presets
and the completed Svelte 5 runes migration. License migrated to
AGPL-3.0-or-later. (Changelog section written retroactively in the v2.3.0
release.)

### Added

- **Daily ritual system** — once-per-day session tracking with configurable
  day cutoff (#1831), locked takeover UI with calendar step (#1837), on-demand
  close-day flow (#1839), unified logical day boundary (#1840), full-page
  ritual experience with goal-styled cards and focus duration picker
  (#1878–#1881)
- **Ritual XP economy** — XP events reward execution over planning (#1827),
  wired to streak check-in hooks (#1838)
- **System "Daily Ritual" streak** — permanent, undeletable, locked controls,
  resets on miss (#1833)
- **Weekly goal review** with active-goal cap (#1836), deterministic daily
  shortlist and adaptive goal limit (#1832)
- **Managed vault inbox folder** with unified inbox triage (#1835)
- **Palette presets** with scheduled switching (#1834) and global icon-pack
  switching via reactive wrappers (#1842)
- **Onboarding personalization** — vault folders, ritual, pomodoro and theme
  steps in the setup wizard (#1830)
- **Vault** — configurable generated-file folders and event-driven daily
  notes (#1841)
- **Dashboard** — tree/bonsai plant stages with max-level animations (#1829),
  share-level CTA (#1854, #1869), 24h GitHub digest in the status bar (#1882)

### Changed

- **License** — migrated to AGPL-3.0-or-later (#1847)
- **Frontend** — mechanical Svelte 5 runes migration completed; goals
  god-component extracted (`NewGoalPanel`, `HistoryTab`); lint warning sweeps
  across routes, components, stores and utils (#1855–#1868)

### Fixed

- **Gamification** — no XP farming from vault imports (#1851); `note_edited`
  XP reverted when the note is deleted (#1858)
- **Widgets** — frames stay fixed while only inner elements animate (#1877);
  pomodoro widget fits short screens (#1876, #1824)
- **Command palette** — deterministic navigation intents (#1852)
- **CI** — push-triggered release auto-runs yield to manual dispatches (#1806);
  oras/SBOM publish retries against registry flakes (#1805)

## [2.1.1] - 2026-12-08

Patch release: repairs the publish pipeline that shipped broken since
v2.0.0-beta.1 — no SBOM/third-party notices were attached and container
images were not cosign-signed in the last three releases. No application
code changes.

### Fixed

- ci(publish): license gate now applies correct CycloneDX OR semantics
  (license arrays are alternatives, not conjunctions) and no longer splits
  SPDX expressions on `OR` inside identifiers like `GPL-2.0-OR-LATER` (#1801)
- ci(publish): GPL-2.0-only denial scoped to application dependencies —
  unmodified distro packages in the container base image are mere
  aggregation under GPL-2.0 §2 (#1801)
- ci(publish): cosign verification retries with backoff instead of racing
  the registry referrer index propagation (#1801)

## [2.1.0] - 2026-12-04

First stable release of the 2.x series. Consolidates the beta line and ships
the priority-UX overhaul, calendar readability fixes and security patches.

### Changed

- **Goal priority UX unified** — one coarse `P0`–`P3` scale across inbox triage,
  the goals page, goal detail and the properties panel; display never leaks raw
  internal scores anymore (`P90`/`P99` rendering is gone) (#1783)
- **Dependabot hardening** — python docker runtime major/minor bumps are now
  ignored: base-image runtime jumps are deliberate decisions, while digest
  security updates for the pinned `python:3.12-slim` tag keep flowing (#1786)

### Fixed

- **Calendar sidebar readability** — goal-linked tasks rendered two truncated
  titles competing inline; the task title now owns the full first line and the
  linked goal renders as a caption beneath it (#1787)
- **Inbox triage** — changing only the energy/context of a goal no longer
  clobbers its stored priority suggestion with the `P1` fallback (#1783)
- **CI resilience** — pinned `opentelemetry-api<1.46.0`: the upstream 1.46.0
  release broke fastapi 0.165.0 telemetry (every HTTP request raised
  `TypeError`), failing the entire backend suite with zero code changes on our
  side (#1794)

### Security

- **dompurify** — bumped past the vulnerable 3.4.x line
  (GHSA-qm7q-q8h9-jg8q, GHSA-hrxw-jjj6-2g2j), unblocking the security gate
  (#1783)
- **Base images** — `python:3.12-slim` digest updates across api, ai-service
  and worker (#1789–#1791); routine dependency updates across npm, pip,
  docker-compose and GitHub Actions

## [2.0.0-beta.2] - 2026-12-02

### Added

- **Mood logging** — one-tap mood logging entry points (#1510)
- **GitHub widget** — defaults to issues+open instead of all+all

### Fixed

- **Calendar sync** — Google 410 tombstones treated as idempotent deletes
- **Settings durability** — remote writes gated on a successful remote read;
  GitHub status-bar counts and UI preference autosave corrected
- **E2E CI** — shard legs bounded to fail fast with artifacts under load

## [2.0.0-beta.1] - 2026-12-02

### Fixed

- **Timers** — active pomodoro sessions mirrored correctly; stopwatch display
  driven by rAF with real centisecond sweep
- **Calendar** — goal mirror deletion drift resolved
- **Frontend** — optional-feature console noise removed

## [2.0.0-beta.0] - 2026-12-01

First beta of the 2.0 series: the goals planning suite, native integrations and the redesigned UI land together. Culminates the `v1.1.0-beta` cycle (beta.0–beta.9).

### Added

- **Planning suite** — unified `/calendar` rebuilt as a full planning surface with Joidy-native metrics: month/week/agenda/year views, day detail with task CRUD, drag & drop between days, recurring tasks + reminders, Google Calendar sync + write-back, auto-sync on entry (#1231–#1686)
- **Goals workspace redesign** — app-header tab navigation, inbox triage with energy context (`GoalContext`, `INBOX` state, `/goals/execution-queue`), execution mode view with prioritized queue + sacred calendar + pomodoro detail rail + goal notes, history tab as agenda feed with summary strip, analytics tab as holistic d3 dashboard (#1198–#1741)
- **Native integrations** — Gmail client (list/read/send/modify, multi-account `email_accounts`, Pub/Sub watch), Google Contacts proxy + UI, Strava OAuth + sync/webhooks, Spotify OAuth + playback + dashboard widget, Telegram bot quick-capture (#42–#45, #1132, #1659)
- **Timers suite** — `/timers` clock dashboard: alarms with editor, parallel timers, stopwatch, live statusbar widget (#1410, #1663, #1677)
- **AI chat** — functional `/ai` chat with RAG context, streaming and persistence (#1382); plan suggestions that slot tasks around Google busy blocks (#1237)
- **CLI & installers** — interactive terminal client + agent-native interface (#1404), cross-platform installers with guided first-run (#983), `joidy pull`, port fallback on `joidy up`, idle watchdog auto-sleep (#879, #1064)
- **Frontend platform** — Svelte 5 runes migration across 25 components (#1271), global motion system (#1657), persistent view preferences (#1673), per-theme accent palette derivation (#1655), vim mode for the note editor (#1681), `/settings` route with section nav (#1691), Windows support & documentation (`docs/troubleshooting.md`) (#981)
- **`joidy pull` command in `joidy.ps1`**: Windows PowerShell CLI parity with `joidy.sh` (#981)

### Changed

- **Security hardening** — field-level encryption at rest + optional backup encryption (#1403), integrity verification on every install channel (AUR SSH/checksums, release-pinned installers, pinned compose, OCI labels), consolidated OAuth callback/token-resolution flows, multi-account email ingestion with provider abstraction (#1659)
- **Global scrollbar** — slim accent-tinted pill, dark+light safe, Firefox `scrollbar-width/color` covered
- **Performance** — frontend chunk shrinking (lazy SettingsPanel, dynamic html-to-image), worker initial-scan skips unchanged files, bounded batch concurrency, api/service query dedupe
- **PowerShell CLI character encoding**: ASCII-safe escape sequences in `joidy.ps1`, `install.ps1`, `install-autostart.ps1`, `start.ps1` — prevents parser errors in Windows PowerShell 5.1 (#981)
- **`joidy.cmd` batch shim**: `-NoProfile -ExecutionPolicy Bypass -File` — no more Notepad on cmd.exe (#981)
- **`.gitattributes`**: CRLF for Windows scripts, LF for Unix (#981)
- **Python dependency split**: per-service `requirements.txt` is runtime-only; canonical root `requirements-dev.txt` kept honest by `scripts/check_requirements_dev_sync.sh` (#999, #1557)

### Fixed

- **Gmail** — provider-auth errors no longer log the user out; list/status retry loop removed; detail hydration drains on auth failures instead of spamming (#1730, #1731, #1758)
- **Calendar day-metrics** — `end` clamped to `start + 369d` so the year view stops 400ing (#1756)
- **CSP** — `media-src 'self' data: blob:` unblocks the pomodoro beep (#1758)
- **`Generate-Secret` on Windows**: `RandomNumberGenerator::Create()` instead of abstract `New-Object` (#981)
- **`start.ps1` `Write-Ok` alias** + **Docker daemon pre-flight check** (#981)
- **E2E suite** — full reconciliation: baseline seeding, ~160 fixed sleeps removed, route-scoped PR selection

### Security

- Field-level encryption at rest for sensitive data + optional encrypted backups (#1403)
- Install-channel integrity: AUR SSH + sha256sums, pinned installer URLs, pinned compose overlay, OCI image labels (#1296, #1394)

## [1.0.0] - 2026-10-26

### Added

- feat(goals): campo de prioridad y ordenación en todos los listados (#1097) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1157
- feat(gamification): persistir logros en PostgreSQL y sincronizar UI (#1137) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1155
- feat(gamification): +15 XP al completar sesión pomodoro (#1133) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1153
- feat(github): filtros de tipo y estado en el widget de GitHub del dashboard (#1094) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1151
- feat(frontend): duplicar densidad vertical del widget de GitHub (#1095) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1139
- feat(goals,streaks): sugerir icono/emoji automáticamente según el título (#1092) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1138
- feat(integrations): bandeja unificada de Gmail (#1140) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1140
- feat(goals): enlazar objetivo con nota real y escribir el contenido en ella (#1146) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1146
- feat(integrations): Google OAuth one-click en Settings + provider IA OpenAI-compatible (#1147) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1147
- feat(goals): recordarse del filtro y la búsqueda del editor entre visitas (#1096) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1098
- feat(frontend): add multiple timer and clock styles by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1065
- feat(scripts): auto-sleep docker stack when idle (idle watchdog) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1064
- feat: automate PostgreSQL backups and restore path by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1060
- feat(ops): json-file log rotation on all compose services by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1037
- feat(github): simplificar integracion con conexion por username y resolver error en Device Flow by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/979
- feat(streaks): permitir configurar rachas persistentes que nunca fallen en modo bola de nieve (#963) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/978
- feat(ui): diferenciar colores de badges de tareas y rachas pendientes con contraste armónico dinámico (#968) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/977
- feat(frontend): mostrar notas recientes si GitHub no está conectado y permitir alternar vistas (#970) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/976
- feat(frontend): migrate Vite from v6 to v8 by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/944
- feat(agents): optimize repository structure and docs for agent-first development by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/943
- feat(goals): add archiving support, top-left action button, and hover-only card action buttons by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/941
- feat(goals): quick delete X button on goal cards with confirmation modal (#913) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/940
- feat(settings): add direct creation links to GitHub PAT and OAuth settings (#937) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/939
- feat(goals): record failed goal entry per uncompleted day for snowball goals by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/934
- feat(goals): prevent automatic failure on rollover goals and add manual fail button by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/929
- feat(goals): add quick complete and delete buttons to Editor tab goal cards by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/923
- feat(goals): add quick complete and delete buttons to GoalEditor by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/921
- feat(goals): default untimed goals to ONEOFF (Indefinido) state by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/919
- feat(integrations): configure GitHub token/keys from settings UI by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/903
- feat(goals): replace goal description with linked note by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/900
- feat(goals): reflect selected goal color on goal cards by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/899
- feat(goals): support one-off tasks in goals by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/898
- feat(cli): make 'joidy up' pull latest images automatically by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/897

### Changed

- **BREAKING:** chore(frontend): migrate to SvelteKit 3 + adapter-node 6 by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1118
- **BREAKING:** chore(deps): Bump anthropic from 1.13.0 to 2.1.0 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1121
- **BREAKING:** chore(deps): Bump grafana/grafana from 11.0.0 to 13.2.4 by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1086
- **BREAKING:** chore(deps): Bump fastapi from 0.142.2 to 0.143.0 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1025
- **BREAKING:** chore(deps): Bump fastapi from 0.141.1 to 0.143.0 in /api by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1021
- **BREAKING:** chore(deps): Bump anthropic from 0.125.0 to 1.3.0 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/906

- perf(api): adopt transactional fixtures + pytest-xdist for the test suite by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1066
- perf(api): reuse a shared httpx.AsyncClient across hot paths by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1056
- perf(http): shared httpx.AsyncClient pool — reuse connections on hot paths by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1038
- perf(embedding): batch-fetch notes in dead-letter retry — fix N+1 by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1036
- perf(docker): optimize dockerfiles for multi-stage caching, security and size by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/942
- perf(db): propose database performance optimizations by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/902
- ci: convertir checks en gates reales (ruff, mypy, coverage floor, security, alembic round-trip) (#994) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1156
- chore(frontend): rutas /ai, /graph y /skills disponibles sin Dev Mode + banner beta (#1135) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1150
- chore(deps-dev): Bump typescript-eslint from 8.71.2 to 8.72.0 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1128
- chore(deps-dev): Bump eslint from 10.11.0 to 10.13.0 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1127
- chore(deps-dev): Bump eslint-plugin-svelte from 3.23.0 to 3.23.1 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1126
- chore(deps): Bump openai from 3.35.1 to 3.36.1 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1125
- chore(deps): Bump force-graph from 1.51.4 to 1.52.0 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1124
- chore(deps): Bump uvicorn from 0.52.4 to 0.54.0 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1123
- chore(deps-dev): Bump globals from 17.12.0 to 17.13.0 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1122
- chore(deps): Bump cohere from 7.2.0 to 7.3.0 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1120
- chore(deps): Bump alembic from 1.20.0 to 1.20.1 in /api by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1119
- chore(deps-dev): Bump undici from 8.11.2 to 8.12.3 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1117
- chore(deps-dev): Bump @sveltejs/vite-plugin-svelte from 7.3.0 to 7.3.1 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1116
- chore(deps-dev): Bump vitest from 5.0.4 to 5.0.5 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1115
- chore(deps): Bump fastapi from 0.146.0 to 0.159.1 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1113
- chore(deps): Bump numpy from 2.5.3 to 2.5.4 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1111
- chore(deps): Bump sqlalchemy from 2.1.4 to 2.1.6 in /api by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1110
- chore(deps): Bump sqlalchemy from 2.1.5 to 2.1.6 in /worker by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1109
- chore(deps): Bump scikit-learn from 1.9.0 to 1.9.1 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1108
- chore(deps-dev): Bump svelte-check from 4.7.6 to 4.7.7 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1107
- chore(deps): Bump pydantic-settings from 2.15.0 to 2.16.1 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1106
- chore(deps): Bump pydantic-settings from 2.16.0 to 2.16.1 in /worker by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1105
- chore(deps): Bump fastapi from 0.146.0 to 0.159.1 in /api by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1104
- chore(deps): Bump prom/prometheus from v3.15.0 to v3.15.1 by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1103
- chore(deps): Bump sqlalchemy from 2.0.52 to 2.1.6 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1102
- chore(deps): Bump pydantic-settings from 2.16.0 to 2.16.1 in /api by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1101
- chore(deps): Bump openai from 3.26.0 to 3.35.1 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1091
- chore(deps): Bump prom/prometheus from v3.0.0 to v3.15.0 by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1088
- chore(deps): Bump sqlalchemy from 2.1.4 to 2.1.5 in /worker by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1087
- chore(deps-dev): Bump vite from 8.2.2 to 8.3.5 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1084
- chore(deps-dev): Bump phosphor-svelte from 3.1.0 to 3.1.1 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1083
- chore(deps): Bump dompurify from 3.4.16 to 3.4.17 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1082
- chore(deps-dev): Bump typescript-eslint from 8.71.1 to 8.71.2 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1081
- chore(deps-dev): Bump @types/node from 26.6.3 to 26.6.5 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1080
- chore(deps): Bump the tiptap group in /frontend with 11 updates by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1079
- chore(deps): Bump pydantic from 2.13.5 to 2.14.1 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1078
- chore(deps): Bump aiohttp from 3.14.4 to 3.14.5 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1076
- chore(deps): Bump pgvector from 0.5.0 to 0.5.1 in /api by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1074
- chore(deps): Bump pydantic-settings from 2.15.0 to 2.16.0 in /api by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1073
- chore(deps): Bump pydantic from 2.13.5 to 2.14.1 in /api by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1072
- chore(deps): Bump pgvector from 0.5.0 to 0.5.1 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1070
- chore(deps): Bump pgvector from 0.5.0 to 0.5.1 in /worker by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1069
- chore(deps): Bump pydantic-settings from 2.15.0 to 2.16.0 in /worker by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1068
- chore(frontend): split oversized route and component files by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1067
- chore(deps-dev): Bump source-map-js from 1.2.1 to 1.2.2 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1052
- chore(deps-dev): Bump brace-expansion from 5.0.9 to 5.0.12 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1051
- chore(deps-dev): Bump postcss-selector-parser from 7.1.4 to 7.1.6 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1050
- chore(deps-dev): Bump @playwright/test from 1.62.1 to 1.64.0 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1047
- chore(deps): Bump openai from 3.22.1 to 3.26.0 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1046
- chore(deps): Bump aiohttp from 3.14.3 to 3.14.4 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1044
- chore(deps-dev): Bump vitest from 4.1.11 to 5.0.3 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1043
- chore(deps-dev): Bump typescript-eslint from 8.67.0 to 8.71.1 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1042
- chore(deps): Bump sqlalchemy from 2.1.1 to 2.1.4 in /api by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1041
- chore(deps-dev): Bump jsdom from 30.0.1 to 30.1.2 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1040
- chore(deps): Bump sqlalchemy from 2.1.3 to 2.1.4 in /worker by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1039
- chore(deps): Bump pyjwt from 2.14.0 to 2.15.0 in /api in the pip group across 1 directory by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1032
- chore(deps-dev): Bump eslint from 10.9.1 to 10.11.0 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1031
- chore(deps): Bump marked from 18.0.11 to 18.0.14 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1030
- chore(deps): Bump dompurify from 3.4.14 to 3.4.16 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1029
- chore(deps-dev): Bump @types/node from 26.4.1 to 26.6.3 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1028
- chore(deps): Bump the tiptap group in /frontend with 11 updates by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1027
- chore(deps): Bump cryptography from 50.0.1 to 50.0.2 in /api by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1026
- chore(deps): Bump pyjwt from 2.15.0 to 2.15.1 in /api by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1024
- chore(deps): Bump cohere from 7.1.1 to 7.2.0 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1022
- chore(deps): Bump anthropic from 1.3.0 to 1.13.0 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1023
- chore(deps): Bump sqlalchemy from 2.0.54 to 2.1.1 in /worker by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1020
- chore(deps): Bump uvicorn from 0.52.4 to 0.54.0 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1019
- chore(deps): Bump uvicorn from 0.52.4 to 0.54.0 in /api by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1018
- chore(deps): Bump openai from 3.11.0 to 3.22.1 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1017
- chore(deps): Bump devalue from 5.9.0 to 5.9.4 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1015
- chore(deps-dev): Bump undici from 8.9.0 to 8.11.2 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1014
- chore(deps): Bump pyjwt from 2.13.0 to 2.14.0 in /api in the pip group across 1 directory by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1013
- chore(deps): Bump watchfiles from 1.2.0 to 1.3.0 in /worker by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/1011
- chore(deps): Bump alembic from 1.19.1 to 1.20.0 in /api by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/989
- chore(deps): Bump sqlalchemy from 2.0.52 to 2.1.1 in /api by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/988
- chore(deps): Bump sqlalchemy from 2.0.52 to 2.0.54 in /worker by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/987
- chore: release v1.1.0-beta.5 by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/986
- chore: release v1.1.0-beta.4 by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/980
- chore(deps): Bump numpy from 2.5.2 to 2.5.3 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/962
- chore(deps): Bump openai from 3.5.0 to 3.11.0 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/961
- chore(deps): Bump psycopg2-binary from 2.9.12 to 2.9.13 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/960
- chore(deps): Bump psycopg2-binary from 2.9.12 to 2.9.13 in /api by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/959
- chore(deps): Bump psycopg2-binary from 2.9.12 to 2.9.13 in /worker by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/958
- chore(deps-dev): Bump svelte from 5.56.9 to 5.57.0 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/954
- chore(deps-dev): Bump @types/node from 26.4.0 to 26.4.1 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/953
- chore(deps-dev): Bump eslint from 10.8.0 to 10.9.1 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/952
- chore(deps-dev): Bump globals from 17.9.0 to 17.12.0 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/951
- chore(deps): Bump the tiptap group across 1 directory with 11 updates by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/950
- chore(deps): Bump pydantic from 2.13.4 to 2.13.5 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/949
- chore(deps): Bump cohere from 7.1.0 to 7.1.1 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/947
- chore(deps): Bump pywebpush from 2.4.0 to 2.5.0 in /api by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/946
- chore(deps): Bump pydantic from 2.13.4 to 2.13.5 in /api by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/945
- style(goals): make GoalCard action buttons permanently visible by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/925
- chore(deps-dev): Bump @types/node from 26.2.0 to 26.4.0 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/912
- chore(deps): Bump marked from 18.0.10 to 18.0.11 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/911
- chore(deps): Bump dompurify from 3.4.13 to 3.4.14 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/910
- chore(deps): Bump highlight.js from 11.11.1 to 11.12.0 in /frontend by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/909
- chore(deps): Bump the tiptap group across 1 directory with 11 updates by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/908
- chore(deps): Bump cohere from 7.0.9 to 7.1.0 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/907
- chore(deps): Bump openai from 3.3.1 to 3.5.0 in /ai-service by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/905
- chore(deps): Bump cryptography from 50.0.0 to 50.0.1 in /api by @app/dependabot in https://github.com/Axel-DaMage/joidy/pull/904
- test(ai-service): add pytest coverage and CI job by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1061
- build: split dev/test deps from production requirements by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1059
- ci(frontend): run Playwright e2e specs in a dedicated job by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1058
- test(api): cover analytics, skills, and system power routers by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1057
- ci(security): add CodeQL analysis workflow (python + javascript-typescript) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1054
- [quality] 134 svelte-check warnings across 21 files + vitest localStorage env warnings — fix and enforce a warning budget by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1005
- Release v1.1.0-beta.3 by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/956
- release: v1.1.0-beta.2 by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/955
- ui(goals): limit goal identity color selector to 8 colors by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/901
- release: merge development into main by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/889

### Fixed

- fix(frontend): estandarizar caja del temporizador entre estilos de reloj (#1093) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1154
- fix(gamification): disparar evento topic_connected al crear relación padre/hijo de tags (#1136) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1152
- fix(integrations): persistir credenciales de Google al pulsar Conectar + estado enmascarado visible (#1148) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1149
- fix(frontend): mover pestaña de Correos debajo de Objetivos en la navegación (#1144) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1144
- fix(frontend): permanecer en la vista general de objetivos al crear uno (#1145) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1145
- fix(frontend): autosave y borradores en notas y objetivos (#1129) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1130
- fix(notes): la nota diaria llega al vault — dominio de source_path, fecha local y sin descartes silenciosos (#1099) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1100
- fix(api): make tests hermetic against a populated .env by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1063
- fix(frontend): audit timer teardown across components by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1062
- fix(api): share runtime state across workers — single worker default + cross-thread broadcasts by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1055
- fix(dependabot): use docker-compose ecosystem for compose files, scan per-service Dockerfiles by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/1053
- fix: StaticPool SQLAlchemy 2.1, sync mtimes en UTC naive, skip de onboarding en E2E by @VECTORG99 in https://github.com/Axel-DaMage/joidy/pull/1049
- fix(goals): redirigir al editor de objetivos tras crearlo (#984) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/985
- fix(windows): resolve powershell script encoding, secrets generation and shims by @VECTORG99 in https://github.com/Axel-DaMage/joidy/pull/982
- fix(streaks): map frequency labels correctly with i18n support (#974) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/975
- fix(focus): preservar el temporizador activo al entrar en modo enfoque (#967) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/973
- fix(streaks): mejorar legibilidad y resplandor del estilo neon en rachas (#964) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/972
- fix(goals): agregar estilos al botón de cerrar en modal de nuevo objetivo (#966) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/971
- fix(goals): update syntax highlight immediately via rAF in GoalEditor (#936) by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/938
- fix(goals): prevent duplicate goals on note sync and compact card vertical space by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/927
- fix(goals): prevent duplicate goal creation when adding objective by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/918
- fix(goals): superpose completed state in week history & add editor quick actions by @Axel-DaMage in https://github.com/Axel-DaMage/joidy/pull/914

## [1.0.0-beta.3] - 2026-08-24

### Added

- **Port fallback for `joidy up`** — if a service's host port is already bound by a foreign process, the CLI tries up to 5 subsequent ports before aborting (no half-started stack). Ports held by joidy's own compose project are reused, so re-running `joidy up` is idempotent (#879)

### Fixed

- **`~` not expanded in `OBSIDIAN_VAULT_PATH`** — Docker bind mounts do not expand `~`, so a vault path like `~/Documentos/notas/mi-vault` resolved to a broken relative path and the worker/api containers mounted the wrong directory. The CLI (`joidy.sh`, `joidy.ps1`, `start.ps1`) and Makefile targets now expand `~` to `$HOME` and export the absolute path for compose. The settings UI and Setup Wizard show examples and hints about `~` support (#880)

## [1.0.0-beta.2] - 2026-08-24

### Added

- **Podman rootless support** alongside Docker — CLI auto-detects engine, socket, and group; compose file and system router handle both label formats (`com.docker.compose.*` and `io.podman.compose.*`)
- **Logout button** in Settings panel with session display and i18n (EN/ES)
- **Service-to-service auth shortcut** — worker can authenticate with the bcrypt-hashed AUTH_PASSWORD stored in `.env` without knowing the plaintext

### Changed

- `AUTH_PASSWORD` and `SECRET_KEY` are now read from disk on every auth operation via `get_persisted()`, ensuring all Uvicorn workers see the same credentials immediately after setup without requiring a restart
- `POST /config/setup` no longer returns `requires_restart: true` — the cross-worker fix makes restart unnecessary
- `.env` updates via `write_env()` now preserve existing comments, blank lines, and commented-out template entries instead of rewriting the file as a flat key-value list
- `joidy.sh` CLI detects container engine (docker-compose → docker compose → podman compose → podman-compose) and auto-detects Docker socket group ID
- `docker-compose.yml` uses configurable `DOCKER_SOCK_PATH` and `DOCKER_GID` with engine-agnostic comments
- `.env.example` documents `DOCKER_SOCK_PATH` and `DOCKER_GID` for both Docker and Podman

### Fixed

- **`/config` HTTP 500** when `.env` bind mount is a directory — Docker creates a directory at `/app/.env` when the host-side bind source doesn't exist (system installs); `read_env()` now uses `Path.is_file()` instead of `exists()` (#876)
- **Cross-worker auth inconsistency** — Uvicorn `--workers 2` meant setup only updated the worker that served the request; siblings kept stale empty credentials; all workers now read from disk on every request
- **Worker 401 authentication failure** — `POST /config/setup` stores `AUTH_PASSWORD` as a bcrypt hash, but the worker sends that hash as the password to `/auth/login`; `verify_password()` now accepts the hash verbatim as a service-to-service shortcut
- **`.env` comments lost on update** — previous `write_env()` rewrote the file as a flat `KEY=VALUE` list, deleting all comments and commented-out template entries; new implementation updates active assignments in place and preserves the file layout

## [1.0.0-beta.1] - 2026-08-24

### Fixed

- **CLI auto-bootstrap .env on first run** — AUR/system installs no longer fail with missing `POSTGRES_PASSWORD`; `.env` is auto-created in `~/.config/joidy/.env` with generated secrets (#873, #874)

## [1.0.0-beta] - 2026-08-24

### Added

- Service power management UI in settings panel — hibernate, wake, and shutdown services from the web UI (#870, #871)
- Podman compatibility in start scripts and Makefile (#810)
- Infinite scroll for notes list (#809)
- Assigned GitHub PRs and issues in the status bar (#792, #805)
- Monthly calendar map and centered planning sort control (#783, #790, #804)
- Goal settings 3-lists-at-once with folded description into note (#788, #789, #803)
- GoalCard polish — borderless pin, state below title, square cards (#785, #786, #787, #801)
- Professional responsive design across all pages and components (#732)
- LAN IP display after `joidy up`/`restart`
- Doctor command to detect root-owned `.svelte-kit` before `make dev` (#781, #782)
- Auto-install joidy CLI into `~/.local/bin`
- PowerShell installer and `--profile ai` handling in CLI/autostart (#848, #850, #858)
- Self-hosted Geist fonts removing Google Fonts CDN dependency (#846, #859)
- Disable AI service in production + harden API for stable release (#845)
- Worker crash recovery with exponential backoff via supervisor (#818)
- Alembic migration serialization across uvicorn workers via `pg_advisory_lock` (#817)
- CI fork PR auto-approval policy documented (#811, #819)

### Changed

- Infra audit fixes — parameterized Docker images, multi-stage builds, cache mounts (#812)
- Dependabot updates: vitest, svelte, typescript-eslint, tiptap, uvicorn, openai, anthropic, cohere, pytest, sqlalchemy, and more

### Fixed

- Streak timezone mismatch — counter showed 0 before check-in due to frontend/backend UTC offset (#864, #868)
- Check-in layout shift — smooth transitions added, share button repositioned to corner (#862, #863, #867)
- Progress track and module dots hardcoded to dark theme via `var(--border)` (#865, #866, #869)
- Theme-aware disconnect buttons and settings panel colors (#844, #857)
- Hardcoded dark colors in goals replaced with theme-aware CSS variables (#839, #842, #861)
- StreakHeatmap theme-aware empty cells + year view spacing (#840, #843, #855)
- Resize handle redesigned to be theme-aware and minimalist (#841, #856)
- Goal pin icon now shows only on hover (#838, #854)
- Google Calendar & Tasks hidden behind dev mode (#851, #853)

### Security

- AI service disabled in production by default (#845)
- API hardened for stable release — internal secret validation, reduced attack surface (#845)

## [0.2.0] - 2026-08-16

### Added

- **Security hardening**: JWT auth enforced on all data/mutation endpoints, API keys/secrets exposure fixed, XSS & input sanitization, CORS & WebSocket auth, ai-service hardening, all containers run as non-root user (#322, #323, #324, #325, #326, #327, #329, #358, #376, #377, #378, #379, #380, #397, #408, #416, #417, #418, #419, #422, #423)
- **Google Calendar & Tasks OAuth integration** (#2, #374)
- **WYSIWYG markdown editor** with TipTap (#6, #344)
- **Real-time sync conflict detection and resolution** (#5, #321)
- **Obsidian bidirectional sync via webhook** (#3, #320)
- **ModalDialog component** replacing inline modals in goals page (#319)
- **Image and file attachments** in notes (#67, #182)
- **Distributed tracing and structured logging** (#38)
- **Dead Letter Queue UI** for failed embeddings
- **Undo/redo history** in note editor
- **Graph minimap, zoom in/out, and search improvements**
- **Dashboard widgets reorderable** via drag & drop
- **Bulk operations on notes** (select multiple, delete/tag/untag)
- **Weekly activity progress bar** on dashboard
- **Search filter and level filter** to skills page
- **Markdown formatting toolbar** to note editor
- **Autosave in note editor** with debounce and crash recovery
- **Scientific calculator** extracted from notes page
- **Unified Integrations page**, fix GitHub OAuth, remove dead routes
- **Onboarding interface** for first run (#106)
- **Backend endpoints for initial setup** (#106)
- **Command palette** (Cmd+K) (#63)
- **Folder creation and deletion** (#47)
- **PWA beforeinstallprompt handling** (#72)
- **Visual indicators to sidebar** for page status (#51)
- **ErrorBoundary component** and global error handlers (#65)
- **Notes file tree reorganization** via context menu
- **Focus trapping and ARIA attributes** to Modal component
- **Weather caching** in WeatherWidget (#50)
- **Multi-platform publish** (npm, brew, AUR, curl) + README with all links
- **Production docker-compose** consuming DockerHub images
- **Workflow to publish images to DockerHub** on release
- **QUICKSTART.md** and mermaid architecture diagram to README (#29, #183)
- **ARCHITECTURE_FRONTEND.md** with frontend stores, components and data flow (#181)
- **Release and versioning process** (`RELEASE.md`, `CHANGELOG.md`, `release.yml`)
- **ESLint + Prettier** configuration for frontend (#346)
- **Pre-commit hooks** for frontend (svelte-check, eslint, prettier) (#337)
- **Docker healthchecks** for ai-service and worker (#335)
- **pip cache** in CI and **coverage artifact** upload (#330)
- **Responsive media queries** to 8 pages for mobile (#405)
- **aria-label** to all icon-only buttons for accessibility (#396)
- **WeatherWidget fetch** extracted to weatherService with caching (#348)
- **Configurable log levels** in production via localStorage (#395)
- **localStorage SSR guards** using `browser` from `$app/environment` (#404)

### Changed

- **Database migrated from SQLite to PostgreSQL 16 + pgvector** in all environments (#273)
- **DI/repository pattern** implemented, removed legacy UnitOfWork (#37)
- **docker-compose.yml** restructured as production, dev compose with builds
- **DynamicIcon** replaces direct lucide-svelte imports for dynamic icons (#74)
- **GoalCard** extracted from goals page into dedicated component
- **StreakListItem** extracted from streaks page into dedicated component
- **Goals chart** simplified — replaced candlestick with bar chart
- **lint-api** now runs via Docker instead of host Python (#334)
- **sed -i** in Makefile made portable for macOS (#334)
- **AUR PKGBUILD** dependency changed from docker-compose to docker plugin (#331)
- **ADRs updated** to reflect PostgreSQL + pgvector migration (#338)
- **Logger** refactored to allow configurable log levels in production (#395)

### Removed

- **npm/bun publishing** (joidy-cli package)
- **6 dead .svelte components** never imported (#385)
- **4 unused icon packages** from devDependencies (#382)
- **Unused Python dependencies** (aiofiles, gitpython) (#383)
- **TODO.md**, the last stray file in repo root (#332)
- **Deprecated files** from repo root

### Fixed

- **High-priority bugs batch** (#359, #360, #361, #368)
- **6 medium-priority issues** (#273, #252, #274, #270, #271, #266)
- **5 high-priority issues** (#269, #268, #265, #261, #260)
- **DynamicIcon prop name** and note source_path type
- **Streaks hover-only buttons** now visible on mobile/touch devices
- **Onboarding 500 error** by removing invalid vault_path setting
- **Service Worker** no longer intercepts Vite Dev dependencies
- **svelte-check strict typing errors** to unblock CI
- **Worker authentication** and volume mounts for local development
- **Type errors** in folder API logic
- **Real user data fetched after login** instead of hardcoding (#61)
- **CI pipeline** fixed for SQLite tests and Docker builds (#20)
- **CI health check** no longer silenced with `|| true` (#330)
- **localStorage access** without browser check causing SSR errors (#404)
- **Logger silencing all logs** in production including errors (#395)
- **WeatherWidget direct API call** bypassing centralized api.ts (#348)

### Security

- **All containers run as non-root user** (#329)
- **API keys & secrets exposure** fixed (#358, #377, #380)
- **XSS & input sanitization** added (#376, #397, #366)
- **CORS & WebSocket auth** hardened (#326, #325, #378)
- **ai-service hardening** with internal secret validation
- **Auth & security hardening** across all endpoints (#322, #323, #324, #327, #379, #408)
- **Explicit permissions** added to all CI jobs (#330)

## [0.1.0] - 2026-07-30

### Added

- Initial project scaffolding: FastAPI backend, SvelteKit frontend, AI service, worker, Docker Compose setup.
- Note CRUD with Markdown, WikiLink parsing, tags, and AI embeddings.
- Gamification engine: XP, streaks, plant growth stages.
- Goals with temporal types and rollover/snowball failure modes.
- Skill tree auto-generation from tag usage.
- Tag co-occurrence knowledge graph.
- Obsidian vault sync and bidirectional import.
- GitHub OAuth device flow integration.
- Image and file attachments in notes.
- Responsive base layout and mobile streak actions.
- CI pipeline: API tests, frontend typecheck, Docker build smoke test.

[unreleased]: https://github.com/Axel-DaMage/joidy/compare/v2.6.1...HEAD
[2.7.0]: https://github.com/Axel-DaMage/joidy/compare/v2.6.1...v2.7.0
[2.5.0]: https://github.com/Axel-DaMage/joidy/compare/v2.4.4...v2.5.0
[2.3.0]: https://github.com/Axel-DaMage/joidy/compare/v2.2.0...v2.3.0
[2.2.0]: https://github.com/Axel-DaMage/joidy/compare/v2.1.1...v2.2.0
[2.1.1]: https://github.com/Axel-DaMage/joidy/compare/v2.1.0...v2.1.1
[2.1.0]: https://github.com/Axel-DaMage/joidy/compare/v2.0.0-beta.2...v2.1.0
[2.0.0-beta.2]: https://github.com/Axel-DaMage/joidy/compare/v2.0.0-beta.1...v2.0.0-beta.2
[2.0.0-beta.1]: https://github.com/Axel-DaMage/joidy/compare/v2.0.0-beta.0...v2.0.0-beta.1
[2.0.0-beta.0]: https://github.com/Axel-DaMage/joidy/compare/v1.1.0-beta.9...v2.0.0-beta.0
[1.0.0]: https://github.com/Axel-DaMage/joidy/compare/v1.0.0-beta.3...v1.0.0
[1.0.0-beta.3]: https://github.com/Axel-DaMage/joidy/compare/v1.0.0-beta.2...v1.0.0-beta.3
[1.0.0-beta.2]: https://github.com/Axel-DaMage/joidy/compare/v1.0.0-beta.1...v1.0.0-beta.2
[1.0.0-beta.1]: https://github.com/Axel-DaMage/joidy/compare/v1.0.0-beta...v1.0.0-beta.1
[1.0.0-beta]: https://github.com/Axel-DaMage/joidy/compare/v0.2.0...v1.0.0-beta
[0.2.0]: https://github.com/Axel-DaMage/joidy/releases/tag/v0.2.0
[0.1.0]: https://github.com/Axel-DaMage/joidy/releases/tag/v0.1.0
