#!/usr/bin/env bash
# joidy — CLI for managing the Joidy Docker stack.
#
# Installation (Linux/macOS):
#   chmod +x scripts/joidy.sh
#   ln -sf "$(pwd)/scripts/joidy.sh" ~/.local/bin/joidy
#
#   Or copy to /usr/local/bin and set the project path:
#     sudo cp scripts/joidy.sh /usr/local/bin/joidy
#     echo "$HOME/Documents/Repos/Joidy" > ~/.config/joidy/path
#
#   Or export JOIDY_DIR in your shell profile:
#     export JOIDY_DIR="$HOME/Documents/Repos/Joidy"
#
# Usage:
#   joidy up       Start all services (detached; checks for updated images)
#   joidy down     Stop all services
#   joidy sleep    Stop heavy services (ai-service, worker)
#   joidy wake     Restart heavy services from hibernation
#   joidy restart  Recreate all containers (applies updated images)
#   joidy update   Pull latest images and recreate all containers
#   joidy pull     Pull latest images without recreating containers
#   joidy status   Show service status
#   joidy logs     Tail logs (all services)
#   joidy logs api Tail logs for a specific service
#   joidy idle enable [--idle-hibernate-db]
#                  Start the idle watchdog (auto-sleep when unused)
#   joidy idle disable  Stop the watchdog (services untouched)
#   joidy idle status   Watcher state, last activity, time until sleep
#   joidy backup   Write a compressed pg_dump to the backups dir
#   joidy restore <file> [--force]   Restore a dump into the database
#   joidy doctor [--json]            Check env/stack health, report documented
#                                    failure modes and their fix status
#   joidy help     Show this help message
#
# Port fallback: if a service's host port is already bound by a foreign
# process, `joidy up` tries up to 5 subsequent ports before aborting (so the
# stack is never left half-started). Ports held by the joidy compose project's
# own containers are reused (idempotent re-runs).

set -e

# Colors — emitted only on a real terminal and when NO_COLOR is unset
# (CLI parity rule #1825; pipes and agents must never see ANSI escapes, #2367).
if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
  RED='\033[0;31m'
  GREEN='\033[0;32m'
  YELLOW='\033[0;33m'
  BLUE='\033[0;34m'
  NC='\033[0m' # No Color
else
  RED=''
  GREEN=''
  YELLOW=''
  BLUE=''
  NC=''
fi

# Exit codes (CLI contract — cli/README.md): usage errors exit 2, not 1.
EXIT_USAGE=2

print_status() {
  echo -e "${BLUE}[$(date +%H:%M:%S)]${NC} $1"
}

print_ok() {
  echo -e "${GREEN}✓${NC} $1"
}

print_warn() {
  echo -e "${YELLOW}⚠${NC} $1"
}

print_err() {
  echo -e "${RED}✗${NC} $1"
}

# Usage errors go to stderr and exit 2 per the CLI contract (cli/README.md),
# so agents never confuse them with generic failures or parse them as output.
die_usage() {
  print_err "$1" >&2
  [ -n "${2:-}" ] && echo "  Usage: $2" >&2
  exit "$EXIT_USAGE"
}

no_extra_args() {
  # $1 = command name; every remaining arg is unexpected → usage error.
  local name="$1"
  shift
  [ "$#" -eq 0 ] || die_usage "Unknown argument for 'joidy $name': $1" "joidy $name"
}

# Resolve project directory.
# Priority: JOIDY_DIR env var → ~/.config/joidy/path (user) → /etc/joidy/path (system, e.g. AUR) → script location (../)
SCRIPT_DIR="$(cd "$(dirname "$(readlink -f -- "$0")")" && pwd)"

if [ -n "$JOIDY_DIR" ] && [ -d "$JOIDY_DIR" ]; then
  PROJECT_DIR="$JOIDY_DIR"
elif [ -f "$HOME/.config/joidy/path" ]; then
  PROJECT_DIR="$(cat -- "$HOME/.config/joidy/path")"
elif [ -f "/etc/joidy/path" ]; then
  PROJECT_DIR="$(cat -- "/etc/joidy/path")"
else
  PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
fi

if [ ! -f "$PROJECT_DIR/docker-compose.yml" ]; then
  echo "Error: docker-compose.yml not found in $PROJECT_DIR" >&2
  echo "Set JOIDY_DIR env var or create ~/.config/joidy/path with the project path." >&2
  exit 1
fi

# Compose project name = lowercased basename of the project dir. Used to tell
# our own containers apart from foreign ones holding a port we want to bind.
COMPOSE_PROJECT="$(basename -- "$PROJECT_DIR" | tr '[:upper:]' '[:lower:]')"

cd -- "$PROJECT_DIR"

# ─── Container engine detection ───────────────────────────────────
# Detect the engine early so the env bootstrap can make engine-specific
# decisions (e.g. skip DOCKER_GID for Podman rootless, set socket path).
# Priority: docker-compose → docker compose → podman compose → podman-compose.
# Only commands that drive the compose stack require an engine — `joidy
# help` and usage errors must work on a bare machine: install.sh explicitly
# lets users install Docker *after* the CLI is on PATH, and help is the
# first thing they reach for.
# DOCKER_CMD is an argv array, not a string: multi-word engines
# ("docker compose") stay intact and every later expansion is exactly one
# word — no unquoted expansion is ever word-split or able to become an
# option it was not meant to be (#1326). All compose calls go through dc().
CONTAINER_ENGINE="docker"
DOCKER_CMD=(docker compose)
case "${1:-help}" in
  up|down|sleep|wake|restart|update|status|pull|logs|idle|backup|restore|doctor)
    if command -v docker-compose &>/dev/null; then
      DOCKER_CMD=(docker-compose)
    elif command -v docker &>/dev/null; then
      DOCKER_CMD=(docker compose)
    elif command -v podman &>/dev/null && podman compose version &>/dev/null 2>&1; then
      DOCKER_CMD=(podman compose)
      CONTAINER_ENGINE="podman"
    elif command -v podman-compose &>/dev/null; then
      DOCKER_CMD=(podman-compose)
      CONTAINER_ENGINE="podman"
    else
      echo -e "${RED}✗ Error: Neither docker nor podman was found in PATH.${NC}" >&2
      exit 1
    fi
    ;;
esac

# ─── .env write serialization (#2350) ─────────────────────────────
# Two processes mutate .env: this CLI (bootstrap secrets, GID/socket
# persistence) and the API's write_env() (POST /config, /config/setup, OAuth
# token persistence — api/services/env_file.py). The api container receives
# ./.env as a SINGLE-FILE bind mount at /app/.env, so a sibling ./.env.lock on
# the host is a different inode from the container's /app/.env.lock and can
# never serialize host↔container writes — the .env inode itself is the only
# lock target both sides share, and write_env() flocks it too. Acquisition
# order is fixed everywhere: .env.lock first, then .env — no deadlock.
#
# Two consequences of that design:
#   * Mutations MUST stay in place (envfile_sed / printf >> below): a
#     temp+rename (sed -i) swaps the inode — the container keeps the orphaned
#     mount and every later write_env() lands where the host never reads it.
#   * The sibling "<env>.lock" is still created (0600, next to .env): it
#     serializes against an API running OUTSIDE Docker and any host-side
#     writer honoring the convention.
# Reads never take either lock, so `joidy status`/`logs` are never delayed.
# flock(1) is util-linux (absent on macOS): degrade to unlocked writes with a
# one-time warning rather than breaking the CLI.
ENV_LOCK_WAIT=30 # seconds to wait for a held lock before proceeding unlocked

env_lock_acquire() {
  # $1 = env file to serialize on (defaults to $ENV_FILE). Re-entrant-safe:
  # each fd is taken at most once per process and released on exit anyway.
  local target="${1:-${ENV_FILE:-}}"
  local lock_file
  [ -n "$target" ] || return 0
  if ! command -v flock >/dev/null 2>&1; then
    if [ -z "${ENV_LOCK_WARNED:-}" ]; then
      ENV_LOCK_WARNED=1
      print_warn "flock(1) not found — .env writes are not serialized against the API"
    fi
    return 0
  fi
  lock_file="${target}.lock"
  if [ -z "${ENV_LOCK_FD_HELD:-}" ]; then
    # Create the sibling lock 0600 when missing; never delete+recreate an
    # existing one — that would strand every process holding the old inode.
    if [ ! -e "$lock_file" ]; then
      (umask 077; : >>"$lock_file") 2>/dev/null || true
    fi
    chmod 600 "$lock_file" 2>/dev/null || true
    # NOTE: the { ...; } group matters — a bare `exec N<>file 2>/dev/null`
    # would redirect the WHOLE script's stderr to /dev/null permanently
    # (exec with only redirections applies them to the shell itself).
    if { exec 9<>"$lock_file"; } 2>/dev/null || { exec 9<"$lock_file"; } 2>/dev/null; then
      ENV_LOCK_FD_HELD=1
      flock -x -w "$ENV_LOCK_WAIT" 9 2>/dev/null \
        || print_warn "Timed out waiting for $lock_file — continuing unlocked"
    fi
  fi
  if [ -z "${ENV_INODE_FD_HELD:-}" ] && [ -e "$target" ]; then
    if { exec 8<>"$target"; } 2>/dev/null || { exec 8<"$target"; } 2>/dev/null; then
      ENV_INODE_FD_HELD=1
      flock -x -w "$ENV_LOCK_WAIT" 8 2>/dev/null \
        || print_warn "Timed out waiting for $target — continuing unlocked"
    fi
  fi
  return 0
}

env_lock_release() {
  # Closing the fds releases the flocks; safe with nothing held.
  { exec 9>&-; exec 9<&-; exec 8>&-; exec 8<&-; } 2>/dev/null || true
  ENV_LOCK_FD_HELD=""
  ENV_INODE_FD_HELD=""
}

# ─── .env bootstrap ───────────────────────────────────────────────
# Bootstrap tiers (#1556): commands that drive the stack get the full
# bootstrap, which may create .env from .env.example, generate missing
# secrets, mkdir the data dirs, enforce 600 perms and persist the engine
# socket path. Read-only commands (`status`, `logs`) only *resolve* an
# existing .env — needed for `--env-file` and compose interpolation — and
# never write files or create directories. `help`/unknown commands skip the
# bootstrap entirely (install.sh supports installing Docker after the CLI).
BOOTSTRAP_MODE=none
case "${1:-help}" in
  up|down|sleep|wake|restart|update|pull|backup|restore)
    BOOTSTRAP_MODE=full ;;
  idle)
    # `joidy idle status` only reads watcher state — the other subcommands
    # (enable/disable/run) need the full bootstrap.
    if [ "${2:-}" = "status" ]; then BOOTSTRAP_MODE=ro; else BOOTSTRAP_MODE=full; fi ;;
  status|logs|doctor)
    BOOTSTRAP_MODE=ro ;;
esac

# Resolve which .env file to use:
# 1. $PROJECT_DIR/.env          (git-clone install — writable)
# 2. ~/.config/joidy/.env        (AUR/system install — project dir is read-only)
# 3. Auto-create from .env.example with generated secrets (full tier only)
ENV_FILE=""
ENV_FILE_ARG=()
CONFIG_DIR_JOIDY="$HOME/.config/joidy"

if [ "$BOOTSTRAP_MODE" != "none" ]; then
  if [ -f "$PROJECT_DIR/.env" ]; then
    ENV_FILE="$PROJECT_DIR/.env"
  elif [ -f "$CONFIG_DIR_JOIDY/.env" ]; then
    # User-config env already exists (AUR/system install) — adopt it.
    ENV_FILE="$CONFIG_DIR_JOIDY/.env"
    ENV_FILE_ARG=(--env-file "$ENV_FILE")
  elif [ "$BOOTSTRAP_MODE" = "full" ] && [ -f "$PROJECT_DIR/.env.example" ]; then
    if [ -w "$PROJECT_DIR" ]; then
      # Project dir is writable (git clone) — create .env there. The lock is
      # taken before the cp so a concurrent write_env() can't be clobbered
      # by the fresh file (the .env inode lock engages once the file exists).
      env_lock_acquire "$PROJECT_DIR/.env"
      cp -- "$PROJECT_DIR/.env.example" "$PROJECT_DIR/.env"
      ENV_FILE="$PROJECT_DIR/.env"
      print_status "Created .env from .env.example"
    else
      # Project dir is read-only (AUR install) — use user config dir
      mkdir -p -- "$CONFIG_DIR_JOIDY"
      ENV_FILE="$CONFIG_DIR_JOIDY/.env"
      env_lock_acquire "$ENV_FILE"
      cp -- "$PROJECT_DIR/.env.example" "$ENV_FILE"
      print_status "Created .env in $CONFIG_DIR_JOIDY (project dir is read-only)"
      ENV_FILE_ARG=(--env-file "$ENV_FILE")
    fi
  fi
fi

# Invoke the compose engine with the resolved env-file args. Quoting the
# arrays keeps paths with spaces (e.g. $HOME on some systems) as single
# arguments end-to-end.
dc() { "${DOCKER_CMD[@]}" "${ENV_FILE_ARG[@]}" "$@"; }

