"""Tests for middleware.body_size_limit and the streamed upload cap (#2273)."""

import io

import pytest
from config import settings
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from middleware.body_size_limit import BodySizeLimitMiddleware
from routers.upload import _UPLOAD_CHUNK_BYTES, _save_upload
from starlette.datastructures import Headers, UploadFile


def _build_app(max_bytes: int) -> tuple[FastAPI, dict]:
    """Minimal app with only the body-cap middleware installed.

    ``hits["count"]`` records how many times a handler ran — it proves a
    rejection happened ahead of routing/body parsing rather than inside it.
    """
    hits = {"count": 0}
    app = FastAPI()

    @app.post("/echo")
    async def echo(request: Request) -> dict:
        hits["count"] += 1
        body = await request.body()
        return {"size": len(body)}

    @app.post("/upload/file")
    async def upload_stub(request: Request) -> dict:
        hits["count"] += 1
        body = await request.body()
        return {"size": len(body)}

    app.add_middleware(BodySizeLimitMiddleware, max_bytes=max_bytes)
    return app, hits


def test_content_length_over_cap_rejected_before_routing():
    app, hits = _build_app(max_bytes=16)
    response = TestClient(app).post("/echo", content=b"x" * 100)
    assert response.status_code == 413
    assert response.json()["detail"] == "Request body too large"
    # The handler never ran: the Content-Length header alone decided (#2273).
    assert hits["count"] == 0


def test_chunked_body_over_cap_rejected_mid_stream():
    app, hits = _build_app(max_bytes=16)
    # An iterator body carries no Content-Length, so the cap is enforced on
    # the streamed chunks themselves.
    response = TestClient(app).post("/echo", content=iter([b"x" * 16, b"more-bytes"]))
    assert response.status_code == 413
    assert hits["count"] == 0


def test_body_at_cap_passes():
    app, hits = _build_app(max_bytes=16)
    response = TestClient(app).post("/echo", content=b"x" * 16)
    assert response.status_code == 200
    assert response.json() == {"size": 16}
    assert hits["count"] == 1


def test_json_body_under_cap_passes():
    app, _ = _build_app(max_bytes=16)
    response = TestClient(app).post("/echo", json={"a": 1})
    assert response.status_code == 200


def test_upload_route_exempt_from_global_cap():
    # /upload has its own upload_max_*_bytes streamed cap, so it is exempt
    # from the global JSON body cap — legit 50MB uploads must not 413 here.
    app, hits = _build_app(max_bytes=16)
    response = TestClient(app).post("/upload/file", content=b"x" * 100)
    assert response.status_code == 200
    assert response.json() == {"size": 100}
    assert hits["count"] == 1


def test_exempt_prefix_does_not_cover_similar_paths():
    # Segment-boundary match: "/uploadish" must not inherit /upload's exemption.
    app, hits = _build_app(max_bytes=16)
    response = TestClient(app).post("/uploadish", content=b"x" * 100)
    assert response.status_code == 413
    assert hits["count"] == 0


def test_real_app_json_route_rejects_oversized_body(client: TestClient):
    # End-to-end on the real middleware stack: a JSON route refuses a body
    # above request_max_body_bytes before parsing it (#2273).
    response = client.post("/notes", content=b"x" * (settings.request_max_body_bytes + 1))
    assert response.status_code == 413


# --- Streamed upload cap (_save_upload) ------------------------------------


class _CountingReader(io.BytesIO):
    """BytesIO that records cumulative bytes handed out via ``read()``."""

    def __init__(self, data: bytes):
        super().__init__(data)
        self.bytes_read = 0

    def read(self, size: int | None = -1) -> bytes:
        chunk = super().read(size)
        self.bytes_read += len(chunk)
        return chunk


@pytest.mark.asyncio
async def test_save_upload_rejects_oversized_body_without_full_read(tmp_path, monkeypatch):
    """An oversized upload aborts mid-stream: at most ``max_bytes`` + one
    chunk is ever read, instead of the client's full body (#2273)."""
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    max_bytes = 10
    payload = b"x" * (10 * 1024 * 1024)  # 10 MB of body
    reader = _CountingReader(payload)
    upload = UploadFile(file=reader, filename="big.txt", headers=Headers({"content-type": "text/plain"}))

    with pytest.raises(HTTPException) as exc_info:
        await _save_upload(upload, max_bytes, {"text/plain"})

    assert exc_info.value.status_code == 413
    # The read loop aborted as soon as the cap was crossed — it never
    # consumed the full 10 MB payload.
    assert max_bytes < reader.bytes_read <= max_bytes + _UPLOAD_CHUNK_BYTES


@pytest.mark.asyncio
async def test_save_upload_multi_chunk_body_succeeds(tmp_path, monkeypatch):
    """A body spanning several read chunks is joined losslessly and still
    passes magic validation."""
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    payload = b"a" * (_UPLOAD_CHUNK_BYTES + 123)  # crosses a chunk boundary
    upload = UploadFile(
        file=io.BytesIO(payload),
        filename="notes.txt",
        headers=Headers({"content-type": "text/plain"}),
    )

    result = await _save_upload(upload, len(payload), {"text/plain"})

    assert result["size"] == len(payload)
    stored = tmp_path / result["url"].rsplit("/", 1)[-1]
    assert stored.read_bytes() == payload


def test_upload_file_size_limit_enforced_via_http(client: TestClient, monkeypatch):
    """Existing cap still applies through the full stack after the streamed
    read: a body over upload_max_file_bytes returns 413, not a stored file."""
    monkeypatch.setattr(settings, "upload_max_file_bytes", 10)
    response = client.post(
        "/upload/file",
        files={"file": ("big.txt", io.BytesIO(b"x" * 100), "text/plain")},
    )
    assert response.status_code == 413
