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
    fake_env = {"JOIDY_VAULT_PATH": "/tmp/vault"}

    # POST /config mutates the process-wide ``settings`` (so hot paths see the
    # change without restart); monkeypatch restores the pre-test value on
    # teardown — without this, ``settings.vault_path`` stays poisoned
    # with the posted value and breaks later tests that rely on the default
    # vault domain (e.g. #1099's normalization tests).
    monkeypatch.setattr(
        config_router.settings,
        "vault_path",
        config_router.settings.vault_path,
    )

    with (
        patch.object(config_router, "read_env", return_value=dict(fake_env)),
        patch.object(config_router, "write_env") as mock_write,
    ):
        resp = client.post("/config", json={"vault_path": "/tmp/new_vault"})

    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    mock_write.assert_called_once()
    # The new value must be persisted to the env dict passed to write_env
    written = mock_write.call_args.args[0]
    assert written["JOIDY_VAULT_PATH"] == "/tmp/new_vault"
    # monkeypatch restores settings.vault_path on teardown (checked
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


# ── google_gmail_pubsub_topic (#1897) ──────────────────────────────────────
# Settings → Integraciones exposes a Pub/Sub topic input so Gmail push watch
# no longer requires hand-editing .env.


def test_get_config_pubsub_topic_null_when_unset(client: TestClient):
    """Unset key is reported as null (public, non-secret setting)."""
    resp = client.get("/config")
    assert resp.status_code == 200
    assert resp.json()["google_gmail_pubsub_topic"] is None


def test_post_config_pubsub_topic_roundtrip_enables_watch(client: TestClient, persisted_env):
    """POST /config persists the topic and ``watch_configured()`` picks it up."""
    from services import gmail_service

    assert gmail_service.watch_configured() is False
    resp = client.post("/config", json={"google_gmail_pubsub_topic": "projects/p/topics/joidy-gmail"})
    assert resp.status_code == 200
    assert read_env()["GOOGLE_GMAIL_PUBSUB_TOPIC"] == "projects/p/topics/joidy-gmail"
    assert gmail_service.watch_configured() is True

    # Public key → GET /config returns the value and marks it configured.
    resp = client.get("/config")
    data = resp.json()
    assert data["google_gmail_pubsub_topic"] == "projects/p/topics/joidy-gmail"
    assert "google_gmail_pubsub_topic" in data["configured_keys"]


def test_post_config_pubsub_topic_clearable(client: TestClient, persisted_env):
    """The key is CLEARABLE: "" wipes the stored topic and un-configures watch."""
    from services import gmail_service

    resp = client.post("/config", json={"google_gmail_pubsub_topic": "projects/p/topics/t"})
    assert resp.status_code == 200
    assert gmail_service.watch_configured() is True

    resp = client.post("/config", json={"google_gmail_pubsub_topic": ""})
    assert resp.status_code == 200
    assert read_env()["GOOGLE_GMAIL_PUBSUB_TOPIC"] == ""
    assert gmail_service.watch_configured() is False


def test_post_config_rejects_unsafe_pubsub_topic(client: TestClient, persisted_env):
    """Values outside the token/path charset fail with the normal 400 path."""
    resp = client.post("/config", json={"google_gmail_pubsub_topic": "proj; rm -rf /"})
    assert resp.status_code == 400
    assert "google_gmail_pubsub_topic" in resp.json()["detail"]
    assert "GOOGLE_GMAIL_PUBSUB_TOPIC" not in read_env()


# ── managed vault folders (#1819) ─────────────────────────────────────────
# The three non-inbox managed folders used to be created only lazily on the
# first generated write; POST /config now materializes them eagerly so a
# Settings/onboarding rename is immediately visible in the vault. On-disk
# rename/adopt of the previous folder is deliberately out of scope — only the
# inbox owns that matrix (#1811).


def test_post_config_creates_managed_folders_eagerly(client: TestClient, tmp_path):
    """Saving daily/objectives/skills keys materializes the dirs in the vault."""
    vault = tmp_path / "isolated-vault"  # autouse per-test vault root (#1463)
    resp = client.post(
        "/config",
        json={
            "daily_notes_folder": "Journal",
            "vault_objectives_folder": "Metas",
            "vault_skills_folder": "Areas/Skills",
        },
    )
    assert resp.status_code == 200
    assert (vault / "Journal").is_dir()
    assert (vault / "Metas").is_dir()
    assert (vault / "Areas" / "Skills").is_dir()

    # Idempotent: a rerun/skip posts the same values and stays a 200 no-op.
    resp = client.post("/config", json={"vault_objectives_folder": "Metas"})
    assert resp.status_code == 200
    assert (vault / "Metas").is_dir()


def test_post_config_unrelated_keys_do_not_create_managed_folders(client: TestClient, tmp_path):
    """An update that touches no managed-folder key must not create dirs."""
    vault = tmp_path / "isolated-vault"
    resp = client.post("/config", json={"github_username": "octocat"})
    assert resp.status_code == 200
    for name in ("Diario", "Objetivos", "Habilidades"):
        assert not (vault / name).exists()


# ── public_url (#771) ─────────────────────────────────────────────────────
# DB-backed setting (system_config) — not an .env key: share links and the
# guest collab WebSocket URL derive from it without a container restart.


