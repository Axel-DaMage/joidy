#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# check_dco_signoff.sh — commit-msg hook enforcing the DCO trailer (#2128).
#
# CI's dco.yml requires every commit to carry a `Signed-off-by:` trailer
# matching the author/committer. Session history shows the recurring failure
# modes (#1849, #1846, #1771, #1857/1858): no sign-off at all, or a blank line
# between trailers that pushed Signed-off-by out of the trailer block.
#
# Rule enforced here: the last non-blank, non-comment line of the message must
# be `Signed-off-by: Name <email>` — i.e. the trailer block ends with the
# sign-off. `git commit -s` always produces this form.
#
# Usage (pre-commit wires it as a commit-msg hook): check_dco_signoff.sh <msgfile>

set -u

MSG_FILE="${1:?usage: check_dco_signoff.sh <commit-msg-file>}"

# Strip comment lines (interactive commit template) and blank lines; the
# trailer block is at the bottom, so the last surviving line decides.
last_line=$(grep -vE '^[[:space:]]*#' "$MSG_FILE" | sed -e '/^[[:space:]]*$/d' | tail -n1 || true)

if ! printf '%s' "$last_line" | grep -qE '^Signed-off-by:[[:space:]]+.+ <[^<>]+>[[:space:]]*$'; then
    cat >&2 <<'EOF'
ERROR: missing DCO sign-off.

The commit message must end with a Signed-off-by trailer:

    Signed-off-by: Your Name <you@example.com>

Use `git commit -s` to add it automatically. To sign off every unsigned
commit on the branch at once:  bash scripts/fix-dco.sh
EOF
    exit 1
fi
