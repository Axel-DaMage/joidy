#!/bin/bash
# Host-side lint parity with CI (.github/workflows/ci.yml) — no Docker needed.
#
# Runs the same cheap gates the api-lint / security / frontend-check jobs use:
#   1. python -m compileall api ai-service worker cli      (syntax)
#   2. ruff check + ruff format --check                    (lint + format)
#   3. ruff version sync — .pre-commit-config.yaml rev must match the ruff
#      pin in requirements-dev.txt (#1586; always runs, no tools needed)
#   4. requirements-dev sync — per-service copies must match the repo-root
#      canonical pins (#1557; always runs, no tools needed)
#   5. env docs sync — every variable in .env.example must be documented in
#      docs/configuration.md (#1992; always runs, no tools needed)
#   6. postgres image digest sync — CI postgres services must match the
#      canonical digest-pinned POSTGRES_IMAGE in docker-compose.yml (#2034;
#      always runs, no tools needed)
#   7. mypy — one invocation per service                   (typecheck)
#   8. bandit -lll -iii (tests excluded, like CI)          (security)
#   9. npm run check (svelte-check) + npm run lint (eslint)
#      if frontend deps exist                            (typecheck + lint)
#  10. scripts/check_docs.py + check_agent_skills.py +     (docs drift, skill
#      check_learning_paths.py                              packs, learn seeds)
#  11. scripts/check_i18n.py                               (i18n hygiene, #2119)
#
# Versions are pinned in the repo-root requirements-dev.txt so local output
# matches CI:
#   pip install -r requirements-dev.txt
# The script probes PATH first, then ./.venv/bin and ./venv/bin.
#
# A missing tool is skipped with a warning (compileall always runs) so the
# command works on a bare checkout. STRICT=1 turns missing tools into a
# failure instead:
#   STRICT=1 make lint
#
# Exit code: 0 only if every gate that ran passed.

set -u

PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_ROOT" || exit 1

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
BLUE='\033[0;34m'
NC='\033[0m'

STRICT="${STRICT:-0}"
FAILED=0
SKIPPED=0
RAN=0

# Resolve a tool from PATH or common venv locations.
find_tool() {
    local name="$1"
    if command -v "$name" >/dev/null 2>&1; then
        command -v "$name"
        return 0
    fi
    for dir in .venv/bin venv/bin env/bin; do
        if [ -x "$PROJECT_ROOT/$dir/$name" ]; then
            echo "$PROJECT_ROOT/$dir/$name"
            return 0
        fi
    done
    return 1
}

gate() { echo -e "\n── ${BLUE}$1${NC} ──"; }

skip() {
    SKIPPED=$((SKIPPED + 1))
    echo -e "${YELLOW}⚠${NC} $1 — skipped"
    if [ "$STRICT" = "1" ]; then
        echo -e "${RED}✗ STRICT=1: missing tool is a failure${NC}"
        FAILED=1
    fi
}

run() {
    RAN=$((RAN + 1))
    "$@"
    local rc=$?
    if [ "$rc" -ne 0 ]; then
        FAILED=1
    fi
    return "$rc"
}

PYTHON="$(find_tool python3 || find_tool python || true)"
RUFF="$(find_tool ruff || true)"
MYPY="$(find_tool mypy || true)"
BANDIT="$(find_tool bandit || true)"

# ── 1. Syntax (always runs — this is the old `make lint` behavior) ──────────
gate "compileall — Python syntax"
if [ -n "$PYTHON" ]; then
    run "$PYTHON" -m compileall -q api ai-service worker cli \
        && echo -e "${GREEN}✓${NC} compileall passed"
else
    skip "python3 not found — cannot run even the syntax check"
fi

# ── 2. Ruff (same invocations as the api-lint CI job) ───────────────────────
gate "ruff check + ruff format --check"
if [ -n "$RUFF" ]; then
    run "$RUFF" check api ai-service worker cli \
        && echo -e "${GREEN}✓${NC} ruff check passed"
    run "$RUFF" format --check api ai-service worker cli \
        && echo -e "${GREEN}✓${NC} ruff format --check passed"
else
    skip "ruff not installed (pip install -r requirements-dev.txt)"
fi

# ── 3. Pre-commit ruff version parity (always runs — pure text check) ──────
# The ruff-pre-commit rev must match the ruff pin in requirements-dev.txt
# (canonical parity source) so local hooks and CI run the same ruff (#1586).
# Shared with the api-lint CI job via check_ruff_precommit_sync.sh.
gate "ruff version sync — .pre-commit-config.yaml vs requirements-dev.txt"
run bash scripts/check_ruff_precommit_sync.sh \
    && echo -e "${GREEN}✓${NC} ruff version sync passed"

