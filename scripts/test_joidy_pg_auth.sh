#!/usr/bin/env bash
# Security tests for scripts/joidy.sh POSTGRES_PASSWORD drift self-heal (#2373).
#
# The auth probe (postgres_auth_ok) and repair (repair_postgres_auth) must
# never expose the DB password on host-visible argv — `env PGPASSWORD=…` or a
# `psql -c "ALTER USER … PASSWORD 'x'"` argument would leak it into
# ps/`/proc/*/cmdline`. Both paths now pass secrets over the exec stdin pipe
# only (the writer side is the printf shell builtin — no spawned process).
#
# These tests run the real CLI (joidy doctor / joidy up) against fake
# docker/docker-compose binaries that log every argv element they receive
# and capture every stdin byte, then assert:
#   1. the sentinel password never appears in any logged argv (raw or
#      SQL-escaped — the sentinel prefix covers both), and
#   2. the drifted-password repair still works: the ALTER USER statement
#      with the correctly escaped literal reaches psql via stdin, the drift
#      flag clears, and the re-probe succeeds.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
CLI="$REPO_ROOT/scripts/joidy.sh"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/joidy-pg-auth-test.XXXXXX")"
trap 'rm -rf -- "$TMP"' EXIT

FAKE_BIN="$TMP/bin"
PROJECT="$TMP/project"
STATE="$TMP/state"
HOME_DIR="$TMP/home"
OUT_FILE="$TMP/out"
mkdir -p "$FAKE_BIN" "$PROJECT" "$STATE" "$HOME_DIR"
touch "$PROJECT/docker-compose.yml"

# Sentinel password: the embedded single quote forces SQL-literal escaping
# (postgres doubles '), so the stdin payload must carry the escaped form
# while argv must carry neither — the shared prefix catches both shapes.
PW="s3ntinel-pw-0123456789'quoted'"
PW_PREFIX='s3ntinel-pw-0123456789'
PW_ESCAPED="s3ntinel-pw-0123456789''quoted'"

cat >"$PROJECT/.env" <<ENV
POSTGRES_PASSWORD=$PW
SECRET_KEY=test-secret-key-0123456789abcdef
INTERNAL_SECRET=test-internal-secret
INTERNAL_API_TOKEN=test-internal-api-token
BACKUP_ENABLED=false
AI_SERVICE_ENABLED=false
ENV
chmod 600 "$PROJECT/.env"

cat >"$FAKE_BIN/sleep" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF

# Ports are treated as free so `joidy up` never races a real socket.
cat >"$FAKE_BIN/ss" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF

cat >"$FAKE_BIN/docker" <<'EOF'
#!/usr/bin/env bash
set -u
state="${FAKE_STATE:?}"
printf 'docker %s\n' "$*" >>"$state/argv.log"
exit 0
EOF

cat >"$FAKE_BIN/docker-compose" <<'EOF'
#!/usr/bin/env bash
set -u
state="${FAKE_STATE:?}"
# Every compose call's argv is logged verbatim — this is exactly what host
# `ps`/`/proc/*/cmdline` would expose. The test greps it for the sentinel.
printf 'compose %s\n' "$*" >>"$state/argv.log"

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
  ps)
    if [ -f "$state/pg-running" ]; then
      printf '%s\n' 'NAME                STATUS'
      printf '%s\n' 'joidy-postgres-1    Up 5 minutes (healthy)'
    fi
    exit 0
    ;;
  config)
    cat "$state/images.txt" 2>/dev/null || true
    exit 0
    ;;
  up|down|start|stop|restart|pull)
    exit 0
    ;;
  exec)
    # stdin carries the secret material (#2373): capture it (skipped on a
    # TTY, where `cat` would block) and fold it into the haystack so the
    # simulated postgres can react to the statements it receives.
    stdin_data=""
    if [ ! -t 0 ]; then stdin_data=$(cat); fi
    [ -n "$stdin_data" ] && printf 'exec-stdin %s\n' "$stdin_data" >>"$state/stdin.log"
    hay="$(printf ' %s' "${args[@]}") ${stdin_data}"
    # Simulated password drift: the TCP auth probe (psql -h 127.0.0.1)
    # fails while pg-auth-drift exists; the ALTER USER repair over the
    # trust socket clears the flag so the re-probe succeeds.
    if printf '%s' "$hay" | grep -q '127\.0\.0\.1'; then
      [ -f "$state/pg-auth-drift" ] && exit 1
      exit 0
    fi
    if printf '%s' "$hay" | grep -q 'ALTER USER'; then
      rm -f "$state/pg-auth-drift"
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

reset_state() {
  rm -f "$STATE"/argv.log "$STATE"/stdin.log \
    "$STATE"/pg-auth-drift "$STATE"/pg-running
  echo "d4mag3/joidy-api:latest" >"$STATE/images.txt"
}

