"""joidy upload image/file — vault-native attachments (#2495)."""

import httpx

from tests.conftest import combined, output_json

VAULT_RESP = {
    "url": "/vault/files/attachments/ab12cd34_pic.png",
    "vault_path": "attachments/ab12cd34_pic.png",
    "markdown": "![pic.png](attachments/ab12cd34_pic.png)",
    "filename": "pic.png",
    "mime": "image/png",
    "size": 4,
    "target": "vault",
}


def test_upload_image_defaults_to_vault_target(invoke, api, tmp_path):
    src = tmp_path / "pic.png"
    src.write_bytes(b"\x89PNG")
    api.respond["fn"] = lambda req: httpx.Response(200, json=VAULT_RESP)
    result = invoke("upload", "image", str(src))
    assert result.exit_code == 0, combined(result)
    req = api.records[-1]
    assert req.method == "POST"
    assert req.url.path == "/upload/image"
    assert req.url.params["target"] == "vault"
    # Multipart body carries the file bytes and declared MIME.
    assert b"multipart/form-data" in req.headers["content-type"].encode()
    assert b"\x89PNG" in req.content
    assert output_json(result)["vault_path"] == "attachments/ab12cd34_pic.png"


def test_upload_image_uploads_target(invoke, api, tmp_path):
    src = tmp_path / "pic.png"
    src.write_bytes(b"\x89PNG")
    api.respond["fn"] = lambda req: httpx.Response(200, json={"url": "/uploads/x.png"})
    result = invoke("upload", "image", str(src), "--target", "uploads")
    assert result.exit_code == 0, combined(result)
    assert api.records[-1].url.params["target"] == "uploads"


def test_upload_file_sends_guessed_mime(invoke, api, tmp_path):
    src = tmp_path / "notes.txt"
    src.write_bytes(b"hello")
    api.respond["fn"] = lambda req: httpx.Response(200, json=VAULT_RESP)
    result = invoke("upload", "file", str(src))
    assert result.exit_code == 0, combined(result)
    req = api.records[-1]
    assert req.url.path == "/upload/file"
    assert b"text/plain" in req.content


def test_upload_rejects_unknown_target(invoke, tmp_path):
    src = tmp_path / "pic.png"
    src.write_bytes(b"\x89PNG")
    result = invoke("upload", "image", str(src), "--target", "nowhere")
    assert result.exit_code == 2


def test_upload_missing_file_fails_usage(invoke):
    result = invoke("upload", "image", "/nonexistent/pic.png")
    assert result.exit_code == 2
