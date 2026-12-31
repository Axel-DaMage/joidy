"""joidy auth login/logout/status."""

import stat
import tomllib

import httpx
from joidy_cli import config

from tests.conftest import combined, last_body, output_json


def test_login_stores_token(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(
        200, json={"access_token": "jwt-abc", "refresh_token": "rt-abc", "token_type": "bearer"}
    )
    result = invoke("auth", "login", "--password", "s3cret")
    assert result.exit_code == 0, combined(result)

    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/auth/login"
    assert last_body(api) == {"username": "user", "password": "s3cret"}

    path = config.config_path()
    stored = tomllib.loads(path.read_text())
    assert stored["auth"]["token"] == "jwt-abc"
    assert stored["auth"]["refresh_token"] == "rt-abc"
    assert stored["api"]["url"] == "http://localhost:8000"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    data = output_json(result)
    assert data["status"] == "ok"
    assert "jwt-abc" not in result.output  # never echo the token


def test_login_emits_role_and_must_set_password(invoke, api):
    """The multi-user login response (#2587) carries role/must_set_password."""
    api.respond["fn"] = lambda req: httpx.Response(
        200,
        json={
            "access_token": "jwt-1",
            "refresh_token": "rt-1",
            "role": "editor",
            "must_set_password": True,
        },
    )
    result = invoke("auth", "login", "--username", "alice", "--password", "pw", "--json")
    assert result.exit_code == 0, combined(result)
    data = output_json(result)
    assert data["role"] == "editor"
    assert data["must_set_password"] is True


def test_login_without_role_fields_keeps_stable_schema(invoke, api):
    """A pre-multi-user API (no role/must_set_password) emits them as null."""
    api.respond["fn"] = lambda req: httpx.Response(200, json={"access_token": "jwt-1"})
    result = invoke("auth", "login", "--password", "pw", "--json")
    assert result.exit_code == 0, combined(result)
    data = output_json(result)
    assert data["role"] is None
    assert data["must_set_password"] is None


def test_login_password_from_stdin(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"access_token": "tok"})
    result = invoke("auth", "login", "--password", "-", stdin="pw-from-stdin\n")
    assert result.exit_code == 0
    assert last_body(api)["password"] == "pw-from-stdin"


def test_login_requires_password_non_tty(invoke, api):
    result = invoke("auth", "login")
    assert result.exit_code == 2
    assert "--password" in combined(result)


def test_login_401_exit_code(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(401, json={"detail": "Invalid credentials"})
    result = invoke("auth", "login", "--password", "wrong")
    assert result.exit_code == 3


def test_auth_status_unauthenticated(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"enabled": True})
    result = invoke("auth", "status")
    assert result.exit_code == 0
    data = output_json(result)
    assert data["reachable"] is True
    assert data["auth_enabled"] is True
    assert data["token_source"] in {"none", "config"}
    assert data["api_url"] == "http://localhost:8000"


def test_auth_status_env_token(invoke, api, monkeypatch):
    monkeypatch.setenv("JOIDY_TOKEN", "env-token")
    api.respond["fn"] = lambda req: httpx.Response(200, json={"enabled": True})
    result = invoke("auth", "status")
    data = output_json(result)
    assert data["authenticated"] is True
    assert data["token_source"] == "env"


def test_logout_clears_token(invoke, api):
    config.store_token("tok")
    assert config.get_token()[0] == "tok"
    result = invoke("auth", "logout")
    assert result.exit_code == 0
    assert config.get_token()[0] is None


def test_logout_revokes_refresh_token_family(invoke, api):
    config.store_token("jwt", "http://localhost:8000", refresh_token="rt-1")
    result = invoke("auth", "logout")
    assert result.exit_code == 0, combined(result)

    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/auth/logout"
    assert last_body(api) == {"refresh_token": "rt-1"}

    stored = tomllib.loads(config.config_path().read_text())
    assert "token" not in stored.get("auth", {})
    assert "refresh_token" not in stored.get("auth", {})


def test_logout_revocation_is_best_effort(invoke, api):
    config.store_token("jwt", refresh_token="rt-1")
    api.respond["fn"] = lambda req: httpx.Response(500, json={"detail": "boom"})
    result = invoke("auth", "logout")
    assert result.exit_code == 0, combined(result)
    assert api.records[-1].url.path == "/auth/logout"
    assert config.get_token()[0] is None
    assert config.get_refresh_token() is None


def test_logout_without_refresh_token_skips_revocation(invoke, api):
    config.store_token("jwt-only")
    result = invoke("auth", "logout")
    assert result.exit_code == 0, combined(result)
    assert api.records == []


def test_refresh_rotates_and_stores_token_pair(invoke, api):
    config.store_token("jwt-old", "http://localhost:8000", refresh_token="rt-old")
    api.respond["fn"] = lambda req: httpx.Response(
        200, json={"access_token": "jwt-new", "refresh_token": "rt-new", "token_type": "bearer"}
    )
    result = invoke("auth", "refresh")
    assert result.exit_code == 0, combined(result)

    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/auth/refresh"
    assert last_body(api) == {"refresh_token": "rt-old"}

    stored = tomllib.loads(config.config_path().read_text())
    assert stored["auth"]["token"] == "jwt-new"
    assert stored["auth"]["refresh_token"] == "rt-new"
    assert output_json(result)["status"] == "ok"


def test_refresh_without_stored_refresh_token_exits_3(invoke, api):
    config.store_token("jwt-only")
    result = invoke("auth", "refresh")
    assert result.exit_code == 3
    assert api.records == []


