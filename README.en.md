<p align="right">
  <a href="README.md"><img src="https://img.shields.io/badge/Español-ES-red?style=flat-square" alt="Español"></a>&nbsp;
  <a href="README.en.md"><img src="https://img.shields.io/badge/English-EN-blue?style=flat-square" alt="English"></a>
</p>

<p align="center">
  <img src="docs/assets/joidy-banner.svg" alt="Joidy — personal knowledge, gamified" width="896">
</p>

<p align="center">
  <a href="https://github.com/Axel-DaMage/joidy/actions/workflows/ci.yml">
    <img src="https://img.shields.io/github/actions/workflow/status/Axel-DaMage/joidy/ci.yml?style=flat&labelColor=000000&color=10b981" alt="CI">
  </a>
  <a href="https://github.com/Axel-DaMage/joidy/releases">
    <img src="https://img.shields.io/badge/JOIDY-v2.2.1-blue?style=flat&labelColor=000000" alt="JOIDY v2.2.1">
  </a>
  <a href="https://github.com/Axel-DaMage/joidy/releases">
    <img src="https://img.shields.io/github/v/release/Axel-DaMage/joidy?include_prereleases&sort=semver&style=flat&labelColor=000000&color=10b981" alt="Release">
  </a>
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/License-AGPL_v3-10b981?style=flat&labelColor=000000" alt="License">
  </a>
</p>

<p align="center">
  <a href="https://joidy-web.vercel.app/">Web App</a>
  &middot;
  <a href="#docker">Docker</a>
  &middot;
  <a href="#curl">curl</a>
  &middot;
  <a href="#homebrew">Homebrew</a>
  &middot;
  <a href="#aur">AUR</a>
</p>

Personal knowledge management system with gamification — notes, goals, planning and habits in one self-hosted dashboard with AI-powered features.

- **Planning suite** — calendar with month/week/agenda/year views, drag-and-drop tasks, recurrence, reminders and two-way Google Calendar sync
- **Goals workspace** — inbox triage with energy context, prioritized execution mode, analytics and history
- **Notes & knowledge** — Obsidian vault sync, tags graph, skills tree, streaks and XP gamification
- **Timers** — pomodoro, stopwatch, alarms and parallel timers with a live status-bar widget
- **Integrations** — one-click Google connect (Calendar/Tasks/Contacts), Gmail, GitHub, Telegram, Strava, Spotify
- **AI chat** — RAG over your own notes with Gemini/OpenAI/Anthropic/Cohere/Ollama/OpenRouter providers

---

## Installation

