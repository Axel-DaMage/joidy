#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Axel-DaMage
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# share-tunnel supervisor (#2572).
#
# Runs a cloudflared quick tunnel against the share-proxy ingress, scrapes the
# ephemeral https://*.trycloudflare.com URL from its output and registers it
# with the API so `public_url` (and therefore share_url/collab_ws_url) follows
# the tunnel. On shutdown or cloudflared exit the registration is torn down —
# a restart yields a NEW URL, and old share links die with the tunnel
# (documented behavior).
set -uo pipefail

API_URL="${API_URL:-http://api:8000}"
SHARE_PROXY_URL="${SHARE_PROXY_URL:-http://share-proxy:8080}"
INTERNAL_SECRET="${INTERNAL_SECRET:-}"
RESTART_DELAY="${TUNNEL_RESTART_DELAY:-5}"
URL_RE='https://[a-z0-9-]+\.trycloudflare\.com'

cf_pid=""
registered_url=""

api_post() {
    # $1 = path, $2 = JSON body. Best-effort: never fail the supervisor.
    local args=(-fsS -X POST -H "Content-Type: application/json" --max-time 10)
    if [ -n "$INTERNAL_SECRET" ]; then
        args+=(-H "X-Internal-Secret: ${INTERNAL_SECRET}")
    fi
    curl "${args[@]}" -d "$2" "${API_URL}$1" >/dev/null 2>&1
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
    # sticks — the API may still be booting when the tunnel comes up.
    while kill -0 "$cf_pid" 2>/dev/null; do
        local url
        url="$(grep -oE "$URL_RE" "$logf" | head -1 || true)"
        if [ -n "$url" ] && [ "$url" != "$registered_url" ]; then
            register "$url"
        fi
        sleep 5
    done
    wait "$cf_pid" 2>/dev/null
    local rc=$?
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

echo "[share-tunnel] starting cloudflared quick tunnel → ${SHARE_PROXY_URL}" >&2
while true; do
    if ! wait_ready; then
        echo "[share-tunnel] api/share-proxy not ready — retrying in ${RESTART_DELAY}s" >&2
        sleep "$RESTART_DELAY"
        continue
    fi
    run_tunnel_once
    echo "[share-tunnel] cloudflared exited — restarting in ${RESTART_DELAY}s" >&2
    sleep "$RESTART_DELAY"
done
