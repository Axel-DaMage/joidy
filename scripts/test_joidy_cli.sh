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
    # #2349: hang-ps simulates a wedged engine — `ps` blocks forever so the
    # caller's `timeout` wrapper can be observed firing.
    if [ -f "$state/hang-ps" ]; then while :; do :; done; fi
    # Report postgres running only while the flag file exists — used by the
    # doctor tests to reach the live auth probe.
    if [ -f "$state/pg-running" ]; then
      printf '%s\n' 'NAME                STATUS'
      printf '%s\n' 'joidy-postgres-1    Up 5 minutes (healthy)'
    fi
    exit 0
    ;;
  exec)
    # #2349: hang-exec wedges every exec (incl. pg_isready) forever.
    if [ -f "$state/hang-exec" ]; then while :; do :; done; fi
    # Secrets/SQL reach the container over the exec stdin pipe (#2373) —
    # drain it into the haystack checked alongside argv (skipped on a TTY,
    # where `cat` would block) and record it for assertions.
    stdin_data=""
    if [ ! -t 0 ]; then stdin_data=$(cat); fi
    [ -n "$stdin_data" ] && printf 'compose-stdin %s\n' "$stdin_data" >>"$state/events.log"
    hay="$(printf ' %s' "${args[@]}") ${stdin_data}"
    # Simulated password drift: the TCP auth probe (psql -h 127.0.0.1) fails
    # while pg-auth-drift exists; the documented ALTER USER repair over the
    # trust socket clears the flag so the re-probe succeeds.
    if printf '%s' "$hay" | grep -q '127\.0\.0\.1'; then
      [ -f "$state/pg-auth-drift" ] && exit 1
      exit 0
    fi
    if printf '%s' "$hay" | grep -q 'ALTER USER'; then
      rm -f "$state/pg-auth-drift"
      exit 0
    fi
    # pg_dump: emit a valid-looking archive, or a truncated stream + failure
    # when pg-dump-fails is set — a mid-dump crash is exactly what a
    # pipefail-less `pg_dump | openssl` pipeline would mask (#2371).
    if printf ' %s' "${args[@]}" | grep -q 'pg_dump'; then
      if [ -f "$state/hang-dump" ]; then while :; do :; done; fi
      if [ -f "$state/pg-dump-fails" ]; then
        printf 'PGDMP-truncated'
        exit 1
      fi
      printf 'PGDMP-fake-archive\n'
      exit 0
    fi
    # Restore live-DB probe: probe-fails simulates an errored psql (auth,
    # transient) — the guard must read that as "unknown → refuse", not
    # "empty → proceed". Otherwise emit the pinned count (default 0).
    if printf ' %s' "${args[@]}" | grep -q 'information_schema\.tables'; then
      [ -f "$state/probe-fails" ] && exit 1
      cat "$state/n-tables" 2>/dev/null || printf '0\n'
      exit 0
    fi
    # pg_restore: drain stdin (the CLI pipes the archive via `cat`) and fail
    # mid-restore when pg-restore-fails is set.
    if printf ' %s' "${args[@]}" | grep -q 'pg_restore'; then
      if [ -f "$state/hang-restore" ]; then while :; do :; done; fi
      cat >/dev/null 2>&1 || true
      [ -f "$state/pg-restore-fails" ] && exit 1
      exit 0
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
    "$STATE"/pg-auth-drift "$STATE"/pg-running "$STATE"/pg-dump-fails \
    "$STATE"/probe-fails "$STATE"/pg-restore-fails "$STATE"/n-tables \
    "$STATE"/hang-exec "$STATE"/hang-dump "$STATE"/hang-restore "$STATE"/hang-ps
  rm -f "$PROJECT"/data/backups/*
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

# 15. Vault bind-mount guard (#2260): an explicit JOIDY_VAULT_PATH that does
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
JOIDY_VAULT_PATH=~/missing-vault-xyz
ENV
chmod 600 "$PROJECT/.env"
run_cli up
assert_rc 1 "joidy up must fail when JOIDY_VAULT_PATH does not exist"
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
JOIDY_VAULT_PATH=~/Documentos/notas/mi-vault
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
JOIDY_VAULT_PATH=~/realvault
ENV
chmod 600 "$PROJECT/.env"
run_cli up
assert_rc 0 "joidy up must succeed with an existing vault path"
grep -q "^compose up -d" "$STATE/events.log" || fail "joidy up must start the stack with a valid vault"

# 17a-legacy. Deprecated name: a pre-#2492 .env carrying only
#      OBSIDIAN_VAULT_PATH must keep working — the CLI resolves the
#      effective vault path with the deprecated name as fallback.
reset_state
mkdir -p "$HOME_DIR/legacyvault"
cat >"$PROJECT/.env" <<'ENV'
POSTGRES_PASSWORD=test-pg-password-0123456789abcdef
SECRET_KEY=test-secret-key-0123456789abcdef
INTERNAL_SECRET=test-internal-secret
INTERNAL_API_TOKEN=test-internal-api-token
GRAFANA_ADMIN_PASSWORD=test-grafana-password
BACKUP_ENABLED=false
AI_SERVICE_ENABLED=false
OBSIDIAN_VAULT_PATH=~/legacyvault
ENV
chmod 600 "$PROJECT/.env"
run_cli up
assert_rc 0 "joidy up must succeed with the deprecated OBSIDIAN_VAULT_PATH name"
grep -q "^compose up -d" "$STATE/events.log" || fail "joidy up must start the stack via the deprecated env name"

# 17b. Zero-config vault (#2491): with no vault path env var set `joidy up`
#      materializes the Joidy-managed internal vault under JOIDY_DATA_DIR
#      (host-user ownership, never a Docker-fabricated root-owned dir) and
#      pins it explicitly so the mount does not resolve inside the install
#      dir on system installs.
reset_state
rm -rf "$PROJECT/data/vault"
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
run_cli up
assert_rc 0 "joidy up must succeed with no vault path env var"
assert_contains "built-in Joidy vault" "joidy up must announce the internal vault"
[ -d "$PROJECT/data/vault" ] || fail "joidy up must materialize JOIDY_DATA_DIR/vault before compose up"
grep -q "^compose up -d" "$STATE/events.log" || fail "joidy up must start the stack with the internal vault"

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

BACKUP_DIR_T="$PROJECT/data/backups"
DUMP_FILE="$TMP/fake.dump"
printf 'PGDMP-fake-archive\n' >"$DUMP_FILE"

# run_cli variant that also passes BACKUP_ENCRYPTION_KEY to the CLI.
run_cli_enc() {
  last_rc=0
  BACKUP_ENCRYPTION_KEY=test-backup-key JOIDY_DIR="$PROJECT" HOME="$HOME_DIR" \
    FAKE_STATE="$STATE" PATH="$FAKE_BIN:$PATH" \
    bash "$CLI" "$@" </dev/null >"$OUT_FILE" 2>&1 || last_rc=$?
  last_output="$(cat "$OUT_FILE")"
}

# 18. Unencrypted `joidy backup`: a failed pg_dump exits non-zero, reports the
#     error, and leaves no archive behind (regression cover for the path that
#     was already correct).
reset_state
touch "$STATE/pg-dump-fails"
run_cli backup
assert_rc 1 "joidy backup must fail when pg_dump fails"
assert_contains "pg_dump failed" "backup must report the dump failure"
assert_not_contains "Backup written" "backup must not claim success for a failed dump"
if ls "$BACKUP_DIR_T"/*.dump >/dev/null 2>&1; then
  fail "backup must not leave a .dump archive when pg_dump failed"
fi

# 19. Encrypted backup happy path: BACKUP_ENCRYPTION_KEY routes the dump
#     through openssl and archives a .enc file.
if command -v openssl >/dev/null 2>&1; then
  reset_state
  run_cli_enc backup
  assert_rc 0 "encrypted joidy backup should succeed"
  assert_contains "Backup written" "encrypted backup must report success"
  ls "$BACKUP_DIR_T"/*.enc >/dev/null 2>&1 \
    || fail "encrypted backup must leave a .enc archive"

# 20. Encrypted backup: a mid-stream pg_dump failure must propagate through the
#     `pg_dump | openssl` pipeline (subshell pipefail, #2371) — openssl exiting
#     0 on truncated input must not archive a corrupt .enc.
  reset_state
  touch "$STATE/pg-dump-fails"
  run_cli_enc backup
  assert_rc 1 "joidy backup must fail when pg_dump fails mid-stream to openssl"
  assert_contains "pg_dump/encryption failed" "backup must report the dump/encryption failure"
  assert_not_contains "Backup written" "backup must not claim success for a truncated dump"
  if ls "$BACKUP_DIR_T"/*.enc >/dev/null 2>&1; then
    fail "backup must not leave a .enc archive when pg_dump failed"
  fi
fi

# 21. Restore live-DB guard fails closed (#2371): when the table-count probe
#     errors, the restore must refuse instead of treating "unknown" as empty.
reset_state
touch "$STATE/probe-fails"
run_cli restore "$DUMP_FILE"
assert_rc 1 "restore must refuse when the table-count probe errors"
assert_contains "table-count probe failed" "restore must explain the probe failure"
assert_not_contains "Restore complete" "restore must not run when the probe failed"
if grep -q "pg_restore" "$STATE/events.log" 2>/dev/null; then
  fail "restore must not invoke pg_restore when the probe failed"
fi

# 22. The same probe failure is overridable with an explicit --force.
reset_state
touch "$STATE/probe-fails"
run_cli restore "$DUMP_FILE" --force
assert_rc 0 "restore --force must proceed even when the probe fails"
assert_contains "Restore complete" "restore --force must finish"
grep -q "pg_restore" "$STATE/events.log" \
  || fail "restore --force must invoke pg_restore"
grep -q -- "--single-transaction" "$STATE/events.log" \
  || fail "pg_restore must run with --single-transaction"

# 23. Live DB (7 tables): refused without --force, allowed with it — the
#     explicit-count guard still works after the fail-closed rewrite.
reset_state
printf '7\n' >"$STATE/n-tables"
run_cli restore "$DUMP_FILE"
assert_rc 1 "restore must refuse a live DB without --force"
assert_contains "is live (7 tables)" "restore must report the live table count"
assert_not_contains "Restore complete" "restore must not run on a live DB"
if grep -q "pg_restore" "$STATE/events.log" 2>/dev/null; then
  fail "restore must not invoke pg_restore on a live DB without --force"
fi
run_cli restore "$DUMP_FILE" --force
assert_rc 0 "restore --force must proceed on a live DB"
assert_contains "Restore complete" "restore --force must finish on a live DB"

# 24. Empty DB (explicit 0): restore proceeds without --force and pg_restore
#     runs inside a single transaction so a mid-restore failure rolls back
#     (#2371).
reset_state
printf '0\n' >"$STATE/n-tables"
run_cli restore "$DUMP_FILE"
assert_rc 0 "restore must proceed on an empty DB without --force"
assert_contains "Restore complete" "restore must finish on an empty DB"
grep -q -- "--single-transaction" "$STATE/events.log" \
  || fail "pg_restore must use --single-transaction"

# 25. A mid-restore pg_restore failure propagates a non-zero exit instead of
#     claiming "Restore complete" — with --single-transaction the engine rolls
#     the torn state back.
reset_state
printf '0\n' >"$STATE/n-tables"
touch "$STATE/pg-restore-fails"
run_cli restore "$DUMP_FILE"
assert_rc 1 "restore must fail when pg_restore fails"
assert_not_contains "Restore complete" "restore must not claim success on failure"

# 26. Encrypted round-trip: a .enc produced by `joidy backup` decrypts and
#     restores through the same code path.
if command -v openssl >/dev/null 2>&1; then
  reset_state
  printf '0\n' >"$STATE/n-tables"
  run_cli_enc backup
  assert_rc 0 "encrypted backup should succeed for the round-trip"
  enc_file="$(find "$BACKUP_DIR_T" -maxdepth 1 -name '*.enc' -print -quit)"
  run_cli_enc restore "$enc_file"
  assert_rc 0 "restore of an encrypted dump should succeed"
  assert_contains "Restore complete" "encrypted restore must finish"
fi

# ─── #2367: ANSI gating + usage-error exit codes ──────────────────

# 27. No ANSI escapes when stdout is not a TTY (piped output).
reset_state
run_cli up
assert_rc 0 "piped joidy up should succeed"
assert_not_contains "$(printf '\033')" "piped joidy up must not emit ANSI escapes"

# 28. NO_COLOR suppresses ANSI even on a TTY; a bare TTY keeps colors.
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

# 29. Usage errors exit 2 per the CLI contract — unknown commands, unknown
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

# 30. `joidy status --json` emits machine-readable compose output.
reset_state
run_cli status --json
assert_rc 0 "joidy status --json should succeed"
assert_not_contains "Joidy service status:" "status --json must not emit the human banner"
assert_not_contains "$(printf '\033')" "status --json must not emit ANSI escapes"

# 31. `joidy status` rejects unknown options with exit 2.
reset_state
run_cli status --bogus
assert_rc 2 "joidy status with an unknown option must exit 2"

# 32. JOIDY_YES=1 (mapped from --yes) auto-accepts the image-pull prompt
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

# 33. .env mutations keep the inode and create a 0600 sibling lock (#2350).
#     A single-file bind mount (./.env → /app/.env) pins the inode inside the
#     api container: a temp+rename (sed -i) would detach the mount AND strand
#     the flock the API takes on that same inode. Regenerating a commented
#     INTERNAL_SECRET exercises the envfile_sed path — the inode must survive.
reset_state
cat >"$PROJECT/.env" <<'ENV'
POSTGRES_PASSWORD=test-pg-password-0123456789abcdef
SECRET_KEY=test-secret-key-0123456789abcdef
GRAFANA_ADMIN_PASSWORD=test-grafana-password
INTERNAL_API_TOKEN=test-internal-api-token
#INTERNAL_SECRET=
BACKUP_ENABLED=false
AI_SERVICE_ENABLED=false
ENV
chmod 600 "$PROJECT/.env"
rm -f "$PROJECT/.env.lock"
inode_before=$(stat -c '%i' -- "$PROJECT/.env" 2>/dev/null || stat -f '%i' "$PROJECT/.env")
run_cli up
assert_rc 0 "joidy up regenerating a commented INTERNAL_SECRET should succeed"
assert_contains "Generated INTERNAL_SECRET" "joidy up must regenerate the commented key"
grep -qE '^INTERNAL_SECRET=.+$' "$PROJECT/.env" \
  || fail "INTERNAL_SECRET must be populated in place"
inode_after=$(stat -c '%i' -- "$PROJECT/.env" 2>/dev/null || stat -f '%i' "$PROJECT/.env")
[ "$inode_before" = "$inode_after" ] \
  || fail ".env mutation must NOT replace the inode (it detaches the container bind mount)"
if [ -f "$PROJECT/.env.lock" ]; then
  lock_perms=$(stat -c '%a' -- "$PROJECT/.env.lock" 2>/dev/null || stat -f '%Lp' "$PROJECT/.env.lock")
  [ "$lock_perms" = "600" ] || fail ".env.lock must be 0600 (got $lock_perms)"
elif command -v flock >/dev/null 2>&1; then
  fail ".env.lock must be created next to .env when flock is available"
fi

# 34. Concurrent writers cannot lose keys (#2350): an API-style writer —
#     flock on .env.lock then the .env inode (write_env's order) + in-place
#     append — hammers the file while `joidy up` regenerates secrets and two
#     parallel `joidy up` runs race on the same missing key.
if command -v flock >/dev/null 2>&1; then
  reset_state
  cat >"$PROJECT/.env" <<'ENV'
POSTGRES_PASSWORD=test-pg-password-0123456789abcdef
SECRET_KEY=test-secret-key-0123456789abcdef
GRAFANA_ADMIN_PASSWORD=test-grafana-password
INTERNAL_API_TOKEN=test-internal-api-token
BACKUP_ENABLED=false
AI_SERVICE_ENABLED=false
ENV
  chmod 600 "$PROJECT/.env"

  envfile_strip_key() {
    # Remove KEY= lines in place while holding the same locks the writers do.
    (
      exec 9<>"$PROJECT/.env.lock" 2>/dev/null || exit 1
      exec 8<>"$PROJECT/.env" 2>/dev/null || exit 1
      flock -x 9 && flock -x 8 || exit 1
      grep -v "^$1=" "$PROJECT/.env" >"$STATE/env.strip" \
        && cat "$STATE/env.strip" >"$PROJECT/.env"
    )
  }

  api_writer_done="$STATE/api-writer-done"
  rm -f "$api_writer_done" "$STATE/api-writer-count"
  (
    i=0
    while [ ! -f "$api_writer_done" ]; do
      i=$((i + 1))
      (
        exec 9<>"$PROJECT/.env.lock" 2>/dev/null || exit 1
        exec 8<>"$PROJECT/.env" 2>/dev/null || exit 1
        flock -x 9 && flock -x 8 || exit 1
        printf 'API_KEY_%s=v%s\n' "$i" "$i" >>"$PROJECT/.env"
      ) || exit 1
    done
    printf '%s\n' "$i" >"$STATE/api-writer-count"
  ) &
  api_writer_pid=$!

  # Serialized regeneration rounds: each up re-adds the stripped key.
  for round in 1 2 3; do
    envfile_strip_key 'INTERNAL_SECRET' \
      || fail "harness strip must hold the lock to stay race-free"
    run_cli up
    assert_rc 0 "joidy up round $round must succeed under writer contention"
  done

  # Two parallel `joidy up` runs both see INTERNAL_SECRET missing — the lock
  # must serialize them so exactly one append lands.
  envfile_strip_key 'INTERNAL_SECRET'
  JOIDY_DIR="$PROJECT" HOME="$HOME_DIR" FAKE_STATE="$STATE" \
    PATH="$FAKE_BIN:$PATH" bash "$CLI" up </dev/null >"$OUT_FILE.2" 2>&1 &
  cli_pid_1=$!
  JOIDY_DIR="$PROJECT" HOME="$HOME_DIR" FAKE_STATE="$STATE" \
    PATH="$FAKE_BIN:$PATH" bash "$CLI" up </dev/null >"$OUT_FILE.3" 2>&1 &
  cli_pid_2=$!
  wait "$cli_pid_1" || fail "first concurrent joidy up failed"
  wait "$cli_pid_2" || fail "second concurrent joidy up failed"

  touch "$api_writer_done"
  wait "$api_writer_pid"

  [ "$(grep -cE '^INTERNAL_SECRET=.+$' "$PROJECT/.env")" -eq 1 ] \
    || fail "INTERNAL_SECRET must appear exactly once after concurrent mutation"
  n_landed=$(grep -cE '^API_KEY_[0-9]+=v[0-9]+$' "$PROJECT/.env")
  n_written=$(cat "$STATE/api-writer-count")
  [ "$n_landed" -eq "$n_written" ] \
    || fail "lost API-style writes under contention: $n_landed of $n_written landed"
fi

# 35. Read-only commands never create or take the lock (#2350): `joidy
#     status` must not leave a .env.lock behind.
reset_state
rm -f "$PROJECT/.env.lock"
run_cli status --json
assert_rc 0 "joidy status --json should succeed"
[ ! -e "$PROJECT/.env.lock" ] \
  || fail "read-only commands must not create .env.lock"

# ─── #2374: duplicated .env keys resolve last-wins in every reader ───

# 36. joidy.sh flag reads: a duplicated flag resolves the LAST KEY= line —
#     the same answer env_file.read_env() gives the API. BACKUP_ENABLED
#     false→true re-enables the backup profile; AI_SERVICE_ENABLED true→false
#     keeps the ai profile off (the old `grep -q ...=true` matched any line).
reset_state
cat >"$PROJECT/.env" <<'ENV'
POSTGRES_PASSWORD=test-pg-password-0123456789abcdef
SECRET_KEY=test-secret-key-0123456789abcdef
INTERNAL_SECRET=test-internal-secret
INTERNAL_API_TOKEN=test-internal-api-token
GRAFANA_ADMIN_PASSWORD=test-grafana-password
BACKUP_ENABLED=false
BACKUP_ENABLED=true
AI_SERVICE_ENABLED=true
AI_SERVICE_ENABLED=false
ENV
chmod 600 "$PROJECT/.env"
run_cli up
assert_rc 0 "joidy up with duplicated flags should succeed"
grep -q -- "--profile backup" "$STATE/events.log" \
  || fail "last-wins BACKUP_ENABLED=true must re-enable the backup profile"
if grep -q -- "--profile ai" "$STATE/events.log"; then
  fail "last-wins AI_SERVICE_ENABLED=false must keep the ai profile off"
fi

# 37. OBSIDIAN_VAULT_PATH (deprecated name, still read as fallback #2492)
#     duplicated: the last line wins — a missing final
#     value must trip the bind-mount guard even though the first line was a
#     valid vault (first-wins would have started the stack).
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
OBSIDIAN_VAULT_PATH=~/missing-vault-xyz
ENV
chmod 600 "$PROJECT/.env"
run_cli up
assert_rc 1 "joidy up must fail on the missing LAST vault path env value"
assert_contains "does not exist" "joidy up must report the missing last vault path"
if grep -q "^compose up" "$STATE/events.log"; then
  fail "joidy up must not reach compose up — the last vault path is missing"
fi

# 38. read_setting itself is last-wins: an empty final POSTGRES_PASSWORD= line
#     is the effective value — read-only `doctor` must flag it even though a
#     stale non-empty line sits above (first-wins would pass the check).
reset_state
cat >"$PROJECT/.env" <<'ENV'
POSTGRES_PASSWORD=stale-nonempty-first
POSTGRES_PASSWORD=
SECRET_KEY=test-secret-key-0123456789abcdef
INTERNAL_SECRET=test-internal-secret
INTERNAL_API_TOKEN=test-internal-api-token
GRAFANA_ADMIN_PASSWORD=test-grafana-password
BACKUP_ENABLED=false
AI_SERVICE_ENABLED=false
ENV
chmod 600 "$PROJECT/.env"
run_cli doctor
assert_contains "POSTGRES_PASSWORD is empty" \
  "doctor must read the LAST POSTGRES_PASSWORD line (empty)"

# 39. The same duplicated file resolves identically across every reader
#     (#2374 AC): api's env_file.read_env(), the Makefile `dotenv` helper,
#     env_bootstrap.sh's env_key and joidy.sh's read_setting all take the
#     last KEY= line.
DUP_ENV="$STATE/dup.env"
cat >"$DUP_ENV" <<'ENV'
DUP_PROBE_KEY=first-value
DUP_PROBE_KEY=last-value
ENV
chmod 600 "$DUP_ENV"

if command -v python3 >/dev/null 2>&1; then
  py_val=$(JOIDY_ENV_FILE="$DUP_ENV" python3 - "$REPO_ROOT" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location(
    "env_file", sys.argv[1] + "/api/services/env_file.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
print(mod.read_env()["DUP_PROBE_KEY"])
PY
)
  [ "$py_val" = "last-value" ] \
    || fail "env_file.read_env must resolve a duplicate to the last line (got '$py_val')"
fi

if command -v make >/dev/null 2>&1; then
  cp "$DUP_ENV" "$STATE/.env"
  mk_val=$(cd "$STATE" && make -s -f "$REPO_ROOT/Makefile" \
    --eval='dotenv-probe: ; @echo $(call dotenv,DUP_PROBE_KEY)' dotenv-probe)
  [ "$mk_val" = "last-value" ] \
    || fail "Makefile dotenv must resolve a duplicate to the last line (got '$mk_val')"
  rm -f "$STATE/.env"
fi

# env_bootstrap.sh's env_key: a non-empty last line is left alone while an
# empty last line triggers regeneration — both prove last-wins.
cat >"$STATE/boot.env" <<'ENV'
POSTGRES_PASSWORD=
POSTGRES_PASSWORD=boot-last-nonempty
SECRET_KEY=test-secret-key-0123456789abcdef
INTERNAL_SECRET=test-internal-secret
INTERNAL_API_TOKEN=test-internal-api-token
ENV
chmod 600 "$STATE/boot.env"
boot_out="$(bash "$REPO_ROOT/scripts/env_bootstrap.sh" "$STATE/boot.env" 2>&1)"
case "$boot_out" in
  *"Generated POSTGRES_PASSWORD"*)
    fail "env_bootstrap must see the last (non-empty) POSTGRES_PASSWORD" ;;
esac
grep -q '^POSTGRES_PASSWORD=boot-last-nonempty$' "$STATE/boot.env" \
  || fail "env_bootstrap must not rotate a non-empty last POSTGRES_PASSWORD"

cat >"$STATE/boot-empty.env" <<'ENV'
POSTGRES_PASSWORD=boot-first-nonempty
POSTGRES_PASSWORD=
SECRET_KEY=test-secret-key-0123456789abcdef
INTERNAL_SECRET=test-internal-secret
INTERNAL_API_TOKEN=test-internal-api-token
ENV
chmod 600 "$STATE/boot-empty.env"
boot_out="$(bash "$REPO_ROOT/scripts/env_bootstrap.sh" "$STATE/boot-empty.env" 2>&1)"
case "$boot_out" in
  *"Generated POSTGRES_PASSWORD"*) ;;
  *) fail "env_bootstrap must regenerate when the LAST POSTGRES_PASSWORD is empty" ;;
esac

# joidy.sh's read_setting on the same duplicated shape: FRONTEND_PORT=3000
# shadowed by =3999 must surface in the access URL.
reset_state
cat >"$PROJECT/.env" <<'ENV'
POSTGRES_PASSWORD=test-pg-password-0123456789abcdef
SECRET_KEY=test-secret-key-0123456789abcdef
INTERNAL_SECRET=test-internal-secret
INTERNAL_API_TOKEN=test-internal-api-token
GRAFANA_ADMIN_PASSWORD=test-grafana-password
BACKUP_ENABLED=false
AI_SERVICE_ENABLED=false
FRONTEND_PORT=3000
FRONTEND_PORT=3999
ENV
chmod 600 "$PROJECT/.env"
run_cli up
assert_rc 0 "joidy up with duplicated FRONTEND_PORT should succeed"
assert_contains "http://localhost:3999" "joidy up must use the LAST FRONTEND_PORT"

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

# 40. A non-numeric port dies with a clear validation error instead of a
#     silent port-0 probe (API_PORT=abc) or an arithmetic crash under set -e
#     (API_PORT="80 00") — and never reaches `compose up` (#2358).
reset_state
last_rc=0
API_PORT=abc JOIDY_DIR="$PROJECT" HOME="$HOME_DIR" FAKE_STATE="$STATE" \
  PATH="$FAKE_BIN:$PATH" bash "$CLI" up </dev/null >"$OUT_FILE" 2>&1 || last_rc=$?
last_output="$(cat "$OUT_FILE")"
assert_rc 1 "joidy up with API_PORT=abc must fail"
assert_contains "Invalid API_PORT" "joidy up must report the non-numeric API_PORT"
if grep -q "^compose up" "$STATE/events.log"; then
  fail "joidy up must not reach compose up with an invalid API_PORT"
fi

reset_state
last_rc=0
API_PORT="80 00" JOIDY_DIR="$PROJECT" HOME="$HOME_DIR" FAKE_STATE="$STATE" \
  PATH="$FAKE_BIN:$PATH" bash "$CLI" up </dev/null >"$OUT_FILE" 2>&1 || last_rc=$?
last_output="$(cat "$OUT_FILE")"
assert_rc 1 "joidy up with API_PORT='80 00' must fail"
assert_contains "Invalid API_PORT" "joidy up must report the non-numeric API_PORT"
if grep -q "^compose up" "$STATE/events.log"; then
  fail "joidy up must not reach compose up with an invalid API_PORT"
fi

reset_state
last_rc=0
FRONTEND_PORT=xyz JOIDY_DIR="$PROJECT" HOME="$HOME_DIR" FAKE_STATE="$STATE" \
  PATH="$FAKE_BIN:$PATH" bash "$CLI" up </dev/null >"$OUT_FILE" 2>&1 || last_rc=$?
last_output="$(cat "$OUT_FILE")"
assert_rc 1 "joidy up with FRONTEND_PORT=xyz must fail"
assert_contains "Invalid FRONTEND_PORT" "joidy up must report the non-numeric FRONTEND_PORT"

# 41. `doctor --json` output stays parseable when a check detail carries
#     control characters — a newline+tab inside JOIDY_DIR surfaces in the
#     env-file detail (#2358).
if command -v python3 >/dev/null 2>&1; then
  reset_state
  BAD_PROJ="$TMP/proj"$'\n\t'"ect"
  mkdir -p "$BAD_PROJ"
  cp "$PROJECT/docker-compose.yml" "$BAD_PROJ/docker-compose.yml"
  cp "$PROJECT/.env" "$BAD_PROJ/.env"
  last_rc=0
  JOIDY_DIR="$BAD_PROJ" HOME="$HOME_DIR" FAKE_STATE="$STATE" \
    PATH="$FAKE_BIN:$PATH" bash "$CLI" doctor --json </dev/null >"$OUT_FILE" 2>&1 || last_rc=$?
  last_output="$(cat "$OUT_FILE")"
  assert_contains '"check":"env-file"' "doctor --json must emit the env-file check"
  tail -1 "$OUT_FILE" | python3 -c 'import json,sys; json.loads(sys.stdin.read())' \
    || fail "doctor --json must emit parseable JSON with control chars in details"
fi

# 42. The idle watcher's poll sleep is interruptible — TERM removes the pid
#     file within ~1s, not after the full poll interval (#2358). A bin shim
#     restores the real `sleep` (the suite's fake exits instantly).
reset_state
REALBIN="$TMP/realbin"
mkdir -p "$REALBIN"
printf '#!/usr/bin/env bash\nexec /usr/bin/sleep "$@"\n' >"$REALBIN/sleep"
chmod +x "$REALBIN/sleep"
IDLE_DIR_T="$PROJECT/data/idle"
JOIDY_DIR="$PROJECT" HOME="$HOME_DIR" FAKE_STATE="$STATE" \
  JOIDY_IDLE_POLL_SECONDS=60 PATH="$REALBIN:$FAKE_BIN:$PATH" \
  bash "$CLI" idle run </dev/null >>"$TMP/idle-watcher.log" 2>&1 &
watcher_pid=$!
for _ in $(seq 1 50); do
  [ -f "$IDLE_DIR_T/watcher.pid" ] && break
  sleep 0.1
done
[ -f "$IDLE_DIR_T/watcher.pid" ] \
  || { kill -9 "$watcher_pid" 2>/dev/null; fail "idle run must write watcher.pid"; }
kill -TERM "$watcher_pid"
for _ in $(seq 1 50); do
  [ -f "$IDLE_DIR_T/watcher.pid" ] || break
  sleep 0.1
done
[ ! -f "$IDLE_DIR_T/watcher.pid" ] \
  || { kill -9 "$watcher_pid" 2>/dev/null; fail "TERM must interrupt the watcher poll sleep within ~1s"; }
wait "$watcher_pid" 2>/dev/null || true

# ─── #2349: a wedged container engine must fail fast, not hang ────
# The fake compose engine busy-spins forever while a hang-* flag exists, so
# the CLI's `timeout` wrappers can be observed firing. JOIDY_*_TIMEOUT=1
# shrinks the deadlines to keep the suite fast. Requires `timeout` (or
# gtimeout on macOS) — without either, calls legitimately run unbounded and
# there is nothing to assert.
if command -v timeout >/dev/null 2>&1 || command -v gtimeout >/dev/null 2>&1; then

  # 43. `joidy backup` on a wedged engine: the readiness probe hits the
  #     deadline, reports it and exits non-zero instead of hanging forever.
  reset_state
  touch "$STATE/hang-exec"
  last_rc=0
  JOIDY_DC_PROBE_TIMEOUT=1 JOIDY_DIR="$PROJECT" HOME="$HOME_DIR" FAKE_STATE="$STATE" \
    PATH="$FAKE_BIN:$PATH" bash "$CLI" backup </dev/null >"$OUT_FILE" 2>&1 || last_rc=$?
  last_output="$(cat "$OUT_FILE")"
  assert_rc 1 "joidy backup must fail when the engine hangs on the probe"
  assert_contains "Timed out" "backup must report the engine timeout"
  assert_not_contains "Backup written" "backup must not claim success on a hung engine"

  # 44. `joidy backup` when pg_dump itself wedges: the dump deadline fires,
  #     reports "pg_dump timed out" and leaves no archive behind.
  reset_state
  touch "$STATE/hang-dump"
  last_rc=0
  JOIDY_BACKUP_TIMEOUT=1 JOIDY_DIR="$PROJECT" HOME="$HOME_DIR" FAKE_STATE="$STATE" \
    PATH="$FAKE_BIN:$PATH" bash "$CLI" backup </dev/null >"$OUT_FILE" 2>&1 || last_rc=$?
  last_output="$(cat "$OUT_FILE")"
  assert_rc 1 "joidy backup must fail when pg_dump hangs"
  assert_contains "pg_dump timed out" "backup must report the pg_dump timeout"
  if ls "$BACKUP_DIR_T"/*.dump >/dev/null 2>&1; then
    fail "backup must not leave a .dump archive when pg_dump timed out"
  fi

  # 45. `joidy restore` when pg_restore wedges: bounded exec kills the client,
  #     reports "pg_restore timed out" and never claims success.
  reset_state
  printf '0\n' >"$STATE/n-tables"
  touch "$STATE/hang-restore"
  last_rc=0
  JOIDY_RESTORE_TIMEOUT=1 JOIDY_DIR="$PROJECT" HOME="$HOME_DIR" FAKE_STATE="$STATE" \
    PATH="$FAKE_BIN:$PATH" bash "$CLI" restore "$DUMP_FILE" --force </dev/null \
    >"$OUT_FILE" 2>&1 || last_rc=$?
  last_output="$(cat "$OUT_FILE")"
  assert_rc 1 "joidy restore must fail when pg_restore hangs"
  assert_contains "pg_restore timed out" "restore must report the pg_restore timeout"
  assert_not_contains "Restore complete" "restore must not claim success on a hung engine"

  # 46. `joidy status` on a wedged engine fails fast with a clear message —
  #     both the human listing and the --json path (error on stderr, no
  #     machine-readable garbage on stdout).
  reset_state
  touch "$STATE/hang-ps"
  last_rc=0
  JOIDY_DC_PROBE_TIMEOUT=1 JOIDY_DIR="$PROJECT" HOME="$HOME_DIR" FAKE_STATE="$STATE" \
    PATH="$FAKE_BIN:$PATH" bash "$CLI" status </dev/null >"$OUT_FILE" 2>&1 || last_rc=$?
  last_output="$(cat "$OUT_FILE")"
  assert_rc 1 "joidy status must fail when the engine hangs"
  assert_contains "Timed out" "status must report the engine timeout"

  reset_state
  touch "$STATE/hang-ps"
  last_rc=0
  JOIDY_DC_PROBE_TIMEOUT=1 JOIDY_DIR="$PROJECT" HOME="$HOME_DIR" FAKE_STATE="$STATE" \
    PATH="$FAKE_BIN:$PATH" bash "$CLI" status --json </dev/null >"$OUT_FILE" 2>&1 || last_rc=$?
  last_output="$(cat "$OUT_FILE")"
  assert_rc 1 "joidy status --json must fail when the engine hangs"
  assert_contains "Timed out" "status --json must report the engine timeout"
fi

echo "joidy CLI update tests passed"
