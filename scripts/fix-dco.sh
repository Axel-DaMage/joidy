#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# fix-dco.sh — sign off every commit on the current branch that lacks a
# Signed-off-by trailer, via `git rebase --signoff` onto the merge base with
# the base branch (default: origin/development).
#
# NOTE: this REWRITES the branch (new commit SHAs). If the branch is already
# pushed, follow up with `git push --force-with-lease`.
#
# Usage: bash scripts/fix-dco.sh [base-ref]

set -euo pipefail

BASE="${1:-origin/development}"

if ! git rev-parse --verify --quiet "$BASE" >/dev/null; then
    echo "Base ref '$BASE' not found — fetching origin development..."
    git fetch origin development --quiet
    BASE="origin/development"
fi

MERGE_BASE="$(git merge-base HEAD "$BASE")"
if [ "$MERGE_BASE" = "$(git rev-parse HEAD)" ]; then
    echo "Nothing to sign: HEAD is the merge base."
    exit 0
fi

UNSIGNED=$(git log --format='%h %(trailers:key=Signed-off-by,valueonly)' "$MERGE_BASE"..HEAD | awk 'NF==1' | wc -l)
echo "Rebasing $(git rev-list --count "$MERGE_BASE"..HEAD) commit(s) with --signoff ($UNSIGNED currently unsigned)..."

git rebase --signoff "$MERGE_BASE"

echo "Done. Verify:"
echo "  git log --format='%h %s' $BASE..HEAD"
echo "  git log --format='%h %(trailers:key=Signed-off-by,valueonly)' $MERGE_BASE..HEAD | grep -c ."
