"""E2E tests for the /config endpoints.

Regression coverage for #199: POST /config used to raise NameError because
`settings` was not imported in `api/routers/config.py`, returning a 500.
"""

from unittest.mock import patch

import pytest
import routers.config as config_router
from fastapi.testclient import TestClient
from services.env_file import read_env


def test_get_config_returns_200(client: TestClient):
    resp = client.get("/config")
    assert resp.status_code == 200
    data = resp.json()
    assert "configured_keys" in data


def test_post_config_returns_200_not_500(client: TestClient, monkeypatch):
    """POST /config must not raise NameError on the in-memory settings update."""
    fake_env = {"OBSIDIAN_VAULT_PATH": "/tmp/vault"}

    # POST /config mutates the process-wide ``settings`` (so hot paths see the
    # change without restart); monkeypatch restores the pre-test value on
    # teardown — without this, ``settings.obsidian_vault_path`` stays poisoned
    # with the posted value and breaks later tests that rely on the default
    # vault domain (e.g. #1099's normalization tests).
    monkeypatch.setattr(
        config_router.settings,
        "obsidian_vault_path",
        config_router.settings.obsidian_vault_path,
    )

    with (
        patch.object(config_router, "read_env", return_value=dict(fake_env)),
        patch.object(config_router, "write_env") as mock_write,
    ):
        resp = client.post("/config", json={"obsidian_vault_path": "/tmp/new_vault"})

    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    mock_write.assert_called_once()
    # The new value must be persisted to the env dict passed to write_env
    written = mock_write.call_args.args[0]
    assert written["OBSIDIAN_VAULT_PATH"] == "/tmp/new_vault"
    # monkeypatch restores settings.obsidian_vault_path on teardown (checked
    # by the vault-domain normalization tests running after this one).


# ── ritual_day_cutoff_hour (#1819) ─────────────────────────────────────────


def test_get_config_ritual_cutoff_null_when_unset(client: TestClient):
    """Unset key is reported as null (it is a public, non-secret setting)."""
    resp = client.get("/config")
    assert resp.status_code == 200
    assert resp.json()["ritual_day_cutoff_hour"] is None


def test_get_config_exposes_ritual_cutoff(client: TestClient, persisted_env):
    persisted_env.write_text("RITUAL_DAY_CUTOFF_HOUR=3\n")
    resp = client.get("/config")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ritual_day_cutoff_hour"] == "3"
    assert "ritual_day_cutoff_hour" in data["configured_keys"]


@pytest.mark.parametrize("hour", ["0", "23"])
def test_post_config_accepts_ritual_cutoff_bounds(client: TestClient, persisted_env, hour):
    """The cutoff is an hour of day: both inclusive bounds are valid."""
    resp = client.post("/config", json={"ritual_day_cutoff_hour": hour})
    assert resp.status_code == 200
    assert read_env()["RITUAL_DAY_CUTOFF_HOUR"] == hour


@pytest.mark.parametrize("hour", ["-1", "24", "abc", "4.5", "4h"])
def test_post_config_rejects_invalid_ritual_cutoff(client: TestClient, persisted_env, hour):
    """Non-digit values and out-of-range hours fail with the normal 400 path."""
    resp = client.post("/config", json={"ritual_day_cutoff_hour": hour})
    assert resp.status_code == 400
    assert "ritual_day_cutoff_hour" in resp.json()["detail"]
    # Nothing may be persisted for the rejected value.
    assert "RITUAL_DAY_CUTOFF_HOUR" not in read_env()
