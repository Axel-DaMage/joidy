# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for the mobile-setup agent tools (#2742, epic #2733).

AC coverage: ``mobile_pairing_status`` reports availability and the caller's
pending code, ``system_connectivity_hints`` exposes remote-access signals,
and ``mobile_create_pairing_code`` stays confirmation-gated (write kind —
dry-run then confirm) while minting a code that honors the #2741 payload
contract ``joidy-pair://v1?base=…&code=…``. The base resolves
``public_url`` → forwarded request origin → ``None`` (the UI rebuilds the
URI locally in that case).
"""

from __future__ import annotations

from typing import Any, cast
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
from models.agent_action import AgentAction
from models.device_pairing import DevicePairing
from services.collab_service import set_public_url
from services.pairing_service import PAIRING_CODE_TTL_MINUTES, create_pairing_code


def _post_tool(
    client: TestClient,
    name: str,
    args: dict[str, Any],
    user_id: int | None = None,
    **extra: Any,
) -> Any:
    body: dict[str, Any] = {"arguments": args, **extra}
    if user_id is not None:
        # The internal caller asserts the user — model args never carry it.
        body["user_id"] = user_id
    return client.post(f"/internal/agent-tools/{name}", json=body)


def _pending(client: TestClient, name: str, args: dict[str, Any], user_id: int | None = None) -> dict[str, Any]:
    """Drive a write tool to its pending-confirmation payload."""
    resp = _post_tool(client, name, args, user_id=user_id)
    assert resp.status_code == 200, resp.text
    result = cast(dict[str, Any], resp.json()["result"])
    assert result["status"] == "pending_confirmation", result
    assert result["action_id"]
    return result


def _confirm(client: TestClient, *ids: int, headers: dict[str, str] | None = None) -> dict[str, Any]:
    resp = client.post("/agent-tools/actions/confirm", json={"ids": list(ids)}, headers=headers or {})
    assert resp.status_code == 200, resp.text
    return cast(dict[str, Any], resp.json())


def _pair_params(pair_url: str) -> dict[str, str]:
    """Decompose a joidy-pair://v1 payload into its query params."""
    parsed = urlsplit(pair_url)
    assert parsed.scheme == "joidy-pair"
    assert parsed.netloc == "v1"  # version rides the authority segment
    params = parse_qs(parsed.query)
    return {k: v[0] for k, v in params.items()}


class TestPairingStatus:
    def test_reports_available_and_no_pending(self, client, db_session):
        resp = _post_tool(client, "mobile_pairing_status", {})
        assert resp.status_code == 200, resp.text
        result = resp.json()["result"]
        # conftest exports a real SECRET_KEY → JWTs can be minted on redeem.
        assert result["pairing_available"] is True
        assert result["pending"] is False
        assert "code" not in result
        assert "base_url" in result
        assert result["remote_access"]["share_tunnel"]["runtime"] == "stopped"

    def test_surfaces_pending_code_with_expiry(self, client, db_session):
        pairing = create_pairing_code(db_session, 1)
        resp = _post_tool(client, "mobile_pairing_status", {})
        result = resp.json()["result"]
        assert result["pending"] is True
        assert result["code"] == pairing.code
        # ISO expiry with tz reattached + a live countdown (~TTL).
        assert "+00:00" in result["expires_at"]
        assert 0 < result["expires_in"] <= PAIRING_CODE_TTL_MINUTES * 60

    def test_pending_scoped_to_caller(self, client, db_session):
        """A code minted for another account must not leak (#2552 scoping)."""
        create_pairing_code(db_session, 2)
        resp = _post_tool(client, "mobile_pairing_status", {})
        assert resp.json()["result"]["pending"] is False
        # …and the owner sees it through their asserted user_id.
        resp = _post_tool(client, "mobile_pairing_status", {}, user_id=2)
        assert resp.json()["result"]["pending"] is True


class TestConnectivityHints:
    def test_defaults_without_remote_access(self, client, db_session):
        resp = _post_tool(client, "system_connectivity_hints", {})
        assert resp.status_code == 200, resp.text
        result = resp.json()["result"]
        assert result["base_url"] is None
        assert result["public_url_configured"] is False
        tunnel = result["share_tunnel"]
        assert tunnel["enabled"] is False
        assert tunnel["active"] is False
        assert tunnel["runtime"] == "stopped"
        assert tunnel["url"] is None

    def test_client_origin_feeds_base_url(self, client, db_session):
        """The forwarded browser origin is the LAN fallback for `base`."""
        resp = _post_tool(
            client,
            "system_connectivity_hints",
            {},
            client_origin="http://192.168.1.10:3000",
        )
        result = resp.json()["result"]
        assert result["base_url"] == "http://192.168.1.10:3000"
        assert result["request_origin"] == "http://192.168.1.10:3000"

    def test_public_url_beats_client_origin(self, client, db_session):
        set_public_url(db_session, "https://notes.example.com")
        resp = _post_tool(
            client,
            "system_connectivity_hints",
            {},
            client_origin="http://192.168.1.10:3000",
        )
        result = resp.json()["result"]
        assert result["base_url"] == "https://notes.example.com"
        assert result["public_url_configured"] is True

    def test_non_http_origin_ignored(self, client, db_session):
        resp = _post_tool(client, "system_connectivity_hints", {}, client_origin="capacitor://app")
        assert resp.json()["result"]["base_url"] is None


