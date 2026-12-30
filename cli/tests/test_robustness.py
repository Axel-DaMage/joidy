"""Regression tests for the client robustness bundle (#2310).

Covers: configurable/export timeouts (A), plaintext-HTTP bearer warning (B),
``status_json`` tolerance of compose noise (C), hint de-duplication in the
JSON error envelope (D), late-appearing columns in table/plain output (E),
and the REPL surviving a non-numeric goal target (G). Defect F — ``joidy
status <args>`` in JSON mode — was fixed by #2367 and is covered in
``test_stack.py``.
"""

from __future__ import annotations

import json

import httpx
import pytest
from joidy_cli import client as client_mod
from joidy_cli import config, interactive, output, stack

from tests.conftest import output_json

# ─── A: timeouts ────────────────────────────────────────────────


def test_get_timeout_defaults_and_env(monkeypatch):
    monkeypatch.delenv("JOIDY_API_TIMEOUT", raising=False)
    assert config.get_timeout() == 15.0
    assert config.get_timeout(300.0) == 300.0
    monkeypatch.setenv("JOIDY_API_TIMEOUT", "42.5")
    assert config.get_timeout() == 42.5
    assert config.get_timeout(300.0) == 42.5


@pytest.mark.parametrize("bad", ["abc", "-5", "0"])
def test_get_timeout_invalid_env_falls_back(monkeypatch, bad):
    monkeypatch.setenv("JOIDY_API_TIMEOUT", bad)
    assert config.get_timeout() == 15.0
    assert config.get_timeout(300.0) == 300.0


def test_client_create_honors_env_timeout(monkeypatch):
    monkeypatch.setenv("JOIDY_API_TIMEOUT", "90")
    monkeypatch.setenv("JOIDY_API_URL", "http://localhost:8000")
    assert client_mod.create()._http.timeout.read == 90


def test_export_uses_extended_timeout(invoke, api, monkeypatch):
    """`joidy export notes` passes a large per-request timeout (#2310)."""
    captured: dict = {}

    def fake_call(client, method, path, **kwargs):
        captured.update(kwargs)
        return b"exported"

    monkeypatch.setattr(client_mod, "call", fake_call)
    result = invoke("export", "notes", "--format", "markdown")
    assert result.exit_code == 0, result.output
    assert captured["timeout"] == 300.0


def test_export_timeout_env_override(invoke, api, monkeypatch):
    monkeypatch.setenv("JOIDY_API_TIMEOUT", "600")
    captured: dict = {}

    def fake_call(client, method, path, **kwargs):
        captured.update(kwargs)
        return b"exported"

    monkeypatch.setattr(client_mod, "call", fake_call)
    result = invoke("export", "notes", "--format", "markdown")
    assert result.exit_code == 0, result.output
    assert captured["timeout"] == 600.0


# ─── B: plaintext-HTTP bearer warning ───────────────────────────


def test_plain_http_remote_token_warns(capsys):
    client_mod.ApiClient("http://203.0.113.10:8000", "secret-token")
    err = capsys.readouterr().err
    assert "plaintext HTTP" in err
    assert "203.0.113.10" in err


@pytest.mark.parametrize(
    "url,token",
    [
        ("http://localhost:8000", "t"),
        ("http://127.0.0.1:8000", "t"),
        ("http://dev.localhost:8000", "t"),
        ("https://203.0.113.10:8000", "t"),
        ("http://203.0.113.10:8000", None),
    ],
)
def test_no_warning_for_safe_or_unauthenticated_urls(capsys, url, token):
    client_mod.ApiClient(url, token)
    assert "plaintext HTTP" not in capsys.readouterr().err


# ─── B: TLS verification plumbing ───────────────────────────────


def test_get_tls_verify_defaults(monkeypatch):
    monkeypatch.delenv("JOIDY_TLS_VERIFY", raising=False)
    monkeypatch.delenv("JOIDY_CA_BUNDLE", raising=False)
    assert config.get_tls_verify() is True


@pytest.mark.parametrize("value", ["0", "false", "no", "off", "FALSE"])
def test_get_tls_verify_disabled(monkeypatch, value):
    monkeypatch.setenv("JOIDY_TLS_VERIFY", value)
    assert config.get_tls_verify() is False


