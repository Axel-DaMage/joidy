"""Tests for Obsidian sync state and webhook endpoint."""

import logging
from datetime import UTC, datetime
from unittest.mock import patch


@patch("config.settings.obsidian_webhook_secret", "super-secret")
def test_obsidian_webhook_requires_secret(client):
    resp = client.post(
        "/webhook/obsidian/legacy?secret=wrong",
        json={
            "note_id": 1,
            "path": "/vault/note.md",
            "remote_mtime": 1_700_000_000,
        },
    )
    assert resp.status_code == 401


from models.sync_state import SyncState


def _create_note(db_session, note_id):
    """Create a parent Note so SyncState's FK constraint is satisfied on PostgreSQL."""
    from models.note import Note

    note = db_session.query(Note).filter_by(id=note_id).first()
    if note is None:
        note = Note(id=note_id, title=f"Test Note {note_id}", content="", source="obsidian")
        db_session.add(note)
        db_session.commit()
    return note


def _create_auto_note(db_session):
    """Create a note with an auto-assigned id — collision-proof against rows
    leaked by earlier tests in the same SQLite session."""
    from models.note import Note

    note = Note(title="Fail-closed note", content="", source="obsidian")
    db_session.add(note)
    db_session.flush()
    db_session.commit()
    return note


@patch("config.settings.obsidian_webhook_secret", "")
@patch("config.settings.auth_password", "")
def test_obsidian_webhook_unconfigured_accepts_any(client, db_session):
    _create_note(db_session, 1)
    resp = client.post(
        "/webhook/obsidian/legacy",
        json={
            "note_id": 1,
            "path": "/vault/note.md",
            "remote_mtime": 1_700_000_000,
        },
    )
    assert resp.status_code == 200

    sync = db_session.query(SyncState).filter_by(note_id=1).first()
    assert sync is not None
    assert sync.remote_mtime is not None
    # DateTime columns store naive UTC; compare against the UTC wall time.
    expected = datetime.fromtimestamp(1_700_000_000, tz=UTC).replace(tzinfo=None)
    assert sync.remote_mtime == expected


def test_sync_state_model_exists():
    assert SyncState.__tablename__ == "sync_state"


@patch("config.settings.obsidian_webhook_secret", "test-secret")
def test_obsidian_webhook_detects_conflict(client, db_session):
    _create_note(db_session, 2)
    sync = SyncState(
        note_id=2,
        local_mtime=datetime.fromtimestamp(1_600_000_000, tz=UTC).replace(tzinfo=None),
    )
    db_session.add(sync)
    db_session.commit()

    resp = client.post(
        "/webhook/obsidian/legacy?secret=test-secret",
        json={
            "note_id": 2,
            "path": "/vault/note.md",
            "remote_mtime": 1_700_000_000,
        },
    )
    assert resp.status_code == 200
    assert resp.json()["conflict"] is True

    updated = db_session.query(SyncState).filter_by(note_id=2).first()
    assert updated.conflict is True


@patch("config.settings.obsidian_webhook_secret", "")
@patch("config.settings.auth_password", "")
def test_obsidian_webhook_conflict_flag_fail_closed(client, db_session):
    """#1314 — without OBSIDIAN_WEBHOOK_SECRET configured, the legacy endpoint
    still records mtimes but must never write the conflict flag (it would arm
    a keep_remote vault read)."""
    note = _create_auto_note(db_session)
    sync = SyncState(
        note_id=note.id,
        local_mtime=datetime.fromtimestamp(1_600_000_000, tz=UTC).replace(tzinfo=None),
    )
    db_session.add(sync)
    db_session.commit()

    resp = client.post(
        "/webhook/obsidian/legacy",
        json={
            "note_id": note.id,
            "path": "/vault/note.md",
            "remote_mtime": 1_700_000_000,
        },
    )
    assert resp.status_code == 200
    assert resp.json()["conflict"] is False

    updated = db_session.query(SyncState).filter_by(note_id=note.id).first()
    assert updated.conflict is False
    # Bookkeeping is still honored — only the flag write is gated.
    assert updated.remote_mtime == datetime.fromtimestamp(1_700_000_000, tz=UTC).replace(tzinfo=None)


@patch("config.settings.obsidian_webhook_secret", "test-secret")
def test_obsidian_webhook_no_conflict_when_mtimes_match(client, db_session):
    _create_note(db_session, 3)
    mtime = 1_700_000_000
    sync = SyncState(
        note_id=3,
        local_mtime=datetime.fromtimestamp(mtime, tz=UTC).replace(tzinfo=None),
    )
    db_session.add(sync)
    db_session.commit()

    resp = client.post(
        "/webhook/obsidian/legacy?secret=test-secret",
        json={
            "note_id": 3,
            "path": "/vault/note.md",
            "remote_mtime": mtime,
        },
    )
    assert resp.status_code == 200
    assert resp.json()["conflict"] is False

    updated = db_session.query(SyncState).filter_by(note_id=3).first()
    assert updated.conflict is False


