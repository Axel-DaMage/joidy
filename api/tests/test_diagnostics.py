"""Tests for the /diagnostics surface (#2553).

Covers:
- the secret-redaction scrubber (denylist keys, Bearer tokens, URL creds),
- log-path confinement (whitelist + symlink/traversal defense-in-depth),
- tail_log filtering (level floor, search, line cap, truncation),
- backend log-level validation,
- router wiring (auth dependency, 404 for missing logs).
"""

import asyncio
import json
import logging
import os

import pytest
from fastapi.testclient import TestClient
from services import diagnostics_service as diag

# ── Redaction scrubber ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "secret_key",
    [
        "SECRET_KEY",
        "INTERNAL_SECRET",
        "GITHUB_TOKEN",
        "GEMINI_API_KEY",
        "AUTH_PASSWORD",
        "VAPID_PRIVATE_KEY",
        "POSTGRES_PASSWORD",
        "SESSION_SECRET",
        "OAUTH_CREDENTIAL",
        "OPENAI_APIKEY",
    ],
)
def test_is_sensitive_key_denylist(secret_key: str):
    assert diag.is_sensitive_key(secret_key)


@pytest.mark.parametrize(
    "safe_key",
    ["APP_ENV", "LOG_DIR", "LOG_LEVEL", "BIND_ADDR", "USER_TIMEZONE", "GITHUB_CLIENT_ID"],
)
def test_is_sensitive_key_allows_safe_names(safe_key: str):
    assert not diag.is_sensitive_key(safe_key)


def test_scrub_env_pair():
    out = diag.scrub_text("failed with GEMINI_API_KEY=AIzaSyABC123xyz retrying")
    assert "AIzaSyABC123xyz" not in out
    assert "GEMINI_API_KEY=" in out
    assert diag.REDACTED in out


def test_scrub_env_pair_quoted():
    out = diag.scrub_text('INTERNAL_SECRET="s3cr3t-value"')
    assert "s3cr3t-value" not in out


def test_scrub_bearer_token():
    out = diag.scrub_text("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig")
    assert "eyJhbGciOiJIUzI1NiJ9" not in out
    assert "Bearer" in out


def test_scrub_url_credentials():
    out = diag.scrub_text("DATABASE_URL=postgresql://joidy:s3cr3t-pw@postgres:5432/joidy")
    assert "s3cr3t-pw" not in out
    # The username and host remain — useful for debugging.
    assert "joidy" in out and "postgres" in out


def test_scrub_url_credentials_in_value():
    out = diag.scrub_text("connect redis://default:sup3rsecret@redis:6379/0")
    assert "sup3rsecret" not in out


def test_scrub_json_secret():
    out = diag.scrub_text('{"token": "abcdef123456789", "other": 1}')
    assert "abcdef123456789" not in out


def test_scrub_leaves_normal_text():
    line = "2026-01-01 INFO notes router loaded 42 routes"
    assert diag.scrub_text(line) == line


def test_redacted_env(persisted_env, monkeypatch):
    persisted_env.write_text(
        "SECRET_KEY=topsecret\nAPP_ENV=production\nDATABASE_URL=postgresql://joidy:pw123@postgres:5432/joidy\n"
    )
    env = diag.redacted_env()
    assert env["SECRET_KEY"] == diag.REDACTED
    assert env["APP_ENV"] == "production"
    # DATABASE_URL is not denylisted by name but its password must be scrubbed.
    assert "pw123" not in env["DATABASE_URL"]
    assert "postgres" in env["DATABASE_URL"]


# ── Log path confinement ─────────────────────────────────────────────────────


def test_resolve_rejects_unknown_service():
    with pytest.raises(ValueError):
        diag.resolve_log_path("postgres")


def test_resolve_rejects_traversal():
    with pytest.raises(ValueError):
        diag.resolve_log_path("../etc/passwd")
    with pytest.raises(ValueError):
        diag.resolve_log_path("../../api")


def test_resolve_pins_inside_log_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(diag.settings, "log_dir", str(tmp_path))
    (tmp_path / "api.log").write_text("x")
    path = diag.resolve_log_path("api")
    assert path == tmp_path / "api.log"


