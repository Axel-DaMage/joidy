"""Tests for Obsidian sync state and webhook endpoint."""

from unittest.mock import patch


@patch("config.settings.obsidian_webhook_secret", "super-secret")
def test_obsidian_webhook_requires_secret(client):
    resp = client.post(
        "/webhook/obsidian",
        json={
            "event": "create",
            "path": "/vault/note.md",
            "content": "x",
        },
        headers={"X-Webhook-Secret": "wrong"},
    )
    assert resp.status_code == 401


from models.sync_state import SyncState


@patch("config.settings.obsidian_webhook_secret", "")
@patch("config.settings.auth_password", "")
def test_obsidian_webhook_unconfigured_accepts_any(client, db_session):
    resp = client.post(
        "/webhook/obsidian",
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


@patch("config.settings.obsidian_webhook_secret", "")
@patch("config.settings.auth_password", "")
def test_webhook_create_note(client, db_session):
    resp = client.post(
        "/webhook/obsidian",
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


@patch("config.settings.obsidian_webhook_secret", "")
@patch("config.settings.auth_password", "")
def test_webhook_update_note(client, db_session):
    # First create
    client.post(
        "/webhook/obsidian",
        json={
            "event": "create",
            "path": "/vault/update-test.md",
            "content": "original",
        },
    )
    # Then update
    resp = client.post(
        "/webhook/obsidian",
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


@patch("config.settings.obsidian_webhook_secret", "")
@patch("config.settings.auth_password", "")
def test_webhook_delete_note(client, db_session):
    # First create
    create_resp = client.post(
        "/webhook/obsidian",
        json={
            "event": "create",
            "path": "/vault/delete-test.md",
            "content": "to be deleted",
        },
    )
    note_id = create_resp.json()["note_id"]

    # Then delete
    resp = client.post(
        "/webhook/obsidian",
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


@patch("config.settings.obsidian_webhook_secret", "")
@patch("config.settings.auth_password", "")
def test_webhook_delete_unknown_path(client, db_session):
    resp = client.post(
        "/webhook/obsidian",
        json={
            "event": "delete",
            "path": "/vault/nonexistent.md",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["action"] == "noop"


def test_webhook_invalid_event(client, db_session):
    resp = client.post(
        "/webhook/obsidian",
        json={
            "event": "invalid",
            "path": "/vault/note.md",
            "content": "test",
        },
    )
    assert resp.status_code == 422


@patch("config.settings.obsidian_webhook_secret", "")
@patch("config.settings.auth_password", "")
def test_webhook_create_missing_content(client, db_session):
    resp = client.post(
        "/webhook/obsidian",
        json={
            "event": "create",
            "path": "/vault/note.md",
        },
    )
    assert resp.status_code == 400


@patch("config.settings.obsidian_webhook_secret", "test-secret")
def test_webhook_new_endpoint_requires_secret(client, db_session):
    resp = client.post(
        "/webhook/obsidian",
        json={
            "event": "create",
            "path": "/vault/secret-test.md",
            "content": "test",
        },
    )
    assert resp.status_code == 401


@patch("config.settings.obsidian_webhook_secret", "test-secret")
def test_webhook_new_endpoint_with_valid_secret(client, db_session):
    resp = client.post(
        "/webhook/obsidian",
        json={
            "event": "create",
            "path": "/vault/valid-secret.md",
            "content": "test content",
        },
        headers={"X-Webhook-Secret": "test-secret"},
    )
    assert resp.status_code == 200
    assert resp.json()["action"] == "created"


@patch("config.settings.obsidian_webhook_secret", "test-secret")
def test_webhook_rejects_wrong_secret_of_any_length(client, db_session):
    """hmac.compare_digest rejects mismatched secrets of any length —
    short, prefix-matching and longer guesses all get 401."""
    for bad_secret in ("x", "test-secre", "test-secret-extra"):
        resp = client.post(
            "/webhook/obsidian",
            json={"event": "create", "path": "/vault/bad-secret.md", "content": "x"},
            headers={"X-Webhook-Secret": bad_secret},
        )
        assert resp.status_code == 401, bad_secret


@patch("config.settings.obsidian_webhook_secret", "")
@patch("config.settings.auth_password", "hashed-password")
def test_webhook_jwt_fallback_rejects_no_token(client, db_session):
    """In production with auth_password set, webhook requires JWT when no secret configured."""
    resp = client.post(
        "/webhook/obsidian",
        json={
            "event": "create",
            "path": "/vault/jwt-fallback.md",
            "content": "test",
        },
    )
    assert resp.status_code == 401


@patch("config.settings.obsidian_webhook_secret", "")
@patch("config.settings.auth_password", "hashed-password")
def test_webhook_jwt_fallback_rejects_invalid_token(client, db_session):
    """Invalid JWT token is rejected when no webhook secret configured."""
    resp = client.post(
        "/webhook/obsidian",
        json={
            "event": "create",
            "path": "/vault/jwt-invalid.md",
            "content": "test",
        },
        headers={"Authorization": "Bearer invalid-token"},
    )
    assert resp.status_code == 401


# ── Payload validation & OpenAPI contract tests (#2047) ────────────────────────


@patch("config.settings.obsidian_webhook_secret", "")
@patch("config.settings.auth_password", "")
def test_webhook_rejects_malformed_payloads_with_422(client, db_session):
    """#2047: bounded Pydantic fields on POST /webhook/obsidian reject bad input with 422."""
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
        resp = client.post("/webhook/obsidian", json=bad)
        assert resp.status_code == 422, f"expected 422 for {bad!r}, got {resp.status_code}: {resp.text}"
        assert resp.json().get("detail")


def test_obsidian_webhook_openapi_contracts(client):
    """#2047: OpenAPI documents typed request & response models for the webhook endpoint."""
    schema = client.app.openapi()
    paths = schema["paths"]
    components = schema["components"]["schemas"]

    modern_post = paths["/webhook/obsidian"]["post"]
    assert (
        modern_post["requestBody"]["content"]["application/json"]["schema"]["$ref"]
        == "#/components/schemas/ObsidianWebhookIn"
    )
    assert (
        modern_post["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
        == "#/components/schemas/ObsidianWebhookOut"
    )
    modern_props = components["ObsidianWebhookIn"]["properties"]
    assert modern_props["path"]["maxLength"] == 4096
