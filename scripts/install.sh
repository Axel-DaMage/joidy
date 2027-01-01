#!/usr/bin/env bash
# Joidy — universal one-shot installer for Linux / macOS / WSL2
#
# Usage (Linux / macOS / WSL2) — the URL is pinned to a release tag so the
# script itself is an immutable artifact (#1394). Check the README or the
# releases page for the latest tag; SHA256SUMS.txt is attached to every
# release if you want to verify the script before piping it to bash:
#   curl -fsSL https://raw.githubusercontent.com/Axel-DaMage/joidy/v2.6.1/scripts/install.sh | bash
#
# Windows (PowerShell) — separate installer:
#   irm https://raw.githubusercontent.com/Axel-DaMage/joidy/v2.6.1/scripts/install.ps1 | iex
#
# What it does:
#   1. Checks git and a container engine (Docker/Podman). If the engine is
#      missing or not running it prints the official install link and waits
#      for one user confirmation, then retries once. It never installs Docker
#      itself (#983).
#   2. Resolves the latest published GitHub release tag via the releases API
#      and clones Axel-DaMage/joidy at that tag (immutable snapshot, #1394)
#      into $JOIDY_DIR (default ~/joidy). An existing checkout is offered an
#      update path; a non-repo directory is never overwritten.
#   3. Bootstraps .env from .env.example and auto-generates SECRET_KEY and
#      POSTGRES_PASSWORD.
#   4. Interactively asks for GEMINI_API_KEY and the vault path —
#      the only configuration Joidy needs — and writes them to .env.
#   5. Installs the `joidy` CLI into ~/.local/bin and wires PATH.
#   6. Runs `joidy up` when an engine is ready and a terminal is attached,
#      then opens http://localhost:<FRONTEND_PORT> in the default browser.
#
# Environment overrides:
#   JOIDY_DIR            — install location (default: $HOME/joidy)
#   JOIDY_BRANCH         — dev-only override: git ref to clone instead of the
#                          latest release tag (e.g. development). Do NOT use
#                          for normal installs — branches are mutable (#1394).
#   JOIDY_NONINTERACTIVE — set to 1 to disable all prompts (CI/scripted use)
#   JOIDY_SKIP_START     — set to 1 to skip `joidy up` at the end
set -euo pipefail

REPO="https://github.com/Axel-DaMage/joidy.git"
REPO_API="https://api.github.com/repos/Axel-DaMage/joidy"
# Empty = resolve the latest release tag below (#1394). JOIDY_BRANCH is a
# dev-only override for installing unreleased code.
BRANCH="${JOIDY_BRANCH:-}"
DIR="${JOIDY_DIR:-$HOME/joidy}"
NONINTERACTIVE="${JOIDY_NONINTERACTIVE:-0}"
SKIP_START="${JOIDY_SKIP_START:-0}"

# ── Colors ────────────────────────────────────────────────────────────────────
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
BLUE='\033[0;34m'
BOLD='\033[1m'
NC='\033[0m'

ok()    { echo -e "${GREEN}✓${NC} $*"; }
warn()  { echo -e "${YELLOW}⚠${NC} $*"; }
err()   { echo -e "${RED}✗${NC} $*" >&2; }
step()  { echo -e "${BLUE}→${NC} ${BOLD}$*${NC}"; }
banner(){ echo -e "\n${BOLD}$*${NC}"; }

# ── Interactivity ─────────────────────────────────────────────────────────────
# `curl | bash` leaves stdin attached to the pipe, so prompts must be read
# from /dev/tty. CI and scripted runs have no controlling terminal at all —
# detect that once and skip every prompt instead of blocking.
CAN_PROMPT=0
if [ "$NONINTERACTIVE" != "1" ]; then
  if [ -t 0 ] || (exec 3</dev/tty) 2>/dev/null; then
    CAN_PROMPT=1
  fi
fi

# read_tty <prompt> <varname> — reads one line from the user's terminal.
# Only call when CAN_PROMPT=1.
read_tty() {
  local prompt_text="$1" var_name="$2"
  if [ -t 0 ]; then
    read -r -p "$prompt_text" "$var_name" || true
  else
    read -r -p "$prompt_text" "$var_name" </dev/tty || true
  fi
}

