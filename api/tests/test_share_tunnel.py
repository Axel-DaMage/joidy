# SPDX-FileCopyrightText: 2026 Axel-DaMage
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for the share tunnel (#2572): ephemeral *.trycloudflare.com URL
registration, public_url auto-config, same-origin collab_ws_url derivation,
unregister/restore semantics, internal-secret enforcement and the operator
status endpoint.
"""

from __future__ import annotations

import pytest
from models.note import Note
from services.collab_service import (
    derive_collab_ws_url,
    get_public_url,
    set_public_url,
)
from services.note_service import create_note
from services.share_tunnel import (
    get_share_tunnel_url,
    register_tunnel_url,
    set_tunnel_enabled,
    share_tunnel_enabled,
    tunnel_status,
    unregister_tunnel,
    validate_tunnel_url,
)

TUNNEL_URL = "https://frost-pine-river-42.trycloudflare.com"
TUNNEL_URL_2 = "https://amber-moss-cloud-77.trycloudflare.com"


def _make_note(db_session, title: str = "Shared note") -> Note:
    note, _ = create_note(
        db_session,
        title=title,
        content="# Hello\n\nShared body",
        tags=[],
        source="joidy",
        source_path=None,
    )
    assert isinstance(note, Note)
    return note


class TestValidateTunnelUrl:
    def test_accepts_bare_trycloudflare_origin(self):
        assert validate_tunnel_url(TUNNEL_URL) == TUNNEL_URL
        assert validate_tunnel_url(TUNNEL_URL + "/") == TUNNEL_URL

    @pytest.mark.parametrize(
        "bad",
        [
            "",
            "not-a-url",
            "http://frost.trycloudflare.com",  # https only
            "https://evil.example.com",  # not a quick-tunnel host
            "https://trycloudflare.com.evil.com",  # suffix spoof
            "https://frost.trycloudflare.com:8443",  # no explicit port
            "https://frost.trycloudflare.com/path",  # no path
            "https://frost.trycloudflare.com/?q=1",  # no query
            "https://user:pw@frost.trycloudflare.com",  # no credentials
        ],
    )
    def test_rejects_non_tunnel_urls(self, bad):
        with pytest.raises(ValueError):
            validate_tunnel_url(bad)


class TestRegisterUnregister:
    def test_register_sets_public_url_and_tunnel_state(self, db_session):
        result = register_tunnel_url(db_session, TUNNEL_URL)
        assert result["url"] == TUNNEL_URL
        assert get_public_url(db_session) == TUNNEL_URL
        assert get_share_tunnel_url(db_session) == TUNNEL_URL
        assert result["registered_at"]

    def test_reregister_replaces_url(self, db_session):
        register_tunnel_url(db_session, TUNNEL_URL)
        register_tunnel_url(db_session, TUNNEL_URL_2)
        assert get_public_url(db_session) == TUNNEL_URL_2
        assert get_share_tunnel_url(db_session) == TUNNEL_URL_2

    def test_unregister_restores_previous_public_url(self, db_session):
        set_public_url(db_session, "https://notes.example.com")
        register_tunnel_url(db_session, TUNNEL_URL)
        unregister_tunnel(db_session)
        assert get_public_url(db_session) == "https://notes.example.com"
        assert get_share_tunnel_url(db_session) is None

    def test_unregister_clears_public_url_when_none_before(self, db_session):
        register_tunnel_url(db_session, TUNNEL_URL)
        unregister_tunnel(db_session)
        assert get_public_url(db_session) is None

    def test_unregister_keeps_manually_overridden_public_url(self, db_session):
        register_tunnel_url(db_session, TUNNEL_URL)
        # Operator re-pointed public_url while the tunnel was running.
        set_public_url(db_session, "https://notes.example.com")
        unregister_tunnel(db_session)
        assert get_public_url(db_session) == "https://notes.example.com"


class TestCollabWsUrlDerivation:
    def test_tunnel_url_derives_same_origin_wss(self, db_session, monkeypatch):
        monkeypatch.delenv("PUBLIC_YJS_URL", raising=False)
        register_tunnel_url(db_session, TUNNEL_URL)
        assert derive_collab_ws_url(db_session) == "wss://frost-pine-river-42.trycloudflare.com/yjs"

    def test_non_tunnel_public_url_keeps_yjs_port(self, db_session, monkeypatch):
        monkeypatch.delenv("PUBLIC_YJS_URL", raising=False)
        set_public_url(db_session, "https://notes.example.com")
        assert derive_collab_ws_url(db_session) == "wss://notes.example.com:8003/yjs"

    def test_public_yjs_url_still_wins_over_tunnel(self, db_session, monkeypatch):
        monkeypatch.setenv("PUBLIC_YJS_URL", "wss://collab.example.com")
        register_tunnel_url(db_session, TUNNEL_URL)
        assert derive_collab_ws_url(db_session) == "wss://collab.example.com/yjs"

    def test_share_url_uses_tunnel_url(self, db_session):
        from services.collab_service import create_share, serialize_share

        note = _make_note(db_session)
        register_tunnel_url(db_session, TUNNEL_URL)
        share = create_share(db_session, note.id, role="editor")
        assert share is not None
        data = serialize_share(share, public_url=get_public_url(db_session))
        assert data["share_url"] == f"{TUNNEL_URL}/shared/{share.share_token}"


class TestTunnelStatus:
    def test_status_disabled_by_default(self, db_session):
        status = tunnel_status(db_session)
        assert status["enabled"] is False
        assert status["url"] is None
        assert status["active"] is False
        assert status["runtime"] == "stopped"

    def test_status_active_after_register(self, db_session):
        register_tunnel_url(db_session, TUNNEL_URL)
        status = tunnel_status(db_session)
        assert status["url"] == TUNNEL_URL
        assert status["public_url"] == TUNNEL_URL
        assert status["active"] is True
        assert status["registered_at"]


class TestRuntimeFlag:
    """DB-backed on/off flag (#2641): toggled at runtime, off by default."""

    @pytest.fixture(autouse=True)
    def _no_legacy_env(self, monkeypatch):
        """Keep the deprecated env seed out of the way unless a test sets it."""
        monkeypatch.delenv("SHARE_TUNNEL_ENABLED", raising=False)
        monkeypatch.setattr("services.share_tunnel.read_env", lambda: {})

    def test_disabled_by_default(self, db_session):
        assert share_tunnel_enabled(db_session) is False

    def test_enable_disable_roundtrip(self, db_session):
        set_tunnel_enabled(db_session, True)
        assert share_tunnel_enabled(db_session) is True
        set_tunnel_enabled(db_session, False)
        assert share_tunnel_enabled(db_session) is False

    def test_disable_restores_public_url(self, db_session):
        """Disable runs unregister inline so public_url is restored even if
        the supervisor's own unregister races or never arrives."""
        set_public_url(db_session, "https://notes.example.com")
        register_tunnel_url(db_session, TUNNEL_URL)
        set_tunnel_enabled(db_session, False)
        assert get_public_url(db_session) == "https://notes.example.com"
        assert get_share_tunnel_url(db_session) is None

    def test_disable_with_no_registration_is_safe(self, db_session):
        set_tunnel_enabled(db_session, False)
        assert share_tunnel_enabled(db_session) is False

    def test_legacy_env_seeds_until_db_flag_written(self, db_session, monkeypatch):
        """Back-compat: SHARE_TUNNEL_ENABLED=true keeps working only while
        the DB key has never been written; the first toggle wins."""
        monkeypatch.setenv("SHARE_TUNNEL_ENABLED", "true")
        assert share_tunnel_enabled(db_session) is True
        set_tunnel_enabled(db_session, False)
        assert share_tunnel_enabled(db_session) is False

    def test_runtime_field_tracks_lifecycle(self, db_session):
        assert tunnel_status(db_session)["runtime"] == "stopped"
        set_tunnel_enabled(db_session, True)
        assert tunnel_status(db_session)["runtime"] == "starting"
        register_tunnel_url(db_session, TUNNEL_URL)
        assert tunnel_status(db_session)["runtime"] == "running"


@pytest.fixture
def internal_secret(monkeypatch):
    """Configure the shared internal secret; clients must present it."""
    monkeypatch.setattr("services.collab_service.get_effective_secret", lambda key, fallback="": "tunnel-secret")
    return {"X-Internal-Secret": "tunnel-secret"}


class TestInternalEndpoints:
    def test_register_endpoint_sets_public_url(self, client, db_session, internal_secret):
        resp = client.post("/internal/share-tunnel/register", json={"url": TUNNEL_URL}, headers=internal_secret)
        assert resp.status_code == 200
        assert resp.json()["url"] == TUNNEL_URL
        assert get_public_url(db_session) == TUNNEL_URL

    def test_register_rejects_bad_url(self, client, db_session, internal_secret):
        resp = client.post(
            "/internal/share-tunnel/register",
            json={"url": "https://evil.example.com"},
            headers=internal_secret,
        )
        assert resp.status_code == 400
        assert get_public_url(db_session) is None

    def test_register_requires_secret(self, client, db_session, internal_secret):
        resp = client.post("/internal/share-tunnel/register", json={"url": TUNNEL_URL})
        assert resp.status_code == 401

    def test_wrong_secret_rejected(self, client, db_session, internal_secret):
        resp = client.post(
            "/internal/share-tunnel/register",
            json={"url": TUNNEL_URL},
            headers={"X-Internal-Secret": "nope"},
        )
        assert resp.status_code == 401

    def test_no_secret_configured_allows_loopback_dev(self, client, db_session):
        """Dev/test posture: no secret configured → loopback caller allowed."""
        resp = client.post("/internal/share-tunnel/register", json={"url": TUNNEL_URL})
        assert resp.status_code == 200

    def test_unregister_endpoint_restores_public_url(self, client, db_session, internal_secret):
        client.post("/internal/share-tunnel/register", json={"url": TUNNEL_URL}, headers=internal_secret)
        resp = client.post("/internal/share-tunnel/unregister", headers=internal_secret)
        assert resp.status_code == 200
        assert resp.json()["status"] == "unregistered"
        assert get_public_url(db_session) is None


class TestStatusEndpoint:
    def test_status_endpoint(self, client, db_session):
        register_tunnel_url(db_session, TUNNEL_URL)
        resp = client.get("/share-tunnel/status")
        assert resp.status_code == 200
        body = resp.json()
        assert body["url"] == TUNNEL_URL
        assert body["active"] is True
        assert body["public_url"] == TUNNEL_URL

    def test_status_endpoint_requires_auth(self, client_no_auth, db_session):
        resp = client_no_auth.get("/share-tunnel/status")
        assert resp.status_code == 401


class TestToggleEndpoints:
    """Runtime enable/disable endpoints (#2641)."""

    def test_enable_endpoint_sets_flag_and_returns_status(self, client, db_session, monkeypatch):
        monkeypatch.delenv("SHARE_TUNNEL_ENABLED", raising=False)
        monkeypatch.setattr("services.share_tunnel.read_env", lambda: {})
        resp = client.post("/share-tunnel/enable")
        assert resp.status_code == 200
        body = resp.json()
        assert body["enabled"] is True
        assert body["runtime"] == "starting"
        assert share_tunnel_enabled(db_session) is True

    def test_disable_endpoint_restores_public_url(self, client, db_session):
        register_tunnel_url(db_session, TUNNEL_URL)
        resp = client.post("/share-tunnel/disable")
        assert resp.status_code == 200
        body = resp.json()
        assert body["enabled"] is False
        assert body["runtime"] == "stopped"
        assert body["active"] is False
        assert get_public_url(db_session) is None

    def test_toggle_endpoints_require_auth(self, client_no_auth):
        assert client_no_auth.post("/share-tunnel/enable").status_code == 401
        assert client_no_auth.post("/share-tunnel/disable").status_code == 401

    def test_internal_enabled_endpoint(self, client, db_session, internal_secret):
        resp = client.get("/internal/share-tunnel/enabled", headers=internal_secret)
        assert resp.status_code == 200
        assert resp.json() == {"enabled": False}
        set_tunnel_enabled(db_session, True)
        resp = client.get("/internal/share-tunnel/enabled", headers=internal_secret)
        assert resp.json() == {"enabled": True}

    def test_internal_enabled_requires_secret(self, client, internal_secret):
        resp = client.get("/internal/share-tunnel/enabled")
        assert resp.status_code == 401
