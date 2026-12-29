#!/usr/bin/env bash
# Unit tests for scripts/joidy.sh update/restart behaviour (#1967).
# Uses fake docker/docker-compose binaries so no container engine is needed.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
CLI="$REPO_ROOT/scripts/joidy.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/joidy-cli-test.XXXXXX")"
trap 'rm -rf -- "$TMP"' EXIT

FAKE_BIN="$TMP/bin"
PROJECT="$TMP/project"
STATE="$TMP/state"
HOME_DIR="$TMP/home"
OUT_FILE="$TMP/out"
mkdir -p "$FAKE_BIN" "$PROJECT" "$STATE" "$HOME_DIR"
touch "$PROJECT/docker-compose.yml"
cat >"$PROJECT/.env" <<'ENV'
POSTGRES_PASSWORD=test-pg-password-0123456789abcdef
SECRET_KEY=test-secret-key-0123456789abcdef
INTERNAL_SECRET=test-internal-secret
INTERNAL_API_TOKEN=test-internal-api-token
GRAFANA_ADMIN_PASSWORD=test-grafana-password
BACKUP_ENABLED=false
AI_SERVICE_ENABLED=false
ENV
chmod 600 "$PROJECT/.env"

cat >"$FAKE_BIN/sleep" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF

# Ports are treated as free so tests never race a real listening socket.
cat >"$FAKE_BIN/ss" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF

cat >"$FAKE_BIN/docker" <<'EOF'
#!/usr/bin/env bash
set -u
state="${FAKE_STATE:?}"
printf 'docker %s\n' "$*" >>"$state/events.log"

if [ "${1:-}" = "image" ] && [ "${2:-}" = "inspect" ]; then
  image="${!#}"
  found=0
  while IFS='|' read -r img local remote pull_ok; do
    [ "$img" = "$image" ] || continue
    found=1
    if [ -n "$local" ]; then
      repo="${image%%@*}"
      case "${repo##*/}" in
        *:*) repo="${repo%:*}" ;;
      esac
      printf '%s@%s\n' "$repo" "$local"
      exit 0
    fi
  done <"$state/images" 2>/dev/null || true
  [ "$found" -eq 1 ] && exit 0
  exit 1
fi

if [ "${1:-}" = "buildx" ] && [ "${2:-}" = "version" ]; then
  [ -f "$state/no-buildx" ] && exit 1
  echo "github.com/docker/buildx test"
  exit 0
fi

if [ "${1:-}" = "buildx" ] && [ "${2:-}" = "imagetools" ]; then
  [ -f "$state/offline" ] && exit 1
  image="${!#}"
  while IFS='|' read -r img local remote pull_ok; do
    [ "$img" = "$image" ] || continue
    [ -n "$remote" ] || exit 1
    printf '%s\n' "$remote"
    exit 0
  done <"$state/images"
  exit 1
fi

if [ "${1:-}" = "pull" ]; then
  [ -f "$state/pull-fails" ] && exit 1
  exit 0
fi

exit 0
EOF

cat >"$FAKE_BIN/docker-compose" <<'EOF'
#!/usr/bin/env bash
set -u
state="${FAKE_STATE:?}"
printf 'compose %s\n' "$*" >>"$state/events.log"

args=("$@")
i=0
while [ "$i" -lt "${#args[@]}" ]; do
  case "${args[$i]}" in
    --env-file|-f|--profile) i=$((i + 2)); continue ;;
    --) i=$((i + 1)); break ;;
    -*) i=$((i + 1)); continue ;;
    *) break ;;
  esac
