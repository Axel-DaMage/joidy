"""Router tests for vault-native attachments (#2495).

``POST /upload/{image,file}?target=vault`` writes into the vault attachments
dir through the confined-path helpers, and ``GET /vault/files/{path}``
streams vault files back with the same auth + hardening contract as the
``/uploads`` mount (#1279).
"""

import io
import os
from pathlib import Path

from config import settings
from fastapi.testclient import TestClient

PNG = b"\x89PNG\r\n\x1a\n" + b"fake-png-data"


def _vault() -> Path:
    """The per-test vault root installed by the autouse _isolated_vault fixture."""
    return Path(settings.obsidian_vault_path)


def _upload_vault_image(client: TestClient, name: str = "pic.png"):
    return client.post(
        "/upload/image?target=vault",
        files={"file": (name, io.BytesIO(PNG), "image/png")},
    )


# ── Upload target=vault ──────────────────────────────────────────────────


def test_upload_image_vault_writes_into_attachments_dir(client: TestClient):
    response = _upload_vault_image(client)
    assert response.status_code == 200
    data = response.json()
    assert data["target"] == "vault"
    assert data["vault_path"].startswith("attachments/")
    assert data["url"] == f"/vault/files/{data['vault_path']}"
    assert data["markdown"] == f"![{data['filename']}]({data['vault_path']})"
    assert data["mime"] == "image/png"
    assert data["size"] == len(PNG)

    stored = _vault() / data["vault_path"]
    assert stored.is_file()
    assert stored.read_bytes() == PNG