# Bounded dc() for non-interactive calls: a wedged container engine makes a
# plain `dc` block forever, so calls that must terminate wrap it in a
# deadline (#2349). `timeout` kills the engine client only — in-container
# processes are untouched. Same degradation ladder as remote_image_digest:
# coreutils `timeout` → gtimeout (macOS coreutils) → unbounded when neither
# exists. $1 is the deadline in seconds (non-numeric → 60s fallback).
dc_timed() {
  local budget="$1"; shift
  case "$budget" in ''|*[!0-9]*) budget=60 ;; esac
  if command -v timeout >/dev/null 2>&1; then
    timeout "$budget" "${DOCKER_CMD[@]}" "${ENV_FILE_ARG[@]}" "$@"
  elif command -v gtimeout >/dev/null 2>&1; then
    gtimeout "$budget" "${DOCKER_CMD[@]}" "${ENV_FILE_ARG[@]}" "$@"
  else
    "${DOCKER_CMD[@]}" "${ENV_FILE_ARG[@]}" "$@"
  fi
}

# Bounded compose probe (ps, pg_isready, count queries) with a clear message
# when the deadline hits: exit 124 → "engine not responding" and 1 for the
# caller; any other status propagates unmodified (#2349).
# JOIDY_DC_PROBE_TIMEOUT overrides the default 15s budget.
dc_probe() {
  local budget="${JOIDY_DC_PROBE_TIMEOUT:-15}" rc=0
  dc_timed "$budget" "$@" || rc=$?
  if [ "$rc" -eq 124 ]; then
    print_err "Timed out after ${budget}s waiting for the container engine — is the Docker daemon responsive?" >&2
    return 1
  fi
  return "$rc"
}

# ─── Power management flag (#1278) ────────────────────────────────
# Resolved once here: env var → .env → default off. When true, `joidy up` adds
# the docker-compose.power.yml overlay (mounts the engine socket into api) and
# the DOCKER_GID detection below runs so `group_add` gets a real GID — never
# group 0/root. Off by default: the socket grants full control of the
# container engine (see SECURITY.md § "Gestión de energía").
POWER_MGMT_ENABLED="${POWER_MANAGEMENT_ENABLED:-}"
if [ -z "$POWER_MGMT_ENABLED" ] && [ -n "$ENV_FILE" ] && [ -f "$ENV_FILE" ]; then
  POWER_MGMT_ENABLED=$(grep -E '^POWER_MANAGEMENT_ENABLED=' "$ENV_FILE" | tail -1 | cut -d'=' -f2-)
fi
[ "$POWER_MGMT_ENABLED" = "true" ] || POWER_MGMT_ENABLED="false"

# ─── Share tunnel flag (#2572, DEPRECATED since #2641) ────────────
# DEPRECATED: the tunnel is toggled at runtime from Settings → Servicios
# (DB-backed flag); both sidecars are always part of the stack now. The
# env var is still read only to warn operators who have it set — the API
# treats env=true as a one-time back-compat seed until the DB flag is
# written (see api/services/share_tunnel.py). Resolved: env var → .env.
SHARE_TUNNEL_ENABLED="${SHARE_TUNNEL_ENABLED:-}"
if [ -z "$SHARE_TUNNEL_ENABLED" ] && [ -n "$ENV_FILE" ] && [ -f "$ENV_FILE" ]; then
  SHARE_TUNNEL_ENABLED=$(grep -E '^SHARE_TUNNEL_ENABLED=' "$ENV_FILE" | tail -1 | cut -d'=' -f2-)
fi
[ "$SHARE_TUNNEL_ENABLED" = "true" ] || SHARE_TUNNEL_ENABLED="false"

# Auto-generate required secrets if empty or placeholder
generate_secret() {
  local len="$1"
  if command -v openssl &>/dev/null; then
    openssl rand -hex "$len"
  else
    # Fallback: use /dev/urandom
    head -c "$((len * 2))" /dev/urandom | od -An -tx1 | tr -d ' \n'
  fi
}

# Rewrite $1 through a sed program read from stdin, IN PLACE — never via
# temp+rename. `sed -i` would swap the inode the api container bind-mounts at
# /app/.env: the container keeps the orphaned inode (writes the host never
# sees) and the flock on $ENV_FILE would be stranded on it (#2350). The
# result is filtered through a temp file so a sed failure never leaves a
# truncated .env; callers hold env_lock_acquire while this runs.
envfile_sed() {
  local file="$1" tmp rc
  tmp=$(mktemp "${TMPDIR:-/tmp}/joidy-env.XXXXXX") || return 1
  if sed -f - "$file" >"$tmp"; then
    if cat -- "$tmp" >"$file"; then rc=0; else rc=1; fi
  else
    rc=1
  fi
  rm -f -- "$tmp"
  return "$rc"
}

# Replace `KEY=...` (optionally commented) in the env file WITHOUT putting the
# secret on the process argv — `sed -i "s|...|KEY=${SECRET}|"` exposes the
# value in /proc/<pid>/cmdline and `ps` for anyone on the host while it runs
# (#1332). The sed program is fed through stdin instead.
envfile_set_secret() {
  local key="$1" value="$2" file="$3"
  printf 's|^#\\?%s=.*|%s=%s|\n' "$key" "$key" "$value" | envfile_sed "$file"
}

if [ "$BOOTSTRAP_MODE" = "full" ] && [ -n "$ENV_FILE" ] && [ -f "$ENV_FILE" ]; then
  # Serialize the whole check-then-mutate block against write_env() (#2350).
  env_lock_acquire "$ENV_FILE"
  CHANGED=0
  # POSTGRES_PASSWORD
  PG_PW=$(grep -E '^POSTGRES_PASSWORD=' "$ENV_FILE" | tail -1 | cut -d'=' -f2-)
  if [ -z "$PG_PW" ]; then
    NEW_PW=$(generate_secret 24)
    envfile_set_secret POSTGRES_PASSWORD "$NEW_PW" "$ENV_FILE"
    print_ok "Generated POSTGRES_PASSWORD"
    CHANGED=1
  fi
  # SECRET_KEY
  SK=$(grep -E '^SECRET_KEY=' "$ENV_FILE" | tail -1 | cut -d'=' -f2-)
  if [ -z "$SK" ] || [ "$SK" = "change_this_to_a_random_secret_key" ]; then
    NEW_SK=$(generate_secret 32)
    envfile_set_secret SECRET_KEY "$NEW_SK" "$ENV_FILE"
    print_ok "Generated SECRET_KEY"
    CHANGED=1
  fi
  # INTERNAL_SECRET — shared secret for API → ai-service auth (#1277).
  # .env files predating #1277 have no INTERNAL_SECRET line at all, so append
  # it when missing instead of relying on sed substitution alone.
  IS=$(grep -E '^INTERNAL_SECRET=' "$ENV_FILE" | tail -1 | cut -d'=' -f2-)
  if [ -z "$IS" ]; then
    NEW_IS=$(generate_secret 32)
    if grep -qE '^#?INTERNAL_SECRET=' "$ENV_FILE"; then
      envfile_set_secret INTERNAL_SECRET "$NEW_IS" "$ENV_FILE"
    else
      printf '\nINTERNAL_SECRET=%s\n' "$NEW_IS" >>"$ENV_FILE"
    fi
    print_ok "Generated INTERNAL_SECRET"
    CHANGED=1
  fi
  # GRAFANA_ADMIN_PASSWORD
  GRAFANA_PW=$(grep -E '^GRAFANA_ADMIN_PASSWORD=' "$ENV_FILE" | tail -1 | cut -d'=' -f2-)
  if [ -z "$GRAFANA_PW" ]; then
    NEW_GRAFANA_PW=$(generate_secret 24)
    envfile_set_secret GRAFANA_ADMIN_PASSWORD "$NEW_GRAFANA_PW" "$ENV_FILE"
    print_ok "Generated GRAFANA_ADMIN_PASSWORD"
    CHANGED=1
  fi
  # INTERNAL_API_TOKEN — dedicated service credential for worker (#1275)
  IAT=$(grep -E '^INTERNAL_API_TOKEN=' "$ENV_FILE" | tail -1 | cut -d'=' -f2-)
  if [ -z "$IAT" ]; then
    NEW_IAT=$(generate_secret 32)
    if grep -qE '^INTERNAL_API_TOKEN=' "$ENV_FILE"; then
      envfile_set_secret INTERNAL_API_TOKEN "$NEW_IAT" "$ENV_FILE"
    else
      printf '\nINTERNAL_API_TOKEN=%s\n' "$NEW_IAT" >>"$ENV_FILE"
    fi
    print_ok "Generated INTERNAL_API_TOKEN"
    CHANGED=1
  fi
  if [ "$CHANGED" = "1" ]; then
    print_warn "Auto-generated required secrets in $ENV_FILE"
    print_warn "Edit $ENV_FILE to add: GEMINI_API_KEY, JOIDY_VAULT_PATH, etc."
  fi

  # ─── Escape literal $ in secrets for compose interpolation (#1490) ────
  # docker compose interpolates the env file itself: a verbatim bcrypt hash
  # (AUTH_PASSWORD=$2b$12$… — three literal $) makes every `joidy`/`compose`
  # invocation print 'The "X" variable is not set. Defaulting to a blank
  # string.', and would silently mangle the value if it were ever referenced
  # through ${VAR} substitution. The fix is compose's own escape — write
  # every literal $ as $$:
  #   * compose renders $$ as a literal $ inside environment:/volumes;
  #   * the API reads AUTH_PASSWORD from the file raw via get_persisted(),
  #     which collapses $$ back to $ (unescape_env_value, #1456), and the
  #     pydantic-settings fallback is normalized by _normalize_stored_password.
  # Only keys whose consumers are all escape-aware belong in this list —
  # most .env values are read RAW somewhere (settings UI, read_setting
  # greps, the JOIDY_VAULT_PATH expansion below), so blanket-escaping the
  # file would corrupt them. AUTH_PASSWORD is the canonical offender:
  # bcrypt hashes always carry three literal $.
  ENV_DOLLAR_ESCAPE_KEYS=(AUTH_PASSWORD)
  for _escape_key in "${ENV_DOLLAR_ESCAPE_KEYS[@]}"; do
    # Effective value = last uncommented KEY= line (read_env is last-wins).
    _escape_val=$(grep -E "^${_escape_key}=" "$ENV_FILE" | tail -1 | cut -d'=' -f2-)
    [ -n "$_escape_val" ] || continue
    # Canonical escaped form: collapse existing $$ pairs to $, then escape
    # every $ as $$. Idempotent — a verbatim value is escaped once, an
    # already-escaped one round-trips unchanged.
    _escaped="${_escape_val//\$\$/$}"
    _escaped="${_escaped//\$/\$\$}"
    if [ "$_escaped" != "$_escape_val" ]; then
      if [ -w "$ENV_FILE" ]; then
        # The value enters a sed replacement, so escape its metachars
        # (& | \) first — the program still travels via stdin (#1332).
        envfile_set_secret "$_escape_key" \
          "$(printf '%s' "$_escaped" | sed 's/[&|\]/\\&/g')" "$ENV_FILE"
        print_warn "Escaped literal \$ as \$\$ in ${_escape_key} (compose env-file interpolation, #1490)"
      else
        print_warn "${_escape_key} in $ENV_FILE contains unescaped '\$' (compose will warn 'variable not set') — the file is not writable, escape each \$ as \$\$ by hand"
      fi
    fi
  done
  unset _escape_key _escape_val _escaped
  # DOCKER_GID — group owning the Docker socket. Only needed when power
  # management is enabled (#1278): the opt-in docker-compose.power.yml overlay
  # requires it for `group_add` and refuses to fall back to group 0 (root).
  # When unset we detect the socket's owner group here and persist it to .env;
  # if detection fails, compose fails fast with a clear `DOCKER_GID:?` error.
  # Skip for Podman: rootless containers already have socket access via UID
  # mapping, so no group_add is needed for access (see the Podman section).
  if [ "$POWER_MGMT_ENABLED" = "true" ] && [ "$CONTAINER_ENGINE" != "podman" ]; then
    DOCKER_GID_CURRENT=$(grep -E '^DOCKER_GID=' "$ENV_FILE" | tail -1 | cut -d'=' -f2-)
    if [ -z "$DOCKER_GID_CURRENT" ]; then
      DOCKER_SOCK=$(grep -E '^DOCKER_SOCK_PATH=' "$ENV_FILE" | tail -1 | cut -d'=' -f2-)
      [ -z "$DOCKER_SOCK" ] && DOCKER_SOCK="/var/run/docker.sock"
      DETECTED_GID=""
      if [ -S "$DOCKER_SOCK" ]; then
        DETECTED_GID=$(stat -c '%g' -- "$DOCKER_SOCK" 2>/dev/null || stat -f '%g' "$DOCKER_SOCK" 2>/dev/null || true)
      fi
      if [ -n "$DETECTED_GID" ]; then
        if grep -qE '^#?DOCKER_GID=' "$ENV_FILE"; then
          printf 's|^#\\?DOCKER_GID=.*|DOCKER_GID=%s|\n' "$DETECTED_GID" | envfile_sed "$ENV_FILE"
        else
          printf '\nDOCKER_GID=%s\n' "$DETECTED_GID" >>"$ENV_FILE"
        fi
        print_ok "Detected Docker socket group (DOCKER_GID=${DETECTED_GID})"
      else
        print_warn "POWER_MANAGEMENT_ENABLED=true but DOCKER_GID could not be detected"
        print_warn "Set it in $ENV_FILE: getent group docker | cut -d: -f3"
      fi
    fi
  fi