done
sub="${args[$i]:-}"
case "$sub" in
  config)
    cat "$state/images.txt" 2>/dev/null || true
    exit 0
    ;;
  pull)
    [ -f "$state/pull-fails" ] && exit 1
    exit 0
    ;;
  up|down|start|stop|restart)
    exit 0
    ;;
  ps)
    # Report postgres running only while the flag file exists — used by the
    # doctor tests to reach the live auth probe.
    if [ -f "$state/pg-running" ]; then
      printf '%s\n' 'NAME                STATUS'
      printf '%s\n' 'joidy-postgres-1    Up 5 minutes (healthy)'
    fi
    exit 0
    ;;
  exec)
    # Simulated password drift: the TCP auth probe (psql -h 127.0.0.1) fails
    # while pg-auth-drift exists; the documented ALTER USER repair over the
    # trust socket clears the flag so the re-probe succeeds.
    if printf ' %s' "${args[@]}" | grep -q '127\.0\.0\.1'; then
      [ -f "$state/pg-auth-drift" ] && exit 1
      exit 0
    fi
    if printf ' %s' "${args[@]}" | grep -q 'ALTER USER'; then
      rm -f "$state/pg-auth-drift"
    fi
    exit 0
    ;;
  *)
    exit 0
    ;;
esac
EOF

chmod +x "$FAKE_BIN/sleep" "$FAKE_BIN/ss" "$FAKE_BIN/docker" "$FAKE_BIN/docker-compose"

API_IMAGE="d4mag3/joidy-api:latest"
WORKER_IMAGE="d4mag3/joidy-worker:latest"
OLD_DIGEST="sha256:1111111111111111111111111111111111111111111111111111111111111111"
NEW_DIGEST="sha256:2222222222222222222222222222222222222222222222222222222222222222"
SAME_DIGEST="sha256:3333333333333333333333333333333333333333333333333333333333333333"

reset_state() {
  rm -f "$STATE"/events.log "$STATE"/offline "$STATE"/no-buildx "$STATE"/pull-fails \
    "$STATE"/pg-auth-drift "$STATE"/pg-running
  {
    echo "$API_IMAGE"
    echo "$WORKER_IMAGE"
    echo "pgvector/pgvector:0.8.7-pg16@sha256:abcdef"
  } >"$STATE/images.txt"
  {
    echo "$API_IMAGE|$OLD_DIGEST|$NEW_DIGEST|1"
    echo "$WORKER_IMAGE|$SAME_DIGEST|$SAME_DIGEST|1"
    echo "pgvector/pgvector:0.8.7-pg16@sha256:abcdef|sha256:abcdef|sha256:abcdef|1"
  } >"$STATE/images"
}

last_output=""
last_rc=0
run_cli() {
  last_rc=0
  JOIDY_DIR="$PROJECT" HOME="$HOME_DIR" FAKE_STATE="$STATE" \
    PATH="$FAKE_BIN:$PATH" bash "$CLI" "$@" </dev/null >"$OUT_FILE" 2>&1 || last_rc=$?
  last_output="$(cat "$OUT_FILE")"
}

# Runs the CLI attached to a pseudo-TTY (via util-linux `script`) with the
# given stdin. Sets HAVE_TTY=0 when `script` is unavailable.
HAVE_TTY=0
command -v script >/dev/null 2>&1 && HAVE_TTY=1
run_cli_tty() {
  local input="$1"
  shift
  last_rc=0
  printf '%b' "$input" | JOIDY_DIR="$PROJECT" HOME="$HOME_DIR" FAKE_STATE="$STATE" \
    PATH="$FAKE_BIN:$PATH" script -qefc "bash '$CLI' $*" /dev/null \
    >"$OUT_FILE" 2>&1 || last_rc=$?
  last_output="$(cat "$OUT_FILE")"
}

fail() {
  echo "FAIL: $*" >&2
  echo "--- CLI output ---" >&2
  echo "$last_output" >&2
  echo "--- events ---" >&2
  cat "$STATE/events.log" 2>/dev/null >&2 || true
  exit 1
}

assert_rc() {
  [ "$last_rc" -eq "$1" ] || fail "$2 (exit $last_rc != $1)"
}

assert_contains() {
  case "$last_output" in
    *"$1"*) ;;
    *) fail "$2 (missing '$1')" ;;
  esac
}

assert_not_contains() {
  case "$last_output" in
    *"$1"*) fail "$2 (unexpected '$1')" ;;
  esac
}

