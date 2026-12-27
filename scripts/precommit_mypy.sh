#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# precommit_mypy.sh — run mypy per service with the same flags as
# scripts/lint.sh and the api-lint CI job (#2128).
#
# Wired as a `language: system` pre-commit hook gated on the local toolchain:
# when mypy is not installed (PATH, ./.venv, ./venv, ./env, ./.venv-cli) the
# hook passes with a notice instead of forcing a toolchain install on every
# contributor — `make lint` / CI still enforce it.

set -u

PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_ROOT" || exit 1

MYPY=""
if command -v mypy >/dev/null 2>&1; then
    MYPY="mypy"
else
    for dir in .venv/bin venv/bin env/bin .venv-cli/bin; do
        if [ -x "$PROJECT_ROOT/$dir/mypy" ]; then
            MYPY="$PROJECT_ROOT/$dir/mypy"
            break
        fi
    done
fi

if [ -z "$MYPY" ]; then
    echo "mypy not installed — skipping (pip install -r requirements-dev.txt for CI parity)"
    exit 0
fi

FAILED=0
for svc in api ai-service worker; do
    echo "[$svc]"
    if ! (cd "$svc" && MYPYPATH=. "$MYPY" --explicit-package-bases --config-file ../pyproject.toml .); then
        FAILED=1
    fi
done

exit "$FAILED"
