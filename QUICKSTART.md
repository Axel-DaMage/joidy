# Joidy — Quick Start

El camino más corto depende de tu sistema. Todas las opciones dejan Joidy
corriendo en `http://localhost:3000`.

## Elige tu instalación

| Plataforma | Opción más fácil | Requiere |
|------------|------------------|----------|
| **Windows** | App de escritorio (`Joidy_*-setup.exe` / `.msi`) | Docker Desktop + WSL2 |
| **Linux** | AppImage / `.deb` o paquete **AUR** | Docker |
| **Arch Linux** | `yay -S joidy` (AUR) | Docker |
| **Linux / macOS** | Script de instalación (`curl … install.sh`) | Docker |
| **macOS** | Homebrew | Docker |
| **Cualquier** | Manual: `git clone` + `docker compose up` | Docker + Git |

> **Nota importante:** la app de escritorio es un *cliente delgado* — es la
> interfaz bonita, pero el backend (API, base de datos, workers) sigue siendo
> el stack Docker. Instala primero el backend con `joidy up` y luego abre la app.

## Opción 1 — App de escritorio (la más visual)

Descarga desde [Releases](https://github.com/Axel-DaMage/joidy/releases):

| Plataforma | Artefacto |
|------------|-----------|
| Windows | `Joidy_*-setup.exe` (instalador) o `Joidy_*-setup.msi` |
| Linux | `Joidy_*.AppImage` (portable) o `Joidy_*.deb` |

```bash
# 1. Primero levanta el stack (ver "Opción 3" o usa la CLI):
joidy up

# 2. Abre la app de escritorio — se conecta sola a localhost:3000
```

En Windows sin WSL2 la app de escritorio no puede hablar con Docker; instala
WSL2 (`wsl --install`) o usa el instalador de PowerShell (Opción 4).

## Opción 2 — AUR (Arch Linux)

```bash
yay -S joidy        # o: paru -S joidy
joidy up            # genera .env con secretos y levanta los servicios
```

La primera vez `joidy up` crea `~/.config/joidy/`, genera `SECRET_KEY` y demás
secretos automáticamente, y abre `http://localhost:3000`. El vault se
auto-provisiona en `~/.local/share/joidy/data/vault` — no hay que crear nada a
mano. Edita `~/.config/joidy/.env` para añadir `GEMINI_API_KEY` (IA) u
`OBSIDIAN_VAULT_PATH` (solo si quieres sincronizar una carpeta existente).

## Opción 3 — Script de instalación (Linux / macOS)

```bash
curl -fsSL https://raw.githubusercontent.com/Axel-DaMage/joidy/v2.5.1/scripts/install.sh | bash
joidy up
```

Clona el repo, genera los secretos e instala el comando `joidy` en tu PATH.
Para actualizar: `joidy update`.

## Opción 4 — Windows (PowerShell)

```powershell
# Requiere Docker Desktop con WSL2. Luego:
irm https://raw.githubusercontent.com/Axel-DaMage/joidy/v2.5.1/scripts/install.ps1 | iex
joidy up
```

Alternativa dentro de WSL2 (Ubuntu): usa la Opción 3 tal cual.

## Opción 5 — Homebrew (macOS)

```bash
brew tap Axel-DaMage/homebrew-tap && brew install joidy
joidy up
```

## Opción 6 — Manual (Docker Compose)

```bash
git clone https://github.com/Axel-DaMage/joidy.git && cd joidy
cp .env.example .env
bash scripts/env_bootstrap.sh .env   # genera los secretos obligatorios
docker compose up -d
```

El paso `env_bootstrap.sh` es obligatorio: `docker-compose.yml` marca
`POSTGRES_PASSWORD` e `INTERNAL_SECRET` como `${VAR:?required}`, así que sin
él `docker compose` aborta en el primer arranque. El script rellena
`POSTGRES_PASSWORD`, `INTERNAL_SECRET`, `SECRET_KEY` e `INTERNAL_API_TOKEN`
solo si están vacíos (nunca rota valores existentes) — es el mismo helper que
usan `make setup` y `joidy up`. Si prefieres generarlos a mano:
`openssl rand -hex 24` para `POSTGRES_PASSWORD` y `openssl rand -hex 32` para
`INTERNAL_SECRET`.

Edita `.env` antes de levantar si quieres IA o apuntar a un vault existente
(tabla abajo) — sin `OBSIDIAN_VAULT_PATH` Joidy provisiona `data/vault` con la
estructura inicial en el primer arranque. Abre http://localhost:3000.

---

## Después de instalar — todos los caminos

| Servicio | URL |
|----------|-----|
| App web | http://localhost:3000 |
| API docs | http://localhost:8000/docs |

### Variables de `.env` que importan

| Variable | Descripción | Obligatoria |
|----------|-------------|-------------|
| `SECRET_KEY` | Firma de sesiones | Se autogenera en `joidy up` / `make setup` / `env_bootstrap.sh` |
| `GEMINI_API_KEY` | IA (chat, embeddings, resúmenes) | No — sin ella la IA queda desactivada |
| `OBSIDIAN_VAULT_PATH` | Ruta a un vault existente | No — sin ella Joidy usa su vault integrado auto-provisionado |
| `GOOGLE_CLIENT_ID` / `SECRET` | Google propio (Gmail + scopes completos) | No — el cliente compartido cubre Calendar/Tasks/Contacts sin configurar nada |
| `GITHUB_TOKEN`, `TELEGRAM_BOT_TOKEN` | Otras integraciones | No |

### Primeros pasos en la app

1. Abre http://localhost:3000.
2. Si es la primera vez, elige contraseña maestra o accede con la configurada en `.env`.
3. Crea una nota desde `/notes`.
4. Crea una racha desde `/streaks`.
5. Abre **Ajustes → Integraciones**: Google conecta con un click (cliente
   compartido); el resto pide credenciales propias.

### Comandos del CLI `joidy`

```bash
joidy up        # Inicia todos los servicios
joidy down      # Detiene todo
joidy status    # Estado de los contenedores
joidy logs      # Logs en tiempo real
joidy update    # Descarga las últimas imágenes y recrea contenedores
joidy backup    # Dump manual de PostgreSQL (data/backups/)
joidy idle enable   # Watchdog: suspende el stack tras inactividad
```

---

# Desarrollo (Dev Onboarding)

Guía para contribuir al código fuente.

## Requisitos

- Docker + Docker Compose
- Git
- Node >=22.19 (para el frontend)
- Python 3.12+ (para api/ai-service/worker)

## 1. Clonar y configurar

```bash
git clone https://github.com/Axel-DaMage/joidy.git
cd joidy
```

```bash
cp .env.example .env
```

Variables mínimas para desarrollo:

| Variable | Descripción | Ejemplo |
|----------|-------------|---------|
| `SECRET_KEY` | Clave para firmar sesiones | `openssl rand -hex 32` |
| `OBSIDIAN_VAULT_PATH` | Ruta a un vault existente (opcional — sin ella se usa `data/vault`) | `/home/usuario/Documents/Obsidian` |
| `GEMINI_API_KEY` | API key de Google AI Studio | `...` |

## 2. Levantar los servicios

### Linux / macOS:
```bash
make setup   # crea .env si no existe, directorios de datos y permisos
make dev     # inicia frontend, api, ai-service y worker con hot reload
```

### Windows (PowerShell):
```powershell
powershell -ExecutionPolicy Bypass -File scripts/start.ps1
# o bien, usando el CLI instalado:
joidy up
```

Para parar:

```bash
make stop      # Linux/Mac
joidy down     # Windows/CLI
```

## 3. Flujo de trabajo diario

```bash
make dev        # levanta todo
make logs       # ver logs en tiempo real
make test       # test-api + test-ai + test-worker + test-cli + test-frontend + svelte-check (frontend)
make migrate    # aplica migraciones de base de datos
```

## 4. Arquitectura simplificada

```mermaid
graph LR
    User[Usuario / Navegador]
    FE[Frontend 3000<br/>SvelteKit]
    API[API 8000<br/>FastAPI]
    AI[AI 8002<br/>FastAPI]
    Worker[Worker 8001<br/>asyncio]
    YJS[Yjs 8003<br/>Node + Yjs]
    DB[(PostgreSQL 16 + pgvector)]
    Vault[Obsidian Vault]

    User --> FE
    FE --> API
    FE --> YJS
    YJS --> API
    API --> DB
    API --> AI
    API --> Worker
    Worker --> Vault
    Worker --> API
```

## 5. Estructura del repositorio

```
.
├── api/              # FastAPI: REST, auth, gamificación, integraciones
├── ai-service/       # Servicio IA multiproveedor (embeddings/clasificación/RAG/chat)
├── worker/           # Tareas en background: sync vault, daily writes, git sync
├── yjs/              # Servidor WebSocket Yjs: edición colaborativa en tiempo real
├── frontend/         # SvelteKit + Vite
├── cli/              # CLI `joidy` (install, up, backup, idle…)
├── desktop/          # Shell de escritorio Tauri 2
├── scripts/          # Instalación, backups, units systemd
├── docs/             # Documentación y ADRs
├── data/             # Datos de la app: uploads, logs, backups (no commitear).
│                     # PostgreSQL vive en el volumen Docker `postgres_data`.
├── docker-compose.yml
└── Makefile
```

## 6. Desarrollo sin Docker (no recomendado)

Si prefieres correr sin Docker, necesitas:

- Node >=22.19 en `frontend/` (ver `engines` en `frontend/package.json`): `npm install && npm run dev`
- Python 3.12+ en `api/`: `pip install -r requirements-dev.txt && uvicorn main:app --reload --port 8000`
- Python 3.12+ en `ai-service/`: `pip install -r requirements-dev.txt && uvicorn main:app --reload --port 8002`
- Worker: `pip install -r requirements-dev.txt` y luego `python main.py` dentro de `worker/`

`requirements.txt` contiene solo dependencias de runtime (lo que instala la imagen de producción); `requirements-dev.txt` añade pytest, ruff, mypy y demás herramientas de test/lint necesarias para desarrollo.

Recuerda que la base de datos PostgreSQL (con la extensión `pgvector`) se comparte entre servicios vía `DATABASE_URL`, así que necesitas una instancia accesible (local o remota).

## 7. Convenciones útiles

- Cada servicio tiene su propio `README.md`. La arquitectura general está en `docs/`.
- El frontend usa Svelte stores en `frontend/src/lib/stores/`.
- El backend separa `routers/` (HTTP), `services/` (lógica) y `models/` (SQLAlchemy).
- `make lint` reproduce los gates de CI en el host (sin Docker, vía `scripts/lint.sh`): `compileall` + `ruff check` + `ruff format --check` + `mypy` por servicio + `bandit` + `svelte-check` del frontend + chequeo de docs. El target solo-`compileall` en Docker es `make lint-api`.

## 8. Resolución de problemas comunes

| Síntoma | Solución |
|---------|----------|
| `svelte-kit sync` falla por permisos | `make fix-permissions` |
| La base de datos no tiene tablas | `make migrate` |
| AI no responde | Revisa `GEMINI_API_KEY` en `.env` y los logs de `ai-service` |
| No se sincroniza el vault | Verifica `OBSIDIAN_VAULT_PATH` y permisos de lectura/escritura |
| La app de escritorio no conecta | Ejecuta `joidy up` primero — es un cliente delgado, no incluye backend |

---

Para más detalles técnicos del frontend ver `docs/frontend.md`.
Para la arquitectura general ver `docs/architecture.md`.
Para el esquema de base de datos ver `docs/database.md`.
Para el índice completo de documentación ver `docs/index.md`.