def test_get_tls_verify_ca_bundle(monkeypatch):
    monkeypatch.delenv("JOIDY_TLS_VERIFY", raising=False)
    monkeypatch.setenv("JOIDY_CA_BUNDLE", "/etc/ssl/corp-ca.pem")
    assert config.get_tls_verify() == "/etc/ssl/corp-ca.pem"


def test_client_create_plumbs_tls_verify(monkeypatch, capsys):
    """``create()`` wires ``config.get_tls_verify()`` into the ApiClient (#2310)."""
    monkeypatch.setattr(config, "get_tls_verify", lambda: False)
    monkeypatch.delenv("JOIDY_TOKEN", raising=False)
    client_mod.create()
    assert "verification disabled" in capsys.readouterr().err


# ─── C: status_json tolerates compose noise ─────────────────────


def test_status_json_skips_non_json_lines(invoke, monkeypatch, tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    (proj / ".env").write_text("X=1\n", encoding="utf-8")
    monkeypatch.setenv("JOIDY_DIR", str(proj))

    class FakeProc:
        returncode = 0
        stdout = (
            'time="2026-01-01" level=warning msg="plugin noise"\n'
            '{"Service":"api","State":"running"}\n'
            "not json at all\n"
            "\n"
            '{"Service":"db","State":"running"}\n'
        )
        stderr = ""

    monkeypatch.setattr(stack.subprocess, "run", lambda *a, **kw: FakeProc())
    result = invoke("status", "--json")
    assert result.exit_code == 0, result.output
    assert output_json(result) == [
        {"Service": "api", "State": "running"},
        {"Service": "db", "State": "running"},
    ]


# ─── D: no hint duplicated inside the JSON error message ────────


def test_json_error_envelope_has_no_duplicated_hint(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(401, json={"detail": "Not authenticated"})
    result = invoke("notes", "ls", "--json")
    assert result.exit_code == 3
    err_stream = getattr(result, "stderr", "") or result.output
    payload = json.loads(err_stream.strip().splitlines()[-1])
    error = payload["error"]
    assert error["hint"] == "run `joidy auth login` or set JOIDY_TOKEN"
    assert error["hint"] not in error["message"]


# ─── E: late-appearing columns in table/plain renderers ─────────


def _heterogeneous_rows() -> list[dict]:
    rows = [{"id": i, "title": f"n{i}"} for i in range(30)]
    rows.append({"id": 99, "title": "late", "extra": "surfaced"})
    return rows


def test_plain_output_includes_late_appearing_columns(capsys):
    output.emit(_heterogeneous_rows(), output_format="plain")
    header = capsys.readouterr().out.splitlines()[0]
    assert "extra" in header.split("\t")


def test_table_output_includes_late_appearing_columns(capsys):
    output.emit(_heterogeneous_rows(), output_format="table")
    header = capsys.readouterr().out.splitlines()[0]
    assert "extra" in header.split()


# ─── G: REPL survives a non-numeric goal target ─────────────────


class _FailOnRequest:
    def request(self, *args, **kwargs):  # pragma: no cover - must not be reached
        raise AssertionError("api.request must not be called for invalid input")


def test_repl_new_goal_rejects_non_numeric_target(monkeypatch, capsys):
    inputs = iter(["My goal", "", "abc"])
    monkeypatch.setattr(interactive, "_input", lambda prompt="": next(inputs))
    interactive._new_goal(_FailOnRequest())  # must not raise
    assert "invalid number" in capsys.readouterr().err


def test_repl_new_goal_accepts_numeric_target(monkeypatch, capsys):
    inputs = iter(["My goal", "", "2.5"])
    monkeypatch.setattr(interactive, "_input", lambda prompt="": next(inputs))
    seen: list[dict] = []

    class FakeApi:
        def request(self, method, path, *, body=None, **kwargs):
            seen.append(body)
            return {"id": 1, "title": body["title"], "temporality": body["temporality"]}

    interactive._new_goal(FakeApi())
    assert seen == [{"title": "My goal", "temporality": "ONEOFF", "target_value": 2.5}]