fi

# ─── Expand ~ in JOIDY_VAULT_PATH ───────────────────────────────
# Docker bind mounts do NOT expand `~` — they require absolute host paths.
# The settings UI and Setup Wizard let users enter home-relative paths
# (e.g. ~/Documentos/notas/mi-vault). Expand `~` to $HOME here and export it
# so compose receives an absolute path. The raw value is kept in .env so the
# UI always shows the clean ~/... form the user typed.
# JOIDY_VAULT_PATH is canonical; OBSIDIAN_VAULT_PATH is the deprecated
# fallback name pre-#2492 .env files still carry — prefer the new one.
if [ -n "$ENV_FILE" ] && [ -f "$ENV_FILE" ]; then
  VAULT_RAW=$(grep -E '^JOIDY_VAULT_PATH=' "$ENV_FILE" | tail -1 | cut -d'=' -f2-)
  [ -n "$VAULT_RAW" ] || VAULT_RAW=$(grep -E '^OBSIDIAN_VAULT_PATH=' "$ENV_FILE" | tail -1 | cut -d'=' -f2-)
  if [ -n "$VAULT_RAW" ]; then
    VAULT_EXPANDED="$VAULT_RAW"
    # Expand leading ~/ or bare ~ to $HOME. The strip pattern must escape the
    # tilde too (${VAULT_RAW#\~/}) — an unescaped ~ in a parameter-expansion
    # pattern is itself tilde-expanded and fails to match a literal '~'.
    case "$VAULT_RAW" in
      \~/*) VAULT_EXPANDED="${HOME}/${VAULT_RAW#\~/}" ;;
      \~)   VAULT_EXPANDED="$HOME" ;;
    esac
    if [ "$VAULT_EXPANDED" != "$VAULT_RAW" ]; then
      print_ok "Expanded JOIDY_VAULT_PATH: ${VAULT_RAW} → ${VAULT_EXPANDED}"
    fi
    # Export so compose uses the expanded value (overrides .env for this run).
    # The deprecated name is exported too so compose overrides that still
    # reference ${OBSIDIAN_VAULT_PATH} keep working (#2492).
    export JOIDY_VAULT_PATH="$VAULT_EXPANDED" OBSIDIAN_VAULT_PATH="$VAULT_EXPANDED"
  fi
fi

# ─── Bind-mount sources ───────────────────────────────────────────
# Compose resolves relative volumes against the compose file directory, which
# is read-only on system installs (/usr/share/joidy). Mounting a non-existent
# ./.env made Docker create a *directory* at /app/.env, so every /config
# request returned 500, and ./data was owned by root so the worker could not
# write its event log. Point both at real, writable paths instead.
if [ -n "$ENV_FILE" ]; then
  export JOIDY_ENV_FILE="$ENV_FILE"
fi
if [ -w "$PROJECT_DIR" ]; then
  export JOIDY_DATA_DIR="$PROJECT_DIR/data"
else
  export JOIDY_DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/joidy/data"
fi
if [ "$BOOTSTRAP_MODE" = "full" ]; then
  mkdir -p -- "$JOIDY_DATA_DIR/db" "$JOIDY_DATA_DIR/uploads" "$JOIDY_DATA_DIR/vault" "$JOIDY_DATA_DIR/backups" "$JOIDY_DATA_DIR/logs"
fi

# Compose interpolates ${UID}/${GID} for the `backup` service so its dumps land
# on the bind mount owned by the host user instead of root. Export them here;
# unset they default to 0:0 in docker-compose.yml.
export UID
export GID="${GID:-$(id -g)}"

# Services that are stopped during hibernation
HIBERNATE_SERVICES=(ai-service worker)

# Idle-watchdog state directory. Honors the same writable-dir fallback as
# JOIDY_DATA_DIR (read-only installs land under ~/.local/share/joidy/data).
IDLE_STATE_DIR="${JOIDY_DATA_DIR}/idle"

# ─── Podman socket setup ──────────────────────────────────────────
# Podman rootless uses a per-user socket at $XDG_RUNTIME_DIR/podman/podman.sock
# (typically /run/user/$UID/podman/podman.sock), owned by the user — no group
# needed. Docker uses /var/run/docker.sock owned by the docker group.
# We set DOCKER_SOCK_PATH so the opt-in power overlay mounts the right socket
# (only applied when POWER_MANAGEMENT_ENABLED=true, #1278), and skip DOCKER_GID
# detection for Podman since rootless containers already have socket access.
# Full tier only: probing can persist DOCKER_SOCK_PATH into .env (#1556).
if [ "$BOOTSTRAP_MODE" = "full" ] && [ "$CONTAINER_ENGINE" = "podman" ]; then
  PODMAN_SOCK="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/podman/podman.sock"
  if [ -S "$PODMAN_SOCK" ]; then
    export DOCKER_SOCK_PATH="$PODMAN_SOCK"
    # docker-compose.power.yml interpolates ${DOCKER_GID:?} for group_add and
    # refuses a root default. Rootless doesn't need group_add for access, so
    # satisfy the required var with the socket's owner group (the user's own
    # GID) — honoring a DOCKER_GID the user set explicitly.
    if [ "$POWER_MGMT_ENABLED" = "true" ] && [ -z "${DOCKER_GID:-}" ]; then
      DOCKER_GID=$(stat -c '%g' -- "$PODMAN_SOCK" 2>/dev/null || stat -f '%g' "$PODMAN_SOCK" 2>/dev/null || id -g)
      export DOCKER_GID
      print_ok "Set DOCKER_GID=${DOCKER_GID} for power overlay (Podman)"
    fi
    # Ensure the env file has the Podman socket path for compose
    if [ -n "$ENV_FILE" ] && [ -f "$ENV_FILE" ]; then
      CURRENT_SOCK=$(grep -E '^DOCKER_SOCK_PATH=' "$ENV_FILE" | tail -1 | cut -d'=' -f2-)
      if [ "$CURRENT_SOCK" != "$PODMAN_SOCK" ]; then
        if grep -qE '^#?DOCKER_SOCK_PATH=' "$ENV_FILE"; then
          printf 's|^#\\?DOCKER_SOCK_PATH=.*|DOCKER_SOCK_PATH=%s|\n' "$PODMAN_SOCK" | envfile_sed "$ENV_FILE"
        else
          printf '\nDOCKER_SOCK_PATH=%s\n' "$PODMAN_SOCK" >>"$ENV_FILE"
        fi
        print_ok "Set DOCKER_SOCK_PATH for Podman ($PODMAN_SOCK)"
      fi
    fi
  else
    print_warn "Podman socket not found at $PODMAN_SOCK"
    print_warn "Enable it with: systemctl --user enable --now podman.socket"
  fi
fi

# ─── .env permissions (#1281) ─────────────────────────────────
# .env holds every deployment secret (SECRET_KEY, POSTGRES_PASSWORD, OAuth
# client secrets, AUTH_PASSWORD hash, INTERNAL_API_TOKEN). Enforce owner-only
# read/write on each mutating invocation — this covers files created above via `cp`,
# written by sed -i/appends, created by hand, or left loose by an older
# release (0644 under a default umask). Full tier only: chmod is a metadata
# write, so read-only commands leave file permissions untouched (#1556).
if [ "$BOOTSTRAP_MODE" = "full" ] && [ -n "$ENV_FILE" ] && [ -f "$ENV_FILE" ]; then
  ENV_PERMS=$(stat -c '%a' -- "$ENV_FILE" 2>/dev/null || stat -f '%Lp' "$ENV_FILE" 2>/dev/null || true)
  if [ -n "$ENV_PERMS" ] && [ "$ENV_PERMS" != "600" ]; then
    if chmod 600 -- "$ENV_FILE"; then
      print_warn "Tightened .env permissions (${ENV_PERMS} → 600): $ENV_FILE"
    else
      print_err "Could not chmod 600 $ENV_FILE — it may be readable by other users"
    fi
  fi
fi

# All .env mutations for this invocation are done — release the flock before
# compose runs so a long `docker compose up` never stalls an API write.
env_lock_release

# Detect the LAN IP address (exclude loopback, docker, virbr, etc.)
get_lan_ip() {
  local ip=""
  # Try ip command first (modern Linux)
  if command -v ip &>/dev/null; then
    ip=$(ip -4 addr show 2>/dev/null | grep -oP '(?<=inet\s)\d+(\.\d+){3}' \
      | grep -vE '127\.|172\.1[6-9]\.|172\.2[0-9]\.|172\.3[01]\.|169\.254\.' \
      | head -1)
  fi
  # Fallback to hostname command (macOS / older Linux)
  if [ -z "$ip" ] && command -v hostname &>/dev/null; then
    ip=$(hostname -I 2>/dev/null | awk '{print $1}')
    # Filter out docker/virbr ranges
    echo "$ip" | grep -qE '^172\.|^169\.254\.' && ip=""
  fi
  # Final fallback
  [ -z "$ip" ] && ip="localhost"
  echo "$ip"
}

print_access_url() {
  local port="${FRONTEND_PORT:-3000}"
  local ip bind
  # Ports bind to loopback by default (#1277): only advertise a LAN URL when
  # BIND_ADDR actually exposes the services.
  bind=$(read_setting BIND_ADDR "127.0.0.1")
  if [ "$bind" = "0.0.0.0" ] || [ "$bind" = "::" ]; then
    ip=$(get_lan_ip)
  else
    ip="localhost"
  fi
  echo ""
  echo -e "${GREEN}╔══════════════════════════════════════════════╗${NC}"
  echo -e "${GREEN}║  Joidy is running at:                        ║${NC}"
  echo -e "${GREEN}║  http://${ip}:${port}${NC}"
  echo -e "${GREEN}╚══════════════════════════════════════════════╝${NC}"
}

# Check which compose profiles should be enabled by reading the .env file.
#   ai      — opt-in: AI_SERVICE_ENABLED=true
#   backup  — opt-out: enabled by default; BACKUP_ENABLED=false disables it.
#             The backup sidecar reuses the postgres image, so it costs ~0 MB
#             of extra pull and only a few MB of RAM while idle.
# Fills the global PROFILE_ARGS argv array — callers splice it quoted so no
# flag list is ever word-split by accident (#1326).
PROFILE_ARGS=()
profile_args() {
  PROFILE_ARGS=()
  local ai_flag=""
  if [ -n "$ENV_FILE" ] && [ -f "$ENV_FILE" ]; then
    ai_flag=$(grep -E '^AI_SERVICE_ENABLED=' "$ENV_FILE" 2>/dev/null | tail -1 | cut -d'=' -f2-)
  fi
  if [ "$ai_flag" = "true" ]; then
    PROFILE_ARGS+=(--profile ai)
  fi
  local backup_flag=""
  if [ -n "$ENV_FILE" ] && [ -f "$ENV_FILE" ]; then
    backup_flag=$(grep -E '^BACKUP_ENABLED=' "$ENV_FILE" 2>/dev/null | tail -1 | cut -d'=' -f2-)
  fi
  if [ "$backup_flag" != "false" ]; then
    PROFILE_ARGS+=(--profile backup)
  fi
}

# Extra `-f` args for opt-in compose overlays.
#   docker-compose.power.yml — mounts the engine socket into `api` and sets
#   POWER_MANAGEMENT_ENABLED=true; only added when the flag is on (#1278).
#   Only `up` needs it: the socket is baked into the container at create time;
#   `down`/`stop`/`start`/`ps` operate on existing containers either way.
# Fills the global POWER_ARGS argv array (same quoting rationale as above).
POWER_ARGS=()
power_compose_args() {
  POWER_ARGS=()
  if [ "$POWER_MGMT_ENABLED" = "true" ] && [ -f "$PROJECT_DIR/docker-compose.power.yml" ]; then
    POWER_ARGS=(-f docker-compose.power.yml)
  fi
}

# docker-compose.share-tunnel.yml — share-only public ingress (#2572); since
# #2641 the overlay is ALWAYS included when present: both sidecars are
# internal-only and near-idle, and the share-tunnel supervisor gates
# cloudflared on the DB flag toggled in Settings → Servicios. Fills the
# global TUNNEL_ARGS argv.
TUNNEL_ARGS=()
tunnel_compose_args() {
  TUNNEL_ARGS=()
  if [ -f "$PROJECT_DIR/docker-compose.share-tunnel.yml" ]; then
    TUNNEL_ARGS=(-f docker-compose.share-tunnel.yml)
  fi
}

# ─── Port fallback helpers ─────────────────────────────────────────
# Before `joidy up`, resolve a free host port for each service that publishes
# to the host (api, frontend — ai-service and worker have no published port
# since #1277 and stay on the internal compose network). If the configured
# port is busy by a foreign process, try up to 5 subsequent ports. Ports held
# by our own compose project's containers are reused (idempotent). If no free
# port is found, abort without running `compose up`.

# Read a setting: env var → .env file → default. tail -1 resolves the last
# KEY= line, matching env_file.read_env()'s last-wins semantics (#2374).
read_setting() {
  local var="$1" default="$2" val=""
  if [ -n "${!var:-}" ]; then
    val="${!var}"
  elif [ -n "$ENV_FILE" ] && [ -f "$ENV_FILE" ]; then
    val=$(grep -E "^${var}=" "$ENV_FILE" 2>/dev/null | tail -1 | cut -d'=' -f2-)
  fi
  [ -z "$val" ] && val="$default"
  echo "$val"
}

# Read a port setting: env var → .env file → default.
read_port() {
  read_setting "$@"
}

# Is anything listening on $1 (TCP, any interface)?
port_in_use() {
  local port="$1"
  if command -v ss &>/dev/null; then
    ss -tlnH 2>/dev/null | awk '{print $4}' | grep -qE ":${port}$"
  elif command -v netstat &>/dev/null; then
    netstat -tlnH 2>/dev/null | awk '{print $4}' | grep -qE ":${port}$"
  else
    return 1 # cannot check — assume free
  fi
}

# Is $1 held by a container of our own compose project? (Docker only)
port_held_by_self() {
  local port="$1"
  [ "$CONTAINER_ENGINE" = "docker" ] || return 1
  command -v docker &>/dev/null || return 1
  docker ps --no-trunc \
    --filter "label=com.docker.compose.project=${COMPOSE_PROJECT}" \
    --format '{{.Ports}}' 2>/dev/null | grep -qE ":${port}->"
}

# Is $1 available for us to bind? (free, or already held by our own stack)
port_available() {
  local port="$1"
  if ! port_in_use "$port"; then
    return 0
  fi
  port_held_by_self "$port"
}

# Find a free port starting at $1, trying up to 5 subsequent ports (6 tries).
# Skips ports already assigned to another joidy service in this run.
# Echoes the chosen port; returns 1 if none free.
find_free_port() {
  local start="$1" port offset p
  for offset in 0 1 2 3 4 5; do
    port=$((start + offset))
    # Skip ports already claimed by another joidy service this run
    for p in "${RESOLVED_PORTS[@]:-}"; do
      [ "$p" = "$port" ] && continue 2
    done
    if port_available "$port"; then
      echo "$port"
      return 0
    fi
  done
  return 1
}

# Resolve free host ports for the services that publish to the host (api,
# frontend) and export them. Aborts (exit 1) without invoking compose if any
# service cannot get a free port.
resolve_ports() {
  local api_def frontend_def
  api_def=$(read_port API_PORT 8000)
  frontend_def=$(read_port FRONTEND_PORT 3000)

  # Validate before any arithmetic (#2358): a non-numeric value (API_PORT=abc
  # resolves to 0 in $((...)); "80 00" is an arithmetic syntax error that
  # aborts mid-`up` under set -e) must die here with a clear message.
  case "$api_def" in ''|*[!0-9]*)
    print_err "Invalid API_PORT '$api_def' — must be a numeric port (e.g. 8000)."
    exit 1 ;;
  esac
  case "$frontend_def" in ''|*[!0-9]*)
    print_err "Invalid FRONTEND_PORT '$frontend_def' — must be a numeric port (e.g. 3000)."
    exit 1 ;;
  esac

  RESOLVED_PORTS=()
  local api frontend
  api=$(find_free_port "$api_def") || {
    print_err "No free port for api (tried ${api_def}..$((api_def + 5))) — aborting."
    exit 1
  }
  RESOLVED_PORTS+=("$api")
  frontend=$(find_free_port "$frontend_def") || {
    print_err "No free port for frontend (tried ${frontend_def}..$((frontend_def + 5))) — aborting."
    exit 1
  }
  RESOLVED_PORTS+=("$frontend")

  export API_PORT="$api"
  export FRONTEND_PORT="$frontend"

  [ "$api" != "$api_def" ] && print_warn "API_PORT bumped ${api_def}→${api}"
  [ "$frontend" != "$frontend_def" ] && print_warn "FRONTEND_PORT bumped ${frontend_def}→${frontend}"
  return 0
}

# ─── Automatic image update detection (#1967) ─────────────────────
# `joidy up` / `joidy restart` compare each locally present image's
# RepoDigest against the registry's current digest before starting. Only
# when a newer image exists does joidy ask before pulling (interactive TTY);
# non-interactive or offline runs warn and keep local images, avoiding a
# surprise multi-GB download on every start. Startup never breaks.
# Set JOIDY_SKIP_UPDATE_CHECK=1 to skip the check entirely.
normalize_image_repo() {
  local ref="$1"
  ref="${ref#docker.io/}"
  ref="${ref#index.docker.io/}"
  ref="${ref#registry-1.docker.io/}"
  ref="${ref#library/}"
  printf '%s\n' "$ref"
}

image_repo() {
  local ref="$1"
  ref="${ref%%@*}"
  case "${ref##*/}" in
    *:*) ref="${ref%:*}" ;;
  esac
  printf '%s\n' "$ref"
}

