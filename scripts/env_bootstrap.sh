#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# env_bootstrap.sh — shared .env bootstrap for the Makefile (#2127).
#
# Previously the secret-generation and `~`-expansion logic was duplicated
# between the `setup` (~72-98) and `start` (~431-462) targets. Both now call
# this script.
#
# Usage:
#   bash scripts/env_bootstrap.sh [env-file]   ensure required secrets exist
#   bash scripts/env_bootstrap.sh --expand-vault <path>
#                                              print path with leading ~ or ~/
#                                              expanded to $HOME (stdout);
#                                              a note goes to stderr when the
#                                              value changed.
#
# Secrets handled (generated only when empty/placeholder — never rotated):
#   POSTGRES_PASSWORD, SECRET_KEY, INTERNAL_SECRET, INTERNAL_API_TOKEN

set -u

expand_vault_path() {
    local raw="$1" expanded="$1"
    # \~ escapes the tilde so the case pattern matches a literal '~' — an
    # unescaped '~' is itself tilde-expanded to $HOME and never matches.
    # Same inside ${var#pattern}: the strip pattern needs \~ too.
    case "$raw" in
        \~/*) expanded="${HOME}/${raw#\~/}" ;;
        \~)   expanded="$HOME" ;;
    esac
    if [ "$expanded" != "$raw" ]; then
        echo "Expanded OBSIDIAN_VAULT_PATH: ${raw} → ${expanded}" >&2
    fi
    printf '%s\n' "$expanded"
}

if [ "${1:-}" = "--expand-vault" ]; then
    expand_vault_path "${2:-}"
    exit 0
fi

ENV_FILE="${1:-.env}"
if [ ! -f "$ENV_FILE" ]; then
    echo "env_bootstrap: $ENV_FILE not found" >&2
    exit 1
fi

# Read a single KEY=value without sourcing the file (same rationale as the
# Makefile env_key helper, #1312). tail -n1 mirrors last-wins semantics.
env_key() {
    grep -E "^$1=" "$ENV_FILE" 2>/dev/null | tail -n1 | cut -d'=' -f2-
}

new_secret() {
    local len="$1" fallback_tag="${2:-secret}"
    openssl rand -hex "$len" 2>/dev/null \
        || python3 -c "import secrets; print(secrets.token_hex($len))" 2>/dev/null \
        || echo "dev_${fallback_tag}_$(date +%s)"
}

# Portable sed -i: GNU uses `sed -i`, BSD/macOS needs `sed -i ''`.
if sed --version >/dev/null 2>&1; then
    SED_I=(sed -i)
else
    SED_I=(sed -i '')
fi

# Set KEY=value in the env file — replaces an existing (optionally commented
# when $3=1) line, or appends a new one.
set_or_append() {
    local key="$1" val="$2" commented="${3:-0}"
    if [ "$commented" = "1" ]; then
        if grep -qE "^#?${key}=" "$ENV_FILE"; then
            "${SED_I[@]}" -E "s|^#?${key}=.*|${key}=${val}|" "$ENV_FILE"
        else
            printf '\n%s=%s\n' "$key" "$val" >> "$ENV_FILE"
        fi
    else
        if grep -qE "^${key}=" "$ENV_FILE"; then
            "${SED_I[@]}" "s|^${key}=.*|${key}=${val}|" "$ENV_FILE"
        else
            printf '\n%s=%s\n' "$key" "$val" >> "$ENV_FILE"
        fi
    fi
    echo "✓ Generated $key"
}

POSTGRES_PASSWORD="$(env_key POSTGRES_PASSWORD)"
if [ -z "$POSTGRES_PASSWORD" ]; then
    set_or_append POSTGRES_PASSWORD "$(new_secret 24 pw)"
fi

SECRET_KEY="$(env_key SECRET_KEY)"
if [ -z "$SECRET_KEY" ] || [ "$SECRET_KEY" = "change_this_to_a_random_secret_key" ]; then
    set_or_append SECRET_KEY "$(new_secret 32 secret)"
fi

INTERNAL_SECRET="$(env_key INTERNAL_SECRET)"
if [ -z "$INTERNAL_SECRET" ]; then
    set_or_append INTERNAL_SECRET "$(new_secret 32 internal)" 1
fi

INTERNAL_API_TOKEN="$(env_key INTERNAL_API_TOKEN)"
if [ -z "$INTERNAL_API_TOKEN" ]; then
    set_or_append INTERNAL_API_TOKEN "$(new_secret 32 tok)"
fi

chmod 600 "$ENV_FILE" 2>/dev/null || true
