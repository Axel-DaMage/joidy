#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# vault_path_guard.sh — validate JOIDY_VAULT_PATH before `docker compose up`.
# (OBSIDIAN_VAULT_PATH is the deprecated pre-#2492 name — callers resolve
# the effective value and pass it in as $1.)
#
# Docker auto-creates missing bind-mount sources on the host as root-owned
# directory trees. A typo'd or never-created vault path therefore fabricates a
# directory tree (e.g. ~/Documentos/...) instead of failing — the stack then
# mounts an empty dir and the vault watcher/writer silently no-op, while the
# user believes Joidy "created a Documents folder" and their real vault is
# ignored (#2260).
#
# Usage:
#   vault_path_guard.sh <raw JOIDY_VAULT_PATH> [fallback_dir]
#
# stdout: the absolute host path compose should mount. Empty output means the
#         variable should stay unset so the compose default ./data/vault
#         (internal storage) applies.
# stderr: human diagnostics.
# exit:   0 = safe to compose up; 1 = abort (explicit path missing on disk).
#
# Callers must run from the project/compose directory so relative paths
# resolve the same way compose resolves them.

set -u

raw="${1:-}"
fallback="${2:-}"

# Trim surrounding whitespace only — .env values reach compose verbatim, so
# quotes are NOT stripped here either (consistent interpolation).
raw="${raw#"${raw%%[![:space:]]*}"}"
raw="${raw%"${raw##*[![:space:]]}"}"

# Unset/empty → internal storage is the documented mode; nothing to check.
[ -n "$raw" ] || exit 0

# Docker bind mounts do not expand `~` — mirror the expansion joidy.sh and
# env_bootstrap.sh --expand-vault already perform.
expanded="$raw"
case "$raw" in
  \~/*) expanded="${HOME}/${raw#\~/}" ;;
  \~)   expanded="$HOME" ;;
esac

# Placeholder values shipped as examples in .env.example / legacy installs are
# never real vault paths — same rule as Makefile doctor/check-env and start.ps1.
is_placeholder() {
  case "$1" in
    "~/Documentos/notas/mi-vault"|"/path/to/your/obsidian/vault") return 0 ;;
    *) return 1 ;;
  esac
}

fallback_to_internal() {
  echo "vault_path_guard: $1 — using the internal vault (${fallback:-./data/vault}). Set your real vault path in .env to enable Obsidian sync." >&2
  [ -n "$fallback" ] && printf '%s\n' "$fallback"
  exit 0
}

if [ -d "$expanded" ]; then
  # A placeholder pointing at an existing-but-empty dir is almost certainly a
  # tree Docker already fabricated on a previous run — keep falling back to the
  # internal vault instead of silently mounting the empty dir. A non-empty dir
  # is honored as a real vault.
  if is_placeholder "$raw" && [ -z "$(ls -A "$expanded" 2>/dev/null)" ]; then
    fallback_to_internal "JOIDY_VAULT_PATH is a placeholder pointing at an empty directory ($expanded), likely auto-created by Docker"
  fi
  printf '%s\n' "$expanded"
  exit 0
fi

# The dir does not exist: placeholders mean "not configured" → internal vault;
# anything else is an explicit path Docker would fabricate → abort.
if is_placeholder "$raw"; then
  fallback_to_internal "JOIDY_VAULT_PATH is still a placeholder"
fi

echo "vault_path_guard: JOIDY_VAULT_PATH does not exist: $expanded" >&2
echo "  Docker would auto-create it as an empty root-owned directory on the host." >&2
echo "  Create the directory first, fix the path in .env, or remove" >&2
echo "  JOIDY_VAULT_PATH to use Joidy's internal vault (./data/vault)." >&2

# Best-effort scan for existing vaults (an Obsidian vault contains
# .obsidian/) so the user can point JOIDY_VAULT_PATH at the right one
# in one edit.
# Depth-bounded and prunes heavy/unrelated trees; timeout guards pathological
# homes (network mounts). Runs only on the failure path — never on hot path.
candidates="$(timeout 15 find "$HOME" -maxdepth 5 \
  \( -name node_modules -o -name .git -o -name .cache -o -name .config \
     -o -name .local -o -name .npm -o -name .cargo -o -name .rustup \
     -o -name .gradle -o -name .bun -o -name .dotnet -o -name .android \
     -o -name .docker -o -name .vscode -o -name .mozilla -o -name snap \) -prune \
  -o -type d -name .obsidian -print 2>/dev/null \
  | head -10 \
  | while IFS= read -r marker; do dirname -- "$marker"; done \
  | sort -u)"

if [ -n "$candidates" ]; then
  echo "  Existing vault candidates found (dirs containing .obsidian):" >&2
  printf '%s\n' "$candidates" | while IFS= read -r candidate; do
    case "$candidate" in
      "$HOME")     echo "    ~" >&2 ;;
      "$HOME"/*)   echo "    ~/${candidate#"$HOME"/}" >&2 ;;
      *)           echo "    $candidate" >&2 ;;
    esac
  done
fi

exit 1