def test_refresh_rejected_token_exits_3(invoke, api):
    config.store_token("jwt-old", refresh_token="rt-revoked")
    api.respond["fn"] = lambda req: httpx.Response(401, json={"detail": "Invalid or expired refresh token"})
    result = invoke("auth", "refresh")
    assert result.exit_code == 3
    assert config.get_token()[0] == "jwt-old"  # session left untouched


def test_new_login_without_refresh_token_drops_stale_one():
    config.store_token("jwt-1", refresh_token="rt-old-family")
    config.store_token("jwt-2")
    assert config.get_token()[0] == "jwt-2"
    assert config.get_refresh_token() is None


def test_api_url_env_override(invoke, api, monkeypatch):
    monkeypatch.setenv("JOIDY_API_URL", "http://remote:9000")
    api.respond["fn"] = lambda req: httpx.Response(200, json={"enabled": True})
    result = invoke("auth", "status")
    assert output_json(result)["api_url"] == "http://remote:9000"


def test_config_save_tightens_existing_loose_perms(tmp_path, monkeypatch):
    monkeypatch.setenv("JOIDY_CONFIG_DIR", str(tmp_path))
    path = config.config_path()
    path.write_text('[auth]\ntoken = "old"\n', encoding="utf-8")
    path.chmod(0o644)

    config.store_token("new-jwt")

    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert config.get_token()[0] == "new-jwt"
    assert list(tmp_path.glob(".config.*.tmp")) == []


def test_config_save_atomic_on_replace_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("JOIDY_CONFIG_DIR", str(tmp_path))
    config.store_token("original-jwt")

    def _boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(config.os, "replace", _boom)

    try:
        config.store_token("replacement-jwt")
    except OSError:
        pass
    else:
        raise AssertionError("expected OSError from os.replace")

    assert config.get_token()[0] == "original-jwt"
    assert list(tmp_path.glob(".config.*.tmp")) == []


def test_config_save_preserves_symlink_and_clears_target_on_logout(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    real_dir = tmp_path / "dotfiles"
    real_dir.mkdir()
    real_cfg = real_dir / "config.toml"
    real_cfg.write_text('[auth]\ntoken = "secret-jwt"\n', encoding="utf-8")
    link = cfg_dir / "config.toml"
    link.symlink_to(real_cfg)

    monkeypatch.setenv("JOIDY_CONFIG_DIR", str(cfg_dir))
    config.clear_token()

    assert link.is_symlink()
    assert link.resolve() == real_cfg.resolve()
    assert "secret-jwt" not in real_cfg.read_text(encoding="utf-8")
    assert stat.S_IMODE(real_cfg.stat().st_mode) == 0o600


def test_auth_passwd(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"status": "ok"})
    result = invoke("auth", "passwd", "--current-password", "old-pw", "--new-password", "new-pw", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/users/me/password"
    assert last_body(api) == {"current_password": "old-pw", "new_password": "new-pw"}
    # Passwords never leak into output.
    assert "old-pw" not in result.output
    assert "new-pw" not in result.output


def test_auth_passwd_stdin_two_lines(invoke, api):
    """Both flags '-' consume one stdin line each, in order."""
    api.respond["fn"] = lambda req: httpx.Response(204)
    result = invoke(
        "auth",
        "passwd",
        "--current-password",
        "-",
        "--new-password",
        "-",
        stdin="old-pw\nnew-pw\n",
    )
    assert result.exit_code == 0, combined(result)
    assert last_body(api) == {"current_password": "old-pw", "new_password": "new-pw"}
    assert output_json(result) == {"status": "ok"}


def test_auth_passwd_requires_flags_non_tty(invoke, api):
    result = invoke("auth", "passwd")
    assert result.exit_code == 2
    assert "--current-password" in combined(result)
    assert api.records == []


def test_auth_passwd_missing_new_password_non_tty(invoke, api):
    result = invoke("auth", "passwd", "--current-password", "old-pw")
    assert result.exit_code == 2
    assert "--new-password" in combined(result)
    assert api.records == []


def test_auth_passwd_wrong_current_maps_exit_code(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(401, json={"detail": "invalid current password"})
    result = invoke("auth", "passwd", "--current-password", "wrong", "--new-password", "new-pw")
    assert result.exit_code == 3


def test_auth_sessions_bare_lists(invoke, api):
    sessions = [
        {"family_id": "fam-1", "current": True, "last_active": "2026-02-01T10:00:00Z"},
        {"family_id": "fam-2", "current": False, "last_active": "2026-01-20T08:00:00Z"},
    ]
    api.respond["fn"] = lambda req: httpx.Response(200, json=sessions)
    result = invoke("auth", "sessions", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "GET"
    assert request.url.path == "/auth/sessions"
    assert output_json(result) == sessions


def test_auth_sessions_ls_lists(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json=[{"family_id": "fam-1"}])
    result = invoke("auth", "sessions", "ls")
    assert result.exit_code == 0, combined(result)
    assert api.records[-1].url.path == "/auth/sessions"


def test_auth_sessions_revoke(invoke, api):
    refused = invoke("auth", "sessions", "revoke", "fam-1")
    assert refused.exit_code == 2
    assert api.records == []

    api.respond["fn"] = lambda req: httpx.Response(204)
    result = invoke("auth", "sessions", "revoke", "fam-1", "--yes", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "DELETE"
    assert request.url.path == "/auth/sessions/fam-1"
    assert output_json(result) == {"status": "revoked", "family_id": "fam-1"}


def test_auth_sessions_revoke_preserves_api_body(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"revoked": "fam-9", "tokens": 3})
    result = invoke("auth", "sessions", "revoke", "fam-9", "--yes", "--json")
    assert result.exit_code == 0
    assert output_json(result) == {"revoked": "fam-9", "tokens": 3}
