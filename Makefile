.PHONY: help setup dev dev-d dev-reset prod stop restart logs logs-api logs-ai logs-worker build clean backup restore db-backup db-restore backup-verify sbom api-docs shell-api shell-worker migrate db-health test-api test-ai test-frontend test-frontend-e2e e2e-local test-frontend-check test lint lint-api docs-check fix-permissions install-deps doctor start

COMPOSE_PROJECT ?= joidy
DOCKER_COMPOSE := $(shell command -v docker-compose >/dev/null 2>&1 && echo "docker-compose" || (command -v docker >/dev/null 2>&1 && echo "docker compose" || (command -v podman-compose >/dev/null 2>&1 && echo "podman-compose" || (command -v podman >/dev/null 2>&1 && echo "podman compose" || echo "docker compose"))))
PLATFORM := $(shell uname -s | tr '[:upper:]' '[:lower:]')
# Portable sed in-place: GNU sed uses -i, BSD sed (macOS) needs -i ''
SED_INPLACE := $(shell sed --version >/dev/null 2>&1 && echo "sed -i" || echo "sed -i ''")

# Read a single KEY=value from .env WITHOUT sourcing the file (#1312).
# `. .env` used to execute $(...) and backticks inside values — a poisoned
# .env (e.g. written through the settings API) turned the next `make` run into
# host command execution. grep|cut returns the raw text, never evaluated.
# tail -n1 mirrors services/env_file.read_env()'s last-wins semantics.
env_key = $$(grep -E '^$(1)=' .env 2>/dev/null | tail -n1 | cut -d'=' -f2-)

# Host UID/GID passed to the dev compose overlay so dev containers run as the
# host user and bind-mounted artifacts (.svelte-kit, data/logs) never need sudo
# to clean (#886). Resolved by make (not the shell) to avoid bash's readonly UID.
HOST_UID := $(shell id -u)
HOST_GID := $(shell id -g)

# Commit sha shown in the dev-mode status bar — the dev frontend bind-mounts
# ./frontend without .git, so the compose env var is the only source (#1511).
GIT_SHA := $(shell git rev-parse --short HEAD 2>/dev/null)
export GIT_SHA