# resolve_latest_release_tag — prints the tag_name of the newest published
# GitHub release (pre-releases included — Joidy ships betas; drafts are never
# returned by the unauthenticated API). Empty output (exit 0) on network/API
# failure so callers can fall back — the trailing `|| true` keeps `set -e`
# from aborting when grep finds no match.
resolve_latest_release_tag() {
  local json=""
  if command -v curl &>/dev/null; then
    json=$(curl -fsSL --max-time 15 "${REPO_API}/releases?per_page=1" 2>/dev/null) || true
  elif command -v wget &>/dev/null; then
    json=$(wget -qO- --timeout=15 "${REPO_API}/releases?per_page=1" 2>/dev/null) || true
  fi
  printf '%s' "$json" | grep -m1 '"tag_name"' | sed 's/.*"tag_name"[^"]*"\([^"]*\)".*/\1/' || true
}

# ── OS detection ──────────────────────────────────────────────────────────────
detect_os() {
  case "$(uname -s)" in
    Linux*)
      if grep -qi microsoft /proc/version 2>/dev/null; then
        echo "wsl"
      else
        echo "linux"
      fi
      ;;
    Darwin*) echo "macos" ;;
    *)       echo "unknown" ;;
  esac
}

OS=$(detect_os)

# ── Windows guard: this script must run inside WSL2 ──────────────────────────
if [ "$OS" = "unknown" ]; then
  err "Unsupported OS. On Windows, use the PowerShell installer:"
  echo ""
  echo "  irm https://raw.githubusercontent.com/Axel-DaMage/joidy/v2.6.1/scripts/install.ps1 | iex"
  echo ""
  exit 1
fi

# ── Release channel (#1394) ─────────────────────────────────────────────────
# The default install target is the newest published release tag — an
# immutable snapshot — never a mutable branch. JOIDY_BRANCH overrides this
# for development/testing only.
if [ -z "$BRANCH" ]; then
  BRANCH="$(resolve_latest_release_tag)"
  if [ -z "$BRANCH" ]; then
    BRANCH="main"
    warn "Could not resolve the latest release tag (offline or rate-limited) — falling back to branch 'main'."
    warn "Set JOIDY_BRANCH=<tag> to pin a specific release."
  fi
fi

banner "=== Joidy Installer ==="
echo "  OS: $OS | Target: $DIR | Ref: $BRANCH"
echo ""

# ── Prerequisites ─────────────────────────────────────────────────────────────
step "Checking prerequisites..."

if ! command -v git &>/dev/null; then
  err "git is required but not installed."
  case "$OS" in
    linux|wsl) echo "  Install: sudo apt install git   (Debian/Ubuntu)"; echo "           sudo dnf install git   (Fedora/RHEL)" ;;
    macos)     echo "  Install: brew install git   or  xcode-select --install" ;;
  esac
  err "Please install git and re-run the installer."
  exit 1
fi
GIT_VER="$(git --version 2>/dev/null | awk '{print $3}' || true)"
ok "git: ${GIT_VER:-found}"

# Container engine: Joidy runs on Docker or Podman. The engine must be both
# installed AND running (docker/podman info) before we can start the stack.
engine_ready() {
  if command -v docker &>/dev/null; then
    docker info &>/dev/null && return 0
  fi
  if command -v podman &>/dev/null; then
    podman info &>/dev/null && return 0
  fi
  return 1
}

docker_install_hint() {
  case "$OS" in
    wsl)   echo "  → Install Docker Desktop on Windows and enable WSL2 integration:"
           echo "    https://docs.docker.com/desktop/wsl/" ;;
    linux) echo "  → Install Docker: https://docs.docker.com/engine/install/"
           echo "    (or Podman: https://podman.io/docs/installation)" ;;
    macos) echo "  → Install Docker Desktop: https://docs.docker.com/desktop/install/mac-install/"
           echo "    (or Podman: https://podman.io/docs/installation)" ;;
  esac
}

