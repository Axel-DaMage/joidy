"""Router tests for the file upload endpoints (#13)."""

import io
from pathlib import Path

from config import settings
from fastapi.testclient import TestClient


def _upload_dir() -> Path:
    """The directory the /uploads StaticFiles mount was built with."""
    path = Path(settings.upload_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def test_upload_image_succeeds(client: TestClient):
    png_data = b"\x89PNG\r\n\x1a\n" + b"fake-png-data"
    response = client.post(
        "/upload/image",
        files={"file": ("test.png", io.BytesIO(png_data), "image/png")},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["url"].startswith("/uploads/")
    assert data["filename"].endswith(".png")
    assert data["mime"] == "image/png"
    assert data["size"] == len(png_data)


def test_upload_image_magic_bytes_mismatch_rejected(client: TestClient):
    # Client claims PNG but payload is an executable — must be rejected.
    response = client.post(
        "/upload/image",
        files={"file": ("evil.png", io.BytesIO(b"MZ\x90\x00binary"), "image/png")},
    )
    assert response.status_code == 400


def test_upload_image_invalid_type_rejected(client: TestClient):
    response = client.post(
        "/upload/image",
        files={"file": ("test.exe", io.BytesIO(b"binary"), "application/octet-stream")},
    )
    assert response.status_code == 400


def test_upload_file_succeeds(client: TestClient):
    content = b"hello world this is a text file"
    response = client.post(
        "/upload/file",
        files={"file": ("notes.txt", io.BytesIO(content), "text/plain")},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["url"].startswith("/uploads/")
    assert data["mime"] == "text/plain"
    assert data["size"] == len(content)


def test_upload_file_invalid_type_rejected(client: TestClient):
    response = client.post(
        "/upload/file",
        files={"file": ("malware.exe", io.BytesIO(b"bad"), "application/x-msdownload")},
    )
    assert response.status_code == 400


def test_upload_dir_creation_failure_returns_503(client: TestClient, tmp_path, monkeypatch):
    """#2352: an unwritable/misconfigured UPLOAD_DIR surfaces as 503, not a
    bare 500 stack trace."""
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("a regular file occupies the upload parent path")
    monkeypatch.setattr(settings, "upload_dir", str(blocker / "uploads"))

    png_data = b"\x89PNG\r\n\x1a\n" + b"fake-png-data"
    response = client.post(
        "/upload/image",
        files={"file": ("test.png", io.BytesIO(png_data), "image/png")},
    )
    assert response.status_code == 503
    assert response.json()["detail"] == "upload storage unavailable"


def test_upload_file_size_limit_enforced(client: TestClient, monkeypatch):
    # Lower the limit to 10 bytes so we can exceed it trivially.
    from config import settings

    monkeypatch.setattr(settings, "upload_max_file_bytes", 10)

    response = client.post(
        "/upload/file",
        files={"file": ("big.txt", io.BytesIO(b"x" * 100), "text/plain")},
    )
    assert response.status_code == 413


def test_upload_image_size_limit_enforced(client: TestClient, monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "upload_max_image_bytes", 5)

    response = client.post(
        "/upload/image",
        files={"file": ("big.png", io.BytesIO(b"x" * 50), "image/png")},
    )
    assert response.status_code == 413


# --- Stored-XSS hardening (#1279) ------------------------------------------


def test_upload_html_filename_stored_with_safe_extension(client: TestClient):
    # A text/plain payload passes magic validation (UTF-8 text), but the stored
    # extension must come from the validated MIME type — never the filename —
    # so "evil.html" can no longer be served inline as text/html.
    payload = b"<html><script>alert(1)</script></html>"
    response = client.post(
        "/upload/file",
        files={"file": ("evil.html", io.BytesIO(payload), "text/plain")},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["filename"].endswith(".txt")
    assert data["url"].endswith(".txt")

    # Defense in depth: the file on disk carries no .html anywhere.
    stored = _upload_dir() / Path(data["url"]).name
    try:
        assert stored.suffix == ".txt"
        assert stored.read_bytes() == payload
    finally:
        stored.unlink(missing_ok=True)


def test_upload_image_extension_derived_from_mime_not_filename(client: TestClient):
    # Same rule for images: a validated PNG named "photo.html" is stored .png.
    png_data = b"\x89PNG\r\n\x1a\n" + b"fake-png-data"
    response = client.post(
        "/upload/image",
        files={"file": ("photo.html", io.BytesIO(png_data), "image/png")},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["filename"].endswith(".png")
    assert data["url"].endswith(".png")

    stored = _upload_dir() / Path(data["url"]).name
    stored.unlink(missing_ok=True)


def test_uploaded_file_served_as_attachment_with_nosniff(client: TestClient):
    # Non-image uploads must download, never render inline in the API origin.
    response = client.post(
        "/upload/file",
        files={"file": ("notes.txt", io.BytesIO(b"plain text body"), "text/plain")},
    )
    assert response.status_code == 200
    url = response.json()["url"]
    stored = _upload_dir() / Path(url).name
    try:
        get = client.get(url)
        assert get.status_code == 200
        assert get.headers["x-content-type-options"] == "nosniff"
        assert get.headers["content-disposition"] == "attachment"
    finally:
        stored.unlink(missing_ok=True)


def test_uploaded_image_served_inline_with_nosniff(client: TestClient):
    # Validated raster images still display inline (notes embed them via
    # markdown), but always with nosniff so the declared type is authoritative.
    png_data = b"\x89PNG\r\n\x1a\n" + b"fake-png-data"
    response = client.post(
        "/upload/image",
        files={"file": ("pic.png", io.BytesIO(png_data), "image/png")},
    )
    assert response.status_code == 200
    url = response.json()["url"]
    stored = _upload_dir() / Path(url).name
    try:
        get = client.get(url)
        assert get.status_code == 200
        assert get.headers["x-content-type-options"] == "nosniff"
        assert "attachment" not in get.headers.get("content-disposition", "")
        assert get.headers["content-type"].startswith("image/png")
    finally:
        stored.unlink(missing_ok=True)


def test_legacy_html_upload_served_as_attachment(client: TestClient):
    # Pre-fix deployments may already hold .html files in the upload dir.
    # They must be attachment-served even though their extension says HTML.
    evil = _upload_dir() / "legacy_evil.html"
    evil.write_text("<html><script>alert(1)</script></html>")
    try:
        get = client.get("/uploads/legacy_evil.html")
        assert get.status_code == 200
        assert get.headers["x-content-type-options"] == "nosniff"
        assert get.headers["content-disposition"] == "attachment"
    finally:
        evil.unlink(missing_ok=True)


def test_uploads_require_auth(client: TestClient, persisted_env: Path):
    # With AUTH_PASSWORD configured, /uploads demands a valid JWT — via the
    # Authorization header or the ?token= query param used by <img>/<a> embeds
    # (same pattern as /ws). Unauthenticated requests get 401 (#1279).
    persisted_env.write_text("AUTH_PASSWORD=testpass\nSECRET_KEY=test-secret-key-for-upload-tests\n")

    target = _upload_dir() / "authcheck.txt"
    target.write_text("secret contents")
    try:
        assert client.get("/uploads/authcheck.txt").status_code == 401
        assert client.get("/uploads/authcheck.txt?token=bogus").status_code == 401
        bad = client.get(
            "/uploads/authcheck.txt",
            headers={"Authorization": "Bearer bogus"},
        )
        assert bad.status_code == 401

        from services.auth_service import create_access_token

        token = create_access_token(1)
        ok_query = client.get(f"/uploads/authcheck.txt?token={token}")
        assert ok_query.status_code == 200
        assert ok_query.headers["x-content-type-options"] == "nosniff"

        ok_header = client.get(
            "/uploads/authcheck.txt",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert ok_header.status_code == 200
        assert ok_header.content == b"secret contents"
    finally:
        target.unlink(missing_ok=True)


# --- Active/deleted user enforcement (#2674) ---------------------------------
#
# The JWT signature alone says nothing about admin actions: /uploads re-checks
# the resolved account's users row, exactly like get_current_user — a
# deactivated account gets the same 403 ``Account disabled`` require_user
# returns, a deleted one (missing row on a seeded table) 401. An empty users
# table preserves the legacy single-user mode — covered by
# test_uploads_require_auth above.


def _seed_upload_user(db_session, *, username: str, is_active: bool = True):
    """Insert a ``users`` row and return it."""
    from models.user import User, UserRole

    user = User(username=username, password_hash="", role=UserRole.EDITOR, is_active=is_active)
    db_session.add(user)
    db_session.commit()
    return user


def test_uploads_reject_deactivated_user(client: TestClient, db_session, persisted_env: Path):
    """#2674: a deactivated account's still-valid JWT gets 403 on /uploads —
    via both the ?token= query param and the Authorization header."""
    persisted_env.write_text("AUTH_PASSWORD=testpass\nSECRET_KEY=test-secret-key-for-upload-tests\n")

    user = _seed_upload_user(db_session, username="deactivated", is_active=False)

    from services.auth_service import create_access_token

    token = create_access_token(user_id=user.id, username=user.username, role=user.role.value)

    target = _upload_dir() / "deactivated-check.txt"
    target.write_text("secret contents")
    try:
        resp = client.get(f"/uploads/deactivated-check.txt?token={token}")
        assert resp.status_code == 403
        assert resp.json()["detail"] == "Account disabled"

        resp = client.get(
            "/uploads/deactivated-check.txt",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 403
        assert resp.json()["detail"] == "Account disabled"
    finally:
        target.unlink(missing_ok=True)


def test_uploads_reject_deleted_user(client: TestClient, db_session, persisted_env: Path):
    """#2674: a token for a deleted account (missing row on a seeded users
    table) fails closed with 401."""
    persisted_env.write_text("AUTH_PASSWORD=testpass\nSECRET_KEY=test-secret-key-for-upload-tests\n")

    user = _seed_upload_user(db_session, username="ghost")
    # A second row keeps the users table non-empty so the missing row is
    # unambiguously a deletion, not the legacy unseeded mode.
    _seed_upload_user(db_session, username="survivor")

    from services.auth_service import create_access_token

    token = create_access_token(user_id=user.id, username=user.username, role=user.role.value)

    db_session.delete(user)
    db_session.commit()

    target = _upload_dir() / "deleted-check.txt"
    target.write_text("secret contents")
    try:
        resp = client.get(f"/uploads/deleted-check.txt?token={token}")
        assert resp.status_code == 401
        assert resp.json()["detail"] == "Not authenticated"
    finally:
        target.unlink(missing_ok=True)


def test_uploads_serve_active_seeded_user(client: TestClient, db_session, persisted_env: Path):
    """A seeded, still-active account keeps reading its uploads — the row
    check passes through to the normal file response."""
    persisted_env.write_text("AUTH_PASSWORD=testpass\nSECRET_KEY=test-secret-key-for-upload-tests\n")

    user = _seed_upload_user(db_session, username="active")

    from services.auth_service import create_access_token

    token = create_access_token(user_id=user.id, username=user.username, role=user.role.value)

    target = _upload_dir() / "active-check.txt"
    target.write_text("secret contents")
    try:
        resp = client.get(f"/uploads/active-check.txt?token={token}")
        assert resp.status_code == 200
        assert resp.content == b"secret contents"
        assert resp.headers["x-content-type-options"] == "nosniff"
    finally:
        target.unlink(missing_ok=True)


def test_uploads_dev_bypass_is_loopback_only(client: TestClient, monkeypatch):
    """#2674 review follow-up: the /uploads dev bypass now mirrors
    get_current_user — a non-loopback dev client must present a token like
    any authenticated deployment instead of reading uploads unauthenticated."""
    monkeypatch.setattr(settings, "auth_password", "")
    monkeypatch.setattr(settings, "app_env", "development")

    from main import app

    remote = TestClient(app, client=("203.0.113.9", 4321))

    target = _upload_dir() / "loopback-check.txt"
    target.write_text("secret contents")
    try:
        # Loopback (the shared `client` fixture's peer) still bypasses.
        assert client.get("/uploads/loopback-check.txt").status_code == 200
        # The same request from a LAN peer no longer does.
        assert remote.get("/uploads/loopback-check.txt").status_code == 401
    finally:
        target.unlink(missing_ok=True)


def test_uploads_dev_bypass_rejects_deactivated_bootstrap_user(client: TestClient, db_session, monkeypatch):
    """The dev bypass resolves user 1 — a seeded, deactivated bootstrap row
    is still rejected (403), mirroring get_current_user (#2674)."""
    monkeypatch.setattr(settings, "auth_password", "")
    monkeypatch.setattr(settings, "app_env", "development")

    from models.user import User, UserRole

    db_session.add(User(id=1, username="bootstrap", password_hash="", role=UserRole.ADMIN, is_active=False))
    db_session.commit()

    target = _upload_dir() / "bootstrap-check.txt"
    target.write_text("secret contents")
    try:
        resp = client.get("/uploads/bootstrap-check.txt")
        assert resp.status_code == 403
        assert resp.json()["detail"] == "Account disabled"
    finally:
        target.unlink(missing_ok=True)