event_order() {
  local first second
  first="$(grep -n "$1" "$STATE/events.log" | head -1 | cut -d: -f1 || true)"
  second="$(grep -n "$2" "$STATE/events.log" | head -1 | cut -d: -f1 || true)"
  [ -n "$first" ] && [ -n "$second" ] && [ "$first" -lt "$second" ]
}

# 1. Non-interactive `joidy up`: detects an outdated image, announces it with
#    local vs remote digest, but falls back to local images with a warning
#    instead of starting an unexpected pull. The stack still starts.
reset_state
run_cli up
assert_rc 0 "non-TTY joidy up should succeed with an updated image"
assert_contains "Updated image available: $API_IMAGE" "joidy up must announce outdated image"
assert_contains "    local:  $OLD_DIGEST" "joidy up must show local digest"
assert_contains "    remote: $NEW_DIGEST" "joidy up must show remote digest"
assert_contains "Non-interactive stdin" "joidy up must explain non-TTY fallback"
assert_contains "Run 'joidy update' to apply." "joidy up must point at joidy update"
if grep -q "^docker pull" "$STATE/events.log"; then
  fail "non-TTY joidy up must not pull images automatically"
fi
grep -q "^compose up -d" "$STATE/events.log" || fail "joidy up must start the stack non-interactively"

# 2. Interactive `joidy up`: prompts, pulls only the outdated image when the
#    user accepts, and starts the stack afterwards.
if [ "$HAVE_TTY" -eq 1 ]; then
  reset_state
  run_cli_tty 'y\n' up
  assert_rc 0 "TTY joidy up should succeed after accepting the pull"
  assert_contains "Pull updated images now? [Y/n]" "TTY joidy up must prompt to pull"
  grep -qx "docker pull $API_IMAGE" "$STATE/events.log" || fail "TTY joidy up must pull the outdated image"
  if grep -q "docker pull $WORKER_IMAGE" "$STATE/events.log"; then
    fail "joidy up must not pull images that are already up to date"
  fi
  event_order "docker pull $API_IMAGE" "^compose up -d" || fail "TTY joidy up must pull before starting"
fi

# 3. Interactive `joidy up` answering "n": skips the pull and keeps local images.
if [ "$HAVE_TTY" -eq 1 ]; then
  reset_state
  run_cli_tty 'n\n' up
  assert_rc 0 "TTY joidy up should succeed after declining the pull"
  assert_contains "Skipped image pull" "declining the prompt must warn"
  if grep -q "^docker pull" "$STATE/events.log"; then
    fail "declining the prompt must not pull images"
  fi
  grep -q "^compose up -d" "$STATE/events.log" || fail "declining the prompt must still start the stack"
fi

# 4. Offline / registry error: warn and continue with local images.
reset_state
touch "$STATE/offline"
run_cli up
assert_rc 0 "joidy up must succeed offline"
assert_contains "Could not check $API_IMAGE for updates" "joidy up must warn when registry check fails"
assert_contains "using local image" "joidy up must say it falls back to local images"
if grep -q "^docker pull" "$STATE/events.log"; then
  fail "joidy up must not pull when registry check fails"
fi
grep -q "^compose up -d" "$STATE/events.log" || fail "joidy up must still start the stack offline"

# 5. No docker buildx: warn once and continue with local images.
reset_state
touch "$STATE/no-buildx"
run_cli up
assert_rc 0 "joidy up must succeed without buildx"
assert_contains "Image update check skipped" "joidy up must warn when buildx is unavailable"
if grep -q "^docker pull" "$STATE/events.log"; then
  fail "joidy up must not pull without buildx"
fi
grep -q "^compose up -d" "$STATE/events.log" || fail "joidy up must start the stack without buildx"

# 6. joidy restart recreates containers and never uses `compose restart`.
reset_state
run_cli restart
assert_rc 0 "joidy restart should succeed"
assert_contains "Updated image available: $API_IMAGE" "joidy restart must warn about outdated images"
assert_contains "Skipped image pull" "non-TTY joidy restart must warn before skipping the pull"
if grep -q "^docker pull" "$STATE/events.log"; then
  fail "non-TTY joidy restart must not pull images automatically"
