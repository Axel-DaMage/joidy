# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Unit and router tests for real-time collaboration (#771):
- Yjs CRDT binary state persistence (notes.crdt_state + derived markdown)
- NoteShare CRUD and token resolution (viewer / editor / expiry)
- Yjs WebSocket connection authorization (JWT, share token, dev loopback)
- Online collaborators endpoint + graceful degradation when yjs is down
- Vault-watcher / non-collaborative update propagation to Yjs
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import jwt
from config import settings
from models.note import Note
from routers.collaboration import MAX_CRDT_STATE_B64_LENGTH
from services.auth_service import (
    ALGORITHM,
    AUDIENCE,
    ISSUER,
    TOKEN_TYPE_ACCESS,
    create_access_token,
)
from services.collab_service import (
    authorize_collab_connection,
    create_share,
    derive_collab_ws_url,
    deterministic_user_color,
    get_crdt_state,
    persist_crdt_state,
    resolve_share_token,
    serialize_share,
    set_public_url,
)
from services.note_service import create_note, update_note
from services.sanitizer import MAX_CONTENT_LENGTH


def _make_note(db_session, title: str = "Collab Note", content: str = "# Hello\n\nInitial body") -> Note:
    note, _ = create_note(
        db_session,
        title=title,
        content=content,
        tags=["collab"],
        source="joidy",
        source_path=None,
    )
    assert isinstance(note, Note)
    return note


def _seed_collab_user(db_session, *, username: str, is_active: bool = True, user_id: int | None = None):
    """Insert a ``users`` row (id optional) and return it (#2679)."""
    from models.user import User, UserRole

    user = User(
        **({"id": user_id} if user_id is not None else {}),
        username=username,
        password_hash="",
        role=UserRole.EDITOR,
        is_active=is_active,
    )
    db_session.add(user)
    db_session.commit()
    return user


class TestCrdtPersistence:
    def test_get_and_persist_crdt_state_roundtrip(self, db_session):
        note = _make_note(db_session)
        initial = get_crdt_state(db_session, note.id)
        assert initial is not None
        assert initial["crdt_state_b64"] is None
        assert initial["content"] == "# Hello\n\nInitial body"

        raw_update = b"\x01\x02\x03yjs-binary-state\x00\xff"
        b64_update = base64.b64encode(raw_update).decode("ascii")

        updated = persist_crdt_state(
            db_session,
            note.id,
            crdt_state_b64=b64_update,
            content="# Hello\n\nEdited collaboratively",
        )
        assert updated is not None
        assert updated.crdt_state == raw_update
        assert updated.content == "# Hello\n\nEdited collaboratively"

        # Reload from DB to verify durability (survives server restart)
        db_session.expire_all()
        reloaded = get_crdt_state(db_session, note.id)
        assert reloaded is not None
        assert reloaded["crdt_state_b64"] == b64_update
        assert base64.b64decode(reloaded["crdt_state_b64"]) == raw_update
        assert reloaded["content"] == "# Hello\n\nEdited collaboratively"

    def test_persist_crdt_invalid_base64_raises(self, db_session):
        note = _make_note(db_session)
        try:
            persist_crdt_state(db_session, note.id, crdt_state_b64="!!!not-base64!!!")
            raise AssertionError("Expected ValueError for invalid base64")
        except ValueError as exc:
            assert "base64" in str(exc).lower()

    def test_internal_crdt_endpoints(self, client, db_session):
        note = _make_note(db_session)
        raw = b"\x00\x01yjs-state"
        b64 = base64.b64encode(raw).decode("ascii")

        put_res = client.put(
            f"/internal/collab/notes/{note.id}/crdt",
            json={"crdt_state_b64": b64, "content": "Derived markdown"},
        )
        assert put_res.status_code == 200
        assert put_res.json()["status"] == "persisted"

        get_res = client.get(f"/internal/collab/notes/{note.id}/crdt")
        assert get_res.status_code == 200
        body = get_res.json()
        assert body["crdt_state_b64"] == b64
        assert body["content"] == "Derived markdown"

    def test_internal_crdt_oversized_state_rejected(self, client, db_session):
        """Oversized ``crdt_state_b64`` payloads are rejected at the schema (#2274)."""
        note = _make_note(db_session)
        res = client.put(
            f"/internal/collab/notes/{note.id}/crdt",
            json={"crdt_state_b64": "A" * (MAX_CRDT_STATE_B64_LENGTH + 1)},
        )
        assert res.status_code == 422

    def test_internal_crdt_boundary_state_persists(self, client, db_session):
        """A CRDT blob exactly at the cap still persists — large notes keep working."""
        note = _make_note(db_session)
        # 'A' is a valid base64 char and the cap is a multiple of 4.
        b64 = "A" * MAX_CRDT_STATE_B64_LENGTH
        res = client.put(
            f"/internal/collab/notes/{note.id}/crdt",
            json={"crdt_state_b64": b64},
        )
        assert res.status_code == 200
        assert res.json()["status"] == "persisted"

    def test_internal_crdt_oversized_content_rejected(self, client, db_session):
        note = _make_note(db_session)
        b64 = base64.b64encode(b"state").decode("ascii")
        res = client.put(
            f"/internal/collab/notes/{note.id}/crdt",
            json={"crdt_state_b64": b64, "content": "x" * (MAX_CONTENT_LENGTH + 1)},
        )
        assert res.status_code == 422

    def test_internal_crdt_boundary_content_persists(self, client, db_session):
        note = _make_note(db_session)
        b64 = base64.b64encode(b"state").decode("ascii")
        res = client.put(
            f"/internal/collab/notes/{note.id}/crdt",
            json={"crdt_state_b64": b64, "content": "x" * MAX_CONTENT_LENGTH},
        )
        assert res.status_code == 200
        assert res.json()["status"] == "persisted"

    def test_internal_authorize_oversized_fields_rejected(self, client, db_session):
        """``CollabAuthorizeIn`` fields are bounded as well (#2274)."""
        note = _make_note(db_session)
        res = client.post(
            f"/internal/collab/notes/{note.id}/authorize",
            json={"jwt_token": "t" * 8193},
        )
        assert res.status_code == 422
        res = client.post(
            f"/internal/collab/notes/{note.id}/authorize",
            json={"share_token": "s" * 257},
        )
        assert res.status_code == 422


