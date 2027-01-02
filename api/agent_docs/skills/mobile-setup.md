---
pack: mobile-setup
version: 1
release: 2.5.1
description: Mobile companion onboarding — device pairing contract (joidy-pair://v1), agent pairing tools, connectivity guidance and the chat QR card.
sources: api/services/pairing_service.py, api/routers/pairing.py, api/services/agent_tools.py, api/services/share_tunnel.py, api/services/collab_service.py, api/routers/agent_tools.py, ai-service/tool_registry.py, frontend/src/lib/utils/pairing.ts, frontend/src/lib/components/SettingsMobile.svelte, frontend/src/lib/components/PairingQrCard.svelte
claims: mobile_pairing_status, mobile_create_pairing_code, system_connectivity_hints, create_pairing_code, get_pending_pairing, redeem_pairing_code, PAIRING_CODE_TTL_MINUTES, buildPairingUri, resolvePairingBase, extractPairingPayload, tunnel_status, get_public_url, client_origin, joidy-pair://v1
---
<!--
SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Skill pack: mobile-setup

How the mobile companion app connects to a self-hosted Joidy instance and
how the agent guides the user through it (#2741 pairing flow, #2742
AI-assisted setup, epic #2733).

## 1. The pairing contract

The web app renders a QR encoding a versioned deep link the app parses
without an HTTP round-trip:

    joidy-pair://v1?base=<reachable_base_url>&code=<8-char code>

- `v1` lives in the URI authority segment; unknown query params must be
  ignored by the client, an unrecognized version segment means reject.
- `code` comes from `create_pairing_code` (`api/services/pairing_service.py`):
  8 chars from a 32-symbol unambiguous alphabet, single-use, ~40 bits of
  entropy, `PAIRING_CODE_TTL_MINUTES` (10 min) TTL, one pending code per
  user (minting again replaces it).
- `base` precedence (frontend `resolvePairingBase` in
  `frontend/src/lib/utils/pairing.ts`): the server's `public_url` setting
  when configured (`get_public_url`), else the browser/request origin — the
  same address the user just reached the UI on.

Endpoints (`api/routers/pairing.py`, prefix `/auth/pair`):

- `POST /auth/pair/start` (JWT) — mints a pending code.
- `GET /auth/pair/status` (JWT) — pending code + countdown for the UI poll.
- `POST /auth/pair/redeem` (unauthenticated, strict rate limit + failure
  lockout) — exchanges `{code, device_name}` for a normal JWT session; the
  refresh-token family records the device name (visible under
  `GET /auth/sessions`) and the `device_pairings` row is the audit record.

## 2. Agent tools (#2742)

Registered in `api/services/agent_tools.py` `TOOL_SPECS` and mirrored in
`ai-service/tool_registry.py` (keep both in sync — the api is the source of
truth for execution):

- `mobile_pairing_status` (read) — pairing availability, pending code
  state/expiry, effective `base_url`, remote-access signals (public_url
  configured? share-tunnel `enabled`/`active`/`runtime`/`url` via
  `tunnel_status`).
- `mobile_create_pairing_code` (write — credential-adjacent, NOT
  auto-confirm) — wraps `create_pairing_code`; the confirm-gated result is
  `{code, expires_in, expires_at, base, pair_url, ttl_minutes}` where
  `pair_url` is the full `joidy-pair://v1` payload. `pair_url` is `null`
  when no base is knowable server-side — the frontend rebuilds it from
  `code` + `base` via `buildPairingUri`/`resolvePairingBase`.
- `system_connectivity_hints` (read) — the same remote-access signals as a
  standalone probe for connectivity advice.

The base-URL fallback chain requires the *request-derived origin*, which the
trusted callers forward out-of-band (never a model argument):
`POST /agent-tools/chat` reads the browser `Origin`/`Referer` header →
`AgentRequest.client_origin` → `tool_registry.execute_tool(client_origin=…)`
→ `ToolExecuteIn.client_origin` → `agent_tools.execute_tool(request_origin=…)`
→ the `_TOOL_REQUEST_ORIGIN` contextvar. The user-facing confirm route does
the same for the deferred write execution.

## 3. Chat QR card

`frontend/src/lib/components/PairingQrCard.svelte` renders the scan-to-pair
card inside the conversation whenever a confirmed action result carries a
`joidy-pair://` payload (`extractPairingPayload` in
`frontend/src/lib/utils/pairing.ts` finds `pair_url`, or rebuilds the URI
from `code` + `base`). It reuses the same `uqr` → SVG-path approach as the
Settings pairing section (`frontend/src/lib/components/SettingsMobile.svelte`)
so the payload contract stays single-sourced.

## 4. Guided-setup playbook

The agent's system prompt (`_AGENT_TOOLS_ADDENDUM` in `ai-service/main.py`)
carries the operative playbook: gather state with the read tools → explain
connectivity for *their* network (LAN zero-config, port-forward + domain via
`public_url`, Tailscale/headscale, share tunnel) → offer a pairing code →
on user approval the confirmed action renders the QR card → optionally
document the setup via `create_note`. The agent must not claim it can
configure routers/ISPs.

## 5. Connectivity options reference

What the agent may recommend, cheapest first:

| Path | When it applies | Config surface |
|------|-----------------|----------------|
| Same-WiFi LAN | Phone and server on one network; `BIND_ADDR=0.0.0.0` so ports listen beyond loopback | nothing — the request-derived `base` just works |
| Domain + port-forward / reverse proxy | Remote access wanted permanently | set `public_url` in Settings |
| Tailscale / headscale | Remote access without exposing ports | external to Joidy — set `public_url` to the tailnet address |
| Share tunnel (`share_tunnel_enabled`, `tunnel_status`) | Ephemeral https ingress — note it is scoped to the share-note surface, not the app API | Settings → Services |

The manual path (Settings → Mobile app → "Pair device") always works without
AI; the agent flow is an accelerator, never a requirement.