ENGINE_READY=0
if engine_ready; then
  ENGINE_READY=1
  if command -v docker &>/dev/null && docker info &>/dev/null; then
    ok "Docker: $(docker --version 2>/dev/null | awk '{print $3}' | tr -d ',' || true)"
  else
    ok "Podman: $(podman --version 2>/dev/null | awk '{print $3}' || true)"
  fi
else
  warn "No running container engine found. Joidy needs Docker (or Podman)."
  docker_install_hint
  if [ "$CAN_PROMPT" = "1" ]; then
    # Per #983: print the official link, wait for user confirmation, retry
    # the check exactly once. Docker is never installed automatically.
    read_tty "Press Enter once the engine is installed and running (Ctrl+C to abort)..." _
    if engine_ready; then
      ENGINE_READY=1
      ok "Container engine is ready."
    else
      warn "Engine still not available — continuing without starting services."
      warn "After installing Docker, start Joidy with: joidy up"
    fi
  else
    warn "Continuing — install a container engine, then run 'joidy up'."
  fi
fi

# ── Clone repo ────────────────────────────────────────────────────────────────
step "Setting up repository at $DIR..."

if [ -d "$DIR/.git" ]; then
  warn "Existing Joidy checkout found at $DIR"
  if [ "$CAN_PROMPT" = "1" ]; then
    REPLY=""
    read_tty "Update it now? [Y/n] " REPLY
    case "$REPLY" in
      [nN]*)
        ok "Keeping existing checkout." ;;
      *)
        if git -C "$DIR" symbolic-ref -q HEAD >/dev/null 2>&1; then
          # On a real branch (e.g. a JOIDY_BRANCH dev install) — fast-forward.
          if git -C "$DIR" pull --ff-only 2>/dev/null; then
            ok "Updated to latest."
          else
            warn "git pull failed — keeping current checkout."
          fi
        else
          # Detached HEAD (release-tag install): `git pull` cannot move a
          # detached checkout — fetch the newest release tag and move HEAD.
          LATEST_TAG="$(resolve_latest_release_tag)"
          if [ -n "$LATEST_TAG" ] && \
             git -C "$DIR" fetch --depth 1 origin "tag" "$LATEST_TAG" 2>/dev/null && \
             git -C "$DIR" checkout -q "$LATEST_TAG" 2>/dev/null; then
            ok "Updated to ${LATEST_TAG}."
          else
            warn "Update failed — keeping current checkout."
            warn "To update manually: cd $DIR && git fetch --tags && git checkout <tag>"
          fi
        fi ;;
    esac
  else
    echo "  To update later: re-run this installer or fetch the latest release tag."
  fi
elif [ -d "$DIR" ] && [ -n "$(ls -A -- "$DIR" 2>/dev/null)" ]; then
  # Never overwrite a directory the installer did not create (#983).
  err "$DIR exists but is not a Joidy git checkout — refusing to overwrite."
  echo "  Move it aside, or install elsewhere:"
  echo "    JOIDY_DIR=/path/to/joidy bash install.sh"
  exit 1
else
  # `--` ends option parsing so a JOIDY_DIR starting with '-' cannot be read
  # as a git flag (#1326).
  git clone --depth 1 --branch "$BRANCH" -- "$REPO" "$DIR"
  ok "Cloned branch '$BRANCH' into $DIR"
fi

cd -- "$DIR"

# ── .env bootstrap ────────────────────────────────────────────────────────────
step "Configuring environment..."

if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
  ok "Created .env from .env.example"

  # Auto-generate secrets so first boot works without manual edits.
  # The sed program is fed through stdin (printf | sed -i -f -) so the secret
  # never sits in the process argv (/proc/<pid>/cmdline, `ps`) — same policy
  # as envfile_set_secret in scripts/joidy.sh (#1332, #2348).
  if command -v openssl &>/dev/null; then
    SECRET_KEY=$(openssl rand -hex 32)
    POSTGRES_PASSWORD=$(openssl rand -hex 24)
    printf 's|^SECRET_KEY=.*|SECRET_KEY=%s|\n' "$SECRET_KEY" | sed -i.bak -f - .env
    printf 's|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=%s|\n' "$POSTGRES_PASSWORD" | sed -i.bak -f - .env
    rm -f .env.bak
    ok "Auto-generated SECRET_KEY and POSTGRES_PASSWORD"
  else
    warn "openssl not found — 'joidy up' will generate the secrets on first run"
  fi
