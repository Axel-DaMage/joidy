# SPDX-FileCopyrightText: 2026 Axel-DaMage
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Share-only public ingress state (#2572).

The share tunnel is a Cloudflare quick tunnel (``cloudflared tunnel --url``,
no account, ephemeral ``*.trycloudflare.com`` hostname per session) pointed at
the ``share-proxy`` nginx sidecar, which whitelists exactly the anonymous
share-note surface: the ``/shared/[token]`` page + static assets and the
``/yjs`` collab WebSocket. Nothing else is routable — no login, no app data.

The ``share-tunnel`` supervisor container parses the assigned URL out of
cloudflared's output and registers it through ``/internal/share-tunnel/*``;
this module persists that state in ``system_config``:

- ``share_tunnel_url`` — the tunnel base URL currently trusted to drive
  ``public_url`` and the guest ``collab_ws_url``.
- ``share_tunnel_registered_at`` — ISO timestamp of the last registration
  (surfaced by ``GET /share-tunnel/status``).
- ``share_tunnel_prev_public_url`` — the operator's previous ``public_url``,
  restored on unregister so enabling the tunnel never destroys a manually
  configured value.

Security boundary: the tunnel URL is NOT a credential — share tokens are.
The URL is only accepted over the internal compose network behind
``X-Internal-Secret`` and must be an https ``*.trycloudflare.com`` origin —
arbitrary redirects of share links can never be registered.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from services.collab_service import get_public_url, set_public_url
from services.env_file import read_env
from sqlalchemy.orm import Session

if TYPE_CHECKING:
    from repositories import ConfigRepository

TUNNEL_URL_KEY = "share_tunnel_url"
TUNNEL_REGISTERED_AT_KEY = "share_tunnel_registered_at"
TUNNEL_PREV_PUBLIC_URL_KEY = "share_tunnel_prev_public_url"

# Quick-tunnel hostnames are always <random>.trycloudflare.com over https.
TUNNEL_HOST_SUFFIX = ".trycloudflare.com"
TUNNEL_SCHEME = "https"


def _config_repo(db: Session) -> ConfigRepository:
    from repositories import ConfigRepository

    return ConfigRepository(db)


def get_share_tunnel_url(db: Session) -> str | None:
    """Return the registered tunnel base URL (normalized), or ``None``."""
    raw = _config_repo(db).get(TUNNEL_URL_KEY)
    if raw is None:
        return None
    cleaned = raw.strip().rstrip("/")
    return cleaned or None


def validate_tunnel_url(raw_url: str) -> str:
    """Validate and normalize a quick-tunnel URL.

    Only bare ``https://<host>.trycloudflare.com`` origins are accepted — no
    port, path, query, fragment or credentials. Anything else raises
    ``ValueError`` so a compromised or buggy supervisor can never point share
    links at an arbitrary host.
    """
    cleaned = (raw_url or "").strip().rstrip("/")
    try:
        parsed = urlparse(cleaned)
        port = parsed.port  # raises ValueError on malformed ports
    except ValueError as exc:
        raise ValueError("tunnel URL must be a valid absolute https URL") from exc
    if (
        parsed.scheme != TUNNEL_SCHEME
        or not parsed.hostname
        or not parsed.hostname.endswith(TUNNEL_HOST_SUFFIX)
        or parsed.username is not None
        or parsed.password is not None
        or port is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("tunnel URL must be an https://<name>.trycloudflare.com origin (no port, path or credentials)")
    return cleaned


def register_tunnel_url(db: Session, raw_url: str) -> dict[str, Any]:
    """Persist a newly assigned tunnel URL and point ``public_url`` at it.

    The previous ``public_url`` is stashed so ``unregister_tunnel`` can
    restore it — enabling the tunnel is a reversible operation.
    """
    url = validate_tunnel_url(raw_url)
    repo = _config_repo(db)

    previous_public = get_public_url(db)
    if previous_public != url:
        repo.set(TUNNEL_PREV_PUBLIC_URL_KEY, previous_public or "")
    repo.set(TUNNEL_URL_KEY, url)
    registered_at = datetime.now(UTC).isoformat()
    repo.set(TUNNEL_REGISTERED_AT_KEY, registered_at)
    set_public_url(db, url)
    return {"url": url, "public_url": url, "registered_at": registered_at}


def unregister_tunnel(db: Session) -> dict[str, Any]:
    """Tear down tunnel state.

    ``public_url`` is only rewritten while it still points at the tunnel —
    if the operator reconfigured it manually in the meantime, their value
    is left alone.
    """
    repo = _config_repo(db)
    tunnel_url = get_share_tunnel_url(db)
    cleared = False
    if tunnel_url is not None and get_public_url(db) == tunnel_url:
        prev = (repo.get(TUNNEL_PREV_PUBLIC_URL_KEY) or "").strip() or None
        set_public_url(db, prev)
        cleared = True
    repo.set(TUNNEL_URL_KEY, "")
    repo.set(TUNNEL_REGISTERED_AT_KEY, "")
    repo.set(TUNNEL_PREV_PUBLIC_URL_KEY, "")
    db.commit()
    return {"public_url_cleared": cleared, "public_url": get_public_url(db)}


def share_tunnel_enabled() -> bool:
    """Whether the operator opted in via ``SHARE_TUNNEL_ENABLED`` (.env)."""
    raw = (os.environ.get("SHARE_TUNNEL_ENABLED") or read_env().get("SHARE_TUNNEL_ENABLED") or "").strip()
    return raw.lower() in ("1", "true", "yes", "on")


def tunnel_status(db: Session) -> dict[str, Any]:
    """Operator-facing tunnel status for Settings / CLI."""
    repo = _config_repo(db)
    url = get_share_tunnel_url(db)
    registered_at = (repo.get(TUNNEL_REGISTERED_AT_KEY) or "").strip() or None
    public_url = get_public_url(db)
    return {
        "enabled": share_tunnel_enabled(),
        "url": url,
        "registered_at": registered_at,
        "public_url": public_url,
        # The tunnel owns the public URL only while both agree — a manual
        # public_url override takes precedence and detaches the status.
        "active": url is not None and public_url == url,
    }