**Prerequisite:** [Docker](https://docs.docker.com/get-started/get-docker/) (includes Docker Compose).

### Linux / macOS

```bash
curl -fsSL https://raw.githubusercontent.com/Axel-DaMage/joidy/v2.2.1/scripts/install.sh | bash
```

Clones the repo, generates secrets automatically and installs the `joidy` command. Then:

```bash
joidy up        # Start all services
# Open http://localhost:3000
```

### Windows

Docker Desktop en Windows requiere WSL2. El camino más simple:

```powershell
# 1. Instala WSL2 con Ubuntu (como Administrador, una sola vez):
wsl --install
# 2. Reinicia y abre Ubuntu desde el menú de inicio, luego pega:
#    curl -fsSL https://raw.githubusercontent.com/Axel-DaMage/joidy/v2.2.1/scripts/install.sh | bash
```

> PowerShell nativo (sin WSL2): `irm https://raw.githubusercontent.com/Axel-DaMage/joidy/v2.2.1/scripts/install.ps1 | iex`

### Otros métodos

```bash
# Homebrew
brew tap Axel-DaMage/homebrew-tap && brew install joidy

# AUR (Arch Linux)
yay -S joidy

# Manual
git clone https://github.com/Axel-DaMage/joidy.git && cd joidy && cp .env.example .env && docker compose up -d
```

### Actualizar

```bash
joidy update    # Descarga las últimas imágenes y recrea los contenedores
```

Tras actualizar el paquete AUR (`yay -Syu joidy`), aplica la nueva release con
`joidy update`. `joidy up` y `joidy restart` también comparan el digest local
con el remoto: en una terminal interactiva preguntan antes de descargar las
imágenes nuevas; sin TTY o sin red avisan y continúan con las imágenes locales.
Usa `JOIDY_SKIP_UPDATE_CHECK=1 joidy up` para omitir la comprobación.

### Desktop app (Linux / Windows)

Native desktop shell (Tauri 2, ~10 MB) that wraps the running Joidy stack in
a dedicated window — download `Joidy_*.AppImage` / `.deb` (Linux) or
`Joidy_*-setup.exe` / `.msi` (Windows) from
[Releases](https://github.com/Axel-DaMage/joidy/releases). Requires `joidy up`
first (it is a thin client, no bundled backend); point it at another server
with `JOIDY_SERVER_URL`. Details:
[docs/desktop.md](docs/desktop.md).

→ Full installation guide: [INSTALL.md](INSTALL.md)

---

## Requirements

- [Docker](https://docs.docker.com/get-started/get-docker/) + Docker Compose
- **Windows:** WSL2 (`wsl --install`) — required for Docker Desktop

→ See [INSTALL.md](INSTALL.md) for detailed per-platform instructions.

---

## Configuration

Edit `.env` after cloning:

| Variable | Description | Source |
|----------|-------------|--------|
| `GEMINI_API_KEY` | AI service key | [Google AI Studio](https://aistudio.google.com/app/apikey) |
| `OBSIDIAN_VAULT_PATH` | Path to your Obsidian vault | e.g. `/home/user/Documents/Obsidian` |
| `OBSIDIAN_WEBHOOK_SECRET` | Shared secret for Obsidian webhook auth | Optional, any random string |
| `SECRET_KEY` | Session signing key | Auto-generated on first setup |

Optional:

```env
GITHUB_TOKEN=          # GitHub sync
GITHUB_USERNAME=
TELEGRAM_BOT_TOKEN=    # Notifications
TELEGRAM_ALLOWED_USER_ID=
```

### Google sign-in

Google integrations work **out of the box**: Joidy ships a shared public OAuth
client, so connecting Calendar, Tasks and Contacts takes one click — no Google
Cloud project or credentials needed.

For **Gmail** access or your own consent screen, create an OAuth client in your
own Google Cloud project and set:

```env
GOOGLE_CLIENT_ID=       # Your OAuth client ID
GOOGLE_CLIENT_SECRET=   # Your OAuth client secret
GOOGLE_REDIRECT_URI=    # Optional; auto-detected for localhost installs
```

Your own client unlocks the full scope set (including Gmail) under your own
quotas and verification status. See [PRIVACY.md](PRIVACY.md) for how each mode
handles your data.

---

## Usage

| Service | URL |
|---------|-----|
| Web App | http://localhost:3000 |
| API Docs | http://localhost:8000/docs |

### Development

```bash
make dev       # Hot reload, source mounts
make stop      # Stop all services
make logs      # View logs
make test      # Run tests
make migrate   # Database migrations
```

### Power saving: idle watchdog

On battery- or thermally-constrained machines the stack can put itself to
sleep when nobody is using it:

```bash
joidy idle enable     # start the background watcher
joidy idle status     # watcher state, last activity, countdown to sleep
joidy idle disable    # stop the watcher (services untouched)
joidy wake            # restore the services that were running before sleep
```

The watcher polls established HTTP connections on the published ports
(frontend/api/ai-service/worker), active PostgreSQL sessions, and file
changes under the vault. After `JOIDY_IDLE_TIMEOUT` minutes in `.env`
(default 15) with no activity it runs the existing `joidy sleep` path and
additionally stops the frontend — the heaviest idle CPU consumer. Postgres
keeps running for data safety; opt into hibernating it with
`joidy idle enable --idle-hibernate-db`. New activity while asleep restores
the recorded services automatically.

An optional systemd user unit keeps the watcher alive across logouts:
`scripts/joidy-idle-watchdog.service` (install notes inside the file).

### Database Backups

`joidy up` starts a `backup` sidecar that automatically takes compressed
`pg_dump -Fc` snapshots — no user action required. Dumps are written to
`data/backups/` (on the host, outside the `postgres_data` volume) with
timestamped filenames and retention pruning. Set `BACKUP_ENABLED=false` in
`.env` to opt out; `make dev` and plain `docker compose up` never start the
sidecar (manual: `docker compose --profile backup up -d backup`).

| Variable | Default | Description |
|----------|---------|-------------|
| `BACKUP_SCHEDULE` | `0 3 * * *` | Cron expression (or `@daily`, `@hourly`, `@weekly`, `@monthly`); evaluated in `USER_TIMEZONE` |
| `BACKUP_RETENTION_DAYS` | `14` | Keep every dump for this many days |
| `BACKUP_RETENTION_WEEKS` | `4` | Additionally keep Sunday dumps (`BACKUP_WEEKLY_DAY`) for this many weeks |
| `JOIDY_BACKUP_DIR` | `<data>/backups` | Host directory for dumps |

```bash
joidy backup                                          # manual dump
joidy restore data/backups/joidy-YYYYMMDD-HHMMSS.dump # restore (refuses on a live DB)
joidy restore <file> --force                          # overwrite a live DB
make db-backup / make db-restore FILE=<dump>          # same via make
make backup-verify   # round-trip test: dump → restore to a throwaway DB → health check
```

### Obsidian Webhook Sync

Joidy supports bidirectional sync with Obsidian. In addition to the local
file watcher (worker), you can configure Obsidian to push changes via webhook
for instant sync without polling.

#### Setup

1. Set `OBSIDIAN_WEBHOOK_SECRET` in `.env` to a random string
2. Configure an Obsidian plugin (e.g. [Obsidian Webhook](https://github.com/)) to send events to:

```
POST http://localhost:8000/webhook/obsidian?secret=YOUR_SECRET
```

#### Payload format

```json
{
  "event": "create",
  "path": "/vault/My Note.md",
  "content": "---\ntitle: My Note\ntags: [python, web]\n---\n# Content here",
  "mtime": 1700000000
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `event` | string | yes | `create`, `update`, or `delete` |
| `path` | string | yes | File path (matches `source_path` in DB) |
| `content` | string | create/update | Full file content (frontmatter + body) |
| `mtime` | int | no | Remote modification time (Unix timestamp) |

#### Events

- **create**: Creates a new note in the DB. Extracts title from frontmatter or filename, tags from frontmatter + inline `#tags`.
- **update**: Updates existing note by `source_path`. If not found, creates it instead.
- **delete**: Deletes the note matching `source_path`. No-op if not found.

#### Authentication

- If `OBSIDIAN_WEBHOOK_SECRET` is set: requests must include `?secret=<secret>` query param
- If not set but `AUTH_PASSWORD` is configured: JWT auth required
- If neither is set (dev mode): no auth required

#### Legacy endpoint

`POST /webhook/obsidian/legacy` — accepts the old payload format (`note_id`, `path`, `remote_mtime`) for backward compatibility. Only records sync state without processing content.

---

## Architecture

```
.
├── api/              FastAPI REST backend
├── ai-service/       AI service (Gemini, OpenAI, etc.)
├── worker/           Background tasks (Obsidian sync, daily summaries)
├── frontend/         SvelteKit web application
├── cli/              joidy CLI (install, up, backup, idle…)
├── desktop/          Tauri desktop shell
├── scripts/          Install, backups, systemd units
├── docs/             Documentation & ADRs
├── data/             Database, uploads, vault
├── docker-compose.yml
└── Makefile
```

```mermaid
graph LR
    User[User / Browser]
    FE[Frontend 3000<br/>SvelteKit]
    API[API 8000<br/>FastAPI]
    AI[AI 8002<br/>FastAPI]
    Worker[Worker 8001<br/>asyncio]
    DB[(PostgreSQL 16 + pgvector)]
    Vault[Obsidian Vault]

    User --> FE
    FE --> API
    API --> DB
    API --> AI
    API --> Worker
    Worker --> Vault
    Worker --> API
```

---

## Quick Start

See [QUICKSTART.md](QUICKSTART.md) for a step-by-step dev onboarding guide.

## Documentation

- [Detailed installation](./INSTALL.md)
- [Architecture](./docs/architecture.md)
- [Architecture Decision Records](./docs/adr/README.md)
- [Frontend Architecture](./docs/frontend.md)
- [Database](./docs/database.md)
- [Troubleshooting](./docs/troubleshooting.md)
- [Full docs index](./docs/index.md)

## Community & Legal

- [Contributing](CONTRIBUTING.md) · [Code of Conduct](CODE_OF_CONDUCT.md) · [Security](SECURITY.md) · [Support](SUPPORT.md)
- [Privacy Policy](PRIVACY.md) · [Terms of Service](TERMS.md) · [DCO](DCO)

## Sponsors

Joidy is free and open-source. If it saves you time, you can support ongoing
development — one-time or monthly, GitHub Sponsors preferred:

<p align="center">
  <a href="https://github.com/sponsors/Axel-DaMage">
    <img src="docs/assets/sponsor-github.svg" height="48" alt="Sponsor Joidy on GitHub Sponsors">
  </a>
  &nbsp;
  <a href="mailto:axel.d4mage@gmail.com">
    <img src="docs/assets/sponsor-email.svg" height="48" alt="Email Axel-DaMage">
  </a>
</p>

Email works for invoicing, custom arrangements or questions. Pick a tier on
the [GitHub Sponsors page](https://github.com/sponsors/Axel-DaMage) — your
support directly funds servers, AI credits and development time.

## Contributors

Thanks to everyone who has contributed code, documentation, translations,
issues and feedback:

<p align="center">
  <a href="https://github.com/Axel-DaMage"><img src="https://avatars.githubusercontent.com/u/178504369?v=4" width="56" alt="@Axel-DaMage" title="@Axel-DaMage"><br><sub>@Axel-DaMage</sub></a>&nbsp;&nbsp;
  <a href="https://github.com/apps/dependabot"><img src="https://avatars.githubusercontent.com/in/29110?v=4" width="56" alt="dependabot[bot]" title="dependabot[bot]"><br><sub>dependabot</sub></a>&nbsp;&nbsp;
  <a href="https://github.com/apps/devin-ai-integration"><img src="https://avatars.githubusercontent.com/in/811515?v=4" width="56" alt="devin-ai-integration[bot]" title="devin-ai-integration[bot]"><br><sub>devin-ai</sub></a>&nbsp;&nbsp;
  <a href="https://github.com/VECTORG99"><img src="https://avatars.githubusercontent.com/u/205457455?v=4" width="56" alt="@VECTORG99" title="@VECTORG99"><br><sub>@VECTORG99</sub></a>&nbsp;&nbsp;
  <a href="https://github.com/hermes-agent"><img src="https://avatars.githubusercontent.com/u/291384122?v=4" width="56" alt="@hermes-agent" title="@hermes-agent"><br><sub>@hermes-agent</sub></a>&nbsp;&nbsp;
  <a href="https://github.com/Sebithaz-dev"><img src="https://avatars.githubusercontent.com/u/172279538?v=4" width="56" alt="@Sebithaz-dev" title="@Sebithaz-dev"><br><sub>@Sebithaz-dev</sub></a>&nbsp;&nbsp;
  <a href="https://github.com/forsaker"><img src="https://avatars.githubusercontent.com/u/19659050?v=4" width="56" alt="@forsaker" title="@forsaker"><br><sub>@forsaker</sub></a>
</p>

<p align="center">
  <sub>AI-assisted contributions are welcome — see <a href="CONTRIBUTING.md">CONTRIBUTING.md</a>. ·
  <a href="https://github.com/Axel-DaMage/joidy/graphs/contributors">full contributors graph</a></sub>
</p>

## License

GNU Affero General Public License v3.0. See [LICENSE](LICENSE).
