#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Axel-DaMage
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# share-tunnel supervisor (#2572, runtime gate #2641).
#
# Runs a cloudflared quick tunnel against the share-proxy ingress, scrapes the
# ephemeral https://*.trycloudflare.com URL from its output and registers it
# with the API so `public_url` (and therefore share_url/collab_ws_url) follows
# the tunnel. On shutdown or cloudflared exit the registration is torn down —
# a restart yields a NEW URL, and old share links die with the tunnel
# (documented behavior).
#
# Since #2641 the container always runs but cloudflared is gated by the
# DB-backed runtime flag (Settings → Servicios): the loop polls
# /internal/share-tunnel/enabled and only keeps a tunnel up while it returns
# true — fail-closed on any error. /tmp/tunnel-state is refreshed every poll
# so the compose healthcheck can tell a live-but-disabled supervisor from a
# dead one.
set -uo pipefail

API_URL="${API_URL:-http://api:8000}"
SHARE_PROXY_URL="${SHARE_PROXY_URL:-http://share-proxy:8080}"
INTERNAL_SECRET="${INTERNAL_SECRET:-}"
RESTART_DELAY="${TUNNEL_RESTART_DELAY:-5}"
URL_RE='https://[a-z0-9-]+\.trycloudflare\.com'
STATE_FILE=/tmp/tunnel-state

cf_pid=""
registered_url=""

api_curl() {
    # Shared curl wrapper: -fsS + internal-secret header when configured.
    # Extra args are appended by the caller. Fails (non-zero) like curl.
    local args=(-fsS)
    if [ -n "$INTERNAL_SECRET" ]; then
        args+=(-H "X-Internal-Secret: ${INTERNAL_SECRET}")
    fi
    curl "${args[@]}" "$@"
}

api_post() {
    # $1 = path, $2 = JSON body. Best-effort: never fail the supervisor.
    api_curl -X POST -H "Content-Type: application/json" --max-time 10 \
        -d "$2" "${API_URL}$1" >/dev/null 2>&1
}

tunnel_enabled() {
    # Poll the DB-backed runtime flag; fail CLOSED on any error (network
    # blip, 401, malformed body) so a broken gate never keeps a tunnel up.
    local body
    body="$(api_curl --max-time 5 "${API_URL}/internal/share-tunnel/enabled" 2>/dev/null)" || return 1
    # JSON spacing is not guaranteed — normalize before the substring match.
    body="${body//[[:space:]]/}"
    [ "${body#*\"enabled\":true}" != "$body" ]
}

beat() {
    # Heartbeat + last-known flag for the compose healthcheck.
    echo "$1" > "$STATE_FILE"
}

register() {
    local url="$1"
    if api_post "/internal/share-tunnel/register" "{\"url\":\"${url}\"}"; then
        if [ "$registered_url" != "$url" ]; then
            echo "[share-tunnel] public share URL registered: ${url}" >&2
        fi
        registered_url="$url"
    fi
}

unregister() {
    [ -n "$registered_url" ] || return 0
    api_post "/internal/share-tunnel/unregister" "{}"
    registered_url=""
}

wait_ready() {
    # Bound the boot wait (~4 min): the outer loop retries either way.
    local i
    for i in $(seq 1 120); do
        if curl -fsS --max-time 3 "${SHARE_PROXY_URL}/healthz" >/dev/null 2>&1 \
            && curl -fsS --max-time 3 "${API_URL}/health/ready" >/dev/null 2>&1; then
            return 0
        fi
        beat waiting
        sleep 2
    done
    return 1
}

run_tunnel_once() {
    local logf
    logf="$(mktemp /tmp/cloudflared.XXXXXX.log)"
    cloudflared tunnel --no-autoupdate --url "$SHARE_PROXY_URL" >"$logf" 2>&1 &
    cf_pid=$!

    # Supervise: poll the log for the assigned URL and (re)register until it
    # sticks — the API may still be booting when the tunnel comes up. The
    # same cadence re-checks the runtime flag: a disable kills cloudflared
    # and unregisters instead of leaving a stale public ingress.
    while kill -0 "$cf_pid" 2>/dev/null; do
        if ! tunnel_enabled; then
            echo "[share-tunnel] runtime flag off — stopping cloudflared" >&2
            kill "$cf_pid" 2>/dev/null || true
            break
        fi
        beat enabled
        local url
        url="$(grep -oE "$URL_RE" "$logf" | head -1 || true)"
        if [ -n "$url" ] && [ "$url" != "$registered_url" ]; then
            register "$url"
        fi
        sleep 5
    done
    wait "$cf_pid" 2>/dev/null
    local rc=$?
    cf_pid=""
    tail -n 20 "$logf" >&2 || true
    rm -f "$logf"
    unregister
    return "$rc"
}

shutdown() {
    echo "[share-tunnel] shutting down — unregistering tunnel URL" >&2
    unregister
    if [ -n "$cf_pid" ]; then
        kill "$cf_pid" 2>/dev/null || true
    fi
    exit 0
}
trap shutdown TERM INT

echo "[share-tunnel] supervisor up — cloudflared gated by the runtime flag (Settings → Servicios)" >&2
beat boot
while true; do
    if ! wait_ready; then
        echo "[share-tunnel] api/share-proxy not ready — retrying in ${RESTART_DELAY}s" >&2
        beat waiting
        sleep "$RESTART_DELAY"
        continue
    fi
    if ! tunnel_enabled; then
        beat disabled
        sleep "$RESTART_DELAY"
        continue
    fi
    beat enabled
    run_tunnel_once
    echo "[share-tunnel] cloudflared exited — rechecking flag in ${RESTART_DELAY}s" >&2
    sleep "$RESTART_DELAY"
done