local_image_digest() {
  local image="$1" repo line digest lrepo
  repo="$(normalize_image_repo "$(image_repo "$image")")"
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    digest="${line##*@}"
    [ "$digest" != "$line" ] || continue
    lrepo="$(normalize_image_repo "${line%@*}")"
    if [ "$lrepo" = "$repo" ]; then
      printf '%s\n' "$digest"
      return 0
    fi
  done < <(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$image" 2>/dev/null || true)
  return 0
}

remote_image_digest() {
  local image="$1" timeout_s out=""
  timeout_s="${JOIDY_UPDATE_CHECK_TIMEOUT:-10}"
  case "$timeout_s" in ''|*[!0-9]*) timeout_s=10 ;; esac
  if command -v timeout >/dev/null 2>&1; then
    out=$(timeout "$timeout_s" docker buildx imagetools inspect --format '{{.Manifest.Digest}}' "$image" 2>/dev/null) || return 1
  elif command -v gtimeout >/dev/null 2>&1; then
    out=$(gtimeout "$timeout_s" docker buildx imagetools inspect --format '{{.Manifest.Digest}}' "$image" 2>/dev/null) || return 1
  else
    out=$(docker buildx imagetools inspect --format '{{.Manifest.Digest}}' "$image" 2>/dev/null) || return 1
  fi
  out="${out%%$'\n'*}"
  case "$out" in
    sha256:*) printf '%s\n' "$out" ;;
    *) return 1 ;;
  esac
}

maybe_update_images() {
  [ "${JOIDY_SKIP_UPDATE_CHECK:-0}" = "1" ] && return 0
  [ "$CONTAINER_ENGINE" = "docker" ] || return 0
  command -v docker >/dev/null 2>&1 || return 0

  local images_raw images image local_digest
  profile_args
  power_compose_args
  tunnel_compose_args
  images_raw=$(dc "${POWER_ARGS[@]}" "${TUNNEL_ARGS[@]}" "${PROFILE_ARGS[@]}" config --images 2>/dev/null || true)
  [ -n "$images_raw" ] || return 0
  # Deduplicate; skip digest-pinned images (compose already pins the exact
  # digest, so they can never drift to a "newer" tag).
  images=$(printf '%s\n' "$images_raw" | awk 'NF && $0 !~ /@sha256:/ && !seen[$0]++')
  [ -n "$images" ] || return 0

  local candidate_images=() candidate_locals=()
  while IFS= read -r image; do
    [ -n "$image" ] || continue
    local_digest=$(local_image_digest "$image")
    [ -n "$local_digest" ] || continue
    candidate_images+=("$image")
    candidate_locals+=("$local_digest")
  done <<< "$images"
  [ "${#candidate_images[@]}" -gt 0 ] || return 0

  if ! docker buildx version >/dev/null 2>&1; then
    print_warn "Image update check skipped: docker buildx is not available — using local images."
    return 0
  fi

  local outdated_images=()
  local remote_digest idx=0
  while [ "$idx" -lt "${#candidate_images[@]}" ]; do
    image="${candidate_images[$idx]}"
    local_digest="${candidate_locals[$idx]}"
    idx=$((idx + 1))
    if ! remote_digest=$(remote_image_digest "$image"); then
      print_warn "Could not check $image for updates (offline or registry unavailable) — using local image."
      continue
    fi
    if [ "$remote_digest" != "$local_digest" ]; then
      outdated_images+=("$image")
      print_warn "Updated image available: $image"
      echo "    local:  $local_digest"
      echo "    remote: $remote_digest"
    fi
  done
  [ "${#outdated_images[@]}" -gt 0 ] || return 0

  local should_pull=1
  if [ "${JOIDY_YES:-0}" = "1" ]; then
    # --yes / -y mapped by the joidy CLI wrapper (#2367): confirmation prompts
    # are auto-accepted — pull without asking.
    print_status "Auto-accepting image pull (JOIDY_YES/--yes)."
  elif [ -t 0 ]; then
    local reply=""
    printf "Pull updated images now? [Y/n] "
    read -r reply || reply="n"
    case "$reply" in
      n|N|no|NO|No|nO) should_pull=0 ;;
    esac
  else
    # Non-interactive (pipes, cron, CI): never start an unexpected download —
    # keep local images and tell the caller how to apply the update (#1967).
    echo "Non-interactive stdin — using local images."
    should_pull=0
  fi
  if [ "$should_pull" -ne 1 ]; then
    print_warn "Skipped image pull — continuing with local images. Run 'joidy update' to apply."
    return 0
  fi

  idx=0
  while [ "$idx" -lt "${#outdated_images[@]}" ]; do
    image="${outdated_images[$idx]}"
    idx=$((idx + 1))
    print_status "Pulling updated image: $image"
    if docker pull "$image"; then
      print_ok "Updated $image"
    else
      print_warn "Could not pull $image — keeping the local image."
    fi
  done
  return 0
}

# ─── POSTGRES_PASSWORD drift self-heal (#2121) ──────────────────
# The DB password is only written into postgres_data at initdb. When the
# CLI's .env and the repo's .env drift (or the env file was regenerated after
# the volume was created), services die on startup with
#   FATAL: password authentication failed for user "joidy"
# and the documented manual repair (AGENTS.md § System Install) is an
# ALTER USER over the local trust socket. Detect the drift by exercising the
# same TCP password-auth path the services use; on failure apply the
# documented repair automatically.

# Wait (bounded) for postgres to accept connections on the local socket.
wait_for_postgres() {
  local pg_user pg_db tries=0
  pg_user=$(read_setting POSTGRES_USER joidy)
  pg_db=$(read_setting POSTGRES_DB joidy)
  while [ "$tries" -lt 30 ]; do
    if dc exec -T postgres pg_isready -U "$pg_user" -d "$pg_db" >/dev/null 2>&1; then
      return 0
    fi
    tries=$((tries + 1))
    sleep 1
  done
  return 1
}

# Probe TCP password auth exactly as api/ai-service do (-h 127.0.0.1 forces
# the md5/scram path; the local socket is `trust` and would always succeed).
# The password is piped into the exec over stdin — never placed on argv:
# `env PGPASSWORD=…` on the command line would leak it into host
# ps/`/proc/*/cmdline` (#2373). printf is a shell builtin, so the writer side
# of the pipe spawns no process carrying it either; the `sh -c` script text
# and psql's argv inside the container stay secret-free (a container
# process's argv is also host-visible).
postgres_auth_ok() {
  local pg_user pg_db pg_pw
  pg_user=$(read_setting POSTGRES_USER joidy)
  pg_db=$(read_setting POSTGRES_DB joidy)
  pg_pw=$(read_setting POSTGRES_PASSWORD "")
  [ -n "$pg_pw" ] || return 0
  printf '%s' "$pg_pw" | dc exec -T postgres \
    sh -c 'PGPASSWORD=$(cat); export PGPASSWORD; psql -h 127.0.0.1 -U "$1" -d "$2" -tAc "SELECT 1"' \
    sh "$pg_user" "$pg_db" >/dev/null 2>&1
}

