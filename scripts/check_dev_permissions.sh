#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# check_dev_permissions.sh — `make dev`/`make prod` pre-flight (#2123).
#
# Dev containers run as the host UID/GID (#886), but a bind-mount artifact can
# still end up owned by a foreign UID — e.g. a container started without the
# dev overlay, the e2e-ci node_modules bind mount built for a different host
# UID, or a pre-#886 checkout. The first thing that notices is `npm ci` or
# `svelte-kit sync` crashing with EACCES.
#
# For each host-visible dir the stack writes into, verify the calling user can
# write it; on failure attempt a best-effort chown (only fixes what the caller
# owns), and if the dir is still not writable fail fast with the one-time sudo
# repair command instead of letting the stack come up half-broken.
#
# Exit code: 0 when every existing dir is writable (or was repaired),
# 1 with the exact sudo hint when foreign-owned entries remain.

set -u

PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_ROOT" || exit 1

FAILED=0

check_dir() {
    local rel="$1"
    local dir="$PROJECT_ROOT/$rel"
    [ -e "$dir" ] || return 0
    [ -w "$dir" ] && return 0
    # Best-effort repair, in escalating order:
    #  1. chmod u+w — we own the tree but the mode lost the write bit
    #  2. chown — some entries are ours, foreign ones fail silently
    # A fully foreign-owned tree still needs the sudo path reported below.
    chmod -R u+w "$dir" 2>/dev/null || true
    chown -R "$(id -u):$(id -g)" "$dir" 2>/dev/null || true
    chmod -R u+w "$dir" 2>/dev/null || true
    if [ -w "$dir" ]; then
        echo "✓ Repaired ownership of $rel"
    else
        echo "✗ $rel is not writable by uid $(id -u) (foreign-owned — a container likely ran without the dev overlay)"
        echo "    one-time fix: sudo chown -R \"$(id -u):$(id -g)\" $rel"
        FAILED=1
    fi
}

# Bind mounts the stack (or a host-side npm/vitest run) must be able to write:
#   frontend/node_modules — npm ci / vitest / vite optimize
#   frontend/.svelte-kit  — svelte-kit sync (postinstall + dev boot)
#   frontend/build        — adapter-node output
#   data                  — api/worker logs, uploads, backups
check_dir frontend/node_modules
check_dir frontend/.svelte-kit
check_dir frontend/build
check_dir data

exit "$FAILED"
