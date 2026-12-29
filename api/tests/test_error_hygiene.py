"""Regression tests for API error-handling hygiene (#2044).

Covers:
A. Raw exception text (internal paths, upstream URLs, env values) is never
   leaked into client-facing error responses; server logs capture tracebacks.
B. Catch-all exception handlers in failure paths (e.g. vault writes after
   ``db.rollback()``) capture tracebacks via ``logger.exception`` / ``exc_info``.
"""

import logging
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient
from routers import config as config_router
from services import oauth_state


def test_vault_restore_goals_redacts_exception_and_logs_traceback(client: TestClient, caplog):
    secret_path = "/srv/internal/secret-vault/Objetivos"
    with (
        caplog.at_level(logging.ERROR, logger="routers.vault"),
        patch("routers.vault.restore_goals_from_vault", side_effect=PermissionError(secret_path)),
    ):
        resp = client.post("/vault/restore-goals")

    assert resp.status_code == 503
    assert resp.json()["detail"] == "Vault not ready"
    assert secret_path not in resp.text
    assert any(r.exc_info is not None for r in caplog.records)


def test_vault_git_proxy_redacts_exception_and_logs_traceback(client: TestClient, caplog):
    secret_err = "http://worker:8001/git/pull internal-secret-token"
    with (
        caplog.at_level(logging.ERROR, logger="routers.vault"),
        patch("routers.vault._worker_git", new=AsyncMock(side_effect=httpx.ConnectError(secret_err))),
    ):
        resp = client.post("/vault/git/pull")

    assert resp.status_code == 503
    assert resp.json()["detail"] == "Worker unreachable"
    assert "ConnectError" not in resp.text
    assert secret_err not in resp.text
    assert any(r.exc_info is not None for r in caplog.records)


def test_obsidian_webhook_value_error_redacts_exception_and_logs_traceback(client: TestClient, caplog):
    leaked = "/vault/private/internal-path.md"
    with (
        caplog.at_level(logging.ERROR, logger="routers.obsidian"),
        patch("config.settings.obsidian_webhook_secret", ""),
        patch("config.settings.auth_password", ""),
        patch("routers.obsidian.process_webhook_event", side_effect=ValueError(f"bad path: {leaked}")),
    ):
        resp = client.post(
            "/webhook/obsidian",
            json={"event": "create", "path": "/vault/note.md", "content": "hi"},
        )

    assert resp.status_code == 400
    assert resp.json()["detail"] == "Invalid webhook event"
    assert leaked not in resp.text
    assert any(r.exc_info is not None for r in caplog.records)


def test_github_device_start_redacts_exception_and_logs_traceback(client: TestClient, monkeypatch, caplog):
    monkeypatch.setattr("routers.integrations.github.settings.github_client_id", "cid-test")
    leaked = "https://github.com/login/device/code?client_secret=supersecret"
    with (
        caplog.at_level(logging.ERROR, logger="routers.integrations.github"),
        patch("httpx.AsyncClient.post", new=AsyncMock(side_effect=httpx.ConnectError(leaked))),
    ):
        resp = client.get("/integrations/github/oauth/device/start")

    assert resp.status_code == 502
    assert resp.json()["detail"] == "Failed to communicate with GitHub"
    assert leaked not in resp.text
    assert any(r.exc_info is not None for r in caplog.records)


def test_github_device_polling_redacts_exception_and_logs_traceback(client: TestClient, monkeypatch, caplog):
    monkeypatch.setattr("routers.integrations.github.settings.github_client_id", "cid-test")
    monkeypatch.setattr("config.settings.secret_key", "test-secret")
    token = oauth_state.seal_value("github-device", "device-code-xyz")
    leaked = "https://github.com/login/oauth/access_token?client_secret=supersecret"
    with (
        caplog.at_level(logging.ERROR, logger="routers.integrations.github"),
        patch("httpx.AsyncClient.post", new=AsyncMock(side_effect=httpx.ConnectError(leaked))),
    ):
        resp = client.post("/integrations/github/oauth/device/polling", json={"poll_token": token})

    assert resp.status_code == 502
    assert resp.json()["detail"] == "Failed to communicate with GitHub"
    assert leaked not in resp.text
    assert any(r.exc_info is not None for r in caplog.records)


def test_config_update_redacts_validation_and_write_env_exceptions(client: TestClient, persisted_env, caplog):
    sentinel = "not-a-number-leaked-token"
    with caplog.at_level(logging.WARNING, logger="routers.config"):
        resp = client.post("/config", json={"telegram_allowed_user_id": sentinel})

    assert resp.status_code == 400
    assert resp.json()["detail"] == "Invalid value for 'telegram_allowed_user_id'"
    assert sentinel not in resp.text
    assert sentinel not in caplog.text
    assert "TELEGRAM_ALLOWED_USER_ID" not in resp.text

    secret_sentinel = "sk-super-secret-value-with-bad-char!"
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="routers.config"):
        resp_secret = client.post("/config", json={"gemini_api_key": secret_sentinel})

    assert resp_secret.status_code == 400
    assert resp_secret.json()["detail"] == "Invalid value for 'gemini_api_key'"
    assert secret_sentinel not in resp_secret.text
    assert secret_sentinel not in caplog.text

    leaked_env = "SECRET_KEY: poisoned value 'leaked-secret'"
    with (
        caplog.at_level(logging.ERROR, logger="routers.config"),
        patch("routers.config.write_env", side_effect=ValueError(leaked_env)),
    ):
        resp2 = client.post("/config", json={"github_username": "valid_user"})

    assert resp2.status_code == 400
    assert resp2.json()["detail"] == "Refusing to persist configuration: invalid value"
    assert leaked_env not in resp2.text
    assert any(r.exc_info is not None for r in caplog.records)


def test_config_setup_redacts_vault_path_and_write_env_exceptions(
    client: TestClient, persisted_env, monkeypatch, caplog
):
    monkeypatch.setattr(config_router.settings, "auth_password", "")
    monkeypatch.setattr(config_router.settings, "secret_key", "")
    sentinel = "bad\nSECRET_KEY=injected"
    resp = client.post(
        "/config/setup",
        json={"auth_password": "pw1234", "obsidian_vault_path": sentinel},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Invalid obsidian_vault_path"
    assert "OBSIDIAN_VAULT_PATH" not in resp.text
    assert "injected" not in resp.text


def test_goal_write_failure_logs_traceback_after_rollback(client: TestClient, caplog):
    with (
        caplog.at_level(logging.ERROR, logger="routers.goals"),
        patch("routers.goals.get_objectives_dir", return_value="/tmp/fake-obj"),
        patch("routers.goals.write_goal_file", side_effect=OSError("disk full")),
    ):
        resp = client.post(
            "/goals/",
            json={"title": "Test goal traceback", "temporality": "DAILY", "measurement_type": "BOOLEAN"},
        )

    assert resp.status_code == 201
    assert any(r.exc_info is not None and "Failed to write goal file" in r.getMessage() for r in caplog.records)


def test_gmail_watch_not_configured_503_redacts_env_details(client: TestClient, monkeypatch):
    monkeypatch.setattr("config.settings.google_gmail_pubsub_topic", "")
    with (
        patch("routers.integrations.gmail._resolve_account", new=AsyncMock(return_value=object())),
        patch("routers.integrations.gmail._account_token", new=AsyncMock(return_value="fake-token")),
    ):
        resp = client.post("/integrations/gmail/watch")

    assert resp.status_code == 503
    assert resp.json()["detail"] == "Gmail push notifications are not configured"
    assert "GOOGLE_GMAIL_PUBSUB_TOPIC" not in resp.text