# Repair: ALTER USER over the local trust socket, then re-probe. The SQL —
# password literal included — is fed to psql on stdin (-f -) instead of a
# `-c` argument, so it never appears on the host-side argv of the exec or
# the psql process (#2373); single quotes are doubled per SQL literal rules.
repair_postgres_auth() {
  local pg_user pg_db pg_pw esc_pw
  pg_user=$(read_setting POSTGRES_USER joidy)
  pg_db=$(read_setting POSTGRES_DB joidy)
  pg_pw=$(read_setting POSTGRES_PASSWORD "")
  [ -n "$pg_pw" ] || return 0
  esc_pw=${pg_pw//\'/\'\'}
  if printf 'ALTER USER "%s" WITH PASSWORD '\''%s'\'';\n' "$pg_user" "$esc_pw" \
      | dc exec -T postgres psql -U "$pg_user" -d "$pg_db" -q -f - >/dev/null 2>&1 \
    && postgres_auth_ok; then
    print_ok "POSTGRES_PASSWORD drift repaired (ALTER USER $pg_user) — services can connect now"
    return 0
  fi
  print_err "POSTGRES_PASSWORD auto-repair failed — apply it manually:"
  echo "  docker exec -it ${COMPOSE_PROJECT}-postgres-1 psql -U $pg_user -d $pg_db"
  echo "    then run: ALTER USER $pg_user WITH PASSWORD '<POSTGRES_PASSWORD from $ENV_FILE>';"
  return 1
}

# Detect + repair drift after `compose up`. Never fatal: a not-yet-ready or
# unreachable postgres is reported as a warning and the stack keeps coming up.
heal_postgres_auth() {
  if ! wait_for_postgres; then
    print_warn "postgres did not become ready in 30s — skipping password-drift check"
    return 0
  fi
  if postgres_auth_ok; then
    return 0
  fi
  print_warn "postgres rejected the current POSTGRES_PASSWORD — env drift detected"
  print_warn "(the postgres_data volume was initialized with a different password)"
  repair_postgres_auth || true
}

# Shared `compose up -d` path for up/restart/update: resolves free host ports,
# active profiles and the optional power overlay. Extra args are forwarded to
# `compose up` (e.g. --force-recreate).
compose_up_stack() {
  resolve_ports
  profile_args
  power_compose_args
  tunnel_compose_args
  if [ "${#POWER_ARGS[@]}" -gt 0 ]; then
    print_warn "Power management enabled — mounting the engine socket into api (docker-compose.power.yml)"
  elif [ "$POWER_MGMT_ENABLED" = "true" ]; then
    print_warn "POWER_MANAGEMENT_ENABLED=true but docker-compose.power.yml not found in $PROJECT_DIR"
    print_warn "The socket will NOT be mounted and Settings → Servicios will show Docker as unavailable."
  fi
  if [ "$SHARE_TUNNEL_ENABLED" = "true" ]; then
    print_warn "SHARE_TUNNEL_ENABLED is deprecated (#2641) — toggle the share tunnel at runtime in Settings → Servicios."
    print_warn "The DB flag wins; the env value only seeds installs that never touched the toggle."
  fi
  # Vault bind-mount guard (#2260): Docker auto-creates missing host paths as
  # root-owned directory trees — a typo'd JOIDY_VAULT_PATH would fabricate
  # e.g. ~/Documentos/... instead of using the real vault. The guard resolves
  # ~, falls back to the internal vault for placeholder values (including a
  # placeholder pointing at an empty dir Docker already fabricated), and
  # aborts on an explicit-but-missing path after listing detected vault
  # candidates. Missing script = packaging bug, not fatal.
  local vault_guard="$SCRIPT_DIR/vault_path_guard.sh"
  if [ -f "$vault_guard" ]; then
    local vault_host_path
    if ! vault_host_path=$(bash "$vault_guard" "${VAULT_RAW:-${JOIDY_VAULT_PATH:-${OBSIDIAN_VAULT_PATH:-}}}" "$JOIDY_DATA_DIR/vault"); then
      return 1
    fi
    if [ -n "$vault_host_path" ]; then
      export JOIDY_VAULT_PATH="$vault_host_path" OBSIDIAN_VAULT_PATH="$vault_host_path"
    else
      # Zero-config vault (#2491): JOIDY_VAULT_PATH unset → the Joidy-managed
      # internal vault. Materialize it under JOIDY_DATA_DIR (host-user
      # ownership — never let Docker fabricate a root-owned dir) and pin the
      # mount explicitly: the compose fallback ./data/vault resolves against
      # the compose file's directory, which is read-only on system installs
      # (AUR, /usr/share/joidy). The API seeds the folder skeleton on boot.
      mkdir -p -- "$JOIDY_DATA_DIR/vault"
      export JOIDY_VAULT_PATH="$JOIDY_DATA_DIR/vault" OBSIDIAN_VAULT_PATH="$JOIDY_DATA_DIR/vault"
      print_status "Using the built-in Joidy vault at $JOIDY_DATA_DIR/vault (set JOIDY_VAULT_PATH in $ENV_FILE to sync an existing folder)"
    fi
  else
    print_warn "vault_path_guard.sh not found next to joidy.sh — skipping vault path check"
  fi
  dc "${POWER_ARGS[@]}" "${TUNNEL_ARGS[@]}" "${PROFILE_ARGS[@]}" up -d "$@"
  heal_postgres_auth
}

cmd_pull() {
  print_status "Pulling latest Joidy images..."
  profile_args
  if dc "${PROFILE_ARGS[@]}" pull; then
    print_ok "Pull complete."
    return 0
  fi
  print_warn "Could not pull latest images, using local/cached images."
  return 1
}

cmd_up() {
  print_status "Starting Joidy services..."
  maybe_update_images
  compose_up_stack
  print_status "Waiting for services to stabilize..."
  sleep 5
  cmd_status
  print_access_url
}

cmd_update() {
  print_status "Updating Joidy..."
  local pull_ok=1
  if ! cmd_pull; then
    pull_ok=0
  fi
  compose_up_stack --force-recreate
  print_status "Waiting for services to stabilize..."
  sleep 5
  cmd_status
  if [ "$pull_ok" -eq 1 ]; then
    print_ok "Update complete — containers recreated with the latest images."
  else
    print_warn "Update complete — containers recreated with local/cached images (registry unreachable)."
  fi
  print_access_url
}

cmd_down() {
  print_status "Stopping all Joidy services..."
  # The share-tunnel overlay is always part of the stack (#2641): include it
  # so down removes the sidecars instead of leaving them as orphans.
  tunnel_compose_args
  dc "${TUNNEL_ARGS[@]}" down
  print_ok "All services stopped."
}

cmd_sleep() {
  print_status "Hibernating heavy services (ai-service, worker)..."
  local svc
  for svc in "${HIBERNATE_SERVICES[@]}"; do
    # Check if the service is running by looking at docker compose ps output
    if dc ps "$svc" 2>/dev/null | grep -q "$svc"; then
      dc stop "$svc"
      print_ok "Stopped $svc"
    else
      print_warn "$svc is already stopped"
    fi
  done
  echo ""
  print_ok "Hibernation complete. API, frontend, and database are still running."
  echo "  Use 'joidy wake' to restart heavy services."
}

cmd_wake() {
  print_status "Waking heavy services from hibernation..."
  local svc
  profile_args
  for svc in "${HIBERNATE_SERVICES[@]}"; do
    # Check if the service is NOT running (use -a to include stopped containers)
    if dc "${PROFILE_ARGS[@]}" ps -a "$svc" 2>/dev/null | grep -q "$svc"; then
      if dc "${PROFILE_ARGS[@]}" ps "$svc" 2>/dev/null | grep -q "$svc"; then
        print_warn "$svc is already running"
      else
        dc "${PROFILE_ARGS[@]}" start "$svc"
        print_ok "Started $svc"
      fi
    else
      print_warn "$svc container not found"
    fi
  done
  echo ""
  # If the idle watchdog put the stack to sleep, restore the other services
  # it recorded (frontend, postgres, ...) that the heavy-services loop above
  # does not cover — `joidy wake` restores the pre-sleep set.
  if [ -f "$IDLE_STATE_DIR/pre_sleep_services" ]; then
    idle_restore_state
    print_ok "Restored services recorded before idle sleep."
  fi
  # Reset the idle timer so a running watcher does not re-sleep immediately.
  if [ -d "$IDLE_STATE_DIR" ]; then
    idle_now >"$IDLE_STATE_DIR/last_activity" 2>/dev/null || true
  fi
  print_ok "Wake complete."
}

cmd_restart() {
  print_status "Restarting all Joidy services (recreating containers)..."
  maybe_update_images
  compose_up_stack --force-recreate
  print_ok "All services restarted."
  print_access_url
}

cmd_status() {
  local arg json=0
  for arg in "$@"; do
    case "$arg" in
      --json) json=1 ;;
      *) die_usage "Unknown option: $arg" "joidy status [--json]" ;;
    esac
  done
  # Always include the share-tunnel overlay (#2641) so share-proxy /
  # share-tunnel show up in status like every other service.
  tunnel_compose_args
  if [ "$json" = "1" ]; then
    # One JSON object per line, matching `docker compose ps --format json`;
    # the joidy CLI wrapper collects these into a JSON array for agents.
    # Bounded: a wedged daemon must fail, not hang the caller (#2349).
    dc_probe "${TUNNEL_ARGS[@]}" ps --format json || return 1
    return 0
  fi
  print_status "Joidy service status:"
  echo ""
  # Both the --format listing and the plain-ps fallback are bounded — a wedged
  # daemon fails fast instead of hanging `joidy status` forever (#2349).
  dc_probe "${TUNNEL_ARGS[@]}" ps --format "table {{.Name}}\t{{.Status}}\t{{.Ports}}" 2>/dev/null || dc_probe "${TUNNEL_ARGS[@]}" ps
}

cmd_logs() {
  # Args are service names only — anything starting with '-' would have been
  # silently treated as a service name before (#2367); report a usage error.
  local arg
  for arg in "$@"; do
    case "$arg" in
      -*) die_usage "Unknown option: $arg" "joidy logs [service ...]" ;;
    esac
  done
  # Include the share-tunnel overlay (always part of the stack since #2641)
  # so `joidy logs share-tunnel`/`share-proxy` resolve — compose validates
  # named services against the loaded files.
  tunnel_compose_args
  if [ "$#" -gt 0 ]; then
    dc "${TUNNEL_ARGS[@]}" logs -f -- "$@"
  else
    dc "${TUNNEL_ARGS[@]}" logs -f
  fi
}

# ─── Idle watchdog (auto-sleep) ─────────────────────────────────
# `joidy idle enable` detaches a watcher (`joidy idle run`, also the ExecStart
# of the optional systemd user unit scripts/joidy-idle-watchdog.service) that
# polls cheap usage signals every JOIDY_IDLE_POLL_SECONDS (default 60):
#   - established TCP connections on the published frontend / api /
#     ai-service / worker ports — real HTTP usage; the in-container
#     healthchecks hit loopback and never appear on the host socket table
#   - active PostgreSQL sessions (pg_stat_activity state='active' — also
#     covers worker job runs, which hold active queries)
#   - file changes under the vault
# After JOIDY_IDLE_TIMEOUT minutes (default 15, from .env) with no signal the
# watcher snapshots the running services into pre_sleep_services, runs the
# existing `joidy sleep` path, and additionally stops the frontend (the
# heaviest idle CPU consumer — #860). postgres stays up for data safety;
# `joidy idle enable --idle-hibernate-db` opts into stopping it too. New
# activity while asleep restores the recorded set automatically; `joidy wake`
# does the same on demand.

idle_now() { date +%s; }

idle_log() {
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"
}

# Format an epoch as a local timestamp (GNU date -d / BSD date -r).
idle_fmt_epoch() {
  date -d "@$1" '+%Y-%m-%d %H:%M:%S' 2>/dev/null \
    || date -r "$1" '+%Y-%m-%d %H:%M:%S' 2>/dev/null \
    || echo "$1"
}

idle_last_activity() {
  if [ -f "$IDLE_STATE_DIR/last_activity" ]; then
    cat -- "$IDLE_STATE_DIR/last_activity"
  else
    idle_now
  fi
}

idle_watcher_alive() {
  local pid
  [ -f "$IDLE_STATE_DIR/watcher.pid" ] || return 1
  pid=$(cat -- "$IDLE_STATE_DIR/watcher.pid" 2>/dev/null) || return 1
  # The pid file is filesystem-controlled data — it must be a bare number
  # before it is trusted by kill/kill -0 anywhere (#1326).
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  kill -0 "$pid" 2>/dev/null
}

# Service names of currently running compose services (one per line).
idle_running_services() {
  local out
  profile_args
  out=$(dc "${PROFILE_ARGS[@]}" ps --services --filter status=running 2>/dev/null || true)
  if [ -z "$out" ]; then
    # Fallback for engines without `ps --services`: match known names in `ps`.
    out=$(dc "${PROFILE_ARGS[@]}" ps 2>/dev/null \
      | grep -oE 'postgres|ai-service|worker|frontend|api' | sort -u || true)
  fi
  echo "$out"
}

idle_is_running() {
  idle_running_services | grep -qx "$1"
}

# Signal 1: established TCP connection on any published service port.
# Only the server side (local address = our port) counts. An open browser tab
# (keep-alive / HMR websocket) is therefore treated as activity — sleeping
# while the UI is open in a tab would be wrong anyway.
idle_tcp_activity() {
  local port
  for port in "$@"; do
    if command -v ss >/dev/null 2>&1; then
      if ss -tnH state established 2>/dev/null \
          | awk -v p="$port" '{n=split($4,a,":"); if (a[n]==p) f=1} END{exit !f}'; then
        return 0
      fi
    elif command -v netstat >/dev/null 2>&1; then
      # BSD netstat prints local addr as host.port (e.g. 127.0.0.1.3000).
      if netstat -an 2>/dev/null \
          | awk -v p="$port" '$NF=="ESTABLISHED"{n=split($4,a,/[.:]/); if (a[n]==p) f=1} END{exit !f}'; then
        return 0
      fi
    fi
  done
  return 1
}