class TestNoteSharesAndPermissions:
    def test_share_crud_endpoints(self, client, db_session):
        note = _make_note(db_session)

        # Create share
        create_res = client.post(
            f"/notes/{note.id}/shares",
            json={"role": "editor", "label": "Alice"},
        )
        assert create_res.status_code == 201
        share = create_res.json()
        assert share["role"] == "editor"
        assert share["label"] == "Alice"
        assert len(share["share_token"]) >= 24

        # List shares
        list_res = client.get(f"/notes/{note.id}/shares")
        assert list_res.status_code == 200
        assert len(list_res.json()["shares"]) == 1

        # Resolve share token publicly
        shared_res = client.get(f"/notes/shared/{share['share_token']}")
        assert shared_res.status_code == 200
        assert shared_res.json()["note"]["id"] == note.id
        assert shared_res.json()["role"] == "editor"

        # Downgrade role to viewer
        patch_res = client.patch(
            f"/notes/{note.id}/shares/{share['id']}",
            json={"role": "viewer"},
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["role"] == "viewer"

        # Revoke share
        del_res = client.delete(f"/notes/{note.id}/shares/{share['id']}")
        assert del_res.status_code == 200
        assert client.get(f"/notes/shared/{share['share_token']}").status_code == 404

    def test_expired_share_is_rejected(self, db_session):
        note = _make_note(db_session)
        past = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=1)
        share = create_share(db_session, note.id, role="editor", label="Expired", expires_at=past)
        assert share is not None
        assert resolve_share_token(db_session, share.share_token) is None

        auth = authorize_collab_connection(db_session, note.id, share_token=share.share_token)
        assert auth["allowed"] is False


