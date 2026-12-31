"""Tests for vault sync state and webhook endpoint."""

from unittest.mock import patch

import pytest


@patch("config.settings.vault_webhook_secret", "super-secret")
def test_vault_webhook_requires_secret(client):
    resp = client.post(
        "/webhook/vault",
        json={
            "event": "create",
            "path": "/vault/note.md",
            "content": "x",
        },
        headers={"X-Webhook-Secret": "wrong"},
    )
    assert resp.status_code == 401


from models.sync_state import SyncState


@patch("config.settings.vault_webhook_secret", "")
@patch("config.settings.auth_password", "")
def test_vault_webhook_unconfigured_accepts_any(client, db_session):
    resp = client.post(
        "/webhook/vault",
        json={
            "event": "create",
            "path": "/vault/webhook-test.md",
            "content": "unconfigured",
            "mtime": 1_700_000_000,
        },
    )
    assert resp.status_code == 200
    assert resp.json()["action"] == "created"


def test_sync_state_model_exists():
    assert SyncState.__tablename__ == "sync_state"


# ── Webhook endpoint tests (create/update/delete) ──────────────────────────────


@patch("config.settings.vault_webhook_secret", "")
@patch("config.settings.auth_password", "")
def test_webhook_create_note(client, db_session):
    resp = client.post(
        "/webhook/vault",
        json={
            "event": "create",
            "path": "/vault/webhook-test.md",
            "content": "---\ntitle: Webhook Test\ntags: [python]\n---\n# Hello",
            "mtime": 1_700_000_000,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["action"] == "created"
    assert data["note_id"] is not None

    from models.note import Note

    note = db_session.query(Note).filter_by(source_path="/vault/webhook-test.md").first()
    assert note is not None
    assert note.title == "Webhook Test"
    assert note.source == "obsidian"


@patch("config.settings.vault_webhook_secret", "")
@patch("config.settings.auth_password", "")
def test_webhook_update_note(client, db_session):
    # First create
    client.post(
        "/webhook/vault",
        json={
            "event": "create",
            "path": "/vault/update-test.md",
            "content": "original",
        },
    )
    # Then update
    resp = client.post(
        "/webhook/vault",
        json={
            "event": "update",
            "path": "/vault/update-test.md",
            "content": "updated content",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["action"] == "updated"

    from models.note import Note

    note = db_session.query(Note).filter_by(source_path="/vault/update-test.md").first()
    assert note.content == "updated content"


@patch("config.settings.vault_webhook_secret", "")
@patch("config.settings.auth_password", "")
def test_webhook_delete_note(client, db_session):
    # First create
    create_resp = client.post(
        "/webhook/vault",
        json={
            "event": "create",
            "path": "/vault/delete-test.md",
            "content": "to be deleted",
        },
    )
    note_id = create_resp.json()["note_id"]

    # Then delete
    resp = client.post(
        "/webhook/vault",
        json={
            "event": "delete",
            "path": "/vault/delete-test.md",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["action"] == "deleted"

    from models.note import Note

    note = db_session.query(Note).filter_by(id=note_id).first()
    assert note is None


@patch("config.settings.vault_webhook_secret", "")
@patch("config.settings.auth_password", "")
def test_webhook_delete_unknown_path(client, db_session):
    resp = client.post(
        "/webhook/vault",
        json={
            "event": "delete",
            "path": "/vault/nonexistent.md",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["action"] == "noop"


def test_webhook_invalid_event(client, db_session):
    resp = client.post(
        "/webhook/vault",
        json={
            "event": "invalid",
            "path": "/vault/note.md",
            "content": "test",
        },
    )
    assert resp.status_code == 422


@patch("config.settings.vault_webhook_secret", "")
@patch("config.settings.auth_password", "")
def test_webhook_create_missing_content(client, db_session):
    resp = client.post(
        "/webhook/vault",
        json={
            "event": "create",
            "path": "/vault/note.md",
        },
    )
    assert resp.status_code == 400


@patch("config.settings.vault_webhook_secret", "test-secret")
def test_webhook_new_endpoint_requires_secret(client, db_session):
    resp = client.post(
        "/webhook/vault",
        json={
            "event": "create",
            "path": "/vault/secret-test.md",
            "content": "test",
        },
    )
    assert resp.status_code == 401


@patch("config.settings.vault_webhook_secret", "test-secret")
def test_webhook_new_endpoint_with_valid_secret(client, db_session):
    resp = client.post(
        "/webhook/vault",
        json={
            "event": "create",
            "path": "/vault/valid-secret.md",
            "content": "test content",
        },
        headers={"X-Webhook-Secret": "test-secret"},
    )
    assert resp.status_code == 200
    assert resp.json()["action"] == "created"


@patch("config.settings.vault_webhook_secret", "test-secret")
def test_webhook_rejects_wrong_secret_of_any_length(client, db_session):
    """hmac.compare_digest rejects mismatched secrets of any length —
    short, prefix-matching and longer guesses all get 401."""
    for bad_secret in ("x", "test-secre", "test-secret-extra"):
        resp = client.post(
            "/webhook/vault",
            json={"event": "create", "path": "/vault/bad-secret.md", "content": "x"},
            headers={"X-Webhook-Secret": bad_secret},
        )
        assert resp.status_code == 401, bad_secret


@patch("config.settings.vault_webhook_secret", "")
@patch("config.settings.auth_password", "hashed-password")
def test_webhook_jwt_fallback_rejects_no_token(client, db_session):
    """In production with auth_password set, webhook requires JWT when no secret configured."""
    resp = client.post(
        "/webhook/vault",
        json={
            "event": "create",
            "path": "/vault/jwt-fallback.md",
            "content": "test",
        },
    )
    assert resp.status_code == 401


@patch("config.settings.vault_webhook_secret", "")
@patch("config.settings.auth_password", "hashed-password")
def test_webhook_jwt_fallback_rejects_invalid_token(client, db_session):
    """Invalid JWT token is rejected when no webhook secret configured."""
    resp = client.post(
        "/webhook/vault",
        json={
            "event": "create",
            "path": "/vault/jwt-invalid.md",
            "content": "test",
        },
        headers={"Authorization": "Bearer invalid-token"},
    )
    assert resp.status_code == 401


@patch("config.settings.vault_webhook_secret", "")
@patch("config.settings.auth_password", "hashed-password")
def test_webhook_jwt_fallback_rejects_deactivated_user(client, db_session):
    """A deactivated account's still-valid JWT must not keep webhook write
    access (#2587): the fallback path re-checks the users row → 403."""
    from models.user import User, UserRole
    from services.auth_service import create_access_token

    user = User(
        username="hookuser",
        password_hash="",
        role=UserRole.EDITOR,
        is_active=False,
    )
    db_session.add(user)
    db_session.commit()

    token = create_access_token(user_id=user.id, username=user.username, role=user.role.value)
    resp = client.post(
        "/webhook/vault",
        json={
            "event": "create",
            "path": "/vault/deactivated.md",
            "content": "test",
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403
    assert resp.json()["detail"] == "Account disabled"


@patch("config.settings.vault_webhook_secret", "")
@patch("config.settings.auth_password", "hashed-password")
def test_webhook_jwt_fallback_rejects_deleted_user(client, db_session):
    """A deleted account's JWT (valid signature, missing row on a seeded
    users table) fails closed with the endpoint's uniform 401 (#2587)."""
    from models.user import User, UserRole
    from services.auth_service import create_access_token

    user = User(username="hookghost", password_hash="", role=UserRole.VIEWER)
    # A second row keeps the users table non-empty so the missing row is
    # unambiguously a deletion, not the legacy unseeded mode.
    db_session.add(user)
    db_session.add(User(username="hooksurvivor", password_hash="", role=UserRole.VIEWER))
    db_session.commit()
    token = create_access_token(user_id=user.id, username=user.username, role=user.role.value)

    db_session.delete(user)
    db_session.commit()

    resp = client.post(
        "/webhook/vault",
        json={
            "event": "create",
            "path": "/vault/deleted.md",
            "content": "test",
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Invalid or expired token"


# ── Payload validation & OpenAPI contract tests (#2047) ────────────────────────


@patch("config.settings.vault_webhook_secret", "")
@patch("config.settings.auth_password", "")
def test_webhook_rejects_malformed_payloads_with_422(client, db_session):
    """#2047: bounded Pydantic fields on POST /webhook/vault reject bad input with 422."""
    bad_payloads = [
        {"event": "create", "path": "", "content": "x"},
        {"event": "create", "path": "a" * 4097, "content": "x"},
        {"event": "create", "path": "/vault/n.md", "content": "x", "mtime": "not-an-int"},
        {"event": "create", "path": "/vault/n.md", "content": "x", "mtime": True},
        {"event": "create", "path": "/vault/n.md", "content": "x", "mtime": -1},
        {"event": "create", "path": "/vault/n.md", "content": "x", "mtime": 10**20},
        "not-an-object",
    ]
    for bad in bad_payloads:
        resp = client.post("/webhook/vault", json=bad)
        assert resp.status_code == 422, f"expected 422 for {bad!r}, got {resp.status_code}: {resp.text}"
        assert resp.json().get("detail")


def test_vault_webhook_openapi_contracts(client):
    """#2047: OpenAPI documents typed request & response models for the webhook endpoint."""
    schema = client.app.openapi()
    paths = schema["paths"]
    components = schema["components"]["schemas"]

    modern_post = paths["/webhook/vault"]["post"]
    assert (
        modern_post["requestBody"]["content"]["application/json"]["schema"]["$ref"]
        == "#/components/schemas/VaultWebhookIn"
    )
    assert (
        modern_post["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
        == "#/components/schemas/VaultWebhookOut"
    )
    modern_props = components["VaultWebhookIn"]["properties"]
    assert modern_props["path"]["maxLength"] == 4096


# ── Deprecated /webhook/obsidian alias (#2492) ────────────────────────────────


@patch("config.settings.vault_webhook_secret", "")
@patch("config.settings.auth_password", "")
def test_deprecated_obsidian_webhook_still_works(client, db_session):
    """/webhook/obsidian stays a working alias for one release (#2492)."""
    resp = client.post(
        "/webhook/obsidian",
        json={
            "event": "create",
            "path": "/vault/legacy-hook.md",
            "content": "legacy",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["action"] == "created"
    assert resp.headers["Deprecation"] == "true"
    assert "/webhook/vault" in resp.headers["Link"]

    from models.note import Note

    note = db_session.query(Note).filter_by(source_path="/vault/legacy-hook.md").first()
    assert note is not None


@patch("config.settings.vault_webhook_secret", "test-secret")
def test_deprecated_obsidian_webhook_enforces_secret(client, db_session):
    """The alias shares the same auth surface as the canonical endpoint."""
    resp = client.post(
        "/webhook/obsidian",
        json={"event": "create", "path": "/vault/legacy-secret.md", "content": "x"},
    )
    assert resp.status_code == 401
    resp = client.post(
        "/webhook/obsidian",
        json={"event": "create", "path": "/vault/legacy-secret.md", "content": "x"},
        headers={"X-Webhook-Secret": "test-secret"},
    )
    assert resp.status_code == 200


def test_deprecated_obsidian_webhook_marked_in_openapi(client):
    """The alias is documented and flagged deprecated in the schema."""
    schema = client.app.openapi()
    deprecated_post = schema["paths"]["/webhook/obsidian"]["post"]
    assert deprecated_post["deprecated"] is True


# ── Deprecated env-var fallbacks (#2492) ──────────────────────────────────────


def test_settings_falls_back_to_obsidian_env_names(monkeypatch):
    """Existing .env files with OBSIDIAN_* names keep working (#2492)."""
    import config

    monkeypatch.delenv("JOIDY_VAULT_PATH", raising=False)
    monkeypatch.delenv("VAULT_WEBHOOK_SECRET", raising=False)
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", "/tmp/legacy-vault")
    monkeypatch.setenv("OBSIDIAN_WEBHOOK_SECRET", "legacy-secret")

    s = config.Settings()
    assert s.vault_path == "/tmp/legacy-vault"
    assert s.vault_webhook_secret == "legacy-secret"


def test_settings_canonical_env_names_win(monkeypatch):
    """When both names are present, JOIDY_* / VAULT_* take precedence."""
    import config

    monkeypatch.setenv("JOIDY_VAULT_PATH", "/tmp/canonical-vault")
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", "/tmp/legacy-vault")
    monkeypatch.setenv("VAULT_WEBHOOK_SECRET", "new-secret")
    monkeypatch.setenv("OBSIDIAN_WEBHOOK_SECRET", "legacy-secret")

    s = config.Settings()
    assert s.vault_path == "/tmp/canonical-vault"
    assert s.vault_webhook_secret == "new-secret"


# ── X-User-Id tenancy on the shared-secret path (#2595) ─────────────────────


@patch("config.settings.vault_webhook_secret", "test-secret")
def test_webhook_secret_user_id_targets_nonbootstrap_vault(client, db_session):
    """A secret-authenticated webhook may address a non-bootstrap vault via
    ``X-User-Id`` — the shared secret already implies deployment trust, the
    same level INTERNAL_API_TOKEN grants (#2595). Without it, trusted
    ingestion can never reach ``{mount}/.users/{id}`` roots."""
    resp = client.post(
        "/webhook/vault",
        json={
            "event": "create",
            "path": "/vault/.users/2/notes/hooked.md",
            "content": "tenant note",
        },
        headers={"X-Webhook-Secret": "test-secret", "X-User-Id": "2"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["action"] == "created"

    from models.note import Note

    note = db_session.query(Note).filter_by(source_path="/vault/.users/2/notes/hooked.md").first()
    assert note is not None
    assert note.user_id == 2


@patch("config.settings.vault_webhook_secret", "test-secret")
def test_webhook_secret_without_user_id_stays_bootstrap(client, db_session):
    """Absent ``X-User-Id`` keeps the pre-#2595 behavior: the shared secret
    writes into the bootstrap owner's vault (user 1)."""
    resp = client.post(
        "/webhook/vault",
        json={"event": "create", "path": "/vault/bootstrap-hook.md", "content": "x"},
        headers={"X-Webhook-Secret": "test-secret"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["action"] == "created"

    from models.note import Note

    note = db_session.query(Note).filter_by(source_path="/vault/bootstrap-hook.md").first()
    assert note is not None
    assert note.user_id == 1


@pytest.mark.parametrize("bad", ["0", "-1", "abc", "1.5", "", "  "])
@patch("config.settings.vault_webhook_secret", "test-secret")
def test_webhook_secret_malformed_user_id_fails_closed(client, db_session, bad):
    """A malformed ``X-User-Id`` must never silently collapse onto the
    bootstrap vault — the request is rejected outright (401), matching the
    fail-closed INTERNAL_API_TOKEN semantics of the same header (#2595)."""
    resp = client.post(
        "/webhook/vault",
        json={"event": "create", "path": "/vault/malformed-uid.md", "content": "x"},
        headers={"X-Webhook-Secret": "test-secret", "X-User-Id": bad},
    )
    assert resp.status_code == 401, bad

    from models.note import Note

    assert db_session.query(Note).filter_by(source_path="/vault/malformed-uid.md").first() is None