fi
grep -qx "compose up -d --force-recreate" "$STATE/events.log" \
  || fail "joidy restart must recreate containers with up -d --force-recreate"
if grep -q "^compose .* restart$" "$STATE/events.log"; then
  fail "joidy restart must not use compose restart"
fi

# 7. joidy update pulls and force-recreates in one step.
reset_state
run_cli update
assert_rc 0 "joidy update should succeed"
grep -q "^compose pull$" "$STATE/events.log" || fail "joidy update must pull images"
grep -qx "compose up -d --force-recreate" "$STATE/events.log" \
  || fail "joidy update must recreate containers"
event_order "^compose pull$" "^compose up -d --force-recreate" \
  || fail "joidy update must pull before recreating"
assert_contains "Update complete — containers recreated with the latest images." \
  "joidy update should report success"

# 8. joidy update when the registry is unreachable: warn but still recreate
#    with local images, and never print the misleading "Pull complete."
reset_state
touch "$STATE/pull-fails"
run_cli update
assert_rc 0 "joidy update must still recreate containers when pull fails"
assert_contains "Could not pull latest images, using local/cached images." \
  "joidy update must warn on pull failure"
assert_not_contains "Pull complete." "joidy update must not claim pull success on failure"
assert_contains "registry unreachable" "joidy update must report local-image fallback"
grep -qx "compose up -d --force-recreate" "$STATE/events.log" \
  || fail "joidy update must recreate containers even if pull failed"

# 9. joidy pull failure propagates a non-zero exit and does not claim success.
reset_state
touch "$STATE/pull-fails"
run_cli pull
assert_rc 1 "joidy pull must fail when the pull fails"
assert_contains "Could not pull latest images, using local/cached images." \
  "joidy pull must warn on pull failure"
assert_not_contains "Pull complete." "joidy pull must not claim success on failure"

# 10. JOIDY_SKIP_UPDATE_CHECK=1 skips digest checks entirely.
reset_state
last_rc=0
JOIDY_SKIP_UPDATE_CHECK=1 JOIDY_DIR="$PROJECT" HOME="$HOME_DIR" FAKE_STATE="$STATE" \
  PATH="$FAKE_BIN:$PATH" bash "$CLI" up </dev/null >"$OUT_FILE" 2>&1 || last_rc=$?
last_output="$(cat "$OUT_FILE")"
assert_rc 0 "joidy up should succeed with JOIDY_SKIP_UPDATE_CHECK=1"
assert_not_contains "Updated image available" "JOIDY_SKIP_UPDATE_CHECK=1 must skip checks"
if grep -q "^docker pull" "$STATE/events.log"; then
  fail "JOIDY_SKIP_UPDATE_CHECK=1 must not pull"
fi

# 11. Help output documents update and the update flow.
reset_state
run_cli help
assert_rc 0 "joidy help should succeed"
assert_contains "joidy update" "help must list update"
assert_contains "joidy restart    Recreate all containers" "help must document restart recreation"
assert_contains "JOIDY_SKIP_UPDATE_CHECK=1" "help must document the skip variable"

# 12. POSTGRES_PASSWORD drift self-heal on `joidy up` (#2121): the TCP auth
#     probe fails while pg-auth-drift is set, the documented ALTER USER repair
#     runs over the local trust socket, and the re-probe succeeds — the stack
#     still comes up with a logged warning instead of a dead API.
reset_state
touch "$STATE/pg-auth-drift" "$STATE/pg-running"
run_cli up
assert_rc 0 "joidy up must keep working while it repairs password drift"
assert_contains "env drift detected" "joidy up must log the detected drift"
assert_contains "drift repaired" "joidy up must log the successful repair"
grep -q "ALTER USER" "$STATE/events.log" \
  || fail "joidy up must run ALTER USER via the local trust socket"

