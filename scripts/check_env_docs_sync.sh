#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# check_env_docs_sync.sh — assert that every environment variable defined in
# .env.example (both active `KEY=...` and commented optional `#KEY=...` lines)
# is documented in docs/configuration.md (#1992).
#
# Single source for the check: invoked by scripts/lint.sh (`make lint`) and
# by the api-lint job in .github/workflows/ci.yml so new .env.example entries
# cannot drift out of docs/configuration.md.
#
# Exit codes:
#   0 — every variable in .env.example is documented in docs/configuration.md
#   1 — one or more variables are missing from docs/configuration.md (or files missing)

set -u

PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_ROOT" || exit 1

ENV_FILE=".env.example"
DOC_FILE="docs/configuration.md"

if [ ! -f "$ENV_FILE" ]; then
    echo "ERROR: $ENV_FILE is missing" >&2
    exit 1
fi
if [ ! -f "$DOC_FILE" ]; then
    echo "ERROR: $DOC_FILE is missing" >&2
    exit 1
fi

# Extract unique variable names from active `KEY=...` and commented `#KEY=...`
# lines (no space after `#`, so explanatory prose comments are ignored).
ENV_KEYS="$(grep -oE '^#?[A-Z][A-Z0-9_]+=' "$ENV_FILE" | sed 's/^#//; s/=$//' | sort -u)"

if [ -z "$ENV_KEYS" ]; then
    echo "ERROR: could not parse any variables from $ENV_FILE" >&2
    exit 1
fi

TOTAL=0
MISSING=()
while IFS= read -r key; do
    TOTAL=$((TOTAL + 1))
    if ! grep -Eq "^\|[[:space:]]*\`${key}\`[[:space:]]*\|" "$DOC_FILE"; then
        MISSING+=("$key")
    fi
done <<< "$ENV_KEYS"

if [ "${#MISSING[@]}" -gt 0 ]; then
    echo "ERROR: ${#MISSING[@]} variable(s) from $ENV_FILE are missing a reference table row in $DOC_FILE:" >&2
    for key in "${MISSING[@]}"; do
        echo "  - $key" >&2
    done
    echo "Add a Markdown table row (\`| \`KEY\` | ... |\`) documenting purpose, default, and security notes in $DOC_FILE." >&2
    exit 1
fi

echo "env docs in sync: all $TOTAL variables from $ENV_FILE are documented in $DOC_FILE"