# ── New webhook endpoint tests (create/update/delete) ──────────────────────────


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
        "/webhook/obsidian?secret=test-secret",
        json={
            "event": "create",
            "path": "/vault/valid-secret.md",
            "content": "test content",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["action"] == "created"


@patch("config.settings.obsidian_webhook_secret", "test-secret")
def test_webhook_accepts_x_webhook_secret_header(client, db_session):
    """#1288: the preferred transport for the webhook secret is the
    X-Webhook-Secret header."""
    resp = client.post(
        "/webhook/obsidian",
        json={
            "event": "create",
            "path": "/vault/header-secret.md",
            "content": "test content",
        },
        headers={"X-Webhook-Secret": "test-secret"},
    )
    assert resp.status_code == 200
    assert resp.json()["action"] == "created"


@patch("config.settings.obsidian_webhook_secret", "test-secret")
def test_webhook_rejects_wrong_secret_of_any_length(client, db_session):
    """#1288: hmac.compare_digest rejects mismatched secrets of any length —
    short, prefix-matching and longer guesses all get 401."""
    for bad_secret in ("x", "test-secre", "test-secret-extra"):
        resp = client.post(
            "/webhook/obsidian",
            json={"event": "create", "path": "/vault/bad-secret.md", "content": "x"},
            headers={"X-Webhook-Secret": bad_secret},
        )
        assert resp.status_code == 401, bad_secret


@patch("config.settings.obsidian_webhook_secret", "test-secret")
def test_webhook_query_secret_still_works_but_warns(client, db_session, caplog):
    """#1288: ?secret= is deprecated — kept working for backward compat but
    logs a deprecation warning."""
    with caplog.at_level(logging.WARNING, logger="routers.obsidian"):
        resp = client.post(
            "/webhook/obsidian?secret=test-secret",
            json={"event": "create", "path": "/vault/deprecated.md", "content": "x"},
        )
    assert resp.status_code == 200
    assert "deprecated" in caplog.text


@patch("config.settings.obsidian_webhook_secret", "test-secret")
def test_webhook_header_secret_no_deprecation_warning(client, db_session, caplog):
    with caplog.at_level(logging.WARNING, logger="routers.obsidian"):
        resp = client.post(
            "/webhook/obsidian",
            json={"event": "create", "path": "/vault/header-ok.md", "content": "x"},
            headers={"X-Webhook-Secret": "test-secret"},
        )
    assert resp.status_code == 200
    assert "deprecated" not in caplog.text


@patch("config.settings.obsidian_webhook_secret", "test-secret")
def test_webhook_header_takes_precedence_over_query(client, db_session):
    """When both transports carry a secret, the header wins."""
    resp = client.post(
        "/webhook/obsidian?secret=wrong",
        json={"event": "create", "path": "/vault/precedence.md", "content": "x"},
        headers={"X-Webhook-Secret": "test-secret"},
    )
    assert resp.status_code == 200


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
def test_legacy_webhook_rejects_malformed_payloads_with_422(client, db_session):
    """#2047: malformed legacy webhook bodies return 422, never 500."""
    bad_payloads = [
        {},
        {"note_id": None},
        {"note_id": 0},
        {"note_id": -5},
        {"note_id": True},
        {"note_id": "not-an-int"},
        {"note_id": 1, "remote_mtime": "not-a-timestamp"},
        {"note_id": 1, "remote_mtime": True},
        {"note_id": 1, "remote_mtime": {"nested": 123}},
        {"note_id": 1, "remote_mtime": -1},
        {"note_id": 1, "remote_mtime": 10**20},
        {"note_id": 1, "path": "a" * 4097},
        "not-a-json-object",
        [1, 2, 3],
    ]
    for bad in bad_payloads:
        resp = client.post("/webhook/obsidian/legacy", json=bad)
        assert resp.status_code == 422, f"expected 422 for {bad!r}, got {resp.status_code}: {resp.text}"
        assert resp.json().get("detail")


@patch("config.settings.obsidian_webhook_secret", "")
@patch("config.settings.auth_password", "")
def test_legacy_webhook_accepts_float_and_missing_remote_mtime(client, db_session):
    """#2047: valid float remote_mtime and omitted remote_mtime succeed."""
    note = _create_auto_note(db_session)

    resp = client.post(
        "/webhook/obsidian/legacy",
        json={"note_id": note.id, "path": "/vault/float.md", "remote_mtime": 1_700_000_000.5},
    )
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "note_id": note.id, "conflict": False}

    resp_none = client.post("/webhook/obsidian/legacy", json={"note_id": note.id})
    assert resp_none.status_code == 200
    assert resp_none.json() == {"status": "ok", "note_id": note.id, "conflict": False}

    resp_zero = client.post("/webhook/obsidian/legacy", json={"note_id": note.id, "remote_mtime": 0})
    assert resp_zero.status_code == 200
    assert resp_zero.json() == {"status": "ok", "note_id": note.id, "conflict": False}
    sync = db_session.query(SyncState).filter_by(note_id=note.id).first()
    assert sync is not None and sync.remote_mtime is None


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
    """#2047: OpenAPI documents typed request & response models for both webhook endpoints."""
    schema = client.app.openapi()
    paths = schema["paths"]
    components = schema["components"]["schemas"]

    legacy_post = paths["/webhook/obsidian/legacy"]["post"]
    legacy_req_ref = legacy_post["requestBody"]["content"]["application/json"]["schema"]["$ref"]
    assert legacy_req_ref == "#/components/schemas/ObsidianLegacyWebhookIn"
    legacy_resp_ref = legacy_post["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
    assert legacy_resp_ref == "#/components/schemas/ObsidianLegacyWebhookOut"

    legacy_props = components["ObsidianLegacyWebhookIn"]["properties"]
    assert legacy_props["note_id"]["minimum"] == 1
    assert "remote_mtime" in legacy_props
    assert {"type": "number", "minimum": 0, "maximum": 253_402_300_799} in legacy_props["remote_mtime"]["anyOf"]
    assert "ge" not in legacy_props["remote_mtime"] and "le" not in legacy_props["remote_mtime"]
    assert "path" in legacy_props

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
