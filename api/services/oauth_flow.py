"""Shared OAuth browser-flow helpers for the integration routers (#1530).

The Google, Strava and Spotify ``GET /callback`` endpoints ran the same
~40-line flow copy-pasted: guard ``error``/``code``, verify the signed CSRF
``state``, exchange the code (mapping its two failure modes), persist the
tokens and answer the self-closing popup page — Strava and Spotify even
imported the Google router's *private* ``_callback_page``. This module is the
single implementation; each router supplies only its provider key, display
label, code-exchange callable and token-persistence callable.

It also hosts ``resolve_access_token`` — the header-override → stored-token →
401 resolution shared by the five integration routers (Google, Gmail and
Contacts via ``google_token_service``; Strava and Spotify via
``integration_token_service``). Only Spotify still accepts a header
override (its manual-token feature); the other providers resolve the
stored token exclusively.
"""

import asyncio
import html as html_module
import json
import re
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from fastapi.responses import HTMLResponse
from services import oauth_state
from services.exceptions import AuthenticationError
from sqlalchemy.orm import Session

# The provider's code-exchange call: code → normalized token payload.
TokenExchange = Callable[[str], Awaitable[dict[str, Any]]]
# Persist the exchanged tokens for a provider: the DB write plus any
# best-effort provider call (e.g. Spotify's post-connect profile fetch).
TokenPersist = Callable[[Session, dict[str, Any]], Awaitable[None]]
# Resolve the stored, auto-refreshed access token for a provider.
StoredTokenResolver = Callable[[Session], Awaitable[str | None]]
# Extra gate on the stored-token path (e.g. Gmail/Contacts capability
# checks); raises an HTTP-mapped error when the stored grant is under-scoped.
CapabilityCheck = Callable[[Session], None]


def callback_page(ok: bool, message: str, status_code: int = 200, provider: str | None = None) -> HTMLResponse:
    """Minimal self-closing page for the popup opened by the settings panel.

    Before attempting ``window.close()`` the page ``postMessage``s a benign
    ``{type: "joidy-oauth", ok, provider?, message?}`` result to
    ``window.opener`` so the settings panel refreshes its status instantly
    instead of waiting for the next poll tick. The payload never carries
    tokens or provider details. ``window.close()`` fires promptly; browsers
    that block scripted closes keep the visible "Puedes cerrar esta ventana"
    fallback text.
    """
    icon = "OK" if ok else "ERROR"
    color = "#2e9e4f" if ok else "#c0392b"
    # Standard-library escaping (incl. quotes) for the text-node interpolation.
    safe = html_module.escape(message or "", quote=True)
    payload: dict[str, Any] = {"type": "joidy-oauth", "ok": ok}
    if provider:
        payload["provider"] = provider
    if message:
        payload["message"] = message
    # JSON-encode for the <script> context; "<\/" escapes keep a stray
    # "</script>" in a message from terminating the block early.
    payload_js = json.dumps(payload).replace("</", "<\\/")
    page = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Joidy</title></head>
<body style="font-family:system-ui;display:flex;align-items:center;justify-content:center;height:100vh;margin:0">
<div style="text-align:center">
<p style="font-size:15px;color:{color};font-weight:600">{icon} — {safe}</p>
<p style="font-size:12px;color:#777">Puedes cerrar esta ventana.</p>
</div>
<script>
(function () {{
  try {{
    var payload = {payload_js};
    if (window.opener && !window.opener.closed) {{
      var target = '*';
      try {{
        if (document.referrer) {{ target = new URL(document.referrer).origin; }}
      }} catch (e) {{}}
      try {{ window.opener.postMessage(payload, target); }} catch (e) {{}}
      // OAuth callbacks arrive via a redirect from the provider's consent
      // page, so document.referrer is the provider's origin — never the
      // opener's — and the strict postMessage above is silently dropped.
      // The payload is benign (no secrets), so a second send with '*' is
      // what actually wakes the settings panel.
      if (target !== '*') {{
        try {{ window.opener.postMessage(payload, '*'); }} catch (e) {{}}
      }}
    }}
  }} catch (e) {{}}
  setTimeout(function () {{ window.close(); }}, 700);
}})();
</script>
</body></html>"""
    return HTMLResponse(content=page, status_code=status_code)


async def run_callback(
    *,
    provider: str,
    provider_label: str,
    code: str,
    error: str,
    state: str,
    db: Session,
    exchange: TokenExchange,
    persist: TokenPersist,
) -> HTMLResponse:
    """Shared body of the public ``GET /callback`` endpoints.

    ``provider`` is the key the CSRF ``state`` was signed for;
    ``provider_label`` is the human name interpolated into the user-facing
    (Spanish) messages — every string is preserved verbatim from the
    per-router copies this replaces. Provider/HTTP details never reach the
    browser (CodeQL py/stack-trace-exposure).
    """
    if error:
        return callback_page(ok=False, message=f"Error de autorización con {provider_label}", provider=provider)
    if not code:
        return callback_page(ok=False, message="Falta el código de autorización", provider=provider)
    # CSRF gate (#1280/#1328): the state must be one this instance signed in
    # /auth. Verified before any token exchange so a forged callback cannot
    # bind an attacker's account here.
    if not oauth_state.verify_state(state, provider):
        return callback_page(ok=False, message="Estado OAuth inválido o expirado", status_code=403, provider=provider)

    try:
        tokens = await exchange(code)
    except httpx.HTTPStatusError:
        # No surface raw provider/HTTP details to the browser (CodeQL py/stack-trace-exposure)
        return callback_page(ok=False, message=f"Intercambio de token con {provider_label} falló", provider=provider)
    except RuntimeError:
        return callback_page(ok=False, message=f"{provider_label} OAuth no está configurado", provider=provider)

    await persist(db, tokens)
    return callback_page(ok=True, message=f"{provider_label} conectado", provider=provider)


def derive_redirect_uri(base_url: str, path: str) -> str:
    """Build ``{base_url}{path}`` for an OAuth ``redirect_uri`` fallback.

    Used when no explicit ``*_redirect_uri`` is configured (public-client
    mode): the URI must match what Google actually redirected to, so callers
    pass ``str(request.base_url)``. ``localhost`` is normalized to the
    ``127.0.0.1`` IP literal — Google installed-app (loopback) redirect URIs
    require an IP-literal host (#2235).
    """
    base = base_url.rstrip("/")
    base = re.sub(r"^(https?://)localhost(?=[:/]|$)", r"\g<1>127.0.0.1", base)
    return f"{base}{path}"


async def resolve_access_token(
    db: Session,
    *,
    get_stored: StoredTokenResolver,
    not_connected_detail: str,
    header_token: str | None = None,
    check_capability: CapabilityCheck | None = None,
) -> str:
    """Resolve the effective access token: header override → stored → 401.

    An explicit ``X-*-Token`` header wins when supplied (the Spotify
    manual-token feature is the remaining consumer). Otherwise the stored
    token is used (``get_stored`` refreshes transparently); a missing or
    failed one maps to 401 with the provider's own ``not_connected_detail``.
    ``check_capability`` — e.g. a Gmail/Contacts scope gate — runs only on
    the stored-token path, exactly like the per-router copies this replaces.
    """
    if header_token:
        return header_token
    token = await get_stored(db)
    if not token:
        raise AuthenticationError(detail=not_connected_detail)
    if check_capability is not None:
        # Sync DB work (e.g. a scope lookup) must not block the event loop.
        await asyncio.to_thread(check_capability, db)
    return token