# Signal 2: an active client session on postgres (pool idles don't count —
# only state='active', excluding the probe itself).
idle_db_activity() {
  local pg_user pg_db n
  idle_is_running postgres || return 1
  pg_user=$(read_port POSTGRES_USER joidy)
  pg_db=$(read_port POSTGRES_DB joidy)
  n=$(dc exec -T postgres psql -U "$pg_user" -d "$pg_db" -tAc \
      "SELECT count(*) FROM pg_stat_activity WHERE state='active' AND pid<>pg_backend_pid()" \
      2>/dev/null | tr -d '[:space:]')
  case "$n" in ''|*[!0-9]*) return 1 ;; esac
  [ "$n" -gt 0 ]
}

# Signal 3: a file under the vault changed since the previous poll
# (`find -newer` + a marker file — portable to BSD find on macOS).
idle_vault_activity() {
  local vault="${JOIDY_VAULT_PATH:-${OBSIDIAN_VAULT_PATH:-$JOIDY_DATA_DIR/vault}}"
  local marker="$IDLE_STATE_DIR/vault.marker"
  local hit=""
  if [ -d "$vault" ] && [ -f "$marker" ]; then
    hit=$(find "$vault" -type f -newer "$marker" -print -quit 2>/dev/null)
  fi
  touch -- "$marker" 2>/dev/null || true
  [ -n "$hit" ]
}

idle_any_activity() {
  # Only host-published ports can carry observable client traffic; ai-service
  # and worker are internal-only since #1277.
  idle_tcp_activity "$(read_port FRONTEND_PORT 3000)" "$(read_port API_PORT 8000)" && return 0
  idle_db_activity && return 0
  idle_vault_activity && return 0
  return 1
}

# Snapshot running services, then sleep via the existing `joidy sleep` path
# plus the frontend (and postgres only when --idle-hibernate-db was given).
idle_do_sleep() {
  local hibernate_db="$1"
  local running
  profile_args
  running="$(idle_running_services)"
  if [ -z "$(echo "$running" | tr -d '[:space:]')" ]; then
    idle_log "idle timeout reached but no services running — nothing to sleep"
    idle_now >"$IDLE_STATE_DIR/last_activity"
    return 0
  fi
  printf '%s\n' "$running" >"$IDLE_STATE_DIR/pre_sleep_services"
  idle_log "idle timeout reached — sleeping (was running: $(echo "$running" | tr '\n' ' '), hibernate_db=$hibernate_db)"
  cmd_sleep || true
  if echo "$running" | grep -qx frontend; then
    dc "${PROFILE_ARGS[@]}" stop frontend >/dev/null 2>&1 \
      && idle_log "stopped frontend" || true
  fi
  if [ "$hibernate_db" = "1" ] && echo "$running" | grep -qx postgres; then
    dc "${PROFILE_ARGS[@]}" stop postgres >/dev/null 2>&1 \
      && idle_log "stopped postgres (--idle-hibernate-db)" || true
  fi
  idle_now >"$IDLE_STATE_DIR/slept"
  idle_log "sleep complete — wake with 'joidy wake' or any new activity"
}

# Restart the services recorded before the idle sleep, in dependency order.
# Shared by `joidy wake` and the watcher's auto-restore on new activity.
idle_restore_state() {
  local file="$IDLE_STATE_DIR/pre_sleep_services"
  local running svc
  profile_args
  running="$(idle_running_services)"
  if [ -f "$file" ]; then
    for svc in postgres api frontend worker ai-service; do
      grep -qx -- "$svc" "$file" 2>/dev/null || continue
      echo "$running" | grep -qx "$svc" && continue
      if dc "${PROFILE_ARGS[@]}" start "$svc" >/dev/null 2>&1; then
        idle_log "restored $svc"
      else
        idle_log "WARN: could not start $svc"
      fi
    done
    # Any recorded service outside the known list (future services).
    while IFS= read -r svc; do
      case "$svc" in postgres|api|frontend|worker|ai-service|'') continue ;; esac
      echo "$running" | grep -qx -- "$svc" && continue
      dc "${PROFILE_ARGS[@]}" start "$svc" >/dev/null 2>&1 \
        && idle_log "restored $svc" || true
    done <"$file"
    rm -f -- "$file"
  fi
  rm -f -- "$IDLE_STATE_DIR/slept"
  idle_now >"$IDLE_STATE_DIR/last_activity"
}

# Foreground watcher loop. Spawned detached by `joidy idle enable`; also the
# ExecStart of scripts/joidy-idle-watchdog.service (systemd --user).
cmd_idle_run() {
  mkdir -p -- "$IDLE_STATE_DIR"
  # Refuse to run a second watcher instance.
  if [ -f "$IDLE_STATE_DIR/watcher.pid" ]; then
    local old_pid
    old_pid=$(cat -- "$IDLE_STATE_DIR/watcher.pid" 2>/dev/null || true)
    # Only trust the pid file when it holds a bare number (#1326).
    if [[ "$old_pid" =~ ^[0-9]+$ ]] && [ "$old_pid" != "$$" ] && kill -0 "$old_pid" 2>/dev/null; then
      echo "idle watcher already running (pid $old_pid) — exiting" >&2
      exit 0
    fi
  fi
  echo "$$" >"$IDLE_STATE_DIR/watcher.pid"
  trap 'rm -f -- "$IDLE_STATE_DIR/watcher.pid"; exit 0' TERM INT

  local timeout_min poll_s hibernate_db
  timeout_min=$(read_port JOIDY_IDLE_TIMEOUT 15)
  poll_s=$(read_port JOIDY_IDLE_POLL_SECONDS 60)
  hibernate_db=0
  if [ -f "$IDLE_STATE_DIR/watcher.conf" ]; then
    # Parse the single expected key instead of dot-sourcing the file —
    # $IDLE_STATE_DIR lives under the user-writable data dir, so `.` would
    # execute anything planted there (#1332).
    IDLE_HIBERNATE_DB=$(grep -E '^IDLE_HIBERNATE_DB=' "$IDLE_STATE_DIR/watcher.conf" | tail -1 | cut -d= -f2-)
    case "$IDLE_HIBERNATE_DB" in 0 | 1) ;; *) IDLE_HIBERNATE_DB="" ;; esac
  fi
  hibernate_db="${IDLE_HIBERNATE_DB:-$hibernate_db}"
  # Numeric sanity — fall back to defaults on garbage values.
  case "$timeout_min" in ''|*[!0-9]*) timeout_min=15 ;; esac
  case "$poll_s" in ''|*[!0-9]*) poll_s=60 ;; esac

  [ -f "$IDLE_STATE_DIR/last_activity" ] || idle_now >"$IDLE_STATE_DIR/last_activity"
  idle_log "watcher started (pid $$, timeout=${timeout_min}m, poll=${poll_s}s, hibernate_db=$hibernate_db)"

  while :; do
    if idle_any_activity; then
      idle_now >"$IDLE_STATE_DIR/last_activity"
      if [ -f "$IDLE_STATE_DIR/slept" ]; then
        idle_log "activity detected while asleep — restoring services"
        idle_restore_state
        idle_log "restore complete"
      fi
    elif [ ! -f "$IDLE_STATE_DIR/slept" ]; then
      local now last
      now=$(idle_now)
      last=$(idle_last_activity)
      if [ $((now - last)) -ge $((timeout_min * 60)) ]; then
        idle_do_sleep "$hibernate_db"
      fi
    fi
    # Foreground `sleep` would delay the TERM/INT trap until it returns —
    # `joidy idle disable` and systemd stop then wait out the whole poll
    # interval before escalating to kill -9. Run it in the background so
    # `wait` is interrupted and the trap fires immediately (#2358; same
    # idiom as db_backup_loop.sh's sleep_interruptible).
    sleep "$poll_s" &
    wait "$!" 2>/dev/null || true
  done
}

cmd_idle_enable() {
  local hibernate_db=0 arg
  for arg in "$@"; do
    case "$arg" in
      --idle-hibernate-db) hibernate_db=1 ;;
      *) die_usage "Unknown option: $arg" "joidy idle enable [--idle-hibernate-db]" ;;
    esac
  done
  mkdir -p -- "$IDLE_STATE_DIR"
  if idle_watcher_alive; then
    print_warn "Idle watcher already running (pid $(cat -- "$IDLE_STATE_DIR/watcher.pid" 2>/dev/null))"
    return 0
  fi
  printf 'IDLE_HIBERNATE_DB=%s\n' "$hibernate_db" >"$IDLE_STATE_DIR/watcher.conf"
  [ -f "$IDLE_STATE_DIR/last_activity" ] || idle_now >"$IDLE_STATE_DIR/last_activity"
  # Re-exec the resolved script path so this works both for repo checkouts
  # and single-file installs (/usr/local/bin/joidy).
  local self
  self="$(readlink -f -- "$0" 2>/dev/null || true)"
  [ -f "$self" ] || self="$0"
  nohup bash -- "$self" idle run </dev/null >>"$IDLE_STATE_DIR/watcher.log" 2>&1 &
  local pid=$!
  disown "$pid" 2>/dev/null || true
  echo "$pid" >"$IDLE_STATE_DIR/watcher.pid"
  local extra="frontend"
  [ "$hibernate_db" = "1" ] && extra="frontend, postgres"
  print_ok "Idle watcher started (pid $pid)"
  echo "  Sleeps the stack after $(read_port JOIDY_IDLE_TIMEOUT 15) min without activity"
  echo "  (via 'joidy sleep' + ${extra}). State: $IDLE_STATE_DIR"
  echo "  Inspect with 'joidy idle status', stop with 'joidy idle disable'."
}

cmd_idle_disable() {
  local pid i
  if ! idle_watcher_alive; then
    print_warn "Idle watcher is not running"
    rm -f -- "$IDLE_STATE_DIR/watcher.pid"
    return 0
  fi
  pid=$(cat -- "$IDLE_STATE_DIR/watcher.pid" 2>/dev/null)
  # idle_watcher_alive() already proved the pid file holds a bare number and a
  # live process, but re-validate at the kill site — never signal a value we
  # have not checked (#1326).
  if [[ ! "$pid" =~ ^[0-9]+$ ]]; then
    print_err "watcher.pid is corrupt ('$pid') — removing it without signalling anything"
    rm -f -- "$IDLE_STATE_DIR/watcher.pid"
    return 1
  fi
  kill "$pid" 2>/dev/null || true
  for i in 1 2 3 4 5 6 7 8 9 10; do
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.5
  done
  if kill -0 "$pid" 2>/dev/null; then
    kill -9 "$pid" 2>/dev/null || true
  fi
  rm -f -- "$IDLE_STATE_DIR/watcher.pid"
  print_ok "Idle watcher stopped (the stack was left untouched)."
}

cmd_idle_status() {
  local timeout_min poll_s last now remaining
  timeout_min=$(read_port JOIDY_IDLE_TIMEOUT 15)
  poll_s=$(read_port JOIDY_IDLE_POLL_SECONDS 60)
  echo ""
  if idle_watcher_alive; then
    print_ok "Idle watcher: RUNNING (pid $(cat -- "$IDLE_STATE_DIR/watcher.pid" 2>/dev/null), poll ${poll_s}s)"
  else
    print_warn "Idle watcher: stopped — enable with 'joidy idle enable'"
  fi
  echo "  Timeout:       ${timeout_min} min (JOIDY_IDLE_TIMEOUT)"
  if [ -f "$IDLE_STATE_DIR/watcher.conf" ] && grep -q -- 'IDLE_HIBERNATE_DB=1' "$IDLE_STATE_DIR/watcher.conf"; then
    echo "  Hibernate DB:  yes (--idle-hibernate-db)"
  fi
  if [ -f "$IDLE_STATE_DIR/last_activity" ]; then
    last=$(cat -- "$IDLE_STATE_DIR/last_activity" 2>/dev/null)
    case "$last" in ''|*[!0-9]*) last=$(idle_now) ;; esac
    now=$(idle_now)
    echo "  Last activity: $(idle_fmt_epoch "$last")"
    if [ -f "$IDLE_STATE_DIR/slept" ]; then
      echo "  Stack state:   ASLEEP since $(idle_fmt_epoch "$(cat -- "$IDLE_STATE_DIR/slept" 2>/dev/null)")"
      echo "                 ('joidy wake' restores the recorded services)"
    else
      remaining=$((timeout_min * 60 - (now - last)))
      [ "$remaining" -lt 0 ] && remaining=0
      echo "  Sleep in:      ${remaining}s (≈$((remaining / 60))m) if no new activity"
    fi
  else
    echo "  Last activity: (not recorded yet)"
  fi
  echo ""
}

