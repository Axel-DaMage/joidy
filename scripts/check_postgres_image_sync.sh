#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# check_postgres_image_sync.sh — assert that every PostgreSQL/pgvector service
# image in .github/workflows/ci.yml and docker-compose.yml is digest-pinned
# (@sha256:<64 hex>) and matches the canonical POSTGRES_IMAGE default in
# docker-compose.yml (#2034).
#
# Single source for the comparison: invoked by scripts/lint.sh (`make lint`)
# and by the api-lint job in .github/workflows/ci.yml so CI cannot silently
# drift to a tag-only or different pgvector image than production.
#
# Usage:
#   bash scripts/check_postgres_image_sync.sh [compose_file] [ci_file]
#
# Exit codes:
#   0 — all compose and CI postgres images carry the exact same digest-pinned ref
#   1 — a file is missing, no pins were parsed, a ref lacks a sha256 digest,
#       or any compose/CI ref diverges from the canonical pin

set -u

PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
COMPOSE_FILE="${1:-$PROJECT_ROOT/docker-compose.yml}"
CI_FILE="${2:-$PROJECT_ROOT/.github/workflows/ci.yml}"

if [ ! -f "$COMPOSE_FILE" ]; then
    echo "ERROR: $COMPOSE_FILE is missing" >&2
    exit 1
fi
if [ ! -f "$CI_FILE" ]; then
    echo "ERROR: $CI_FILE is missing" >&2
    exit 1
fi

DIGEST_RE='^.+@sha256:[0-9a-f]{64}$'

COMPOSE_REFS="$(awk '
/^[[:space:]]*["'\'']?(postgres|backup)["'\'']?:[[:space:]]*(#.*)?$/ {
    match($0, /^[[:space:]]*/)
    svc_indent = RLENGTH
    in_svc = 1
    next
}
in_svc {
    if ($0 ~ /^[[:space:]]*($|#)/) next
    match($0, /^[[:space:]]*/)
    if (RLENGTH <= svc_indent) {
        in_svc = 0
        next
    }
    if ($0 ~ /^[[:space:]]*image:[[:space:]]*/) {
        line = $0
        sub(/^[[:space:]]*image:[[:space:]]*/, "", line)
        sub(/[[:space:]]+#.*$/, "", line)
        sub(/[[:space:]]+$/, "", line)
        gsub(/^["'\'']|["'\'']$/, "", line)
        if (line ~ /^\$\{POSTGRES_IMAGE:-.*\}$/) {
            sub(/^\$\{POSTGRES_IMAGE:-/, "", line)
            sub(/\}$/, "", line)
        }
        print NR ":" line
        in_svc = 0
    }
}
' "$COMPOSE_FILE")"

if [ -z "$COMPOSE_REFS" ]; then
    echo "ERROR: could not parse any POSTGRES_IMAGE defaults from $COMPOSE_FILE" >&2
    exit 1
fi

CI_REFS="$(awk '
/^[[:space:]]*["'\'']?postgres["'\'']?:[[:space:]]*(#.*)?$/ {
    match($0, /^[[:space:]]*/)
    pg_indent = RLENGTH
    in_pg = 1
    next
}
in_pg {
    if ($0 ~ /^[[:space:]]*($|#)/) next
    match($0, /^[[:space:]]*/)
    if (RLENGTH <= pg_indent) {
        in_pg = 0
        next
    }
    if ($0 ~ /^[[:space:]]*image:[[:space:]]*/) {
        line = $0
        sub(/^[[:space:]]*image:[[:space:]]*/, "", line)
        sub(/[[:space:]]+#.*$/, "", line)
        gsub(/^["'\'']|["'\'']$/, "", line)
        sub(/[[:space:]]+$/, "", line)
        print NR ":" line
        in_pg = 0
    }
}
' "$CI_FILE")"

if [ -z "$CI_REFS" ]; then
    echo "ERROR: could not parse any postgres service images from $CI_FILE" >&2
    exit 1
fi

CANONICAL=""
COMPOSE_COUNT=0
CI_COUNT=0
FAILED=0

while IFS= read -r entry; do
    lineno="${entry%%:*}"
    ref="${entry#*:}"
    COMPOSE_COUNT=$((COMPOSE_COUNT + 1))

    if [[ ! "$ref" =~ $DIGEST_RE ]]; then
        echo "ERROR: $COMPOSE_FILE:$lineno POSTGRES_IMAGE default is not digest-pinned: '$ref'" >&2
        FAILED=1
    fi

    if [ -z "$CANONICAL" ]; then
        CANONICAL="$ref"
    elif [ "$ref" != "$CANONICAL" ]; then
        echo "ERROR: $COMPOSE_FILE:$lineno POSTGRES_IMAGE default ('$ref') != canonical ('$CANONICAL')" >&2
        FAILED=1
    fi
done <<< "$COMPOSE_REFS"

while IFS= read -r entry; do
    lineno="${entry%%:*}"
    ref="${entry#*:}"
    CI_COUNT=$((CI_COUNT + 1))

    if [[ ! "$ref" =~ $DIGEST_RE ]]; then
        echo "ERROR: $CI_FILE:$lineno postgres service image is not digest-pinned: '$ref'" >&2
        FAILED=1
    fi

    if [ "$ref" != "$CANONICAL" ]; then
        echo "ERROR: $CI_FILE:$lineno postgres service image ('$ref') != compose canonical ('$CANONICAL')" >&2
        FAILED=1
    fi
done <<< "$CI_REFS"

if [ "$FAILED" -ne 0 ]; then
    echo "Keep docker-compose.yml (POSTGRES_IMAGE defaults) and .github/workflows/ci.yml (services.postgres.image) pinned to the exact same tag@sha256 digest." >&2
    exit 1
fi

echo "postgres image pin in sync ($COMPOSE_COUNT compose + $CI_COUNT CI): $CANONICAL"