# 13. `joidy doctor --json` reports the repaired drift as ok and exits 0.
reset_state
touch "$STATE/pg-auth-drift" "$STATE/pg-running"
run_cli doctor --json
assert_rc 0 "joidy doctor should exit 0 when the only issue is auto-repaired"
assert_contains '"check":"postgres-auth"' "doctor --json must emit the postgres-auth check"
assert_contains 'auto-repaired' "doctor should report the drift was auto-repaired"
[ ! -f "$STATE/pg-auth-drift" ] || fail "doctor must apply the ALTER USER repair"

# 14. `joidy doctor` fails (exit 1) when a check cannot be fixed —
#     e.g. postgres auth rejected and no repair path (drift marker pinned).
reset_state
touch "$STATE/pg-running"
rm -f "$PROJECT/.env"
run_cli doctor
assert_rc 1 "joidy doctor must exit 1 when the env file is missing"
assert_contains "no .env resolved" "doctor must report the missing env file"

# 15. Vault bind-mount guard (#2260): an explicit OBSIDIAN_VAULT_PATH that does
#     not exist must abort before `compose up` — Docker would otherwise
#     auto-create it as a root-owned directory tree on the host.
reset_state
cat >"$PROJECT/.env" <<'ENV'
POSTGRES_PASSWORD=test-pg-password-0123456789abcdef
SECRET_KEY=test-secret-key-0123456789abcdef
INTERNAL_SECRET=test-internal-secret
INTERNAL_API_TOKEN=test-internal-api-token
GRAFANA_ADMIN_PASSWORD=test-grafana-password
BACKUP_ENABLED=false
AI_SERVICE_ENABLED=false
OBSIDIAN_VAULT_PATH=~/missing-vault-xyz
ENV
chmod 600 "$PROJECT/.env"
run_cli up
assert_rc 1 "joidy up must fail when OBSIDIAN_VAULT_PATH does not exist"
assert_contains "does not exist" "joidy up must report the missing vault path"
if grep -q "^compose up" "$STATE/events.log"; then
  fail "joidy up must not reach compose up with a missing vault path"
fi

# 16. The shipped .env.example placeholder falls back to the internal vault
#     with a warning instead of fabricating ~/Documentos/... (#2260).
reset_state
cat >"$PROJECT/.env" <<'ENV'
POSTGRES_PASSWORD=test-pg-password-0123456789abcdef
SECRET_KEY=test-secret-key-0123456789abcdef
INTERNAL_SECRET=test-internal-secret
INTERNAL_API_TOKEN=test-internal-api-token
GRAFANA_ADMIN_PASSWORD=test-grafana-password
BACKUP_ENABLED=false
AI_SERVICE_ENABLED=false
OBSIDIAN_VAULT_PATH=~/Documentos/notas/mi-vault
ENV
chmod 600 "$PROJECT/.env"
run_cli up
assert_rc 0 "joidy up must succeed with the placeholder vault path"
assert_contains "placeholder" "joidy up must warn about the placeholder vault path"
grep -q "^compose up -d" "$STATE/events.log" || fail "joidy up must start the stack with internal vault fallback"
[ ! -d "$HOME_DIR/Documentos" ] || fail "joidy up must never create ~/Documentos"

# 17. An existing vault path keeps working unchanged (#2260).
reset_state
mkdir -p "$HOME_DIR/realvault"
cat >"$PROJECT/.env" <<'ENV'
POSTGRES_PASSWORD=test-pg-password-0123456789abcdef
SECRET_KEY=test-secret-key-0123456789abcdef
INTERNAL_SECRET=test-internal-secret
INTERNAL_API_TOKEN=test-internal-api-token
GRAFANA_ADMIN_PASSWORD=test-grafana-password
BACKUP_ENABLED=false
AI_SERVICE_ENABLED=false
OBSIDIAN_VAULT_PATH=~/realvault
ENV
chmod 600 "$PROJECT/.env"
run_cli up
assert_rc 0 "joidy up must succeed with an existing vault path"
grep -q "^compose up -d" "$STATE/events.log" || fail "joidy up must start the stack with a valid vault"