class TestCreatePairingCode:
    def test_dry_run_stages_pending_without_minting(self, client, db_session):
        result = _pending(client, "mobile_create_pairing_code", {})
        assert "pairing code" in result["preview"]["summary"].lower()
        # Preview-only: no DevicePairing row until the user confirms.
        assert db_session.query(DevicePairing).count() == 0
        row = db_session.get(AgentAction, result["action_id"])
        assert row.status == AgentAction.STATUS_PENDING
        assert row.tool == "mobile_create_pairing_code"

    def test_confirm_mints_single_use_code(self, client, db_session):
        pending = _pending(client, "mobile_create_pairing_code", {})
        out = _confirm(client, pending["action_id"])
        res = out["results"][0]
        assert res["status"] == "executed"
        result = res["result"]
        pairing = db_session.query(DevicePairing).first()
        assert pairing is not None
        assert result["code"] == pairing.code
        assert len(result["code"]) == 8
        assert result["ttl_minutes"] == PAIRING_CODE_TTL_MINUTES
        # No base knowable (no public_url, no Origin header) → UI rebuilds.
        assert result["base"] is None
        assert result["pair_url"] is None
        row = db_session.get(AgentAction, pending["action_id"])
        assert row.status == AgentAction.STATUS_EXECUTED

    def test_confirm_origin_header_builds_pair_url(self, client, db_session):
        """The confirming request's Origin feeds the QR base (LAN case)."""
        pending = _pending(client, "mobile_create_pairing_code", {})
        out = _confirm(
            client,
            pending["action_id"],
            headers={"Origin": "http://192.168.1.50:8080"},
        )
        result = out["results"][0]["result"]
        assert result["base"] == "http://192.168.1.50:8080"
        params = _pair_params(result["pair_url"])
        assert params["base"] == "http://192.168.1.50:8080"
        assert params["code"] == result["code"]

    def test_public_url_wins_over_origin(self, client, db_session):
        set_public_url(db_session, "https://notes.example.com")
        pending = _pending(client, "mobile_create_pairing_code", {})
        # The preview already surfaces where the QR will point.
        assert pending["preview"]["base_url"] == "https://notes.example.com"
        out = _confirm(client, pending["action_id"], headers={"Origin": "http://lan.local"})
        result = out["results"][0]["result"]
        assert result["base"] == "https://notes.example.com"
        assert _pair_params(result["pair_url"])["base"] == "https://notes.example.com"

    def test_reject_mints_nothing(self, client, db_session):
        pending = _pending(client, "mobile_create_pairing_code", {})
        resp = client.post(f"/agent-tools/actions/{pending['action_id']}/reject")
        assert resp.status_code == 200
        assert db_session.query(DevicePairing).count() == 0

    def test_no_secret_key_fails_closed(self, client, db_session, monkeypatch):
        """Same guard as POST /auth/pair/start — a minted code would be a
        dead credential without a signing key."""
        monkeypatch.setattr("services.auth_service._effective_secret_key", lambda: "")
        pending = _pending(client, "mobile_create_pairing_code", {})
        out = _confirm(client, pending["action_id"])
        res = out["results"][0]
        assert res["status"] == "error"
        assert "not configured" in res["error"]
        assert db_session.query(DevicePairing).count() == 0
        row = db_session.get(AgentAction, pending["action_id"])
        assert row.status == AgentAction.STATUS_FAILED


class TestToolRegistration:
    def test_internal_listing_advertises_mobile_tools(self, client):
        resp = client.get("/internal/agent-tools")
        kinds = {t["name"]: t.get("kind") for t in resp.json()["tools"]}
        assert kinds["mobile_pairing_status"] == "read"
        assert kinds["system_connectivity_hints"] == "read"
        # Credential-adjacent: confirmation-gated like every write tool.
        assert kinds["mobile_create_pairing_code"] == "write"

    def test_empty_args_accepted(self, client, db_session):
        """Parameterless tools validate against an empty object."""
        for name in ("mobile_pairing_status", "system_connectivity_hints"):
            resp = _post_tool(client, name, {})
            assert resp.status_code == 200, resp.text
            assert resp.json()["status"] == "ok"