RED := \033[0;31m
GREEN := \033[0;32m
YELLOW := \033[0;33m
BLUE := \033[0;34m
NC := \033[0m

# ─────────────────────────────────────────────────
# Joidy Makefile
# Usage: make <command>
# ─────────────────────────────────────────────────

help: ## Show this help
	@echo ""
	@echo "$(BLUE)Joidy - Personal Knowledge Management System$(NC)"
	@echo ""
	@echo "$(YELLOW)Quick Start (Linux/Mac):$(NC)"
	@echo "  make start            🚀 Setup + start all services (interactive)"
	@echo "  make doctor           Verify prerequisites"
	@echo "  make install-deps     Check Docker installation"
	@echo ""
	@echo "$(YELLOW)Basic Commands:$(NC)"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-15s %s\n", $$1, $$2}'
	@echo ""
	@echo "$(YELLOW)Windows Users:$(NC)"
	@echo "  Use start.ps1 instead of make start"
	@echo "  Run: powershell -ExecutionPolicy Bypass -File start.ps1"
	@echo "────────────────────────────────────────────────────"

setup: ## First-time setup: copy .env, create data directories
	@echo ""
	@echo "── $(BLUE)Joidy Setup$(NC) ────────────────────────────────"
	@mkdir -p data/db data/uploads data/vault data/backups data/logs
	@if [ ! -f .env ]; then \
		cp .env.example .env; \
		echo "$(GREEN)✓$(NC) Created .env from .env.example"; \
		echo ""; \
		echo "$(YELLOW)Next steps:$(NC)"; \
		echo "  1. Edit .env with your API keys"; \
		echo "     - GEMINI_API_KEY: get free at https://aistudio.google.com/"; \
		echo "     - OBSIDIAN_VAULT_PATH: path to your vault (supports ~, e.g. ~/Documentos/notas/mi-vault)"; \
		echo "  2. Run: make dev"; \
	else \
		echo "$(GREEN)✓$(NC) .env already exists"; \
		echo "  Run 'make doctor' to check your configuration"; \
	fi
	@POSTGRES_PASSWORD=$(call env_key,POSTGRES_PASSWORD); \
	if [ -z "$$POSTGRES_PASSWORD" ]; then \
		NEW_PW=$$(openssl rand -hex 24 2>/dev/null || python3 -c "import secrets; print(secrets.token_hex(24))" 2>/dev/null || echo "dev_pw_$$(date +%s)"); \
		$(SED_INPLACE) "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$$NEW_PW|" .env; \
		echo "$(GREEN)✓$(NC) Generated POSTGRES_PASSWORD"; \
	fi
	@INTERNAL_SECRET=$(call env_key,INTERNAL_SECRET); \
	if [ -z "$$INTERNAL_SECRET" ]; then \
		NEW_IS=$$(openssl rand -hex 32 2>/dev/null || python3 -c "import secrets; print(secrets.token_hex(32))" 2>/dev/null || echo "dev_internal_$$(date +%s)"); \
		if grep -qE '^#?INTERNAL_SECRET=' .env; then \
			$(SED_INPLACE) -E "s|^#?INTERNAL_SECRET=.*|INTERNAL_SECRET=$$NEW_IS|" .env; \
		else \
			printf '\nINTERNAL_SECRET=%s\n' "$$NEW_IS" >> .env; \
		fi; \
		echo "$(GREEN)✓$(NC) Generated INTERNAL_SECRET"; \
	fi
	@INTERNAL_API_TOKEN=$(call env_key,INTERNAL_API_TOKEN); \
	if [ -z "$$INTERNAL_API_TOKEN" ]; then \
		NEW_TOKEN=$$(openssl rand -hex 32 2>/dev/null || python3 -c "import secrets; print(secrets.token_hex(32))" 2>/dev/null || echo "dev_tok_$$(date +%s)"); \
		if grep -qE '^INTERNAL_API_TOKEN=' .env; then \
			$(SED_INPLACE) "s|^INTERNAL_API_TOKEN=.*|INTERNAL_API_TOKEN=$$NEW_TOKEN|" .env; \
		else \
			echo "INTERNAL_API_TOKEN=$$NEW_TOKEN" >> .env; \
		fi; \
		echo "$(GREEN)✓$(NC) Generated INTERNAL_API_TOKEN"; \
	fi
	@chmod 600 .env 2>/dev/null || true
	@echo ""
	@echo "Or use 'make start' for a guided setup + start!"
	@echo "────────────────────────────────────────────────────"

dev: ## Start all services in development mode (with hot reload)
	@if [ ! -f .env ]; then echo "Run 'make setup' first"; exit 1; fi
	@mkdir -p data/db data/uploads data/vault data/backups data/logs
	@OBSIDIAN_VAULT_PATH=$(call env_key,OBSIDIAN_VAULT_PATH); \
	case "$$OBSIDIAN_VAULT_PATH" in ~/*) export OBSIDIAN_VAULT_PATH="$(HOME)/$${OBSIDIAN_VAULT_PATH#~/}";; ~) export OBSIDIAN_VAULT_PATH="$(HOME)";; esac; \
	env UID=$(HOST_UID) GID=$(HOST_GID) $(DOCKER_COMPOSE) -p $(COMPOSE_PROJECT) -f docker-compose.yml -f docker-compose.dev.yml --profile ai up --build

dev-d: ## Start all services in development mode (detached)
	@if [ ! -f .env ]; then echo "Run 'make setup' first"; exit 1; fi
	@mkdir -p data/db data/uploads data/vault data/backups data/logs
	@OBSIDIAN_VAULT_PATH=$(call env_key,OBSIDIAN_VAULT_PATH); \
	case "$$OBSIDIAN_VAULT_PATH" in ~/*) export OBSIDIAN_VAULT_PATH="$(HOME)/$${OBSIDIAN_VAULT_PATH#~/}";; ~) export OBSIDIAN_VAULT_PATH="$(HOME)";; esac; \
	env UID=$(HOST_UID) GID=$(HOST_GID) $(DOCKER_COMPOSE) -p $(COMPOSE_PROJECT) -f docker-compose.yml -f docker-compose.dev.yml --profile ai up --build -d

dev-reset: ## Recreate all services in development mode from scratch (one command)
	@if [ ! -f .env ]; then echo "Run 'make setup' first"; exit 1; fi
	@mkdir -p data/db data/uploads data/vault data/backups data/logs
	@OBSIDIAN_VAULT_PATH=$(call env_key,OBSIDIAN_VAULT_PATH); \
	case "$$OBSIDIAN_VAULT_PATH" in ~/*) export OBSIDIAN_VAULT_PATH="$(HOME)/$${OBSIDIAN_VAULT_PATH#~/}";; ~) export OBSIDIAN_VAULT_PATH="$(HOME)";; esac; \
	env UID=$(HOST_UID) GID=$(HOST_GID) $(DOCKER_COMPOSE) -p $(COMPOSE_PROJECT) -f docker-compose.yml -f docker-compose.dev.yml --profile ai down --remove-orphans --volumes
	@OBSIDIAN_VAULT_PATH=$(call env_key,OBSIDIAN_VAULT_PATH); \
	case "$$OBSIDIAN_VAULT_PATH" in ~/*) export OBSIDIAN_VAULT_PATH="$(HOME)/$${OBSIDIAN_VAULT_PATH#~/}";; ~) export OBSIDIAN_VAULT_PATH="$(HOME)";; esac; \
	env UID=$(HOST_UID) GID=$(HOST_GID) $(DOCKER_COMPOSE) -p $(COMPOSE_PROJECT) -f docker-compose.yml -f docker-compose.dev.yml --profile ai up --build -d --force-recreate --remove-orphans --wait
	@echo "✓ Services recreated. Use 'make logs' to follow output."

# NOTE: `joidy up` (scripts/joidy.sh) remains the full-featured prod path —
# it also resolves free ports, exports JOIDY_ENV_FILE/JOIDY_DATA_DIR and
# layers the power-management overlay. This target covers the common clone
# case: project name + ai/backup profile flags read from .env.
prod: ## Start all services in production mode (prefer `joidy up` for port fallback + power mgmt)
	@if [ ! -f .env ]; then echo "Run 'make setup' first"; exit 1; fi
	@mkdir -p data/db data/uploads data/vault data/backups data/logs
	@OBSIDIAN_VAULT_PATH=$(call env_key,OBSIDIAN_VAULT_PATH); \
	case "$$OBSIDIAN_VAULT_PATH" in ~/*) export OBSIDIAN_VAULT_PATH="$(HOME)/$${OBSIDIAN_VAULT_PATH#~/}";; ~) export OBSIDIAN_VAULT_PATH="$(HOME)";; esac; \
	PROFILES=""; \
	if [ "$(call env_key,AI_SERVICE_ENABLED)" = "true" ]; then PROFILES="$$PROFILES --profile ai"; fi; \
	if [ "$(call env_key,BACKUP_ENABLED)" != "false" ]; then PROFILES="$$PROFILES --profile backup"; fi; \
	$(DOCKER_COMPOSE) -p $(COMPOSE_PROJECT) $$PROFILES up --build -d

stop: ## Stop all services
	$(DOCKER_COMPOSE) down

restart: ## Restart all services
	$(DOCKER_COMPOSE) restart

logs: ## Tail logs from all services
	$(DOCKER_COMPOSE) logs -f

logs-api: ## Tail API logs
	$(DOCKER_COMPOSE) logs -f api

logs-ai: ## Tail AI service logs
	$(DOCKER_COMPOSE) logs -f ai-service

logs-worker: ## Tail worker logs
	$(DOCKER_COMPOSE) logs -f worker

build: ## Rebuild all Docker images
	$(DOCKER_COMPOSE) build --no-cache

clean: ## Stop services and remove containers, __pycache__ and MCP logs (keeps named volumes and data/)
	$(DOCKER_COMPOSE) down --remove-orphans
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	find . -type d -name .playwright-mcp -prune -exec rm -rf {} +
	find . -type f -name '*.py[co]' -delete

backup: ## Backup all user data to a timestamped archive
	@BACKUP_FILE="joidy-backup-$$(date +%Y-%m-%d_%H-%M-%S).tar.gz"; \
	tar -czf $$BACKUP_FILE data/; \
	echo "✓ Backup saved to $$BACKUP_FILE"

# FILE travels to the recipe through the environment (target-specific export),
# not through textual $(FILE) expansion — quotes/spaces/dashes in the value
# can no longer break out of the shell quoting or inject tar options (#1326).
# `-f` consumes the archive name verbatim, so a FILE starting with '-' is also
# safe; --no-same-owner keeps an untrusted archive from chowning files when
# restored as root.
restore: export FILE := $(FILE)
restore: ## Restore from a backup file: make restore FILE=joidy-backup-xxx.tar.gz
	@test -n "$$FILE" || { echo "Usage: make restore FILE=joidy-backup-xxx.tar.gz" >&2; exit 1; }
	@test -f "$$FILE" || { echo "Backup file not found: $$FILE" >&2; exit 1; }
	tar -xz --no-same-owner -f "$$FILE"
	@echo "✓ Restored from $$FILE"

db-backup: ## Dump the database (pg_dump -Fc) to the backups dir — same as `joidy backup`
	bash scripts/joidy.sh backup

db-restore: export FILE := $(FILE)
db-restore: ## Restore a database dump: make db-restore FILE=data/backups/joidy-*.dump [FORCE=1]
	@test -n "$$FILE" || { echo "Usage: make db-restore FILE=<dump file> [FORCE=1]" >&2; exit 1; }
	bash scripts/joidy.sh restore "$$FILE" $(if $(FORCE),--force,)

backup-verify: ## Round-trip test: dump → restore into throwaway DB → health check (needs a running stack)
	COMPOSE_PROJECT_NAME=$(COMPOSE_PROJECT) bash scripts/backup_verify.sh

api-docs: ## Regenerate the endpoint index in docs/api.md from the API's OpenAPI schema (#1999)
	env UID=$(HOST_UID) GID=$(HOST_GID) $(DOCKER_COMPOSE) -f docker-compose.yml -f docker-compose.dev.yml run --rm --no-deps -v "$(CURDIR)/docs:/docs" api python scripts/gen_api_reference.py --doc /docs/api.md

sbom: ## Generate SPDX + CycloneDX SBOMs and THIRD-PARTY-NOTICES for all services into ./sbom/
	bash scripts/generate_sbom.sh --mode source --out-dir sbom
	python3 scripts/generate_notices.py --output sbom/THIRD-PARTY-NOTICES.txt sbom/*.cdx.json

shell-api: ## Open a shell in the api container
	$(DOCKER_COMPOSE) exec api bash

shell-worker: ## Open a shell in the worker container
	$(DOCKER_COMPOSE) exec worker bash

migrate: ## Run Alembic migrations up to head in api container
	$(DOCKER_COMPOSE) -f docker-compose.yml -f docker-compose.dev.yml run --rm api sh -c "cd /app && alembic -c /app/alembic.ini upgrade head"

db-health: ## Verify migration head and required core tables
	$(DOCKER_COMPOSE) -f docker-compose.yml -f docker-compose.dev.yml run --rm api sh -c "cd /app && alembic -c /app/alembic.ini current && PYTHONPATH=/app python scripts/verify_db_health.py"

test-api: ## Run all API unit tests via pytest (parallel: one joidy_test_gwN DB per worker, #996)
	$(DOCKER_COMPOSE) -f docker-compose.yml -f docker-compose.dev.yml run --rm api sh -c "cd /app && pytest -n auto --durations=20 --cov --cov-report=term-missing"

test-ai: ## Run all AI service unit tests via pytest (parallel: -n auto, matches CI; suite is xdist-safe — no shared state/ports/files)
	$(DOCKER_COMPOSE) -f docker-compose.yml -f docker-compose.dev.yml run --rm ai-service sh -c "cd /app && python -m pytest tests/ -v -n auto"

test-frontend: ## Run frontend unit tests (vitest) inside Docker
	$(DOCKER_COMPOSE) -f docker-compose.yml -f docker-compose.dev.yml run --rm frontend npm run test:run

test-frontend-e2e: ## Run frontend E2E tests (Playwright) — requires the dev stack running (make dev)
	$(DOCKER_COMPOSE) -f docker-compose.yml -f docker-compose.dev.yml run --rm frontend npx playwright test

e2e-local: ## Reproduce the CI e2e stack locally (docker-compose.e2e-ci.yml + same env/health gating). Usage: make e2e-local [SHARD=1/4] [KEEP_UP=1] [ARGS="--grep x"]
	bash scripts/e2e-local.sh

test-frontend-check: ## Run frontend typechecking (svelte-check) inside Docker
	$(DOCKER_COMPOSE) -f docker-compose.yml -f docker-compose.dev.yml run --rm frontend npm run check

test: test-api test-ai test-frontend test-frontend-check ## Run all unit/typecheck suites (API + AI service + Frontend). E2E is separate: make test-frontend-e2e (needs make dev running)

lint-api: ## Docker fallback: compileall syntax check in each backend container (prefer `make lint`)
	$(DOCKER_COMPOSE) -f docker-compose.yml -f docker-compose.dev.yml run --rm api python -m compileall -q /app || (echo "Syntax errors found in api"; exit 1)
	$(DOCKER_COMPOSE) -f docker-compose.yml -f docker-compose.dev.yml run --rm ai-service python -m compileall -q /app || (echo "Syntax errors found in ai-service"; exit 1)
	$(DOCKER_COMPOSE) -f docker-compose.yml -f docker-compose.dev.yml run --rm worker python -m compileall -q /app || (echo "Syntax errors found in worker"; exit 1)

lint: ## Lint like CI on the host (no Docker): compileall + ruff + ruff format --check + mypy + bandit + frontend svelte-check + docs-check
	bash scripts/lint.sh

docs-check: ## Check docs for broken links/paths, env-var drift and locale key parity
	python3 scripts/check_docs.py

fix-permissions: ## Clean Docker artifacts and fix project permissions (no sudo needed since #886)
	bash scripts/fix-permissions.sh

# ─────────────────────────────────────────────────
# Quick Start Commands (Linux/Mac)
# ─────────────────────────────────────────────────

install-deps: ## Check and show Docker installation instructions
	@echo ""
	@echo "── $(BLUE)Checking Docker...$(NC) ────────────────────────────"
	@if command -v docker &> /dev/null; then \
		echo "$(GREEN)✓$(NC) Docker is installed"; \
		docker --version; \
	else \
		echo "$(RED)✗$(NC) Docker is not installed"; \
		echo ""; \
		echo "$(YELLOW)Install Docker:$(NC)"; \
		echo "  macOS:  https://docs.docker.com/desktop/install/mac-install/"; \
		echo "  Linux:  https://docs.docker.com/engine/install/"; \
		echo "  Windows: https://docs.docker.com/desktop/install/windows-install/"; \
	fi
	@echo ""
	@if command -v docker compose &> /dev/null; then \
		echo "$(GREEN)✓$(NC) Docker Compose is available"; \
	elif docker compose version &> /dev/null; then \
		echo "$(GREEN)✓$(NC) Docker Compose (plugin) is available"; \
	else \
		echo "$(RED)✗$(NC) Docker Compose is not available"; \
	fi
	@echo ""

doctor: ## Verify all prerequisites are met
	@echo "── $(BLUE)Joidy Doctor$(NC) ────────────────────────────────────"
	@echo ""
	@echo "Checking prerequisites..."
	@echo ""
	@EXIT_CODE=0; \
	if command -v docker &> /dev/null; then \
		echo "$(GREEN)✓$(NC) Docker: $$(docker --version | head -n1)"; \
		if command -v docker-compose &> /dev/null || docker compose version &> /dev/null; then \
			echo "$(GREEN)✓$(NC) Docker Compose: available"; \
		else \
			echo "$(RED)✗$(NC) Docker Compose not found"; \
			EXIT_CODE=1; \
		fi; \
	elif command -v podman &> /dev/null; then \
		echo "$(GREEN)✓$(NC) Podman: $$(podman --version | head -n1)"; \
		if command -v podman-compose &> /dev/null || podman compose version &> /dev/null; then \
			echo "$(GREEN)✓$(NC) Podman Compose: available"; \
		else \
			echo "$(RED)✗$(NC) Podman Compose not found"; \
			EXIT_CODE=1; \
		fi; \
	else \
		echo "$(RED)✗$(NC) Neither Docker nor Podman found"; \
		EXIT_CODE=1; \
	fi; \
	if ! command -v make &> /dev/null; then \
		echo "$(RED)✗$(NC) make not found"; \
		EXIT_CODE=1; \
	else \
		echo "$(GREEN)✓$(NC) make found"; \
	fi; \
	if ! command -v python3 &> /dev/null; then \
		echo "$(YELLOW)⚠$(NC) python3 not found (optional, but recommended)"; \
	else \
		echo "$(GREEN)✓$(NC) python3 found"; \
	fi; \
	if ! command -v npm &> /dev/null; then \
		echo "$(YELLOW)⚠$(NC) npm not found (optional, but recommended for frontend)"; \
	else \
		echo "$(GREEN)✓$(NC) npm found"; \
	fi; \
	echo ""; \
	if [ ! -f .env ]; then \
		echo "$(YELLOW)⚠$(NC) .env file not found"; \
		echo "  Run: make setup"; \
		EXIT_CODE=1; \
	else \
		echo "$(GREEN)✓$(NC) .env exists"; \
	fi; \
	echo ""; \
	GEMINI_API_KEY=$(call env_key,GEMINI_API_KEY); \
	OBSIDIAN_VAULT_PATH=$(call env_key,OBSIDIAN_VAULT_PATH); \
	if [ -z "$$GEMINI_API_KEY" ] || [ "$$GEMINI_API_KEY" = "your_gemini_api_key_here" ]; then \
		echo "$(YELLOW)⚠$(NC) GEMINI_API_KEY not configured"; \
		echo "  Get free key at: https://aistudio.google.com/"; \
		EXIT_CODE=1; \
	else \
		echo "$(GREEN)✓$(NC) GEMINI_API_KEY configured"; \
	fi; \
	if [ -z "$$OBSIDIAN_VAULT_PATH" ] || [ "$$OBSIDIAN_VAULT_PATH" = "/path/to/your/obsidian/vault" ] || [ "$$OBSIDIAN_VAULT_PATH" = "~/Documentos/notas/mi-vault" ]; then \
		echo "$(YELLOW)⚠$(NC) OBSIDIAN_VAULT_PATH not configured"; \
		EXIT_CODE=1; \
	else \
		echo "$(GREEN)✓$(NC) OBSIDIAN_VAULT_PATH: $$OBSIDIAN_VAULT_PATH"; \
		VAULT_CHECK="$$OBSIDIAN_VAULT_PATH"; \
		case "$$VAULT_CHECK" in ~/*) VAULT_CHECK="$(HOME)/$${VAULT_CHECK#~/}";; ~) VAULT_CHECK="$(HOME)";; esac; \
		if [ -d "$$VAULT_CHECK" ]; then \
			echo "$(GREEN)  ✓ Vault directory exists$(NC)"; \
		else \
			echo "$(YELLOW)  ⚠ Vault directory does not exist yet$(NC)"; \
		fi; \
	fi; \
	echo ""; \
	if [ -d "./data/db" ]; then \
		echo "$(GREEN)✓$(NC) data/db directory exists"; \
	else \
		echo "$(YELLOW)⚠$(NC) data/db directory not found"; \
	fi; \
	echo ""; \
	if [ -d "frontend/.svelte-kit" ]; then \
		if [ -e "frontend/.svelte-kit/env.d.ts" ] && [ ! -w "frontend/.svelte-kit/env.d.ts" ]; then \
			echo "$(YELLOW)⚠$(NC) frontend/.svelte-kit/env.d.ts is not writable (legacy root-owned)"; \
			echo "  The frontend dev container will crash on start with EACCES."; \
			echo "  One-time cleanup (then never again, dev runs as your UID since #886):"; \
			echo "    sudo chown -R \"\$$(id -u):\$$(id -g)\" frontend/.svelte-kit"; \
			EXIT_CODE=1; \
		elif [ ! -w "frontend/.svelte-kit" ]; then \
			echo "$(YELLOW)⚠$(NC) frontend/.svelte-kit is not writable (legacy root-owned)"; \
			echo "  One-time cleanup (then never again, dev runs as your UID since #886):"; \
			echo "    sudo chown -R \"\$$(id -u):\$$(id -g)\" frontend/.svelte-kit"; \
			EXIT_CODE=1; \
		else \
			echo "$(GREEN)✓$(NC) frontend/.svelte-kit is writable"; \
		fi; \
	else \
		echo "$(GREEN)✓$(NC) frontend/.svelte-kit will be generated on first start"; \
	fi; \
	echo ""; \
	if [ $$EXIT_CODE -eq 0 ]; then \
		echo "$(GREEN)All checks passed! Run 'make dev' to start.$(NC)"; \
	else \
		echo "$(YELLOW)Please fix the issues above before starting.$(NC)"; \
	fi; \
	exit $$EXIT_CODE

start: ## 🚀 Quick start: setup + start all services
	@echo ""
	@echo "── $(BLUE)Joidy Quick Start$(NC) ────────────────────────────────"
	@echo ""
	@if ! command -v docker &> /dev/null && ! command -v podman &> /dev/null; then \
		echo "$(RED)Neither Docker nor Podman is installed.$(NC)"; \
		echo ""; \
		echo "$(YELLOW)Please install Docker or Podman first:$(NC)"; \
		echo "  Docker:  https://docs.docker.com/engine/install/"; \
		echo "  Podman:  https://podman.io/docs/installation"; \
		echo ""; \
		exit 1; \
	fi
	@if ! command -v docker-compose &> /dev/null && ! docker compose version &> /dev/null && ! command -v podman-compose &> /dev/null && ! podman compose version &> /dev/null; then \
		echo "$(RED)Container Compose tool is not available.$(NC)"; \
		exit 1; \
	fi
	@echo "Step 1: Setting up environment..."
	@mkdir -p data/db data/uploads data/vault data/backups data/logs
	@if [ ! -f .env ]; then \
		cp .env.example .env; \
		echo "  ✓ Created .env from .env.example"; \
	fi
	@if [ ! -f .env ]; then \
		echo "$(RED)Failed to create .env$(NC)"; \
		exit 1; \
	fi
	@GEMINI_API_KEY=$(call env_key,GEMINI_API_KEY); \
	if [ -z "$$GEMINI_API_KEY" ] || [ "$$GEMINI_API_KEY" = "your_gemini_api_key_here" ]; then \
		echo ""; \
		echo "$(YELLOW)⚠ GEMINI_API_KEY not set in .env$(NC)"; \
		echo "  Get your free key at: https://aistudio.google.com/"; \
		echo "  Then edit .env and add your key"; \
		echo ""; \
		echo -n "$(BLUE)Continue without AI features? (y/N)$(NC): "; \
		read -r CONTINUE; \
		if [ "$$CONTINUE" != "y" ] && [ "$$CONTINUE" != "Y" ]; then \
			echo "Aborted."; \
			exit 1; \
		fi; \
	fi
	@OBSIDIAN_VAULT_PATH=$(call env_key,OBSIDIAN_VAULT_PATH); \
	if [ -z "$$OBSIDIAN_VAULT_PATH" ] || [ "$$OBSIDIAN_VAULT_PATH" = "/path/to/your/obsidian/vault" ] || [ "$$OBSIDIAN_VAULT_PATH" = "~/Documentos/notas/mi-vault" ]; then \
		echo ""; \
		echo "$(YELLOW)⚠ OBSIDIAN_VAULT_PATH not set in .env$(NC)"; \
		echo "  Enter the path to your Obsidian vault (supports ~):"; \
		echo "  (e.g., ~/Documentos/notas/mi-vault or /home/username/Documents/Obsidian)"; \
		echo ""; \
		echo -n "$(BLUE)Vault path (or press Enter to skip):$(NC) "; \
		read -r VAULT_PATH; \
		if [ -n "$$VAULT_PATH" ]; then \
			$(SED_INPLACE) "s|^OBSIDIAN_VAULT_PATH=.*|OBSIDIAN_VAULT_PATH=$$VAULT_PATH|" .env; \
			echo "  ✓ Updated OBSIDIAN_VAULT_PATH in .env"; \
		fi; \
	fi
	@SECRET_KEY=$(call env_key,SECRET_KEY); \
	if [ -z "$$SECRET_KEY" ] || [ "$$SECRET_KEY" = "change_this_to_a_random_secret_key" ]; then \
		NEW_SECRET=$$(openssl rand -hex 32 2>/dev/null || python3 -c "import secrets; print(secrets.token_hex(32))" 2>/dev/null || echo "dev_secret_$$(date +%s)"); \
		$(SED_INPLACE) "s|^SECRET_KEY=.*|SECRET_KEY=$$NEW_SECRET|" .env; \
		echo "  ✓ Generated new SECRET_KEY"; \
	fi
	@POSTGRES_PASSWORD=$(call env_key,POSTGRES_PASSWORD); \
	if [ -z "$$POSTGRES_PASSWORD" ]; then \
		NEW_PW=$$(openssl rand -hex 24 2>/dev/null || python3 -c "import secrets; print(secrets.token_hex(24))" 2>/dev/null || echo "dev_pw_$$(date +%s)"); \
		$(SED_INPLACE) "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$$NEW_PW|" .env; \
		echo "  ✓ Generated new POSTGRES_PASSWORD"; \
	fi
	@INTERNAL_SECRET=$(call env_key,INTERNAL_SECRET); \
	if [ -z "$$INTERNAL_SECRET" ]; then \
		NEW_IS=$$(openssl rand -hex 32 2>/dev/null || python3 -c "import secrets; print(secrets.token_hex(32))" 2>/dev/null || echo "dev_internal_$$(date +%s)"); \
		if grep -qE '^#?INTERNAL_SECRET=' .env; then \
			$(SED_INPLACE) -E "s|^#?INTERNAL_SECRET=.*|INTERNAL_SECRET=$$NEW_IS|" .env; \
		else \
			printf '\nINTERNAL_SECRET=%s\n' "$$NEW_IS" >> .env; \
		fi; \
		echo "  ✓ Generated new INTERNAL_SECRET"; \
	fi
	@INTERNAL_API_TOKEN=$(call env_key,INTERNAL_API_TOKEN); \
	if [ -z "$$INTERNAL_API_TOKEN" ]; then \
		NEW_TOKEN=$$(openssl rand -hex 32 2>/dev/null || python3 -c "import secrets; print(secrets.token_hex(32))" 2>/dev/null || echo "dev_tok_$$(date +%s)"); \
		if grep -qE '^INTERNAL_API_TOKEN=' .env; then \
			$(SED_INPLACE) "s|^INTERNAL_API_TOKEN=.*|INTERNAL_API_TOKEN=$$NEW_TOKEN|" .env; \
		else \
			echo "INTERNAL_API_TOKEN=$$NEW_TOKEN" >> .env; \
		fi; \
		echo "  ✓ Generated new INTERNAL_API_TOKEN"; \
	fi
	@chmod 600 .env 2>/dev/null || true
	@echo ""
	@echo "Step 2: Starting services..."
	@OBSIDIAN_VAULT_PATH=$(call env_key,OBSIDIAN_VAULT_PATH); \
	case "$$OBSIDIAN_VAULT_PATH" in ~/*) export OBSIDIAN_VAULT_PATH="$(HOME)/$${OBSIDIAN_VAULT_PATH#~/}";; ~) export OBSIDIAN_VAULT_PATH="$(HOME)";; esac; \
	$(DOCKER_COMPOSE) -p $(COMPOSE_PROJECT) -f docker-compose.yml -f docker-compose.dev.yml up --build -d
	@echo ""
	@echo "── $(GREEN)Joidy is running!$(NC) ───────────────────────────────"
	@echo ""
	@echo "$(GREEN)  Web App:$(NC)   http://localhost:3000"
	@echo "$(GREEN)  API Docs:$(NC)  http://localhost:8000/docs"
	@echo ""
	@echo "To view logs:  make logs"
	@echo "To stop:       make stop"
	@echo "────────────────────────────────────────────────────"