else
  ok ".env already exists — keeping your existing configuration"
fi

# ── Interactive initial configuration ────────────────────────────────────────
# set_env <KEY> <value> <file> — set or append KEY=value, escaping sed
# metacharacters in the value (& | \) so user input cannot corrupt the file.
# The sed program is fed through stdin (printf | sed -i -f -) so the value —
# e.g. GEMINI_API_KEY — never appears in the process argv (#1332, #2348).
set_env() {
  local key="$1" value="$2" file="$3" esc
  esc=$(printf '%s' "$value" | sed -e 's/\([\\&|]\)/\\\1/g')
  if grep -qE "^${key}=" "$file"; then
    printf 's|^%s=.*|%s=%s|\n' "$key" "$key" "$esc" | sed -i.bak -f - "$file" && rm -f "${file}.bak"
  else
    printf '%s=%s\n' "$key" "$value" >> "$file"
  fi
}

if [ "$CAN_PROMPT" = "1" ]; then
  step "Initial configuration (press Enter to skip — you can edit .env later)"
  echo "  Get a free Gemini API key at: https://aistudio.google.com/"

  GEMINI=""
  read_tty "  GEMINI_API_KEY: " GEMINI
  if [ -n "$GEMINI" ]; then
    set_env GEMINI_API_KEY "$GEMINI" .env
    ok "GEMINI_API_KEY saved to .env"
  fi

  VAULT=""
  read_tty "  Path to your vault (e.g. ~/Documents/MyVault): " VAULT
  if [ -n "$VAULT" ]; then
    # Docker needs an absolute host path; keep the raw value in .env (the CLI
    # expands ~ itself) but warn early if the directory does not exist.
    VAULT_CHECK="${VAULT/#\~/$HOME}"
    if [ -d "$VAULT_CHECK" ]; then
      ok "Vault found: $VAULT_CHECK"
    else
      warn "Directory does not exist yet: $VAULT_CHECK (create it before 'joidy up')"
    fi
    # Canonical name is JOIDY_VAULT_PATH (#2492); a pre-existing
    # OBSIDIAN_VAULT_PATH line (deprecated name) is migrated in place.
    if ! grep -qE '^JOIDY_VAULT_PATH=' .env && grep -qE '^OBSIDIAN_VAULT_PATH=' .env; then
      esc=$(printf '%s' "$VAULT" | sed -e 's/\([\\&|]\)/\\\1/g')
      printf 's|^OBSIDIAN_VAULT_PATH=.*|JOIDY_VAULT_PATH=%s|\n' "$esc" | sed -i.bak -f - .env && rm -f .env.bak
    else
      set_env JOIDY_VAULT_PATH "$VAULT" .env
    fi
    ok "JOIDY_VAULT_PATH saved to .env"
  fi
else
  echo "  Non-interactive run — set these in $DIR/.env before 'joidy up':"
  echo "    GEMINI_API_KEY        (free at https://aistudio.google.com/)"
  echo "    JOIDY_VAULT_PATH      (absolute path to your vault)"
fi

# ── Install 'joidy' CLI ───────────────────────────────────────────────────────
step "Installing joidy CLI..."

LOCAL_BIN="$HOME/.local/bin"
CONFIG_DIR="$HOME/.config/joidy"
JOIDY_SCRIPT="$DIR/scripts/joidy.sh"
CLI_VENV="$DIR/.venv-cli"
CLI_BIN="$CLI_VENV/bin/joidy"

mkdir -p -- "$LOCAL_BIN" "$CONFIG_DIR"

# Persist the project path so the CLI works from any directory
echo "$DIR" > "$CONFIG_DIR/path"
ok "Project path saved to $CONFIG_DIR/path"

chmod +x -- "$JOIDY_SCRIPT"