def test_resolve_refuses_symlink_escape(tmp_path, monkeypatch):
    monkeypatch.setattr(diag.settings, "log_dir", str(tmp_path))
    outside = tmp_path.parent / f"{tmp_path.name}-outside.log"
    outside.write_text("secret")
    try:
        os.symlink(outside, tmp_path / "api.log")
        with pytest.raises(ValueError):
            diag.resolve_log_path("api")
    finally:
        outside.unlink(missing_ok=True)


# ── tail_log ─────────────────────────────────────────────────────────────────


def _json_line(level: str, message: str, ts: str = "2026-01-01T00:00:00+00:00") -> str:
    return json.dumps({"timestamp": ts, "level": level, "logger": "test", "message": message})


def test_tail_log_parses_json_and_filters_level(tmp_path, monkeypatch):
    monkeypatch.setattr(diag.settings, "log_dir", str(tmp_path))
    lines = [
        _json_line("DEBUG", "dbg", "2026-01-01T00:00:01+00:00"),
        _json_line("INFO", "info-msg", "2026-01-01T00:00:02+00:00"),
        _json_line("ERROR", "err-msg", "2026-01-01T00:00:03+00:00"),
        "not json at all",
    ]
    (tmp_path / "api.log").write_text("\n".join(lines))

    data = diag.tail_log("api", level="ERROR")
    assert [e["message"] for e in data["lines"]] == ["err-msg"]

    data = diag.tail_log("api", level="INFO")
    # INFO keeps INFO, ERROR and the unparseable (level-less) line.
    assert len(data["lines"]) == 3


def test_tail_log_search(tmp_path, monkeypatch):
    monkeypatch.setattr(diag.settings, "log_dir", str(tmp_path))
    (tmp_path / "worker.log").write_text(
        _json_line("INFO", "sync started") + "\n" + _json_line("INFO", "vault watcher tick")
    )
    data = diag.tail_log("worker", search="VAULT")
    assert data["matched"] == 1
    assert data["lines"][0]["message"] == "vault watcher tick"


def test_tail_log_line_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(diag.settings, "log_dir", str(tmp_path))
    (tmp_path / "api.log").write_text("\n".join(_json_line("INFO", f"m{i}") for i in range(50)))
    data = diag.tail_log("api", lines=10)
    assert len(data["lines"]) == 10
    assert data["matched"] == 50
    # Tail returns the NEWEST lines.
    assert data["lines"][-1]["message"] == "m49"


def test_tail_log_missing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(diag.settings, "log_dir", str(tmp_path))
    with pytest.raises(FileNotFoundError):
        diag.tail_log("api")