def test_upload_file_vault_writes_into_attachments_dir(client: TestClient):
    content = b"plain text attachment"
    response = client.post(
        "/upload/file?target=vault",
        files={"file": ("notes.txt", io.BytesIO(content), "text/plain")},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["vault_path"].startswith("attachments/")
    # Non-image files insert a link, not an image embed.
    assert data["markdown"].startswith("[")
    stored = _vault() / data["vault_path"]
    assert stored.read_bytes() == content


def test_upload_vault_default_target_is_uploads(client: TestClient):
    # Back-compat (#2495 migration criterion): no target → legacy /uploads.
    response = client.post(
        "/upload/image",
        files={"file": ("pic.png", io.BytesIO(PNG), "image/png")},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["url"].startswith("/uploads/")
    assert "vault_path" not in data
    assert not (_vault() / "attachments").exists()


def test_upload_vault_size_limit_still_enforced(client: TestClient, monkeypatch):
    monkeypatch.setattr(settings, "upload_max_image_bytes", 5)
    response = _upload_vault_image(client)
    assert response.status_code == 413


def test_upload_vault_type_policy_still_enforced(client: TestClient):
    response = client.post(
        "/upload/image?target=vault",
        files={"file": ("evil.png", io.BytesIO(b"MZ\x90\x00binary"), "image/png")},
    )
    assert response.status_code == 400
    assert not (_vault() / "attachments").exists()


def test_upload_vault_extension_derived_from_mime(client: TestClient):
    # Same stored-XSS rule as /uploads (#1279): the filename suffix is ignored.
    response = _upload_vault_image(client, name="photo.html")
    assert response.status_code == 200
    data = response.json()
    assert data["filename"].endswith(".png")
    assert data["vault_path"].endswith(".png")


def test_upload_vault_custom_attachments_folder(client: TestClient, monkeypatch):
    monkeypatch.setattr(settings, "vault_attachments_folder", "Media/Files")
    response = _upload_vault_image(client)
    assert response.status_code == 200
    assert response.json()["vault_path"].startswith("Media/Files/")
    assert (_vault() / response.json()["vault_path"]).is_file()


def test_upload_vault_unsafe_attachments_folder_falls_back(client: TestClient, monkeypatch):
    # A hostile .env value never escapes the vault — validate_managed_folder
    # loudly falls back to the default (#2481 pattern).
    monkeypatch.setattr(settings, "vault_attachments_folder", "../escape")
    response = _upload_vault_image(client)
    assert response.status_code == 200
    assert response.json()["vault_path"].startswith("attachments/")


def test_upload_vault_no_vault_configured(client: TestClient, monkeypatch):
    monkeypatch.setattr(settings, "obsidian_vault_path", "")
    response = _upload_vault_image(client)
    assert response.status_code == 503


# ── GET /vault/files/{path} ──────────────────────────────────────────────


def test_vault_files_serves_image_inline(client: TestClient):
    response = _upload_vault_image(client)
    data = response.json()

    get = client.get(data["url"])
    assert get.status_code == 200
    assert get.content == PNG
    assert get.headers["content-type"].startswith("image/png")
    assert get.headers["x-content-type-options"] == "nosniff"
    assert "attachment" not in get.headers.get("content-disposition", "")


def test_vault_files_serves_non_image_as_attachment(client: TestClient):
    target = _vault() / "attachments" / "doc.txt"
    target.parent.mkdir(parents=True)
    target.write_text("hello")

    get = client.get("/vault/files/attachments/doc.txt")
    assert get.status_code == 200
    assert get.headers["x-content-type-options"] == "nosniff"
    assert get.headers["content-disposition"].startswith("attachment")


def test_vault_files_active_content_downloads(client: TestClient):
    # A .html/.svg file planted in the vault must never render inline in the
    # API origin — it downloads with nosniff (stored-XSS parity, #1279).
    target = _vault() / "attachments" / "page.html"
    target.parent.mkdir(parents=True)
    target.write_text("<script>alert(1)</script>")

    get = client.get("/vault/files/attachments/page.html")
    assert get.status_code == 200
    assert get.headers["x-content-type-options"] == "nosniff"
    assert get.headers["content-disposition"].startswith("attachment")


def test_vault_files_bare_name_resolves_attachments_dir(client: TestClient):
    # Obsidian ![[name.png]] embeds carry no directory — bare names resolve
    # against the attachments folder first.
    target = _vault() / "attachments" / "bare.png"
    target.parent.mkdir(parents=True)
    target.write_bytes(PNG)

    get = client.get("/vault/files/bare.png")
    assert get.status_code == 200
    assert get.content == PNG


def test_vault_files_bare_name_falls_back_to_vault_root(client: TestClient):
    target = _vault() / "rootfile.pdf"
    target.write_bytes(b"%PDF-1.4 fake")

    get = client.get("/vault/files/rootfile.pdf")
    assert get.status_code == 200
    assert get.content == b"%PDF-1.4 fake"


def test_vault_files_traversal_rejected(client: TestClient):
    # %2e%2e is decoded by the router into real ".." segments — confinement
    # must refuse them (and a prefix-confusion sibling must not leak either).
    for encoded in (
        "/vault/files/%2e%2e/%2e%2e/etc/passwd",
        "/vault/files/attachments/%2e%2e/%2e%2e/secret.txt",
    ):
        assert client.get(encoded).status_code == 404


def test_vault_files_hidden_segments_rejected(client: TestClient):
    # .obsidian/.git-style internals are never servable (#1313 parity).
    hidden = _vault() / ".git" / "config"
    hidden.parent.mkdir(parents=True)
    hidden.write_text("secret")
    assert client.get("/vault/files/.git/config").status_code == 404


def test_vault_files_symlink_escape_rejected(client: TestClient):
    # A symlink planted inside the vault pointing outside is refused —
    # realpath confinement + O_NOFOLLOW open (#1287, #2148).
    outside = _vault().parent / "outside-secret.txt"
    outside.write_text("outside")
    link_dir = _vault() / "attachments"
    link_dir.mkdir(parents=True)
    (link_dir / "evil.png").symlink_to(outside)

    assert client.get("/vault/files/attachments/evil.png").status_code == 404


def test_vault_files_missing_returns_404(client: TestClient):
    assert client.get("/vault/files/attachments/nonexistent.png").status_code == 404


def test_vault_files_require_auth(client: TestClient, persisted_env: Path):
    # With AUTH_PASSWORD configured the endpoint demands a valid JWT — Bearer
    # header or ?token= query param, same contract as /uploads (#1279).
    persisted_env.write_text("AUTH_PASSWORD=testpass\nSECRET_KEY=test-secret-key-for-upload-tests\n")

    target = _vault() / "attachments" / "authcheck.txt"
    target.parent.mkdir(parents=True)
    target.write_text("secret contents")

    assert client.get("/vault/files/attachments/authcheck.txt").status_code == 401
    assert client.get("/vault/files/attachments/authcheck.txt?token=bogus").status_code == 401
    bad = client.get(
        "/vault/files/attachments/authcheck.txt",
        headers={"Authorization": "Bearer bogus"},
    )
    assert bad.status_code == 401

    from services.auth_service import create_access_token

    token = create_access_token(1)
    ok_query = client.get(f"/vault/files/attachments/authcheck.txt?token={token}")
    assert ok_query.status_code == 200
    assert ok_query.headers["x-content-type-options"] == "nosniff"

    ok_header = client.get(
        "/vault/files/attachments/authcheck.txt",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert ok_header.status_code == 200
    assert ok_header.content == b"secret contents"


# ── Binary confined opens (#2495) ────────────────────────────────────────


def test_open_confined_vault_file_binary_roundtrip():
    from services.vault_paths import open_confined_vault_file

    dest = _vault() / "attachments" / "bin.dat"
    resolved = os.path.realpath(dest)
    with open_confined_vault_file(resolved, "wb", create_parents=True) as f:
        f.write(b"\x00\x01binary\xff")
    with open_confined_vault_file(resolved, "rb") as f:
        assert f.read() == b"\x00\x01binary\xff"
