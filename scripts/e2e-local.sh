#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Reproduce the CI e2e stack locally (#2135).
#
# Mirrors the frontend-e2e leg of .github/workflows/ci.yml: same compose file
# set (docker-compose.yml + docker-compose.dev.yml + docker-compose.e2e-ci.yml),
# same .env values and health gating as .github/actions/boot-joidy-stack, and
# the same Playwright env vars — so a flaky CI shard can be reproduced and
# debugged on the host without pushing to CI.
#
# Usage:
#   make e2e-local                          # full run: build (if needed) + boot + playwright + teardown
#   make e2e-local SHARD=1/4                # reproduce CI shard leg 1 of 4
#   make e2e-local KEEP_UP=1                # leave the stack running afterwards
#   make e2e-local ARGS="--grep 'login'"    # pass extra args to playwright
#   scripts/e2e-local.sh --shard 1/4 --keep-up -- --grep login   # equivalent CLI form
#
# The stack runs under its own compose project (joidy-e2e-local) so the
# default `down -v` teardown only ever removes THIS stack's volumes — a
# running `make dev` stack's postgres_data is never touched. Published
# ports can be moved with FRONTEND_PORT / API_PORT / YJS_PORT.
set -euo pipefail
cd "$(dirname "$0")/.."

FRONTEND_PORT="${FRONTEND_PORT:-3000}"
API_PORT="${API_PORT:-8000}"
YJS_PORT="${YJS_PORT:-8003}"
PROJECT="${JOIDY_E2E_PROJECT:-joidy-e2e-local}"
COMPOSE_FILES=(-f docker-compose.yml -f docker-compose.dev.yml -f docker-compose.e2e-ci.yml)

# GNU vs BSD sed -i (same convention as Makefile's SED_INPLACE and
# release_bump.sh, #2377): bare `sed -i` breaks on macOS/BSD sed where -i
# requires a backup-suffix argument.
if sed --version >/dev/null 2>&1; then
    SED_INPLACE=(sed -i)
else
    SED_INPLACE=(sed -i '')
fi
sedi() { "${SED_INPLACE[@]}" "$@"; }

# CLI flag form (equivalent to the SHARD=/KEEP_UP=/ARGS= env vars used by
# `make e2e-local`). Anything unrecognized is forwarded to playwright.
PW_ARGS=()
if [ -n "${ARGS:-}" ]; then
    # Intentional word-splitting: ARGS is a user-provided flag string.
    # shellcheck disable=SC2206
    PW_ARGS+=($ARGS)
fi
while [ $# -gt 0 ]; do
    case "$1" in
        --shard) SHARD="${2:?--shard needs N/M}"; shift 2 ;;
        --shard=*) SHARD="${1#--shard=}"; shift ;;
        --keep-up) KEEP_UP=1; shift ;;
        --) shift; PW_ARGS+=("$@"); break ;;
        *) PW_ARGS+=("$1"); shift ;;
    esac
done
[ -n "${SHARD:-}" ] && PW_ARGS+=(--shard="$SHARD")

# Same engine detection as the Makefile: docker compose | docker-compose |
# podman compose | podman-compose.
if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    DC=(docker compose -p "$PROJECT")
elif command -v docker-compose >/dev/null 2>&1; then
    DC=(docker-compose -p "$PROJECT")
elif command -v podman >/dev/null 2>&1; then
    DC=(podman compose -p "$PROJECT")
elif command -v podman-compose >/dev/null 2>&1; then
    DC=(podman-compose -p "$PROJECT")
else
    echo "ERROR: no container engine found (need docker compose or podman compose)" >&2
    exit 1
fi

# --- Port conflict guard ---------------------------------------------------
# The published ports must be free before we start — a `make dev` stack on
# the same ports would make every probe ambiguous.
if curl -fsS -m 2 "http://localhost:${FRONTEND_PORT}" >/dev/null 2>&1; then
    echo "ERROR: http://localhost:${FRONTEND_PORT} already serves something" >&2
    echo "       (a 'make dev' stack?). Stop it first or set FRONTEND_PORT." >&2
    exit 1
fi

# --- .env (CI values, own file — the repo .env is never touched) ----------
ENV_FILE="$(mktemp /tmp/joidy-e2e-local.XXXXXX.env)"
cp .env.example "$ENV_FILE"
sedi \
    -e 's/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=joidy-ci/' \
    -e 's/^INTERNAL_SECRET=.*/INTERNAL_SECRET=joidy-ci-internal/' \
    -e 's/^SECRET_KEY=.*/SECRET_KEY=joidy-ci-secret-key-not-for-production/' \
    -e 's|^JOIDY_VAULT_PATH=.*|JOIDY_VAULT_PATH=./data/vault|' \
    "$ENV_FILE"
{
    # Same values boot-joidy-stack writes, plus the deterministic e2e login
    # (bcrypt hash of "joidy-e2e-ci" — AUTH_PASSWORD is bcrypt-only, #2246;
    # $$ is the compose/.env escape for a literal $).
    echo 'AUTH_PASSWORD=$$2b$$12$$Zxl8DNz31tv9zOj4jMo.sOMPTtWJbWAn.mcbzNqWGdf2DitUTB0si'
    echo "UID=$(id -u)"
    echo "GID=$(id -g)"
    echo "GIT_SHA=$(git rev-parse --short HEAD 2>/dev/null || echo local)"
    echo "FRONTEND_PORT=${FRONTEND_PORT}"
    echo "API_PORT=${API_PORT}"
    echo "YJS_PORT=${YJS_PORT}"
} >> "$ENV_FILE"