cmd_idle() {
  local sub="${1:-status}"
  [ "$#" -gt 0 ] && shift
  case "$sub" in
    enable)  cmd_idle_enable "$@" ;;
    disable) no_extra_args "idle disable" "$@"; cmd_idle_disable ;;
    status)  no_extra_args "idle status" "$@";  cmd_idle_status ;;
    run)     no_extra_args "idle run" "$@";     cmd_idle_run ;;  # foreground loop — used by enable/systemd
    *) die_usage "Unknown idle subcommand: $sub" \
         "joidy idle enable [--idle-hibernate-db] | disable | status" ;;
  esac
}

# Host directory where dumps are written:
# JOIDY_BACKUP_DIR (env/.env) → $JOIDY_DATA_DIR/backups (same default compose
# uses for the backup service's bind mount).
backup_dir() {
  local d
  d=$(read_setting JOIDY_BACKUP_DIR "")
  [ -z "$d" ] && d="$JOIDY_DATA_DIR/backups"
  echo "$d"
}

pg_ready_or_fail() {
  local pg_user pg_db rc=0
  pg_user=$(read_setting POSTGRES_USER joidy)
  pg_db=$(read_setting POSTGRES_DB joidy)
  # Bounded probe (#2349): a wedged engine reports a timeout instead of
  # hanging `joidy backup|restore` on `compose exec` forever.
  dc_timed "${JOIDY_DC_PROBE_TIMEOUT:-15}" exec -T postgres \
    pg_isready -U "$pg_user" -d "$pg_db" >/dev/null 2>&1 || rc=$?
  if [ "$rc" -eq 124 ]; then
    print_err "Timed out after ${JOIDY_DC_PROBE_TIMEOUT:-15}s waiting for the container engine — is the Docker daemon responsive?"
    exit 1
  elif [ "$rc" -ne 0 ]; then
    print_err "The 'postgres' service is not running — start it first (joidy up or make dev)."
    exit 1
  fi
}

cmd_backup() {
  pg_ready_or_fail
  local pg_user pg_db dir file ts dump_rc=0
  pg_user=$(read_setting POSTGRES_USER joidy)
  pg_db=$(read_setting POSTGRES_DB joidy)
  dir=$(backup_dir)
  mkdir -p -- "$dir"
  ts=$(date +%Y%m%d-%H%M%S)
  local enc_key encrypt=0
  # env var → .env file (read_setting handles both)
  enc_key=$(read_setting BACKUP_ENCRYPTION_KEY "")
  if [ -n "$enc_key" ]; then
    if command -v openssl >/dev/null 2>&1; then
      encrypt=1
      file="$dir/joidy-${ts}.dump.enc"
    else
      print_warn "BACKUP_ENCRYPTION_KEY is set but openssl is not installed — writing an UNENCRYPTED dump"
      file="$dir/joidy-${ts}.dump"
    fi
  else
    file="$dir/joidy-${ts}.dump"
  fi
  print_status "Dumping '$pg_db' → $file"
  # Local socket auth inside the postgres container is trust, so no password is
  # needed here. Write to a temp name first: a failed dump never leaves a
  # truncated archive masquerading as a good backup. umask 077 in the subshell
  # makes the archive owner-only from creation — dumps contain the full DB
  # contents, including secrets (#1281). With BACKUP_ENCRYPTION_KEY set the
  # dump stream is piped through openssl AES-256-CBC so plaintext never
  # touches disk (#1286); pipefail in that subshell propagates pg_dump's
  # exit status past openssl's so a failed dump can't encrypt+archive a
  # truncated stream as a valid .enc (#2371).
  if [ "$encrypt" -eq 1 ]; then
    if (umask 077; set -o pipefail; dc_timed "${JOIDY_BACKUP_TIMEOUT:-300}" exec -T postgres pg_dump -Fc -U "$pg_user" -d "$pg_db" \
      | BACKUP_ENCRYPTION_KEY="$enc_key" openssl enc -aes-256-cbc -pbkdf2 -salt \
        -pass env:BACKUP_ENCRYPTION_KEY > "$file.tmp"); then
      mv -- "$file.tmp" "$file"
    else
      dump_rc=$?
      rm -f -- "$file.tmp"
      if [ "$dump_rc" -eq 124 ]; then
        print_err "pg_dump timed out after ${JOIDY_BACKUP_TIMEOUT:-300}s — is the Docker daemon responsive?"
      else
        print_err "pg_dump/encryption failed"
      fi
      exit 1
    fi
  elif (umask 077; dc_timed "${JOIDY_BACKUP_TIMEOUT:-300}" exec -T postgres pg_dump -Fc -U "$pg_user" -d "$pg_db" > "$file.tmp"); then
    mv -- "$file.tmp" "$file"
  else
    dump_rc=$?
    rm -f -- "$file.tmp"
    if [ "$dump_rc" -eq 124 ]; then
      print_err "pg_dump timed out after ${JOIDY_BACKUP_TIMEOUT:-300}s — is the Docker daemon responsive?"
    else
      print_err "pg_dump failed"
    fi
    exit 1
  fi
  print_ok "Backup written: $file ($(du -h -- "$file" | cut -f1))"
  # Apply the same retention policy the scheduled sidecar uses. The script
  # lives next to joidy in repo clones and in <project>/scripts on system
  # installs (e.g. AUR /usr/share/joidy/scripts).
  local prune_script=""
  for candidate in "$SCRIPT_DIR/db_backup.sh" "$PROJECT_DIR/scripts/db_backup.sh"; do
    [ -f "$candidate" ] && prune_script="$candidate" && break
  done
  if [ -n "$prune_script" ]; then
    BACKUP_DIR="$dir" \
    BACKUP_RETENTION_DAYS="$(read_setting BACKUP_RETENTION_DAYS 14)" \
    BACKUP_RETENTION_WEEKS="$(read_setting BACKUP_RETENTION_WEEKS 4)" \
    BACKUP_WEEKLY_DAY="$(read_setting BACKUP_WEEKLY_DAY 0)" \
      bash -- "$prune_script" prune || print_warn "retention pruning failed"
  fi
}

cmd_restore() {
  local file="" force=0 arg
  for arg in "$@"; do
    case "$arg" in
      --force|-f) force=1 ;;
      -*) die_usage "Unknown option: $arg" "joidy restore <file.dump> [--force]" ;;
      *) [ -n "$file" ] && die_usage "Unexpected extra argument: $arg" \
           "joidy restore <file.dump> [--force]"
         file="$arg" ;;
    esac
  done
  # --yes / -y from the joidy CLI wrapper maps to the same overwrite
  # confirmation as --force (#2367).
  [ "${JOIDY_YES:-0}" = "1" ] && force=1
  if [ -z "$file" ]; then
    die_usage "Missing backup file" "joidy restore <file.dump> [--force]"
  fi
  if [ ! -f "$file" ]; then
    print_err "Backup file not found: $file"
    echo "  Dumps live in: $(backup_dir)" >&2
    exit 1
  fi
  # Encrypted dumps (*.dump.enc, #1286) are decrypted to a temp file first;
  # the rest of the flow then sees a normal pg_dump custom archive.
  # display_name keeps the original path for user-facing messages after
  # `file` is repointed at the temp copy.
  local display_name="$file"
  if [ "${file%.enc}" != "$file" ]; then
    local enc_key dec_tmp
    enc_key=$(read_setting BACKUP_ENCRYPTION_KEY "")
    if [ -z "$enc_key" ]; then
      print_err "'$file' is encrypted — set BACKUP_ENCRYPTION_KEY (env or .env) to decrypt it."
      exit 1
    fi
    if ! command -v openssl >/dev/null 2>&1; then
      print_err "openssl is required to decrypt '$file' but is not installed."
      exit 1
    fi
    dec_tmp="$(mktemp "${TMPDIR:-/tmp}/joidy-restore-XXXXXX.dump")"
    trap 'rm -f "$dec_tmp"' EXIT
    if ! BACKUP_ENCRYPTION_KEY="$enc_key" openssl enc -d -aes-256-cbc -pbkdf2 \
      -pass env:BACKUP_ENCRYPTION_KEY -in "$file" -out "$dec_tmp"; then
      print_err "Decryption failed — wrong BACKUP_ENCRYPTION_KEY?"
      exit 1
    fi
    file="$dec_tmp"
  fi
  if [ "$(head -c 5 -- "$file" 2>/dev/null)" != "PGDMP" ]; then
    print_err "'$file' is not a pg_dump custom-format archive (missing PGDMP header)"
    exit 1
  fi
  pg_ready_or_fail
  local pg_user pg_db n_tables probe_ok=1
  pg_user=$(read_setting POSTGRES_USER joidy)
  pg_db=$(read_setting POSTGRES_DB joidy)
  # The probe's exit status must distinguish "DB is empty" from "count
  # unknown". A probe failure (auth, transient container error) previously
  # produced an empty n_tables that skipped the guard entirely — failing
  # *open* exactly when the DB is unreachable/sick and a mistaken
  # `pg_restore --clean` is most destructive (#2371). Only an explicit
  # numeric count clears the guard; --force bypasses it as before.
  n_tables=$(dc_timed "${JOIDY_DC_PROBE_TIMEOUT:-15}" exec -T postgres psql -U "$pg_user" -d "$pg_db" -tAc \
    "SELECT count(*) FROM information_schema.tables WHERE table_schema='public'" 2>/dev/null) || probe_ok=0
  case "$n_tables" in ''|*[!0-9]*) probe_ok=0 ;; esac
  if [ "$force" -ne 1 ]; then
    if [ "$probe_ok" -ne 1 ]; then
      print_err "Could not verify that '$pg_db' is empty (table-count probe failed) — refusing to restore without --force."
      echo "  The restore runs pg_restore --clean, which drops existing objects first."
      echo "  To proceed anyway:  joidy restore $display_name --force"
      exit 1
    elif [ "$n_tables" -gt 0 ]; then
      print_err "Database '$pg_db' is live ($n_tables tables) — refusing to overwrite without --force."
      echo "  The restore runs pg_restore --clean, which drops existing objects first."
      echo "  To proceed:  joidy restore $display_name --force"
      exit 1
    fi
  fi
  print_status "Restoring $display_name → '$pg_db'"
  # --single-transaction wraps the restore in one transaction so a mid-restore
  # failure rolls back instead of leaving a half-restored, --clean-torn DB
  # (#2371). It is only incompatible with -j, which we do not use. The engine
  # call is bounded (#2349): on the deadline `timeout` kills the client and a
  # wedged daemon fails with a clear message instead of hanging forever.
  local restore_rc=0
  cat -- "$file" | dc_timed "${JOIDY_RESTORE_TIMEOUT:-300}" exec -T postgres \
    pg_restore -U "$pg_user" -d "$pg_db" --clean --if-exists --no-owner \
    --no-privileges --single-transaction || restore_rc=$?
  if [ "$restore_rc" -eq 124 ]; then
    print_err "pg_restore timed out after ${JOIDY_RESTORE_TIMEOUT:-300}s — is the Docker daemon responsive?"
    exit 1
  elif [ "$restore_rc" -ne 0 ]; then
    print_err "pg_restore failed"
    exit 1
  fi
  print_ok "Restore complete."
  print_warn "Restart the services so they pick up the restored state: joidy restart"
}

# ─── joidy doctor (#2121) ───────────────────────────────────────
# Bundles the documented failure modes into one diagnostic pass: env-file
# resolution/permissions, POSTGRES_PASSWORD presence and live auth drift
# (auto-repaired exactly like `joidy up`), data-dir existence/ownership,
# dev-artifact writability and worktree staleness.
# Exit code: 0 when every check is ok or only informational warnings were
# found, 1 when something needs the operator. `--json` emits one object with
# a `checks` array ({check, status, detail, fix}) for scripts/agents.
DOCTOR_JSON=0
DOCTOR_FAILED=0
DOCTOR_RESULTS=()