# Install the agent-native Python CLI into an isolated venv when Python >= 3.11
# is available; fall back cleanly to scripts/joidy.sh otherwise so lifecycle
# commands (`joidy up|down|status|logs|...`) always work.
find_python311() {
  local cand
  for cand in python3.13 python3.12 python3.11 python3; do
    if command -v "$cand" &>/dev/null \
      && "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      printf '%s\n' "$cand"
      return 0
    fi
  done
  return 1
}

PYTHON_CLI_INSTALLED=0
if [ "${JOIDY_NO_PYTHON_CLI:-0}" != "1" ] && [ -f "$DIR/cli/pyproject.toml" ]; then
  PY_BIN="$(find_python311 || true)"
  if [ -n "$PY_BIN" ]; then
    if "$PY_BIN" -m venv "$CLI_VENV" >/dev/null 2>&1 \
      && "$CLI_VENV/bin/python" -m pip install --quiet --disable-pip-version-check "$DIR/cli" >/dev/null 2>&1 \
      && [ -x "$CLI_BIN" ]; then
      ln -sf -- "$CLI_BIN" "$LOCAL_BIN/joidy"
      PYTHON_CLI_INSTALLED=1
      ok "Installed Python 'joidy' CLI → $LOCAL_BIN/joidy (delegates stack commands to scripts/joidy.sh)"
    else
      rm -rf -- "$CLI_VENV"
      warn "Could not install Python CLI into $CLI_VENV — falling back to scripts/joidy.sh"
    fi
  else
    warn "Python 3.11+ not found — installing bash stack CLI (install Python 3.11+ and re-run for full agent CLI)"
  fi
fi

if [ "$PYTHON_CLI_INSTALLED" = "0" ]; then
  # (Re)create symlink — -f replaces any stale previous install
  ln -sf -- "$JOIDY_SCRIPT" "$LOCAL_BIN/joidy"
  ok "Installed 'joidy' CLI → $LOCAL_BIN/joidy"
fi

# ── PATH setup ────────────────────────────────────────────────────────────────
ensure_path() {
  local rc_file="$1"
  local marker="# Added by Joidy installer"
  if [ -f "$rc_file" ] && ! grep -q "$marker" "$rc_file"; then
    printf '\n%s\nexport PATH="$HOME/.local/bin:$PATH"\n' "$marker" >> "$rc_file"
    ok "Added ~/.local/bin to PATH in $rc_file"
    return 0
  fi
  return 1
}

PATH_UPDATED=0
case ":$PATH:" in
  *":$LOCAL_BIN:"*)
    ok "~/.local/bin already in PATH" ;;
  *)
    SHELL_NAME="$(basename "${SHELL:-bash}")"
    case "$SHELL_NAME" in
      zsh)  ensure_path "$HOME/.zshrc"  && PATH_UPDATED=1 ;;
      fish) warn "Fish shell detected. Run: fish_add_path ~/.local/bin" ;;
      *)    ensure_path "$HOME/.bashrc" && PATH_UPDATED=1 ;;
    esac
    if [ "$PATH_UPDATED" = "0" ] && [ "$SHELL_NAME" != "fish" ]; then
      warn "Could not auto-update PATH. Add this to your shell rc file:"
      echo '  export PATH="$HOME/.local/bin:$PATH"'
    fi
    ;;
esac

# ── Start services ────────────────────────────────────────────────────────────
# Auto-start only in interactive runs with a ready engine: first `joidy up`
# pulls several container images, so unattended/CI runs just get instructions.
STARTED=0
if [ "$SKIP_START" = "1" ]; then
  echo "JOIDY_SKIP_START=1 — skipping service start."
elif [ "$ENGINE_READY" = "1" ] && [ "$CAN_PROMPT" = "1" ]; then
  step "Starting Joidy services (first run downloads container images)..."
  if "$JOIDY_SCRIPT" up; then
    STARTED=1
  else
    warn "'joidy up' did not finish cleanly — check 'joidy logs' and retry: joidy up"
  fi
elif [ "$ENGINE_READY" != "1" ]; then
  warn "Container engine not ready — skipping service start."