class TestCollabAuthorizationAndPresence:
    def test_deterministic_user_color_is_stable(self):
        c1 = deterministic_user_color("user-42")
        c2 = deterministic_user_color("user-42")
        assert c1 == c2
        assert c1.startswith("#")

    def test_authorize_with_jwt_returns_owner(self, db_session):
        note = _make_note(db_session)  # owner: user_id=1
        token = create_access_token(user_id=1, username="axel")
        auth = authorize_collab_connection(db_session, note.id, jwt_token=token)
        assert auth["allowed"] is True
        assert auth["role"] == "owner"
        assert auth["user"]["id"] == "1"
        assert auth["user"]["name"] == "axel"
        assert auth["user"]["color"] == deterministic_user_color("1")

    def test_authorize_with_foreign_jwt_denied(self, db_session):
        """A valid JWT whose subject is not the note's owner must not get
        owner access to the collab room (#2591) — without a share token the
        connection is rejected."""
        note = _make_note(db_session)  # owner: user_id=1
        token = create_access_token(user_id=7, username="mallory")
        auth = authorize_collab_connection(db_session, note.id, jwt_token=token)
        assert auth["allowed"] is False

    def test_authorize_with_foreign_jwt_falls_through_to_share(self, db_session):
        """A non-owner JWT can still join via a valid share token (#2591)."""
        note = _make_note(db_session)
        share = create_share(db_session, note.id, role="viewer", label="Guest")
        token = create_access_token(user_id=7, username="mallory")
        auth = authorize_collab_connection(db_session, note.id, jwt_token=token, share_token=share.share_token)
        assert auth["allowed"] is True
        assert auth["role"] == "viewer"

    # --- Deactivated / deleted account enforcement (#2679) --------------------
    #
    # Same rule as get_current_user and the /ws handshake (#2587, #2674): the
    # JWT signature alone says nothing about admin actions, so authorization
    # re-checks the resolved account's users row. A deactivated account is
    # denied with "Account disabled"; a deleted one (missing row on a seeded
    # table) collapses into the generic auth failure. The empty users table
    # keeps the legacy single-user mode — covered above by
    # test_authorize_with_jwt_returns_owner (user_id=7 with no users rows).

    def test_authorize_jwt_active_seeded_user_allowed(self, db_session):
        """A seeded, still-active account keeps owner access — no regression."""
        note = _make_note(db_session)
        user = _seed_collab_user(db_session, username="collab-active")
        token = create_access_token(user_id=user.id, username=user.username, role=user.role.value)
        auth = authorize_collab_connection(db_session, note.id, jwt_token=token)
        assert auth["allowed"] is True
        assert auth["role"] == "owner"
        assert auth["user"]["id"] == str(user.id)
        assert auth["user"]["name"] == user.username

    def test_authorize_jwt_deactivated_user_denied(self, db_session):
        """A deactivated account's still-valid JWT must not keep collab access."""
        note = _make_note(db_session)
        user = _seed_collab_user(db_session, username="collab-inactive", is_active=False)
        token = create_access_token(user_id=user.id, username=user.username, role=user.role.value)
        auth = authorize_collab_connection(db_session, note.id, jwt_token=token)
        assert auth["allowed"] is False
        assert auth["reason"] == "Account disabled"

    def test_authorize_jwt_deleted_user_denied_when_table_seeded(self, db_session):
        """A token for a deleted account (missing row on a seeded users table)
        is denied like any other auth failure."""
        note = _make_note(db_session)
        user = _seed_collab_user(db_session, username="collab-ghost")
        # A second row keeps the users table non-empty so the missing row is
        # unambiguously a deletion, not the legacy unseeded mode.
        _seed_collab_user(db_session, username="collab-survivor")
        token = create_access_token(user_id=user.id, username=user.username, role=user.role.value)

        db_session.delete(user)
        db_session.commit()

        auth = authorize_collab_connection(db_session, note.id, jwt_token=token)
        assert auth["allowed"] is False
        assert auth["reason"] == "Missing or invalid authentication token"

    def test_authorize_dev_bypass_allowed_on_empty_users_table(self, db_session, monkeypatch):
        """Legacy unseeded mode: the loopback dev bypass still authorizes."""
        monkeypatch.setattr(settings, "auth_password", "")
        monkeypatch.setattr(settings, "app_env", "development")
        note = _make_note(db_session)
        auth = authorize_collab_connection(db_session, note.id, peer_host="127.0.0.1")
        assert auth["allowed"] is True
        assert auth["role"] == "owner"

    def test_authorize_dev_bypass_denied_for_deactivated_bootstrap_user(self, db_session, monkeypatch):
        """The loopback dev bypass resolves user 1 — a seeded, deactivated
        bootstrap row is still rejected, mirroring get_current_user (#2679)."""
        monkeypatch.setattr(settings, "auth_password", "")
        monkeypatch.setattr(settings, "app_env", "development")
        note = _make_note(db_session)
        _seed_collab_user(db_session, user_id=1, username="bootstrap", is_active=False)
        auth = authorize_collab_connection(db_session, note.id, peer_host="127.0.0.1")
        assert auth["allowed"] is False
        assert auth["reason"] == "Account disabled"

    def test_authorize_jwt_without_sub_claim_denied(self, db_session):
        """A verified token with no ``sub`` has no account to enforce —
        fail closed rather than silently mapping to bootstrap user 1."""
        note = _make_note(db_session)
        forged = jwt.encode(
            {
                "username": "nosub",
                "exp": datetime.now(UTC) + timedelta(hours=1),
                "iat": datetime.now(UTC),
                "iss": ISSUER,
                "aud": AUDIENCE,
                "typ": TOKEN_TYPE_ACCESS,
            },
            settings.secret_key,
            algorithm=ALGORITHM,
        )
        auth = authorize_collab_connection(db_session, note.id, jwt_token=forged)
        assert auth["allowed"] is False
        assert auth["reason"] == "Missing or invalid authentication token"

    def test_authorize_jwt_malformed_sub_denied(self, db_session):
        """A verified token whose ``sub`` is not an integer fails closed."""
        note = _make_note(db_session)
        forged = jwt.encode(
            {
                "sub": "not-a-user-id",
                "exp": datetime.now(UTC) + timedelta(hours=1),
                "iat": datetime.now(UTC),
                "iss": ISSUER,
                "aud": AUDIENCE,
                "typ": TOKEN_TYPE_ACCESS,
            },
            settings.secret_key,
            algorithm=ALGORITHM,
        )
        auth = authorize_collab_connection(db_session, note.id, jwt_token=forged)
        assert auth["allowed"] is False
        assert auth["reason"] == "Missing or invalid authentication token"

    def test_authorize_deactivated_jwt_does_not_fall_through_to_share(self, db_session):
        """Mixed credentials: a verified-but-deactivated JWT is denied before
        the share token is considered — the share path must not resurrect the
        account's collab access."""
        note = _make_note(db_session)
        share = create_share(db_session, note.id, role="editor")
        assert share is not None
        user = _seed_collab_user(db_session, username="collab-mixed-inactive", is_active=False)
        token = create_access_token(user_id=user.id, username=user.username, role=user.role.value)
        auth = authorize_collab_connection(db_session, note.id, jwt_token=token, share_token=share.share_token)
        assert auth["allowed"] is False
        assert auth["reason"] == "Account disabled"

    def test_authorize_invalid_jwt_falls_through_to_share(self, db_session):
        """An unverifiable JWT never reaches the users-row check, so a valid
        share token still authorizes as a guest (existing precedence)."""
        note = _make_note(db_session)
        share = create_share(db_session, note.id, role="editor")
        assert share is not None
        auth = authorize_collab_connection(db_session, note.id, jwt_token="not.a.jwt", share_token=share.share_token)
        assert auth["allowed"] is True
        assert auth["role"] == "editor"
        assert auth["share_id"] == share.id

    def test_authorize_with_share_token_respects_role(self, db_session):
        note = _make_note(db_session)
        viewer_share = create_share(db_session, note.id, role="viewer", label="Bob")
        assert viewer_share is not None
        auth = authorize_collab_connection(db_session, note.id, share_token=viewer_share.share_token)
        assert auth["allowed"] is True
        assert auth["role"] == "viewer"
        assert auth["user"]["name"] == "Bob"

    def test_collaborators_endpoint_graceful_fallback_when_yjs_down(self, client, db_session):
        note = _make_note(db_session)
        res = client.get(f"/notes/{note.id}/collaborators")
        assert res.status_code == 200
        body = res.json()
        assert body["note_id"] == note.id
        assert body["collaborators"] == []
        assert body["yjs_available"] is False

    def test_collaborators_endpoint_returns_active_users_from_yjs(self, client, db_session):
        note = _make_note(db_session)
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "collaborators": [
                {"id": "1", "name": "axel", "color": "#2f81f7", "role": "owner"},
                {"id": "share-2", "name": "Alice", "color": "#e05d44", "role": "editor"},
            ]
        }
        with patch("services.collab_service.httpx.get", return_value=mock_resp):
            res = client.get(f"/notes/{note.id}/collaborators")
        assert res.status_code == 200
        body = res.json()
        assert body["yjs_available"] is True
        assert body["count"] == 2
        assert body["collaborators"][1]["name"] == "Alice"


