# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Real-time collaboration service (#771): CRDT state persistence, note shares,
Yjs connection authorization, and vault-watcher propagation.
"""

from __future__ import annotations

import base64
import binascii
import logging
import os
import re
import secrets
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import httpx
import yaml
from config import settings
from models.note import Note, NoteShare
from services.auth_service import (
    _effective_auth_password,
    _enforce_active_user,
    _is_loopback,
    verify_token,
)
from services.env_file import get_effective_secret, read_env
from services.exceptions import AuthenticationError, ForbiddenError
from services.response_cache import invalidate_cache_groups
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

VALID_SHARE_ROLES = ("viewer", "editor")

# Accessible, high-contrast collaborator cursor/avatar colors.
# Matches frontend/src/lib/utils/collab.ts so server-assigned and client-assigned
# colors are identical for the same user_id.
COLLAB_COLORS: tuple[str, ...] = (
    "#e05d44",
    "#2f81f7",
    "#2da44e",
    "#9a6700",
    "#8250df",
    "#bf3989",
    "#0969da",
    "#1f883d",
    "#d29922",
    "#cf222e",
)

# Short timeout for internal API <-> Yjs HTTP calls: collaboration presence and
# external-update notifications are best-effort and must never stall note writes.
_YJS_HTTP_TIMEOUT_SECONDS = 2.0


def deterministic_user_color(user_id: str) -> str:
    """Return a deterministic hex color for a collaborator ID (32-bit FNV-1a)."""
    h = 2166136261
    for ch in user_id:
        h ^= ord(ch)
        h = (h * 16777619) & 0xFFFFFFFF
    return COLLAB_COLORS[h % len(COLLAB_COLORS)]


def effective_internal_secret() -> str:
    """Return the active INTERNAL_SECRET for internal service-to-service auth."""
    return get_effective_secret("INTERNAL_SECRET", settings.internal_secret)


def _yjs_headers() -> dict[str, str]:
    headers: dict[str, str] = {}
    secret = effective_internal_secret()
    if secret:
        headers["X-Internal-Secret"] = secret
    return headers


def _is_share_expired(share: NoteShare) -> bool:
    if share.expires_at is None:
        return False
    exp = share.expires_at
    now = datetime.now(UTC)
    if exp.tzinfo is None:
        return exp < now.replace(tzinfo=None)
    return exp < now


# ── Public URL / remote share links (#771) ──────────────────────────────────
#
# ``public_url`` is stored in ``system_config`` (DB, not .env) so it can be
# changed from Settings without restarting containers. It is the externally
# reachable base URL of the Joidy frontend (e.g. ``https://notes.example.com``)
# and drives two guest-facing values:
#   * ``share_url`` — the absolute share link copied from the share modal.
#   * ``collab_ws_url`` — the WebSocket base URL handed to share-link guests so
#     their browser can reach the owner's Yjs server.
PUBLIC_URL_CONFIG_KEY = "public_url"
DEFAULT_YJS_PORT = 8003


def get_public_url(db: Session) -> str | None:
    """Return the configured public base URL (normalized), or ``None``."""
    from repositories import ConfigRepository

    raw = ConfigRepository(db).get(PUBLIC_URL_CONFIG_KEY)
    if raw is None:
        return None
    cleaned = raw.strip().rstrip("/")
    return cleaned or None


def set_public_url(db: Session, raw_value: str | None) -> None:
    """Validate and persist (or clear) the ``public_url`` system_config value.

    Only absolute ``http(s)`` URLs with a hostname and no credentials are
    accepted — anything else is rejected with ``ValueError`` so a typo can
    never produce share links that send guests nowhere.
    """
    from repositories import ConfigRepository

    cleaned = (raw_value or "").strip().rstrip("/")
    if cleaned:
        try:
            parsed = urlparse(cleaned)
            port = parsed.port  # raises ValueError on malformed ports
        except ValueError as exc:
            raise ValueError("public_url must be a valid absolute http(s) URL") from exc
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("public_url must be an absolute http(s) URL, e.g. https://notes.example.com")
        if port is not None and not 1 <= port <= 65535:
            raise ValueError("public_url port must be between 1 and 65535")
    ConfigRepository(db).set(PUBLIC_URL_CONFIG_KEY, cleaned)
    db.commit()


def _normalize_yjs_ws_url(url: str) -> str | None:
    """Normalize a PUBLIC_YJS_URL-style value to ``ws(s)://host[:port][/path]``.

    Mirrors the ``publicYjsUrl`` branch of the frontend
    ``resolveYjsWsUrl`` (``frontend/src/lib/utils/collab.ts``): http→ws,
    https/wss→wss, existing path kept (``/yjs`` when absent).
    """
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return None
    if not parsed.hostname:
        return None
    ws_scheme = "wss" if parsed.scheme in ("https", "wss") else "ws"
    path = parsed.path.rstrip("/") or "/yjs"
    return f"{ws_scheme}://{parsed.netloc}{path}"


def _public_yjs_port() -> int:
    """Published Yjs port on the host (``PUBLIC_YJS_PORT``/``YJS_PORT``, 8003).

    ``PUBLIC_YJS_PORT`` is the frontend-container env; ``YJS_PORT`` is the
    .env key compose maps it from — the API sees the file, not the derived
    frontend env, so both are consulted.
    """
    raw = (
        os.environ.get("PUBLIC_YJS_PORT") or read_env().get("PUBLIC_YJS_PORT") or read_env().get("YJS_PORT") or ""
    ).strip()
    try:
        port = int(raw)
    except ValueError:
        return DEFAULT_YJS_PORT
    return port if 1 <= port <= 65535 else DEFAULT_YJS_PORT


def derive_collab_ws_url(db: Session) -> str | None:
    """Best guest-facing Yjs WebSocket base URL for shared-note viewers.

    Precedence:
    1. ``PUBLIC_YJS_URL`` (container env or .env) — explicit split-host /
       collab-domain override, normalized like the frontend resolver.
    2. ``public_url`` setting — ``ws(s)://<public_url host>[:port]/yjs``.
       An explicit port in ``public_url`` is kept; otherwise the published
       Yjs port (default 8003) is appended. When ``public_url`` is the
       registered share-tunnel URL (#2572) the WS stays same-origin on 443 —
       the ingress path-routes ``/yjs`` to the yjs container.
    3. ``None`` — the guest's browser falls back to its own hostname:8003.
    """
    explicit = (os.environ.get("PUBLIC_YJS_URL") or read_env().get("PUBLIC_YJS_URL") or "").strip()
    if explicit:
        return _normalize_yjs_ws_url(explicit)

    public_url = get_public_url(db)
    if public_url is None:
        return None
    try:
        parsed = urlparse(public_url)
        explicit_port = parsed.port  # raises ValueError on malformed ports
    except ValueError:
        return None
    if not parsed.hostname:
        return None
    # Share tunnel (#2572): when ``public_url`` is the registered ephemeral
    # tunnel URL, the share-proxy ingress path-routes ``/yjs`` to the yjs
    # container on the same origin (port 443) — appending the published YJS
    # port would produce an unreachable ws(s)://<tunnel>:8003 address.
    from services.share_tunnel import get_share_tunnel_url

    if get_share_tunnel_url(db) == public_url:
        return f"{'wss' if parsed.scheme == 'https' else 'ws'}://{parsed.netloc}/yjs"
    ws_scheme = "wss" if parsed.scheme == "https" else "ws"
    host = parsed.netloc if explicit_port is not None else f"{parsed.netloc}:{_public_yjs_port()}"
    return f"{ws_scheme}://{host}/yjs"


def serialize_share(share: NoteShare, *, public_url: str | None = None) -> dict[str, Any]:
    return {
        "id": share.id,
        "note_id": share.note_id,
        "share_token": share.share_token,
        "role": share.role,
        "label": share.label,
        "created_at": share.created_at.isoformat() if share.created_at else None,
        "expires_at": share.expires_at.isoformat() if share.expires_at else None,
        "expired": _is_share_expired(share),
        # Absolute link for remote collaborators; ``None`` when no public_url
        # is configured — the share modal falls back to window.location.origin.
        "share_url": f"{public_url}/shared/{share.share_token}" if public_url else None,
    }


def list_shares(db: Session, note_id: int, user_id: int = 1) -> list[NoteShare] | None:
    note = db.query(Note).filter(Note.id == note_id, Note.user_id == user_id).first()
    if note is None:
        return None
    return db.query(NoteShare).filter(NoteShare.note_id == note_id).order_by(NoteShare.created_at.desc()).all()


def create_share(
    db: Session,
    note_id: int,
    *,
    role: str = "viewer",
    label: str | None = None,
    expires_at: datetime | None = None,
    user_id: int = 1,
) -> NoteShare | None:
    note = db.query(Note).filter(Note.id == note_id, Note.user_id == user_id).first()
    if note is None:
        return None
    clean_role = role.lower().strip()
    if clean_role not in VALID_SHARE_ROLES:
        raise ValueError(f"role must be one of {VALID_SHARE_ROLES}")
    clean_label = label.strip()[:200] if label and label.strip() else None
    token = secrets.token_urlsafe(32)[:48]
    share = NoteShare(
        note_id=note_id,
        user_id=note.user_id,
        share_token=token,
        role=clean_role,
        label=clean_label,
        expires_at=expires_at,
    )
    db.add(share)
    db.commit()
    db.refresh(share)
    return share


def update_share(
    db: Session,
    note_id: int,
    share_id: int,
    *,
    role: str | None = None,
    label: str | None = None,
    expires_at: datetime | None = None,
    clear_expires_at: bool = False,
    user_id: int = 1,
) -> NoteShare | None:
    share = (
        db.query(NoteShare)
        .filter(NoteShare.id == share_id, NoteShare.note_id == note_id, NoteShare.user_id == user_id)
        .first()
    )
    if share is None:
        return None
    if role is not None:
        clean_role = role.lower().strip()
        if clean_role not in VALID_SHARE_ROLES:
            raise ValueError(f"role must be one of {VALID_SHARE_ROLES}")
        share.role = clean_role
    if label is not None:
        share.label = label.strip()[:200] if label.strip() else None
    if clear_expires_at:
        share.expires_at = None
    elif expires_at is not None:
        share.expires_at = expires_at
    db.commit()
    db.refresh(share)
    notify_yjs_share_changed(
        note_id,
        share.id,
        action="updated",
        role=share.role,
        expires_at=share.expires_at.isoformat() if share.expires_at else None,
    )
    return share


def delete_share(db: Session, note_id: int, share_id: int, user_id: int = 1) -> bool:
    share = (
        db.query(NoteShare)
        .filter(NoteShare.id == share_id, NoteShare.note_id == note_id, NoteShare.user_id == user_id)
        .first()
    )
    if share is None:
        return False
    db.delete(share)
    db.commit()
    notify_yjs_share_changed(note_id, share_id, action="revoked")
    return True


def resolve_share_token(db: Session, share_token: str) -> tuple[NoteShare, Note] | None:
    """Resolve an active, non-expired share token to its (NoteShare, Note)."""
    if not share_token or not share_token.strip():
        return None
    share = db.query(NoteShare).filter(NoteShare.share_token == share_token.strip()).first()
    if share is None or _is_share_expired(share):
        return None
    note = db.query(Note).filter(Note.id == share.note_id).first()
    if note is None:
        return None
    return share, note


def _collab_user_denial(db: Session, user_id: int) -> dict[str, Any] | None:
    """Apply the #2587 users-row check to a resolved collab ``user_id`` (#2679).

    Returns ``None`` when the account may connect, else the denial dict the
    authorizer hands to the Yjs sidecar. Reason strings mirror the ``/ws``
    handshake (#2674): a deactivated account is identifiable
    (``"Account disabled"``) while a deleted one collapses into the generic
    auth failure so account existence is not leaked. An empty users table
    keeps the legacy single-user mode untouched — ``_enforce_active_user``
    returns without raising there.
    """
    try:
        _enforce_active_user(db, user_id)
    except ForbiddenError:
        return {"allowed": False, "reason": "Account disabled"}
    except AuthenticationError:
        return {"allowed": False, "reason": "Missing or invalid authentication token"}
    return None


def authorize_collab_connection(
    db: Session,
    note_id: int,
    *,
    jwt_token: str | None = None,
    share_token: str | None = None,
    peer_host: str | None = None,
    display_name: str | None = None,
) -> dict[str, Any]:
    """Authorize a Yjs WebSocket connection for ``note_id``.

    Precedence:
    1. Valid Joidy user JWT **of the note's owner** → ``owner`` role
       (full read/write). A valid JWT from a *different* user grants no
       owner access — tenancy boundary (#2591) — and falls through to the
       share-token check so a shared-with-them link still works. The JWT
       signature alone says nothing about admin actions either, so the
       resolved ``sub`` is re-checked against the users row like
       ``get_current_user`` — a deactivated or deleted account is denied
       before token expiry (#2679).
    2. Valid, unexpired ``share_token`` for ``note_id`` → ``editor`` or ``viewer``.
    3. Development loopback bypass when ``AUTH_PASSWORD`` is unset → ``owner``.
    """
    note = db.query(Note).filter(Note.id == note_id).first()
    if note is None:
        return {"allowed": False, "reason": "Note not found"}

    # 1. Valid JWT token — owner role only when the token subject is the
    # note's owner; a stranger's valid JWT must not unlock the room.
    if jwt_token:
        payload = verify_token(jwt_token)
        if payload:
            # A verified token without a ``sub`` claim — or with one that is
            # not an integer — has no account to enforce against: fail closed
            # instead of silently mapping onto the legacy bootstrap user 1.
            sub = payload.get("sub")
            if sub is None:
                return {"allowed": False, "reason": "Missing or invalid authentication token"}
            try:
                user_pk = int(str(sub))
            except (TypeError, ValueError):
                return {"allowed": False, "reason": "Missing or invalid authentication token"}
            # A deactivated or deleted account is denied before any role
            # check (#2679) — including before the share-token fallback
            # below, so a killed account cannot keep collab access through a
            # previously shared link either.
            denial = _collab_user_denial(db, user_pk)
            if denial is not None:
                return denial
            # Owner role only when the token subject is the note's owner —
            # tenancy boundary (#2591). A valid JWT from a different user
            # falls through to the share-token check below so a link shared
            # with them still works.
            if user_pk == note.user_id:
                user_id = str(sub)
                username = (display_name or "").strip() or str(payload.get("username", "user"))
                return {
                    "allowed": True,
                    "role": "owner",
                    "user": {
                        "id": user_id,
                        "name": username,
                        "color": deterministic_user_color(user_id),
                    },
                }

    # 2. Share token scoped to this note
    if share_token:
        share = (
            db.query(NoteShare)
            .filter(NoteShare.share_token == share_token.strip(), NoteShare.note_id == note_id)
            .first()
        )
        if share is not None and not _is_share_expired(share):
            collab_id = f"share-{share.id}"
            name = (display_name or "").strip() or share.label or f"Guest ({share.role})"
            return {
                "allowed": True,
                "role": share.role,
                "share_id": share.id,
                "expires_at": share.expires_at.isoformat() if share.expires_at else None,
                "user": {
                    "id": collab_id,
                    "name": name,
                    "color": deterministic_user_color(collab_id),
                },
            }
        return {"allowed": False, "reason": "Invalid or expired share token"}

    # 3. Dev-mode loopback bypass when AUTH_PASSWORD is not configured —
    # owner access only for the bootstrap owner's notes (single-user dev). Not
    # offered under "desktop" (#2315): this path is only reached by the yjs
    # sidecar, which the bundled runtime does not ship — failing closed is
    # strictly better than a fallback nothing legitimate can use.
    auth_configured = bool(_effective_auth_password())
    if (
        not auth_configured
        and settings.app_env not in ("production", "desktop")
        and _is_loopback(peer_host)
        and note.user_id == 1
    ):
        # The bypass resolves the same legacy user-1 row as get_current_user
        # (#1282), is scoped to the bootstrap owner's notes (#2591), and is
        # subject to the same users-row check (#2679): a seeded, deactivated
        # bootstrap account is still rejected while the empty-table legacy
        # mode passes through.
        denial = _collab_user_denial(db, 1)
        if denial is not None:
            return denial
        dev_name = (display_name or "").strip() or "dev"
        dev_id = f"dev-{dev_name}"
        return {
            "allowed": True,
            "role": "owner",
            "user": {
                "id": dev_id,
                "name": dev_name,
                "color": deterministic_user_color(dev_id),
            },
        }

    return {"allowed": False, "reason": "Missing or invalid authentication token"}


_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)


def _split_yaml_frontmatter(text: str) -> tuple[str, str]:
    """Split leading YAML frontmatter from a Markdown note body.

    Only treats a leading ``--- ... ---`` block as YAML frontmatter when its
    body parses as a YAML mapping (or empty block), so Markdown horizontal rules
    surrounding plain prose are left untouched (#771).
    """
    if not text:
        return "", ""
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return "", text
    try:
        parsed = yaml.safe_load(match.group(1))
    except (yaml.YAMLError, ValueError):
        return "", text
    if parsed is not None and not isinstance(parsed, dict):
        return "", text
    return match.group(0), text[match.end() :]


def get_crdt_state(db: Session, note_id: int) -> dict[str, Any] | None:
    """Load persisted binary Yjs CRDT state and markdown body for a note."""
    note = db.query(Note).filter(Note.id == note_id).first()
    if note is None:
        return None
    crdt_b64 = base64.b64encode(note.crdt_state).decode("ascii") if note.crdt_state else None
    _, body = _split_yaml_frontmatter(note.content or "")
    return {
        "note_id": note.id,
        "title": note.title,
        "content": body,
        "crdt_state_b64": crdt_b64,
        "updated_at": note.updated_at.isoformat() if note.updated_at else None,
    }


def persist_crdt_state(
    db: Session,
    note_id: int,
    *,
    crdt_state_b64: str,
    content: str | None = None,
) -> Note | None:
    """Persist Yjs binary CRDT state and derived Markdown to ``notes``.

    Called by the Yjs server on debounced document updates (2s) and on room
    teardown. Does NOT call back into Yjs (avoids echo loops).
    """
    note = db.query(Note).filter(Note.id == note_id).first()
    if note is None:
        return None

    try:
        raw_state = base64.b64decode(crdt_state_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Invalid base64 crdt_state_b64") from exc

    note.crdt_state = raw_state

    if content is not None:
        from services.gamification_engine import process_event
        from services.note_service import sanitize_content, sync_goals_from_note, sync_note_links, write_to_vault
        from services.sync_service import update_local_mtime

        old_content = note.content or ""
        existing_fm, _ = _split_yaml_frontmatter(old_content)
        clean_body = sanitize_content(content)
        if existing_fm:
            sep = "" if (not clean_body or existing_fm.endswith("\n")) else "\n"
            full_content = f"{existing_fm}{sep}{clean_body}"
        else:
            full_content = clean_body
        note.content = full_content
        process_event(
            db,
            "note_edited",
            {"note_id": note.id, "delta_chars": abs(len(full_content) - len(old_content))},
            user_id=note.user_id,
        )
        sync_note_links(db, note.id, full_content, note.user_id)
        sync_goals_from_note(db, note.id, full_content)
        db.commit()
        db.refresh(note)
        write_to_vault(note)
        update_local_mtime(db, note.id, user_id=note.user_id)
        db.commit()
    else:
        db.commit()
        db.refresh(note)

    invalidate_cache_groups("notes")

    try:
        from routers.websocket import broadcast_note_updated

        broadcast_note_updated(note.id, note.title, user_id=note.user_id)
    except Exception as exc:
        logger.debug("Best-effort realtime broadcast failed for note %s: %s", note.id, exc)

    return note


def notify_yjs_external_update(note_id: int, content: str) -> bool:
    """Push a non-collaborative note update (vault watcher / REST) to Yjs.

    Best-effort: if the Yjs server is unreachable, logs at debug level and
    returns False so regular note writes never fail.
    """
    yjs_url = (settings.yjs_url or "").rstrip("/")
    if not yjs_url:
        return False
    try:
        _, body = _split_yaml_frontmatter(content)
        resp = httpx.post(
            f"{yjs_url}/internal/notes/{note_id}/external-update",
            json={"content": body},
            headers=_yjs_headers(),
            timeout=_YJS_HTTP_TIMEOUT_SECONDS,
        )
        return resp.status_code < 400
    except Exception as exc:
        logger.debug("Yjs external-update notification skipped for note %s: %s", note_id, exc)
        return False


def notify_yjs_share_changed(
    note_id: int,
    share_id: int,
    *,
    action: str,
    role: str | None = None,
    expires_at: str | None = None,
) -> bool:
    """Notify Yjs immediately when a share is revoked or its role/expiry changes."""
    yjs_url = (settings.yjs_url or "").rstrip("/")
    if not yjs_url:
        return False
    try:
        resp = httpx.post(
            f"{yjs_url}/internal/notes/{note_id}/share-event",
            json={"share_id": share_id, "action": action, "role": role, "expires_at": expires_at},
            headers=_yjs_headers(),
            timeout=_YJS_HTTP_TIMEOUT_SECONDS,
        )
        return resp.status_code < 400
    except Exception as exc:
        logger.debug("Yjs share-event notification skipped for note %s: %s", note_id, exc)
        return False


def fetch_yjs_collaborators(note_id: int) -> tuple[list[dict[str, Any]], bool]:
    """Query the Yjs server for active collaborators in ``note_id``'s room.

    Returns ``(collaborators, yjs_available)``. Degrades gracefully to
    ``([], False)`` when the Yjs service is down.
    """
    yjs_url = (settings.yjs_url or "").rstrip("/")
    if not yjs_url:
        return [], False
    try:
        resp = httpx.get(
            f"{yjs_url}/internal/notes/{note_id}/collaborators",
            headers=_yjs_headers(),
            timeout=_YJS_HTTP_TIMEOUT_SECONDS,
        )
        if resp.status_code >= 400:
            return [], False
        data = resp.json()
        collaborators = data.get("collaborators", [])
        if not isinstance(collaborators, list):
            return [], True
        return collaborators, True
    except Exception as exc:
        logger.debug("Yjs collaborator query failed for note %s: %s", note_id, exc)
        return [], False