# Restore the vault-less .env for any later additions.
cat >"$PROJECT/.env" <<'ENV'
POSTGRES_PASSWORD=test-pg-password-0123456789abcdef
SECRET_KEY=test-secret-key-0123456789abcdef
INTERNAL_SECRET=test-internal-secret
INTERNAL_API_TOKEN=test-internal-api-token
GRAFANA_ADMIN_PASSWORD=test-grafana-password
BACKUP_ENABLED=false
AI_SERVICE_ENABLED=false
ENV
chmod 600 "$PROJECT/.env"

# ─── #2367: ANSI gating + usage-error exit codes ──────────────────

# 18. No ANSI escapes when stdout is not a TTY (piped output).
reset_state
run_cli up
assert_rc 0 "piped joidy up should succeed"
assert_not_contains "$(printf '\033')" "piped joidy up must not emit ANSI escapes"

# 19. NO_COLOR suppresses ANSI even on a TTY; a bare TTY keeps colors.
if [ "$HAVE_TTY" -eq 1 ]; then
  reset_state
  last_rc=0
  printf 'n\n' | NO_COLOR=1 JOIDY_DIR="$PROJECT" HOME="$HOME_DIR" FAKE_STATE="$STATE" \
    PATH="$FAKE_BIN:$PATH" script -qefc "bash '$CLI' up" /dev/null \
    >"$OUT_FILE" 2>&1 || last_rc=$?
  last_output="$(cat "$OUT_FILE")"
  assert_rc 0 "NO_COLOR TTY joidy up should succeed"
  assert_not_contains "$(printf '\033')" "NO_COLOR must suppress ANSI escapes on a TTY"

  reset_state
  run_cli_tty 'n\n' up
  assert_rc 0 "TTY joidy up should succeed"
  assert_contains "$(printf '\033')" "TTY joidy up should emit ANSI colors"
fi

# 20. Usage errors exit 2 per the CLI contract — unknown commands, unknown
#     options, and extra args on commands that take none.
reset_state
run_cli notacommand
assert_rc 2 "unknown command must exit 2"

reset_state
run_cli up --bogus-flag
assert_rc 2 "joidy up with an unknown option must exit 2"

reset_state
run_cli up extra-arg
assert_rc 2 "joidy up with an extra argument must exit 2"

reset_state
run_cli logs --json
assert_rc 2 "joidy logs --json must exit 2 (not treat it as a service name)"

reset_state
run_cli doctor --bogus
assert_rc 2 "joidy doctor with an unknown option must exit 2"

reset_state
run_cli idle bogus
assert_rc 2 "joidy idle with an unknown subcommand must exit 2"

reset_state
run_cli idle enable --bogus
assert_rc 2 "joidy idle enable with an unknown option must exit 2"

reset_state
run_cli restore
assert_rc 2 "joidy restore without a file must exit 2"

# 21. `joidy status --json` emits machine-readable compose output.
reset_state
run_cli status --json
assert_rc 0 "joidy status --json should succeed"
assert_not_contains "Joidy service status:" "status --json must not emit the human banner"
assert_not_contains "$(printf '\033')" "status --json must not emit ANSI escapes"

# 22. `joidy status` rejects unknown options with exit 2.
reset_state
run_cli status --bogus
assert_rc 2 "joidy status with an unknown option must exit 2"

# 23. JOIDY_YES=1 (mapped from --yes) auto-accepts the image-pull prompt
#     without a TTY — the non-interactive fallback is bypassed.
reset_state
last_rc=0
JOIDY_YES=1 JOIDY_DIR="$PROJECT" HOME="$HOME_DIR" FAKE_STATE="$STATE" \
  PATH="$FAKE_BIN:$PATH" bash "$CLI" up </dev/null >"$OUT_FILE" 2>&1 || last_rc=$?
last_output="$(cat "$OUT_FILE")"
assert_rc 0 "joidy up with JOIDY_YES=1 should succeed"
grep -qx "docker pull $API_IMAGE" "$STATE/events.log" \
  || fail "JOIDY_YES=1 must auto-accept the image pull prompt"
assert_not_contains "Pull updated images now?" "JOIDY_YES=1 must not prompt"

echo "joidy CLI update tests passed"