class TestPublicUrlAndCollabWs:
    """Remote-collaborator plumbing (#771): the DB-backed ``public_url``
    setting feeds absolute share links (``share_url``) and the guest-facing
    Yjs WebSocket URL (``collab_ws_url``).
    """

    def test_share_url_is_null_without_public_url(self, db_session):
        note = _make_note(db_session)
        share = create_share(db_session, note.id, role="editor")
        data = serialize_share(share, public_url=None)
        assert data["share_url"] is None

    def test_share_url_is_absolute_with_public_url(self, db_session):
        note = _make_note(db_session)
        share = create_share(db_session, note.id, role="editor")
        data = serialize_share(share, public_url="https://notes.example.com")
        assert data["share_url"] == f"https://notes.example.com/shared/{share.share_token}"

    def test_share_endpoints_emit_absolute_share_url(self, client, db_session, monkeypatch):
        monkeypatch.delenv("PUBLIC_YJS_URL", raising=False)
        note = _make_note(db_session)
        set_public_url(db_session, "https://notes.example.com")

        create_res = client.post(f"/notes/{note.id}/shares", json={"role": "editor"})
        assert create_res.status_code == 201
        share = create_res.json()
        assert share["share_url"] == f"https://notes.example.com/shared/{share['share_token']}"

        list_res = client.get(f"/notes/{note.id}/shares")
        assert list_res.json()["shares"][0]["share_url"] == share["share_url"]

    def test_derive_collab_ws_url_none_when_unconfigured(self, db_session, monkeypatch):
        monkeypatch.delenv("PUBLIC_YJS_URL", raising=False)
        assert derive_collab_ws_url(db_session) is None

    def test_derive_collab_ws_url_https_public_url_defaults_yjs_port(self, db_session, monkeypatch):
        monkeypatch.delenv("PUBLIC_YJS_URL", raising=False)
        set_public_url(db_session, "https://notes.example.com")
        assert derive_collab_ws_url(db_session) == "wss://notes.example.com:8003/yjs"

    def test_derive_collab_ws_url_http_public_url_keeps_explicit_port(self, db_session, monkeypatch):
        monkeypatch.delenv("PUBLIC_YJS_URL", raising=False)
        set_public_url(db_session, "http://192.168.1.50:3000/")
        assert derive_collab_ws_url(db_session) == "ws://192.168.1.50:3000/yjs"

    def test_derive_collab_ws_url_uses_configured_yjs_port(self, db_session, monkeypatch):
        monkeypatch.delenv("PUBLIC_YJS_URL", raising=False)
        monkeypatch.setenv("PUBLIC_YJS_PORT", "9001")
        set_public_url(db_session, "https://notes.example.com")
        assert derive_collab_ws_url(db_session) == "wss://notes.example.com:9001/yjs"

    def test_derive_collab_ws_url_prefers_public_yjs_url(self, db_session, monkeypatch):
        monkeypatch.setenv("PUBLIC_YJS_URL", "https://collab.example.com/yjs/")
        set_public_url(db_session, "https://notes.example.com")
        # Explicit override wins over the derived public_url address.
        assert derive_collab_ws_url(db_session) == "wss://collab.example.com/yjs"

    def test_shared_note_response_includes_collab_ws_url(self, client, db_session, monkeypatch):
        monkeypatch.delenv("PUBLIC_YJS_URL", raising=False)
        note = _make_note(db_session)
        share = create_share(db_session, note.id, role="editor")
        set_public_url(db_session, "https://notes.example.com")

        res = client.get(f"/notes/shared/{share.share_token}")
        assert res.status_code == 200
        assert res.json()["collab_ws_url"] == "wss://notes.example.com:8003/yjs"

    def test_shared_note_response_collab_ws_url_null_when_unconfigured(self, client, db_session, monkeypatch):
        monkeypatch.delenv("PUBLIC_YJS_URL", raising=False)
        note = _make_note(db_session)
        share = create_share(db_session, note.id, role="editor")
        res = client.get(f"/notes/shared/{share.share_token}")
        assert res.status_code == 200
        assert res.json()["collab_ws_url"] is None


class TestVaultWatcherPropagation:
    def test_update_note_from_vault_notifies_yjs(self, db_session):
        note = _make_note(db_session)
        with patch("services.collab_service.notify_yjs_external_update") as mock_notify:
            update_note(
                db_session,
                note.id,
                content="# Updated from Obsidian\n\nVault content",
                from_vault=True,
            )
            mock_notify.assert_called_once_with(note.id, "# Updated from Obsidian\n\nVault content")
