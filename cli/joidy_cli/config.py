"""Client-side configuration for the Joidy CLI.

Config lives at ``$JOIDY_CONFIG_DIR/config.toml`` — by default
``~/.config/joidy/config.toml`` — and is written with mode 0600.

Environment variables always win over the file:

- ``JOIDY_API_URL`` overrides ``[api].url``
- ``JOIDY_TOKEN`` overrides ``[auth].token``
- ``JOIDY_API_TIMEOUT`` overrides the default request timeout (seconds)
- ``JOIDY_TLS_VERIFY`` / ``JOIDY_CA_BUNDLE`` control TLS verification

This lets agents target a local dev stack, the Docker install, or a remote
instance without touching the user's stored credentials.
"""

from __future__ import annotations

import contextlib
import os
import tempfile
import tomllib
from pathlib import Path
from typing import Any

DEFAULT_API_URL = "http://localhost:8000"
DEFAULT_TIMEOUT = 15.0


def config_dir() -> Path:
    """Directory holding ``config.toml`` (``$JOIDY_CONFIG_DIR`` override)."""
    override = os.environ.get("JOIDY_CONFIG_DIR")
    if override:
        return Path(override)
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "joidy"


def config_path() -> Path:
    return config_dir() / "config.toml"


def load() -> dict[str, Any]:
    path = config_path()
    if not path.is_file():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def save(cfg: dict[str, Any]) -> Path:
    directory = config_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = config_path()
    # Follow an existing symlink so dotfile-managed configs are updated in place
    # (e.g. ``joidy auth logout`` clears the token in the linked target instead
    # of replacing the symlink and leaving the token behind).
    target = path.resolve() if path.is_symlink() else path
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = _dump_toml(cfg)
    # Create a 0600 temp file in the same directory and atomically swap it into
    # place so credentials are never briefly world-readable under a permissive
    # umask and a mid-write crash cannot leave a truncated config.toml (#2148).
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".config.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, target)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise
    return path


def _toml_str(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _dump_toml(cfg: dict[str, Any]) -> str:
    lines: list[str] = []
    for section, values in sorted(cfg.items()):
        lines.append(f"[{section}]")
        for key, value in sorted(values.items()):
            if isinstance(value, bool):
                rendered = "true" if value else "false"
            elif isinstance(value, (int, float)):
                rendered = str(value)
            else:
                rendered = _toml_str(str(value))
            lines.append(f"{key} = {rendered}")
        lines.append("")
    return "\n".join(lines)


def get_api_url(cli_value: str | None = None) -> str:
    """Effective API base URL: flag > ``JOIDY_API_URL`` > config > default."""
    if cli_value:
        return cli_value
    env = os.environ.get("JOIDY_API_URL")
    if env:
        return env
    stored = (load().get("api") or {}).get("url")
    return stored or DEFAULT_API_URL


def get_token(cli_value: str | None = None) -> tuple[str | None, str]:
    """Effective bearer token and its source: flag > ``JOIDY_TOKEN`` > config."""
    if cli_value:
        return cli_value, "flag"
    env = os.environ.get("JOIDY_TOKEN")
    if env:
        return env, "env"
    stored = (load().get("auth") or {}).get("token")
    if stored:
        return stored, "config"
    return None, "none"


def get_timeout(default: float = DEFAULT_TIMEOUT) -> float:
    """Request timeout in seconds — ``JOIDY_API_TIMEOUT`` overrides ``default``.

    Callers pass their own floor (e.g. 300s for exports); a valid positive
    ``JOIDY_API_TIMEOUT`` wins so agents can stretch slow endpoints.
    """
    env = os.environ.get("JOIDY_API_TIMEOUT")
    if env:
        try:
            value = float(env)
        except ValueError:
            return default
        if value > 0:
            return value
    return default


_TLS_FALSE_VALUES = {"0", "false", "no", "off"}


def get_tls_verify() -> bool | str:
    """TLS verification setting for API requests (``httpx`` ``verify=``).

    - ``JOIDY_TLS_VERIFY`` set to ``0``/``false``/``no``/``off`` disables
      certificate verification — insecure, opt-in for self-signed setups.
    - ``JOIDY_CA_BUNDLE`` points at a PEM CA bundle for private/enterprise CAs.
    - Unset: default verification.
    """
    env = os.environ.get("JOIDY_TLS_VERIFY")
    if env and env.strip().lower() in _TLS_FALSE_VALUES:
        return False
    bundle = os.environ.get("JOIDY_CA_BUNDLE")
    if bundle:
        return bundle
    return True


def get_refresh_token() -> str | None:
    """Stored refresh token from ``[auth].refresh_token`` (config file only).

    There is intentionally no env/flag override: refresh tokens are long-lived
    session credentials written by ``auth login``/``auth refresh``, not
    per-invocation overrides like ``JOIDY_TOKEN``.
    """
    return (load().get("auth") or {}).get("refresh_token")


def store_token(token: str, api_url: str | None = None, refresh_token: str | None = None) -> Path:
    cfg = load()
    auth = cfg.setdefault("auth", {})
    auth["token"] = token
    if refresh_token:
        auth["refresh_token"] = refresh_token
    else:
        # A new session established without a refresh token must not inherit a
        # stale one from a previous login — it would rotate/revoke the wrong
        # token family on `auth refresh`/`auth logout`.
        auth.pop("refresh_token", None)
    if api_url:
        cfg.setdefault("api", {})["url"] = api_url
    return save(cfg)


def store_api_url(api_url: str) -> Path:
    cfg = load()
    cfg.setdefault("api", {})["url"] = api_url
    return save(cfg)


def clear_token() -> Path:
    cfg = load()
    auth = cfg.setdefault("auth", {})
    auth.pop("token", None)
    auth.pop("refresh_token", None)
    return save(cfg)