# ── 4. requirements-dev pin sync (always runs — pure text check) ──────────
# Each service's requirements-dev.txt repeats the canonical pins from the
# repo-root requirements-dev.txt because Docker build contexts are
# per-service (#1557). Shared with the api-lint CI job via
# check_requirements_dev_sync.sh.
gate "requirements-dev sync — service copies vs root requirements-dev.txt"
run bash scripts/check_requirements_dev_sync.sh \
    && echo -e "${GREEN}✓${NC} requirements-dev sync passed"

# ── 5. .env.example vs docs/configuration.md sync (always runs — pure text) ─
# Every variable in .env.example (active and commented optional) must be
# documented in docs/configuration.md (#1992). Shared with the api-lint CI
# job via check_env_docs_sync.sh.
gate "env docs sync — .env.example vs docs/configuration.md"
run bash scripts/check_env_docs_sync.sh \
    && echo -e "${GREEN}✓${NC} env docs sync passed"

# ── 6. Postgres image digest sync (always runs — pure text) ────────────────
# CI postgres services and docker-compose.yml's postgres + backup services
# must pin the exact same pgvector tag@sha256 digest (#2034). Shared with
# the api-lint CI job via check_postgres_image_sync.sh.
gate "postgres image digest sync — docker-compose.yml vs .github/workflows/ci.yml"
run bash scripts/check_postgres_image_sync.sh \
    && echo -e "${GREEN}✓${NC} postgres image digest sync passed"

# ── 7. Mypy (one invocation per service, same as CI) ────────────────────────
gate "mypy — per-service typecheck"
if [ -n "$MYPY" ]; then
    for svc in api ai-service worker; do
        echo "[$svc]"
        (cd "$svc" && MYPYPATH=. "$MYPY" --explicit-package-bases --config-file ../pyproject.toml .)
        if [ "$?" -ne 0 ]; then
            FAILED=1
        fi
        RAN=$((RAN + 1))
    done
else
    skip "mypy not installed (pip install -r requirements-dev.txt)"
fi

# ── 8. Bandit (same flags as the security CI job) ───────────────────────────
gate "bandit — security scan (-lll -iii, tests excluded)"
if [ -n "$BANDIT" ]; then
    run "$BANDIT" -r api/ ai-service/ worker/ -lll -iii -x api/tests,ai-service/tests,worker/tests -q \
        && echo -e "${GREEN}✓${NC} bandit passed"
else
    skip "bandit not installed (pip install -r requirements-dev.txt)"
fi

# ── 9. Frontend typecheck + eslint (same as the frontend-check CI job) ──────
gate "frontend — npm run check (svelte-check) + npm run lint (eslint)"
if [ -d "$PROJECT_ROOT/frontend/node_modules" ] && command -v npm >/dev/null 2>&1; then
    (cd frontend && npm run check)
    if [ "$?" -ne 0 ]; then
        FAILED=1
    fi
    RAN=$((RAN + 1))
    (cd frontend && npm run lint)
    if [ "$?" -ne 0 ]; then
        FAILED=1
    fi
    RAN=$((RAN + 1))
else
    skip "frontend deps missing (cd frontend && npm ci)"
fi

# ── 10. Docs drift check (same as the docs-check CI job) ────────────────────
gate "docs-check — references, links, env-var coverage, locale parity"
if [ -n "$PYTHON" ]; then
    run "$PYTHON" scripts/check_docs.py \
        && run "$PYTHON" scripts/check_agent_skills.py \
        && run "$PYTHON" scripts/check_learning_paths.py \
        && echo -e "${GREEN}✓${NC} docs-check passed"
else
    skip "python3 not found — cannot run docs-check"
fi

# ── 11. i18n locale hygiene (same as the frontend-check CI step, #2119) ─────
gate "i18n — cross-locale parity + orphan-key ratchet"
if [ -n "$PYTHON" ]; then
    run "$PYTHON" scripts/check_i18n.py \
        && echo -e "${GREEN}✓${NC} i18n check passed"
else
    skip "python3 not found — cannot run i18n check"
fi

# ── Summary ──────────────────────────────────────────────────────────────────
echo ""
if [ "$FAILED" -ne 0 ]; then
    echo -e "${RED}✗ Lint failed${NC} — $RAN gates ran, $SKIPPED skipped."
    exit 1
fi
if [ "$SKIPPED" -gt 0 ]; then
    echo -e "${YELLOW}⚠ Lint passed but $SKIPPED gate(s) were skipped${NC} (tools not installed)."
    echo "  For full CI parity: pip install -r requirements-dev.txt && (cd frontend && npm ci)"
    exit 0
fi
echo -e "${GREEN}✓ Lint passed${NC} — $RAN gates ran, same checks as CI."
exit 0
