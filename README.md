<p align="right">
  <a href="README.md"><img src="https://img.shields.io/badge/Español-ES-red?style=flat-square" alt="Español"></a>&nbsp;
  <a href="README.en.md"><img src="https://img.shields.io/badge/English-EN-blue?style=flat-square" alt="English"></a>
</p>

<p align="center">
  <img src="docs/assets/joidy-banner.svg" alt="Joidy — conocimiento personal, gamificado" width="896">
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
    <img src="https://img.shields.io/badge/License-AGPL_v3-10b981?style=flat&labelColor=000000" alt="Licencia">
  </a>
</p>

<p align="center">
  <a href="https://joidy-web.vercel.app/">App Web</a>
  &middot;
  <a href="#docker">Docker</a>
  &middot;
  <a href="#curl">curl</a>
  &middot;
  <a href="#homebrew">Homebrew</a>
  &middot;
  <a href="#aur">AUR</a>
</p>

Sistema de gestión de conocimiento personal con gamificación — notas, metas, planificación y hábitos en un solo dashboard auto-hospedado con funciones de IA.

- **Suite de planificación** — calendario con vistas de mes/semana/agenda/año, tareas drag-and-drop, recurrencia, recordatorios y sync bidireccional con Google Calendar
- **Espacio de metas** — triaje de inbox con contexto de energía, modo de ejecución priorizado, analíticas e historial
- **Notas y conocimiento** — sync con vault de Obsidian, grafo de etiquetas, árbol de habilidades, rachas y gamificación XP
- **Temporizadores** — pomodoro, cronómetro, alarmas y temporizadores paralelos con widget de barra de estado en vivo
- **Integraciones** — conexión Google con un click (Calendar/Tasks/Contacts), Gmail, GitHub, Telegram, Strava, Spotify
- **Chat con IA** — RAG sobre tus propias notas con proveedores Gemini/OpenAI/Anthropic/Cohere/Ollama/OpenRouter

---

## Instalación