fi

open_browser() {
  local url="$1"
  (
    case "$OS" in
      macos)
        command -v open &>/dev/null && exec open "$url" ;;
      wsl)
        if command -v wslview &>/dev/null; then exec wslview "$url"
        elif command -v cmd.exe &>/dev/null; then exec cmd.exe /c start "$url"
        fi ;;
      *)
        command -v xdg-open &>/dev/null && exec xdg-open "$url" ;;
    esac
  ) &>/dev/null &
  return 0
}

if [ "$STARTED" = "1" ]; then
  FRONTEND_PORT_OPEN="$(grep -E '^FRONTEND_PORT=' .env 2>/dev/null | head -1 | cut -d'=' -f2- || true)"
  FRONTEND_PORT_OPEN="${FRONTEND_PORT_OPEN:-3000}"
  ok "Joidy is running — opening http://localhost:${FRONTEND_PORT_OPEN} in your browser..."
  open_browser "http://localhost:${FRONTEND_PORT_OPEN}"
fi

# ── Done ──────────────────────────────────────────────────────────────────────
echo ""
echo -e "${GREEN}${BOLD}╔═══════════════════════════════════════════════╗${NC}"
echo -e "${GREEN}${BOLD}║   Joidy installed successfully!               ║${NC}"
echo -e "${GREEN}${BOLD}╚═══════════════════════════════════════════════╝${NC}"
echo ""

if [ "$STARTED" = "1" ]; then
  echo -e "${YELLOW}${BOLD}Joidy is running:${NC}  http://localhost:${FRONTEND_PORT_OPEN}"
  echo ""
  echo "  Manage it with the 'joidy' CLI (restart your shell if it is not found):"
else
  echo -e "${YELLOW}${BOLD}Next steps:${NC}"
  echo ""
  STEP_N=1
  if ! grep -qE '^GEMINI_API_KEY=.' .env 2>/dev/null; then
    echo "  $STEP_N. Set your GEMINI_API_KEY (free at https://aistudio.google.com/):"
    echo "       nano $DIR/.env"
    echo ""
    STEP_N=$((STEP_N + 1))
  fi
  VAULT_CFG="$(grep -E '^JOIDY_VAULT_PATH=' .env 2>/dev/null | head -1 | cut -d'=' -f2- || true)"
  [ -n "$VAULT_CFG" ] || VAULT_CFG="$(grep -E '^OBSIDIAN_VAULT_PATH=' .env 2>/dev/null | head -1 | cut -d'=' -f2- || true)"
  VAULT_DIR="${VAULT_CFG/#\~/$HOME}"
  if [ -z "$VAULT_CFG" ] || [ ! -d "$VAULT_DIR" ]; then
    echo "  $STEP_N. Set your vault path in .env:"
    echo "       JOIDY_VAULT_PATH=~/Documents/MyVault"
    echo ""
    STEP_N=$((STEP_N + 1))
  fi
  if [ "$PATH_UPDATED" = "1" ]; then
    echo "  $STEP_N. Reload your shell:"
    echo "       source ~/.${SHELL_NAME}rc"
    echo ""
    STEP_N=$((STEP_N + 1))
  fi
  if [ "$ENGINE_READY" != "1" ]; then
    echo "  $STEP_N. Install a container engine:"
    docker_install_hint
    echo ""
    STEP_N=$((STEP_N + 1))
  fi
  echo "  $STEP_N. Start Joidy:"
  echo "       joidy up"
fi
echo ""
echo -e "${BLUE}Help:${NC}    joidy help"
echo -e "${BLUE}Logs:${NC}    joidy logs"
echo -e "${BLUE}Stop:${NC}    joidy down"
echo -e "${BLUE}Update:${NC}  re-run this installer (it moves the checkout to the newest release tag)"
echo ""
if [ "$OS" = "wsl" ]; then
  echo -e "${YELLOW}WSL2 note:${NC} Make sure Docker Desktop → Settings → Resources → WSL Integration"
  echo "  has your distro enabled, then click 'Apply & Restart'."
  echo ""
fi