# Escape a string for embedding inside a JSON string literal: backslashes and
# quotes first, then the named control escapes \n \r \t, then strip any other
# control characters (<0x20, DEL) that JSON forbids raw. A detail carrying a
# newline or tab (an env path, find output with odd filenames) must not
# produce unparseable output for agent consumers (#2358).
json_escape() {
  local s="$1"
  s=${s//\\/\\\\}
  s=${s//\"/\\\"}
  s=${s//$'\n'/\\n}
  s=${s//$'\r'/\\r}
  s=${s//$'\t'/\\t}
  s=$(printf '%s' "$s" | tr -d '\000-\010\013\014\016-\037\177')
  printf '%s' "$s"
}

doctor_check() {
  # $1 name, $2 status(ok|warn|fail), $3 detail, $4 fix hint (optional)
  local name="$1" status="$2" detail="$3" fix="${4:-}"
  [ "$status" = "fail" ] && DOCTOR_FAILED=1
  if [ "$DOCTOR_JSON" = "1" ]; then
    local d f
    d=$(json_escape "$detail")
    f=$(json_escape "$fix")
    DOCTOR_RESULTS+=("{\"check\":\"$name\",\"status\":\"$status\",\"detail\":\"$d\",\"fix\":\"$f\"}")
    return 0
  fi
  case "$status" in
    ok)   print_ok "$name: $detail" ;;
    warn) print_warn "$name: $detail" ;;
    fail) print_err "$name: $detail" ;;
  esac
  [ -n "$fix" ] && echo "    fix: $fix"
  return 0
}

cmd_doctor() {
  DOCTOR_JSON=0
  DOCTOR_FAILED=0
  DOCTOR_RESULTS=()
  local arg
  for arg in "$@"; do
    case "$arg" in
      --json) DOCTOR_JSON=1 ;;
      *) die_usage "Unknown option: $arg" "joidy doctor [--json]" ;;
    esac
  done

  [ "$DOCTOR_JSON" = "0" ] && print_status "Joidy doctor — checking documented failure modes"

  # 1. env file resolution + permissions (#1281: secrets file must be 600).
  if [ -n "$ENV_FILE" ] && [ -f "$ENV_FILE" ]; then
    doctor_check env-file ok "$ENV_FILE"
    local perms
    perms=$(stat -c '%a' -- "$ENV_FILE" 2>/dev/null || stat -f '%Lp' "$ENV_FILE" 2>/dev/null || true)
    if [ "$perms" = "600" ]; then
      doctor_check env-perms ok "owner-only (600)"
    else
      doctor_check env-perms warn "permissions ${perms:-unknown} — secrets file should be 600" \
        "any mutating joidy command (e.g. joidy up) tightens it automatically"
    fi
  else
    doctor_check env-file fail "no .env resolved (looked in $PROJECT_DIR and $CONFIG_DIR_JOIDY)" \
      "run 'joidy up' once — it creates .env from .env.example with generated secrets"
  fi

  # 2. POSTGRES_PASSWORD presence — compose refuses to start without it (:?).
  local pg_pw pg_user pg_db
  pg_pw=$(read_setting POSTGRES_PASSWORD "")
  pg_user=$(read_setting POSTGRES_USER joidy)
  pg_db=$(read_setting POSTGRES_DB joidy)
  if [ -n "$pg_pw" ]; then
    doctor_check postgres-password ok "set"
  else
    doctor_check postgres-password fail "POSTGRES_PASSWORD is empty — compose refuses to start (POSTGRES_PASSWORD:?)" \
      "run 'joidy up' to generate one, or add it to ${ENV_FILE:-$PROJECT_DIR/.env}"
  fi

  # 3. Live password-auth drift — the self-heal from `joidy up` applies here
  # too so `joidy doctor` reports the fix status, not just the failure.
  if dc ps postgres 2>/dev/null | grep -qE 'Up|running'; then
    if postgres_auth_ok; then
      doctor_check postgres-auth ok "TCP password auth works for '$pg_user'"
    elif repair_postgres_auth; then
      doctor_check postgres-auth ok "env drift detected and auto-repaired (ALTER USER $pg_user)"
    else
      doctor_check postgres-auth fail "password auth rejected for '$pg_user' and auto-repair failed" \
        "docker exec -it ${COMPOSE_PROJECT}-postgres-1 psql -U $pg_user -d $pg_db — then: ALTER USER $pg_user WITH PASSWORD '<POSTGRES_PASSWORD>';"
    fi
  else
    doctor_check postgres-auth warn "postgres container not running — auth probe skipped" \
      "start the stack first (joidy up or make dev)"
  fi

  # 4. data dir: existence, writability, expected subdirs, foreign-owned
  # entries (the classic root-owned bind-mount artifact from AGENTS.md).
  if [ -d "$JOIDY_DATA_DIR" ]; then
    if [ -w "$JOIDY_DATA_DIR" ]; then
      doctor_check data-dir ok "$JOIDY_DATA_DIR writable"
    else
      doctor_check data-dir fail "$JOIDY_DATA_DIR not writable by uid $(id -u)" \
        "sudo chown -R $(id -u):$(id -g) $JOIDY_DATA_DIR"
    fi
    local sub missing=""
    for sub in db uploads vault backups logs; do
      [ -d "$JOIDY_DATA_DIR/$sub" ] || missing="$missing $sub"
    done
    if [ -z "$missing" ]; then
      doctor_check data-subdirs ok "db uploads vault backups logs present"
    else
      doctor_check data-subdirs warn "missing:${missing}" \
        "any mutating joidy command (e.g. joidy up) creates them"
    fi
    local foreign
    foreign=$(find "$JOIDY_DATA_DIR" -mindepth 1 -maxdepth 2 ! -user "$(id -u)" -print -quit 2>/dev/null || true)
    if [ -z "$foreign" ]; then
      doctor_check data-ownership ok "top-level entries owned by uid $(id -u)"
    else
      doctor_check data-ownership fail "foreign-owned entry: $foreign" \
        "sudo chown -R $(id -u):$(id -g) $JOIDY_DATA_DIR"
    fi
  else
    doctor_check data-dir warn "$JOIDY_DATA_DIR does not exist yet" \
      "created on the next 'joidy up'"
  fi

  # 5. Dev artifacts a root-run container can leave behind (#886 notes):
  # root-owned node_modules/.svelte-kit crash npm/svelte-kit with EACCES.
  local art
  for art in frontend/node_modules frontend/.svelte-kit; do
    if [ -d "$PROJECT_DIR/$art" ]; then
      if [ -w "$PROJECT_DIR/$art" ]; then
        doctor_check "dev-artifact:$art" ok "writable"
      else
        doctor_check "dev-artifact:$art" fail "not writable (root-owned — npm/svelte-kit sync crash with EACCES)" \
          "make fix-permissions, or sudo chown -R $(id -u):$(id -g) $art"
      fi
    fi
  done

  # 6. Worktree staleness — read-only check against the local upstream ref
  # (no fetch; a stale ref is still the best signal available offline).
  if git -C "$PROJECT_DIR" rev-parse --git-dir >/dev/null 2>&1; then
    local behind
    behind=$(git -C "$PROJECT_DIR" rev-list --count 'HEAD..@{upstream}' 2>/dev/null || true)
    if [ -z "$behind" ]; then
      doctor_check worktree ok "no upstream configured (detached or local-only branch)"
    elif [ "$behind" = "0" ]; then
      doctor_check worktree ok "up to date with upstream"
    else
      doctor_check worktree warn "$behind commit(s) behind upstream (local refs — run 'git fetch' to be sure)" \
        "git pull --ff-only, then rebuild images (AGENTS.md § Docker Rebuild After Pull)"
    fi
  fi

  if [ "$DOCTOR_JSON" = "1" ]; then
    if [ "${#DOCTOR_RESULTS[@]}" -gt 0 ]; then
      printf '{"checks":[%s]}\n' "$(printf '%s\n' "${DOCTOR_RESULTS[@]}" | paste -sd, -)"
    else
      printf '{"checks":[]}\n'
    fi
  else
    echo ""
    if [ "$DOCTOR_FAILED" = "1" ]; then
      print_err "doctor found problems — apply the fixes above"
    else
      print_ok "doctor: all checks passed"
    fi
  fi
  return "$DOCTOR_FAILED"
}

cmd_help() {
  cat <<'HELP'
joidy — Manage the Joidy Docker stack

Usage:
  joidy up         Start all services (detached; checks for updated images)
  joidy update     Pull latest images and recreate all containers
  joidy down       Stop all services
  joidy sleep      Stop heavy services (ai-service, worker) — hibernation
  joidy wake       Restart heavy services from hibernation
  joidy restart    Recreate all containers (applies updated images)
  joidy status     Show service status
  joidy pull       Pull latest images (without recreating containers)
  joidy logs       Tail logs (all services)
  joidy logs api   Tail logs for a specific service
  joidy idle enable [--idle-hibernate-db]
                   Start the background idle watchdog (auto-sleep)
  joidy idle disable
                   Stop the watchdog (running services untouched)
  joidy idle status
                   Watcher state, last activity, time until sleep
  joidy backup     Write a compressed pg_dump to the backups dir
  joidy restore <file> [--force]  Restore a dump into the database
                   (refuses to overwrite a live DB without --force)
  joidy doctor [--json]  Diagnose documented failure modes (env drift,
                   postgres auth, data dirs/ownership, worktree staleness)
                   and auto-repair what `joidy up` would repair
  joidy help       Show this help message

Image updates: `joidy up` and `joidy restart` compare each image's local
digest with the registry's current digest. If a newer image exists you are
prompted before pulling in an interactive TTY; non-interactive or offline runs
warn and continue with local images (startup never breaks). `joidy restart`
recreates containers instead of restarting them in place, so a pulled image is
always applied. `joidy update` pulls and recreates every container in one step
(used after upgrading the AUR package). Set JOIDY_SKIP_UPDATE_CHECK=1 to skip
the automatic digest check.

Idle watchdog: `joidy idle enable` detaches a watcher that polls established
HTTP connections on the published ports (frontend/api/ai-service/worker),
active PostgreSQL sessions, and vault file changes. After JOIDY_IDLE_TIMEOUT
minutes (.env, default 15) with no activity it snapshots the running services
and sleeps the stack via the existing `joidy sleep` path plus the frontend;
postgres keeps running unless enabled with --idle-hibernate-db. `joidy wake`
— or any new activity — restores the recorded services. An optional systemd
user unit ships in scripts/joidy-idle-watchdog.service.

Scheduled backups: `joidy up` starts the `backup` sidecar automatically —
pg_dump -Fc on BACKUP_SCHEDULE (cron, default "0 3 * * *"), dumps in
<data>/backups (or JOIDY_BACKUP_DIR), pruned to BACKUP_RETENTION_DAYS daily +
BACKUP_RETENTION_WEEKS weekly dumps. Set BACKUP_ENABLED=false to opt out.
Set BACKUP_ENCRYPTION_KEY to encrypt dumps with AES-256-CBC (openssl) —
files are written as *.dump.enc and `joidy restore` decrypts them with the
same key (#1286). Dumps are plaintext otherwise — see SECURITY.md.
Verify backups end-to-end with: make backup-verify

Engine timeouts (#2349): non-interactive docker/compose calls in the
status/backup/restore paths run under a deadline so a wedged daemon fails
with a clear message instead of hanging forever. Budgets (seconds):
JOIDY_DC_PROBE_TIMEOUT (default 15 — readiness/status/table-count probes),
JOIDY_BACKUP_TIMEOUT and JOIDY_RESTORE_TIMEOUT (default 300 — pg_dump /
pg_restore). Without coreutils `timeout` or `gtimeout`, calls run unbounded.

Power management (Settings → Servicios): DISABLED by default (#1278).
Set POWER_MANAGEMENT_ENABLED=true in .env and `joidy up` mounts the engine
socket into the API via docker-compose.power.yml (DOCKER_GID auto-detected
on Docker). The socket grants full container-engine control — read the
residual-risk section in SECURITY.md before enabling.

On first run, .env is auto-created from .env.example with generated
POSTGRES_PASSWORD, SECRET_KEY, INTERNAL_SECRET, INTERNAL_API_TOKEN, and
GRAFANA_ADMIN_PASSWORD.
For AUR installs (read-only /usr/share/joidy), .env is stored in
~/.config/joidy/.env. Edit it to add GEMINI_API_KEY, JOIDY_VAULT_PATH, etc.

The project directory is auto-detected from the script location.

Port fallback: `joidy up` checks the host ports for api (8000) and frontend
(3000) — the only services published to the host, bound to BIND_ADDR
(default 127.0.0.1; set BIND_ADDR=0.0.0.0 in .env for LAN access).
ai-service (8002) and worker (8001) stay on the internal compose network.
If a port is already bound by a foreign process, it tries up to 5
subsequent ports; if none are free, it aborts without starting any service
(no half-started stack). Ports held by joidy's own containers are reused,
so re-running `joidy up` is idempotent.
HELP
}

# Main
# Commands that take no arguments reject extras with a usage error (exit 2,
# #2367) — previously they were silently ignored.
case "${1:-help}" in
  up)       shift; no_extra_args up "$@";      cmd_up ;;
  update)   shift; no_extra_args update "$@";  cmd_update ;;
  down)     shift; no_extra_args down "$@";    cmd_down ;;
  sleep)    shift; no_extra_args sleep "$@";   cmd_sleep ;;
  wake)     shift; no_extra_args wake "$@";    cmd_wake ;;
  restart)  shift; no_extra_args restart "$@"; cmd_restart ;;
  status)   shift; cmd_status "$@" ;;
  pull)     shift; no_extra_args pull "$@";    cmd_pull ;;
  logs)     shift; cmd_logs "$@" ;;
  idle)     shift; cmd_idle "$@" ;;
  backup)   shift; no_extra_args backup "$@";  cmd_backup ;;
  restore)  shift; cmd_restore "$@" ;;
  doctor)   shift; cmd_doctor "$@" ;;
  help|--help|-h) cmd_help ;;
  *)
    print_err "Unknown command: $1" >&2
    echo "" >&2
    cmd_help >&2
    exit "$EXIT_USAGE"
    ;;
esac