**Requisito:** [Docker](https://docs.docker.com/get-started/get-docker/) (incluye Docker Compose).

### Linux / macOS

```bash
curl -fsSL https://raw.githubusercontent.com/Axel-DaMage/joidy/v2.2.1/scripts/install.sh | bash
```

Clona el repo, genera los secretos automáticamente e instala el comando `joidy`. Luego:

```bash
joidy up        # Inicia todos los servicios
# Abre http://localhost:3000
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

### App de escritorio (Linux / Windows)

Shell de escritorio nativo (Tauri 2, ~10 MB) que envuelve el stack de Joidy en
una ventana dedicada — descarga `Joidy_*.AppImage` / `.deb` (Linux) o
`Joidy_*-setup.exe` / `.msi` (Windows) desde
[Releases](https://github.com/Axel-DaMage/joidy/releases). Requiere `joidy up`
primero (es un cliente delgado, sin backend incluido); apúntala a otro servidor
con `JOIDY_SERVER_URL`. Detalles:
[docs/desktop.md](docs/desktop.md).

→ Guía completa de instalación: [INSTALL.md](INSTALL.md)

---

## Requisitos

- [Docker](https://docs.docker.com/get-started/get-docker/) + Docker Compose
- **Windows:** WSL2 (`wsl --install`) — necesario para Docker Desktop

→ Ver [INSTALL.md](INSTALL.md) para instrucciones detalladas por plataforma.

---

## Configuración

Edita `.env` después de clonar:

| Variable | Descripción | Fuente |
|----------|-------------|--------|
| `GEMINI_API_KEY` | Key del servicio de IA | [Google AI Studio](https://aistudio.google.com/app/apikey) |
| `OBSIDIAN_VAULT_PATH` | Ruta a tu vault de Obsidian | ej. `/home/user/Documents/Obsidian` |
| `OBSIDIAN_WEBHOOK_SECRET` | Secreto compartido para auth del webhook de Obsidian | Opcional, cualquier string aleatorio |
| `SECRET_KEY` | Clave de firma de sesiones | Se autogenera en la primera instalación |

Opcionales:

```env
GITHUB_TOKEN=          # Sync con GitHub
GITHUB_USERNAME=
TELEGRAM_BOT_TOKEN=    # Notificaciones
TELEGRAM_ALLOWED_USER_ID=
```

### Conexión con Google

Las integraciones de Google funcionan **out of the box**: Joidy incluye un
cliente OAuth público compartido, así que conectar Calendar, Tasks y Contacts
toma un solo click — sin proyecto de Google Cloud ni credenciales.

Para acceso a **Gmail** o tu propia pantalla de consentimiento, crea un cliente
OAuth en tu propio proyecto de Google Cloud y configura:

```env
GOOGLE_CLIENT_ID=       # Tu OAuth client ID
GOOGLE_CLIENT_SECRET=   # Tu OAuth client secret
GOOGLE_REDIRECT_URI=    # Opcional; se autodetecta en instalaciones localhost
```

Tu propio cliente desbloquea el set completo de scopes (incluido Gmail) con
tus propias cuotas y estado de verificación. Ver [PRIVACY.md](PRIVACY.md) para
cómo cada modo maneja tus datos.

---

## Uso

| Servicio | URL |
|----------|-----|
| App Web | http://localhost:3000 |
| Docs de la API | http://localhost:8000/docs |

### Desarrollo

```bash
make dev       # Hot reload, montaje de código fuente
make stop      # Detiene todos los servicios
make logs      # Ver logs
make test      # Ejecutar tests
make migrate   # Migraciones de base de datos
```

### Ahorro de energía: watchdog de inactividad

En equipos con batería o limitaciones térmicas el stack puede suspenderse
solo cuando nadie lo está usando:

```bash
joidy idle enable     # inicia el vigilante en segundo plano
joidy idle status     # estado del vigilante, última actividad, cuenta atrás
joidy idle disable    # detiene el vigilante (los servicios no se tocan)
joidy wake            # restaura los servicios que estaban corriendo
```

El vigilante sondea las conexiones HTTP establecidas en los puertos
publicados (frontend/api/ai-service/worker), las sesiones activas de
PostgreSQL y los cambios de archivos en el vault. Tras `JOIDY_IDLE_TIMEOUT`
minutos en `.env` (15 por defecto) sin actividad ejecuta el flujo
`joidy sleep` existente y además detiene el frontend — el mayor consumidor
de CPU en reposo. Postgres sigue corriendo por seguridad de datos; puedes
optar por hibernarlo con `joidy idle enable --idle-hibernate-db`. La nueva
actividad durante la suspensión restaura los servicios registrados
automáticamente.

Una unidad systemd de usuario opcional mantiene el vigilante vivo entre
sesiones: `scripts/joidy-idle-watchdog.service` (instrucciones de instalación
dentro del archivo).

### Copias de seguridad de la base de datos

`joidy up` inicia un sidecar `backup` que toma snapshots `pg_dump -Fc`
comprimidos automáticamente — sin acción del usuario. Los dumps se escriben
en `data/backups/` (en el host, fuera del volumen `postgres_data`) con
nombres timestamped y poda por retención. Define `BACKUP_ENABLED=false` en
`.env` para desactivarlo; `make dev` y `docker compose up` simple nunca
inician el sidecar (manual: `docker compose --profile backup up -d backup`).

| Variable | Default | Descripción |
|----------|---------|-------------|
| `BACKUP_SCHEDULE` | `0 3 * * *` | Expresión cron (o `@daily`, `@hourly`, `@weekly`, `@monthly`); evaluada en `USER_TIMEZONE` |
| `BACKUP_RETENTION_DAYS` | `14` | Conservar cada dump esta cantidad de días |
| `BACKUP_RETENTION_WEEKS` | `4` | Además conservar dumps de domingo (`BACKUP_WEEKLY_DAY`) esta cantidad de semanas |
| `JOIDY_BACKUP_DIR` | `<data>/backups` | Directorio del host para los dumps |

```bash
joidy backup                                          # dump manual
joidy restore data/backups/joidy-YYYYMMDD-HHMMSS.dump # restaurar (rechaza con DB en vivo)
joidy restore <file> --force                          # sobrescribir una DB en vivo
make db-backup / make db-restore FILE=<dump>          # lo mismo vía make
make backup-verify   # test round-trip: dump → restore a DB desechable → health check
```

### Sync con Obsidian por webhook

Joidy soporta sync bidireccional con Obsidian. Además del file watcher local
(worker), puedes configurar Obsidian para empujar cambios vía webhook y sync
instantáneo sin polling.

#### Configuración

1. Define `OBSIDIAN_WEBHOOK_SECRET` en `.env` con un string aleatorio
2. Configura un plugin de Obsidian (ej. [Obsidian Webhook](https://github.com/)) para enviar eventos a:

```
POST http://localhost:8000/webhook/obsidian?secret=TU_SECRETO
```

#### Formato del payload

```json
{
  "event": "create",
  "path": "/vault/Mi Nota.md",
  "content": "---\ntitle: Mi Nota\ntags: [python, web]\n---\n# Contenido aquí",
  "mtime": 1700000000
}
```

| Campo | Tipo | Requerido | Descripción |
|-------|------|-----------|-------------|
| `event` | string | sí | `create`, `update` o `delete` |
| `path` | string | sí | Ruta del archivo (calza con `source_path` en la DB) |
| `content` | string | create/update | Contenido completo del archivo (frontmatter + cuerpo) |
| `mtime` | int | no | Tiempo de modificación remoto (Unix timestamp) |

#### Eventos

- **create**: Crea una nota nueva en la DB. Extrae el título del frontmatter o del nombre de archivo, etiquetas del frontmatter + `#tags` inline.
- **update**: Actualiza la nota existente por `source_path`. Si no existe, la crea.
- **delete**: Elimina la nota que calza con `source_path`. No-op si no existe.

#### Autenticación

- Si `OBSIDIAN_WEBHOOK_SECRET` está definido: las requests deben incluir `?secret=<secreto>` como query param
- Si no está definido pero `AUTH_PASSWORD` está configurado: se requiere auth JWT
- Si ninguno está definido (modo dev): no se requiere auth

#### Endpoint legacy

`POST /webhook/obsidian/legacy` — acepta el formato antiguo de payload (`note_id`, `path`, `remote_mtime`) por compatibilidad. Solo registra el estado de sync sin procesar contenido.

---

## Arquitectura

```
.
├── api/              Backend REST FastAPI
├── ai-service/       Servicio de IA (Gemini, OpenAI, etc.)
├── worker/           Tareas en background (sync Obsidian, resúmenes diarios)
├── frontend/         Aplicación web SvelteKit
├── cli/              CLI joidy (install, up, backup, idle…)
├── desktop/          Shell de escritorio Tauri
├── scripts/          Instalación, backups, units systemd
├── docs/             Documentación y ADRs
├── data/             Base de datos, uploads, vault
├── docker-compose.yml
└── Makefile
```

```mermaid
graph LR
    User[Usuario / Navegador]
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

## Inicio rápido

Ver [QUICKSTART.md](QUICKSTART.md) para la guía paso a paso de instalación y onboarding de desarrollo.

## Documentación

- [Instalación detallada](./INSTALL.md)
- [Arquitectura](./docs/architecture.md)
- [Architecture Decision Records](./docs/adr/README.md)
- [Arquitectura del frontend](./docs/frontend.md)
- [Base de datos](./docs/database.md)
- [Solución de problemas](./docs/troubleshooting.md)
- [Índice completo de docs](./docs/index.md)

## Comunidad y legal

- [Contribuir](CONTRIBUTING.md) · [Código de conducta](CODE_OF_CONDUCT.md) · [Seguridad](SECURITY.md) · [Soporte](SUPPORT.md)
- [Política de privacidad](PRIVACY.md) · [Términos de servicio](TERMS.md) · [DCO](DCO)

## Patrocinadores

Joidy es software libre y de código abierto. Si te ahorra tiempo, puedes
apoyar el desarrollo continuo — aporte único o mensual, GitHub Sponsors
preferido:

<p align="center">
  <a href="https://github.com/sponsors/Axel-DaMage">
    <img src="docs/assets/sponsor-github.svg" height="48" alt="Patrocina Joidy en GitHub Sponsors">
  </a>
  &nbsp;
  <a href="mailto:axel.d4mage@gmail.com">
    <img src="docs/assets/sponsor-email.svg" height="48" alt="Email a Axel-DaMage">
  </a>
</p>

El email sirve para facturación, arreglos personalizados o consultas. Elige un
tier en la [página de GitHub Sponsors](https://github.com/sponsors/Axel-DaMage)
— tu apoyo financia directamente servidores, créditos de IA y tiempo de
desarrollo.

## Contribuidores

Gracias a todos los que han contribuido código, documentación, traducciones,
issues y feedback:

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
  <sub>Las contribuciones asistidas por IA son bienvenidas — ver <a href="CONTRIBUTING.md">CONTRIBUTING.md</a>. ·
  <a href="https://github.com/Axel-DaMage/joidy/graphs/contributors">grafo completo de contribuidores</a></sub>
</p>

## Licencia

GNU Affero General Public License v3.0. Ver [LICENSE](LICENSE).