def test_public_url_roundtrip(client: TestClient):
    """POST persists a normalized value; "" clears it back to un-configured."""
    resp = client.get("/config")
    assert resp.status_code == 200
    assert resp.json()["public_url"] is None

    resp = client.post("/config", json={"public_url": "https://notes.example.com/"})
    assert resp.status_code == 200

    resp = client.get("/config")
    assert resp.status_code == 200
    assert resp.json()["public_url"] == "https://notes.example.com"
    assert "public_url" in resp.json()["configured_keys"]

    resp = client.post("/config", json={"public_url": ""})
    assert resp.status_code == 200

    resp = client.get("/config")
    assert resp.json()["public_url"] is None


def test_public_url_rejects_non_http_urls(client: TestClient):
    """Only absolute http(s) URLs are accepted — no typos or exfil schemes."""
    for bad in ("notaurl", "ftp://x.example", "javascript:alert(1)", "https://user:pw@x.example"):
        resp = client.post("/config", json={"public_url": bad})
        assert resp.status_code == 400, f"expected 400 for {bad!r}"


# ── vault_path generic naming (#2492) ─────────────────────────────────────────
# Canonical config key: vault_path → JOIDY_VAULT_PATH. The deprecated
# obsidian_vault_path / OBSIDIAN_VAULT_PATH names keep working during the
# transition: reads prefer the canonical name and mirror onto the alias,
# writes always land on the canonical env var.


def test_get_config_returns_vault_path_and_deprecated_mirror(client: TestClient, persisted_env):
    persisted_env.write_text("JOIDY_VAULT_PATH=/home/user/vault\n")
    resp = client.get("/config")
    assert resp.status_code == 200
    data = resp.json()
    assert data["vault_path"] == "/home/user/vault"
    assert data["obsidian_vault_path"] == "/home/user/vault"
    assert "vault_path" in data["configured_keys"]
    assert "obsidian_vault_path" in data["configured_keys"]


def test_get_config_falls_back_to_deprecated_env_name(client: TestClient, persisted_env):
    """A .env carrying only OBSIDIAN_VAULT_PATH still reports its value."""
    persisted_env.write_text("OBSIDIAN_VAULT_PATH=/home/user/legacy\n")
    resp = client.get("/config")
    assert resp.status_code == 200
    data = resp.json()
    assert data["vault_path"] == "/home/user/legacy"
    assert data["obsidian_vault_path"] == "/home/user/legacy"


def test_post_config_deprecated_key_writes_canonical_env(client: TestClient, persisted_env):
    """POST /config {obsidian_vault_path: …} lands in JOIDY_VAULT_PATH."""
    resp = client.post("/config", json={"obsidian_vault_path": "/tmp/new_vault"})
    assert resp.status_code == 200
    env = read_env()
    assert env["JOIDY_VAULT_PATH"] == "/tmp/new_vault"


def test_post_config_canonical_key_wins_over_deprecated(client: TestClient, persisted_env):
    """Sending both keys: vault_path wins over obsidian_vault_path."""
    resp = client.post(
        "/config",
        json={"vault_path": "/tmp/canonical", "obsidian_vault_path": "/tmp/legacy"},
    )
    assert resp.status_code == 200
    assert read_env()["JOIDY_VAULT_PATH"] == "/tmp/canonical"


def test_config_keys_lists_deprecated_alias(client: TestClient):
    resp = client.get("/config/keys")
    assert resp.status_code == 200
    keys = {entry["key"]: entry for entry in resp.json()["keys"]}
    assert keys["vault_path"]["env_key"] == "JOIDY_VAULT_PATH"
    assert keys["obsidian_vault_path"]["deprecated"] is True
    assert keys["obsidian_vault_path"]["alias_of"] == "vault_path"


# ── requires_restart scoping ──────────────────────────────────────────────
# The settings panel posts its whole config object on every save, so the
# AI / git-sync restart notices must fire only when a submitted value
# actually changed — resubmitting the stored value is a no-op save and must
# not nag the user with a restart prompt.


def test_post_config_unchanged_ai_keys_do_not_flag_restart(client: TestClient, persisted_env):
    """Resubmitting the configured AI values flags no restart."""
    persisted_env.write_text("LLM_MODEL=gpt-4o\nOPENAI_BASE_URL=https://api.example.com\n")
    resp = client.post(
        "/config",
        json={"llm_model": "gpt-4o", "openai_base_url": "https://api.example.com"},
    )
    assert resp.status_code == 200
    assert "requires_restart" not in resp.json()


def test_post_config_changed_ai_key_flags_restart(client: TestClient, persisted_env):
    """A real value change keeps flagging requires_restart."""
    persisted_env.write_text("LLM_MODEL=gpt-4o\n")
    resp = client.post("/config", json={"llm_model": "gpt-4o-mini"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["requires_restart"] is True
    assert data["restart_reason"]


def test_post_config_unchanged_git_sync_keys_do_not_flag_restart(client: TestClient, persisted_env):
    """SettingsVaultGit self-saves — unchanged values must not flag a restart."""
    persisted_env.write_text("GIT_SYNC_ENABLED=true\nGIT_SYNC_COMMIT_INTERVAL=30\n")
    resp = client.post(
        "/config",
        json={"git_sync_enabled": "true", "git_sync_commit_interval": "30"},
    )
    assert resp.status_code == 200
    assert "requires_restart" not in resp.json()


def test_post_config_changed_git_sync_key_flags_restart(client: TestClient, persisted_env):
    persisted_env.write_text("GIT_SYNC_COMMIT_INTERVAL=30\n")
    resp = client.post("/config", json={"git_sync_commit_interval": "60"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["requires_restart"] is True
    assert "worker" in data["restart_reason"]