# The API container reads secrets (AUTH_PASSWORD, SECRET_KEY, INTERNAL_SECRET)
# from its mounted /app/.env, not from compose environment: — point the
# ${JOIDY_ENV_FILE:-./.env} mount source at this generated file so the stack
# gets exactly the CI env while the repo .env stays untouched (and may not
# even exist in a fresh worktree, where Docker would mount /app/.env as a
# directory and read_env() would return {} → login 500s).
export JOIDY_ENV_FILE="$ENV_FILE"

cleanup() {
    if [ "${KEEP_UP:-0}" = "1" ]; then
        echo "KEEP_UP=1 — stack left running (project ${PROJECT})."
        echo "  Re-run only playwright : cd frontend && CI=true PLAYWRIGHT_BASE_URL=http://localhost:${FRONTEND_PORT} PLAYWRIGHT_API_URL=http://localhost:${API_PORT} JOIDY_TEST_PASSWORD=joidy-e2e-ci npx playwright test"
        echo "  Tear down when done     : JOIDY_ENV_FILE=${ENV_FILE} ${DC[*]} --env-file ${ENV_FILE} ${COMPOSE_FILES[*]} down -v --remove-orphans"
    else
        echo "Tearing down e2e-local stack (project ${PROJECT}, volumes included)..."
        "${DC[@]}" --env-file "$ENV_FILE" "${COMPOSE_FILES[@]}" down -v --remove-orphans || true
        rm -f "$ENV_FILE"
    fi
}
trap cleanup EXIT

# --- Host-side prerequisites (bind-mounted into the container by the -------
# e2e-ci override, exactly like CI populates them before `compose up`)
mkdir -p frontend/node_modules data/db data/uploads data/vault
if [ ! -f frontend/node_modules/.package-lock.json ] && [ -z "$(ls -A frontend/node_modules 2>/dev/null)" ]; then
    if ! command -v npm >/dev/null 2>&1; then
        echo "ERROR: frontend/node_modules is empty and npm is not installed." >&2
        echo "       Run 'cd frontend && npm ci' once, then retry." >&2
        exit 1
    fi
    echo "Populating frontend/node_modules (npm ci, one-time)..."
    (cd frontend && npm ci)
fi

# --- Images ----------------------------------------------------------------
missing=0
for img in joidy-api joidy-ai-service joidy-worker joidy-frontend; do
    docker image inspect "${img}:dev" >/dev/null 2>&1 || missing=1
done
if [ "$missing" -ne 0 ]; then
    echo "Building dev images joidy-*:dev (one-time; CI does this per run)..."
    "${DC[@]}" --env-file "$ENV_FILE" -f docker-compose.yml -f docker-compose.dev.yml build
fi

# --- Boot (same single `up` as boot-joidy-stack; --no-build turns a missing
# image into a loud failure instead of a silent rebuild) ---------------------
# yjs included (CI parity — collab-editing.spec.ts needs it; it was missing
# here, which made the collab suite unreproducible locally).
"${DC[@]}" --env-file "$ENV_FILE" "${COMPOSE_FILES[@]}" up -d --no-build \
    postgres api ai-service worker yjs frontend

wait_for() {
    local url="$1" what="$2"
    for i in $(seq 1 60); do
        if curl -fsS -m 2 "$url" >/dev/null; then
            echo "$what is up"
            return 0
        fi
        echo "Attempt $i/60: $what not ready yet..."
        sleep 1
    done
    echo "::error::$what did not come up within 60 seconds" >&2
    "${DC[@]}" --env-file "$ENV_FILE" "${COMPOSE_FILES[@]}" logs --tail=100
    return 1
}
wait_for "http://localhost:${API_PORT}/health" "API"
wait_for "http://localhost:${FRONTEND_PORT}" "frontend"

# --- Playwright (host-side, identical env vars to the CI leg) ---------------
echo "Running playwright${SHARD:+ (shard ${SHARD})}${PW_ARGS:+ ${PW_ARGS[*]}}..."
cd frontend
CI=true \
PLAYWRIGHT_BASE_URL="http://localhost:${FRONTEND_PORT}" \
PLAYWRIGHT_API_URL="http://localhost:${API_PORT}" \
JOIDY_TEST_PASSWORD=joidy-e2e-ci \
    npx playwright test "${PW_ARGS[@]}"