def test_tail_log_truncates_large_file(tmp_path, monkeypatch):
    monkeypatch.setattr(diag.settings, "log_dir", str(tmp_path))
    big = _json_line("INFO", "x" * 1000) + "\n"
    (tmp_path / "api.log").write_text(big * (diag.MAX_TAIL_BYTES // 800))
    data = diag.tail_log("api")
    assert data["truncated"] is True
    assert data["lines"]


def test_list_log_files(tmp_path, monkeypatch):
    monkeypatch.setattr(diag.settings, "log_dir", str(tmp_path))
    (tmp_path / "api.log").write_text("x")
    listing = {entry["service"]: entry for entry in diag.list_log_files()}
    assert listing["api"]["available"] is True
    assert listing["worker"]["available"] is False
    assert listing["ai-service"]["available"] is False


# ── Backend log level ────────────────────────────────────────────────────────


def test_set_log_level_applies_and_persists(persisted_env, monkeypatch):
    monkeypatch.setattr(diag.settings, "log_level", "INFO")
    result = diag.set_backend_log_level("debug")
    assert result == {"level": "DEBUG", "persisted": True}
    assert logging.getLogger().getEffectiveLevel() == logging.DEBUG
    assert "LOG_LEVEL=DEBUG" in persisted_env.read_text()
    # Restore — other tests rely on the default level.
    logging.getLogger().setLevel(logging.INFO)
    diag.settings.log_level = "INFO"


def test_set_log_level_rejects_unknown(monkeypatch):
    monkeypatch.setattr(diag.settings, "log_level", "INFO")
    with pytest.raises(ValueError):
        diag.set_backend_log_level("CHATTY")


# ── Bundle + agent context ───────────────────────────────────────────────────


def test_agent_context_shape():
    ctx = diag.agent_context()
    assert ctx["ports"]["api"] == 8000
    assert ctx["logs"]["files"] == diag.LOG_FILES
    assert "manifest" in ctx["cli"]
    # The payload must not leak secrets.
    assert diag.REDACTED not in json.dumps(ctx)


def test_bundle_contains_no_secrets(persisted_env, tmp_path, monkeypatch):
    monkeypatch.setattr(diag.settings, "log_dir", str(tmp_path))
    persisted_env.write_text("SECRET_KEY=topsecret-value\nAPP_ENV=test\n")
    (tmp_path / "api.log").write_text(_json_line("ERROR", "connect failed SECRET_KEY=topsecret-value"))
    bundle = asyncio.run(diag.build_diagnostics_bundle())
    blob = json.dumps(bundle)
    assert "topsecret-value" not in blob
    assert bundle["environment"]["SECRET_KEY"] == diag.REDACTED
    assert bundle["recent_errors"]


# ── Router wiring ────────────────────────────────────────────────────────────


def test_logs_endpoint_requires_service(client: TestClient, tmp_path, monkeypatch):
    monkeypatch.setattr(diag.settings, "log_dir", str(tmp_path))
    resp = client.get("/diagnostics/logs?service=postgres")
    assert resp.status_code == 422  # Literal validation


def test_logs_endpoint_404_when_missing(client: TestClient, tmp_path, monkeypatch):
    monkeypatch.setattr(diag.settings, "log_dir", str(tmp_path))
    resp = client.get("/diagnostics/logs?service=worker")
    assert resp.status_code == 404


def test_logs_endpoint_returns_tail(client: TestClient, tmp_path, monkeypatch):
    monkeypatch.setattr(diag.settings, "log_dir", str(tmp_path))
    (tmp_path / "api.log").write_text(_json_line("INFO", "hello"))
    resp = client.get("/diagnostics/logs?service=api&lines=10")
    assert resp.status_code == 200
    body = resp.json()
    assert body["service"] == "api"
    assert body["lines"][0]["message"] == "hello"


def test_log_services_endpoint(client: TestClient, tmp_path, monkeypatch):
    monkeypatch.setattr(diag.settings, "log_dir", str(tmp_path))
    resp = client.get("/diagnostics/logs/services")
    assert resp.status_code == 200
    names = {s["service"] for s in resp.json()["services"]}
    assert names == {"api", "worker", "ai-service"}


def test_log_level_endpoint_roundtrip(client: TestClient, persisted_env, monkeypatch):
    monkeypatch.setattr(diag.settings, "log_level", "INFO")
    resp = client.post("/diagnostics/log-level", json={"level": "WARNING"})
    assert resp.status_code == 200
    assert resp.json()["level"] == "WARNING"
    get_resp = client.get("/diagnostics/log-level")
    assert get_resp.json()["level"] == "WARNING"
    # Restore for the rest of the suite.
    diag.set_backend_log_level("INFO")


def test_log_level_endpoint_rejects_bad_value(client: TestClient):
    resp = client.post("/diagnostics/log-level", json={"level": "NOPE"})
    assert resp.status_code == 422


def test_agent_context_endpoint(client: TestClient):
    resp = client.get("/diagnostics/agent-context")
    assert resp.status_code == 200
    assert resp.json()["logs"]["files"]["api"] == "api.log"


def test_bundle_endpoint(client: TestClient, tmp_path, monkeypatch):
    monkeypatch.setattr(diag.settings, "log_dir", str(tmp_path))
    resp = client.get("/diagnostics/bundle")
    assert resp.status_code == 200
    body = resp.json()
    assert "environment" in body and "recent_errors" in body


def test_diagnostics_requires_auth(client_no_auth: TestClient):
    resp = client_no_auth.get("/diagnostics/bundle")
    assert resp.status_code == 401