last_output=""
last_rc=0
run_cli() {
  last_rc=0
  JOIDY_SKIP_UPDATE_CHECK=1 JOIDY_DIR="$PROJECT" HOME="$HOME_DIR" FAKE_STATE="$STATE" \
    PATH="$FAKE_BIN:$PATH" bash "$CLI" "$@" </dev/null >"$OUT_FILE" 2>&1 || last_rc=$?
  last_output="$(cat "$OUT_FILE")"
}

fail() {
  echo "FAIL: $*" >&2
  echo "--- CLI output ---" >&2
  echo "$last_output" >&2
  echo "--- argv log ---" >&2
  cat "$STATE/argv.log" 2>/dev/null >&2 || true
  echo "--- stdin log ---" >&2
  cat "$STATE/stdin.log" 2>/dev/null >&2 || true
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

# The sentinel must never appear in any argv logged by the fake engine —
# neither the raw password nor the SQL-escaped literal (shared prefix).
assert_no_pw_on_argv() {
  if [ -f "$STATE/argv.log" ] && grep -qF "$PW_PREFIX" "$STATE/argv.log"; then
    fail "$1 (password found in argv.log)"
  fi
}

assert_stdin_contains() {
  [ -f "$STATE/stdin.log" ] && grep -qF "$1" "$STATE/stdin.log" \
    || fail "$2 (missing '$1' in stdin.log)"
}

# ─── 1. doctor probe, healthy auth ──────────────────────────────────────
# No drift: the TCP password-auth probe runs and succeeds. The password
# reaches psql's PGPASSWORD through the exec stdin pipe — never argv.
reset_state
touch "$STATE/pg-running"
run_cli doctor
assert_rc 0 "doctor must pass when TCP password auth works"
assert_contains "postgres-auth" "doctor must report the postgres-auth check"
assert_contains "TCP password auth works" "doctor must report a working probe"
assert_no_pw_on_argv "probe leaked the password on argv"
assert_stdin_contains "$PW" "probe must receive the password on stdin"
# The probe must still exercise the TCP path (-h 127.0.0.1) — the local
# trust socket would always succeed and could not detect drift.
grep -qF '127.0.0.1' "$STATE/argv.log" \
  || fail "probe must keep exercising TCP auth via -h 127.0.0.1"

# ─── 2. doctor probe + drift repair ─────────────────────────────────────
# Drifted password (the scenario the AC requires): probe fails, ALTER USER
# repair is fed to psql on stdin with the correctly escaped literal, the
# re-probe succeeds, and the doctor reports the auto-repair.
reset_state
touch "$STATE/pg-running" "$STATE/pg-auth-drift"
run_cli doctor
assert_rc 0 "doctor must exit 0 when drift is auto-repaired"
assert_contains "auto-repaired" "doctor must report the drift was auto-repaired"
[ ! -f "$STATE/pg-auth-drift" ] || fail "doctor must apply the ALTER USER repair"
assert_no_pw_on_argv "repair leaked the password on argv"
assert_stdin_contains \
  "ALTER USER \"joidy\" WITH PASSWORD '$PW_ESCAPED'" \
  "repair must feed the escaped ALTER USER statement to psql via stdin"
# The repair's psql argv itself must be secret-free: -f - reads stdin.
grep -qF 'psql -U joidy -d joidy -q -f -' "$STATE/argv.log" \
  || fail "repair must run psql with -f - (SQL on stdin, not -c on argv)"

# ─── 3. joidy up self-heal path ─────────────────────────────────────────
# The same probe/repair runs automatically after `compose up -d`
# (heal_postgres_auth): drift is detected, warned about, and repaired
# without aborting the stack bring-up — again with no argv exposure.
reset_state
touch "$STATE/pg-running" "$STATE/pg-auth-drift"
run_cli up
assert_rc 0 "joidy up must keep working while it repairs password drift"
assert_contains "env drift detected" "joidy up must log the detected drift"
assert_contains "drift repaired" "joidy up must log the successful repair"
[ ! -f "$STATE/pg-auth-drift" ] || fail "joidy up must apply the ALTER USER repair"
assert_no_pw_on_argv "joidy up leaked the password on argv"
assert_stdin_contains \
  "ALTER USER \"joidy\" WITH PASSWORD '$PW_ESCAPED'" \
  "joidy up repair must feed the ALTER USER statement via stdin"

# ─── 4. regression: the two known-leaky shapes must be gone ────────────
# Belt-and-suspenders: assert the exact legacy argv patterns no longer
# appear anywhere the CLI drives the compose engine.
if [ -f "$STATE/argv.log" ]; then
  grep -qE 'env PGPASSWORD=' "$STATE/argv.log" \
    && fail "argv still contains 'env PGPASSWORD=…' (#2373 regression)"
  grep -qE 'PASSWORD .'"'"'.*'"'"'' "$STATE/argv.log" \
    && fail "argv still contains a psql -c password literal (#2373 regression)"
fi

echo "PASS: all joidy pg-auth argv-exposure tests passed"
