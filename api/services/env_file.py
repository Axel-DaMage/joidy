"""Read/write access to the deployment's ``.env`` file.

Lives in ``services/`` because both ``routers/config.py`` (settings UI) and
``services/auth_service.py`` (cross-worker password lookup) need it, and a
router must never be imported from a service.
"""

import errno
import fcntl
import json
import logging
import os
import re
import shutil
import stat
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

logger = logging.getLogger(__name__)


def _default_env_file() -> Path:
    """The deployment's ``.env`` when ``JOIDY_ENV_FILE`` is not set.

    ``/app/.env`` inside Docker (the compose bind-mount target), the repo-root
    ``.env`` otherwise.
    """
    if Path("/app").exists():
        return Path("/app/.env")
    return Path(__file__).parent.parent.parent / ".env"


def get_env_file() -> Path:
    """Resolve the env file path, honoring the ``JOIDY_ENV_FILE`` override.

    ``JOIDY_ENV_FILE`` already selects the host-side bind-mount source in
    docker-compose; honoring it in Python as well lets read-only installs and
    the test suite (#991) redirect persistence without touching the real
    ``.env``. Resolved on every call (not at import) so tests can point it at a
    per-test file after app modules are already imported.
    """
    return Path(os.getenv("JOIDY_ENV_FILE") or _default_env_file())


# Kept as a module-level constant for backwards compatibility (re-exported by
# ``routers/config.py``). Prefer ``get_env_file()`` — it picks up runtime
# changes to ``JOIDY_ENV_FILE``.
ENV_FILE = get_env_file()


# ── .env file permissions (#1281) ───────────────────────────────────────────
# .env holds every deployment secret (SECRET_KEY, POSTGRES_PASSWORD, OAuth
# client secrets, the AUTH_PASSWORD hash, INTERNAL_API_TOKEN, ...). Any mode
# looser than owner-only lets local users/processes read all of them, so:
#   * write_env() creates the file 0o600 and tightens pre-existing loose
#     files on every write;
#   * env_file_permissions() backs the API startup warning so files created
#     by hand or with a permissive umask get flagged even before the first
#     write.
# The CLI (`joidy` bootstrap) enforces the same 0o600 on every invocation;
# both together cover "create" and "mutate" paths on host and in-container.
ENV_FILE_MODE = 0o600


def env_file_permissions() -> int | None:
    """Permission bits of the env file (e.g. ``0o644``), or ``None``.

    ``None`` when the file does not exist or cannot be stat'ed — callers
    should treat that as "nothing to warn about".
    """
    env_file = get_env_file()
    try:
        return stat.S_IMODE(env_file.stat().st_mode)
    except OSError:
        return None


def _secure_env_file(env_file: Path) -> None:
    """Best-effort ``chmod 0o600``; a failure must never break a write."""
    try:
        os.chmod(env_file, ENV_FILE_MODE)
    except OSError as exc:
        logger.warning("could not restrict permissions on %s: %s", env_file, exc)


# ── Parsed-.env cache (#1518) ───────────────────────────────────────────────
# A single authenticated request reaches read_env() ~7-10 times (rate-limit
# middleware → signing_secret → get_persisted, token verification, vault path
# normalization...). The parsed dict is cached keyed on
# ``(path, mtime_ns, ctime_ns, size)``: each call pays one stat() and only
# re-parses when the file changed. This preserves the cross-worker freshness
# get_persisted() requires — a write by any process bumps the signature and
# the next read re-parses — while eliminating the repeated open+parse. The
# path is part of the signature so tests that repoint JOIDY_ENV_FILE never
# see a stale entry. The lock only avoids a benign double-parse race; a
# lost update costs at most one redundant parse.
_env_cache_lock = threading.Lock()
_env_cache: tuple[tuple[str, int, int, int], dict[str, str]] | None = None


def _drop_env_cache(key: str | None = None) -> None:
    """Drop the cached parse (unconditionally or only for ``key``'s path)."""
    global _env_cache
    with _env_cache_lock:
        if key is None or (_env_cache is not None and _env_cache[0][0] == key):
            _env_cache = None


def clear_env_cache() -> None:
    """Public invalidation hook for callers that rewrite the file in place."""
    _drop_env_cache()


def _parse_env_file(env_file: Path) -> dict[str, str]:
    """Parse ``env_file`` into a dict, ignoring comments and blank lines."""
    env_vars: dict[str, str] = {}
    with open(env_file) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                env_vars[key.strip()] = value.strip()
    return env_vars


def read_env() -> dict[str, str]:
    """Parse the env file into a dict, ignoring comments and blank lines.

    Uses a regular-file check instead of ``exists``: when the bind mount
    source does not exist on the host, Docker silently creates /app/.env as a
    *directory* and ``open()`` raised IsADirectoryError, turning every /config
    request into a 500 and breaking the whole settings page.

    Returns a fresh dict on every call so callers may mutate the result
    without corrupting the cache.
    """
    global _env_cache
    env_file = get_env_file()
    key = str(env_file)
    try:
        st = env_file.stat()
    except OSError:
        st = None
    if st is None or not stat.S_ISREG(st.st_mode):
        _drop_env_cache(key)
        return {}
    signature = (key, st.st_mtime_ns, st.st_ctime_ns, st.st_size)
    with _env_cache_lock:
        if _env_cache is not None and _env_cache[0] == signature:
            return dict(_env_cache[1])
    parsed = _parse_env_file(env_file)
    with _env_cache_lock:
        _env_cache = (signature, parsed)
    return dict(parsed)


# ── .env value validation (#1312) ───────────────────────────────────────────
# Values persisted by write_env() must stay inert under *every* consumer.
# docker-compose treats them literally, but the file used to be `source`d by
# the Makefile — where $(...) and backticks execute as the host user — and a
# newline forges an extra KEY= line that read_env()'s last-wins parsing lets
# override a legit key (e.g. injected AUTH_PASSWORD beats the real one).
#
# Two layers:
#   * _assert_safe_chars() runs on EVERY value write_env() persists: rejects
#     control chars, quotes/backticks and $( / ${ expansion — the pieces that
#     make a value executable or forge additional lines. A poisoned key that
#     predates this fix therefore blocks further writes (fail closed) instead
#     of silently round-tripping.
#   * validate_env_value() adds per-key validators on top — the check the
#     routers run against *incoming* user values (POST /config, /config/setup).

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_EXPANSION_SEQUENCES = ("$(", "${", "`")

# Keys whose legitimate syntax requires double quotes. Kept deliberately tiny —
# a quoted value can break out of quoting contexts when a file is sourced.
_QUOTE_PERMITTED_KEYS = frozenset({"XP_TABLE_JSON"})

_TOKEN_RE = re.compile(r"[A-Za-z0-9_.:/@+=$-]+")  # API keys, secrets, bcrypt hashes ($2b$…)
_NAME_RE = re.compile(r"[A-Za-z0-9_-]+")  # usernames, DB identifiers
_MODEL_RE = re.compile(r"[A-Za-z0-9_./:-]+")  # "provider:model" refs, image tags
_INT_RE = re.compile(r"[0-9]+")
_BOOL_RE = re.compile(r"(true|false|yes|no|0|1)", re.IGNORECASE)
_APP_ENV_RE = re.compile(r"[a-z_]+")
_TZ_RE = re.compile(r"[A-Za-z0-9_+/\-]+")  # IANA names: UTC, America/Santiago, Etc/GMT-3
_CRON_RE = re.compile(r"[0-9*,/ -]+|@(hourly|daily|weekly|monthly|yearly|annually|reboot)")
# Keep in sync with services.joidy_vault_writer.DAILY_NOTE_DATE_FORMATS —
# importing it here would cycle through services.vault_paths (#2482).
_DAILY_DATE_FORMAT_RE = re.compile(r"YYYY-MM-DD|DD-MM-YYYY|MM-DD-YYYY|DD/MM/YYYY|YYYYMMDD")
_CORS_ORIGINS_RE = re.compile(r"[A-Za-z0-9_.:/, \-*]+")  # CSV origins, '*' wildcard
_EMAIL_RE = re.compile(r"(mailto:)?[A-Za-z0-9_.@+\-]+")
_PATH_START_RE = re.compile(r"[~/.\w]")  # paths must not start with '-' or shell metachars


def _assert_safe_chars(key: str, value: str) -> None:
    """Reject values that could execute or forge lines if .env were sourced.

    Applied to every value write_env() persists — including keys already on
    disk — so a value smuggled in before this fix cannot keep re-writing.
    """
    if _CONTROL_CHARS_RE.search(value):
        raise ValueError(f"{key}: control characters are not allowed in .env values")
    for seq in _EXPANSION_SEQUENCES:
        if seq in value:
            raise ValueError(f"{key}: '{seq}' is not allowed in .env values")
    if "'" in value:
        raise ValueError(f"{key}: single quotes are not allowed in .env values")
    if '"' in value and key not in _QUOTE_PERMITTED_KEYS:
        raise ValueError(f"{key}: double quotes are not allowed in .env values")


def _regex_validator(pattern: re.Pattern, description: str) -> Callable[[str, str], str]:
    def check(key: str, value: str) -> str:
        if not pattern.fullmatch(value):
            raise ValueError(f"{key}: expected {description} (got {value!r})")
        return value

    return check


def _validate_path_value(key: str, value: str) -> str:
    """Absolute, ~-relative or ./-relative POSIX path; normalized on return.

    A leading ``./`` is preserved through normalization: the .env file feeds
    docker-compose bind mounts, where a bare ``data/vault`` parses as a named
    volume instead of a relative host path — persisting the stripped form
    breaks the project's ``up``/``down`` (observed in the #2615 e2e teardown).
    """
    if "\\" in value or not _PATH_START_RE.match(value):
        raise ValueError(f"{key}: expected a filesystem path (got {value!r})")
    normalized = os.path.normpath(value)
    if value.startswith("./") and not normalized.startswith(("/", "~", ".")):
        normalized = f"./{normalized}"
    return normalized


def _validate_rel_folder_value(key: str, value: str) -> str:
    """Relative folder inside the vault — no absolute paths or '..' escapes."""
    if "\\" in value or value.startswith(("/", "~")) or ".." in PurePosixPath(value).parts:
        raise ValueError(f"{key}: expected a relative folder inside the vault (got {value!r})")
    return os.path.normpath(value)


def _validate_url_value(key: str, value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"{key}: expected an http(s) URL (got {value!r})")
    return value


def _validate_json_value(key: str, value: str) -> str:
    try:
        json.loads(value)
    except (ValueError, TypeError):
        raise ValueError(f"{key}: expected valid JSON (got {value!r})") from None
    return value


def _validate_port_value(key: str, value: str) -> str:
    if not _INT_RE.fullmatch(value) or not (0 < int(value) <= 65535):
        raise ValueError(f"{key}: expected a TCP port 1-65535 (got {value!r})")
    return value


def _validate_hour_value(key: str, value: str) -> str:
    if not _INT_RE.fullmatch(value) or not (0 <= int(value) <= 23):
        raise ValueError(f"{key}: expected an hour 0-23 (got {value!r})")
    return value


_TOKEN_DESC = "letters, digits and _ - . : / @ + = $ only"  # noqa: S105 — validation hint text, not a password
_KEY_VALIDATORS: dict[str, Callable[[str, str], str]] = {
    # Paths & folders
    # OBSIDIAN_VAULT_PATH is the deprecated name — kept so on-disk values and
    # fallback reads still validate during the transition (#2492).
    "JOIDY_VAULT_PATH": _validate_path_value,
    "OBSIDIAN_VAULT_PATH": _validate_path_value,
    "DOCKER_SOCK_PATH": _validate_path_value,
    "JOIDY_BACKUP_DIR": _validate_path_value,
    "JOIDY_DATA_DIR": _validate_path_value,
    "JOIDY_ENV_FILE": _validate_path_value,
    "LOG_DIR": _validate_path_value,
    "UPLOAD_DIR": _validate_path_value,
    "DAILY_NOTES_FOLDER": _validate_rel_folder_value,
    "DAILY_NOTES_DATE_FORMAT": _regex_validator(_DAILY_DATE_FORMAT_RE, "a daily-note date format preset"),
    # URLs
    "OPENAI_BASE_URL": _validate_url_value,
    "OLLAMA_BASE_URL": _validate_url_value,
    "GOOGLE_REDIRECT_URI": _validate_url_value,
    "STRAVA_REDIRECT_URI": _validate_url_value,
    "SPOTIFY_REDIRECT_URI": _validate_url_value,
    "GITHUB_OAUTH_WEB_URL": _validate_url_value,
    "GITHUB_WEBHOOK_URL": _validate_url_value,
    # Secrets & API tokens (AUTH_PASSWORD stores a bcrypt hash: "$2b$12$…")
    "GEMINI_API_KEY": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "OPENAI_API_KEY": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "ANTHROPIC_API_KEY": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "COHERE_API_KEY": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "OPENROUTER_API_KEY": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "GITHUB_TOKEN": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "GITHUB_CLIENT_ID": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "GITHUB_CLIENT_SECRET": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "GOOGLE_CLIENT_ID": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "GOOGLE_CLIENT_SECRET": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    # Pub/Sub resource name "projects/<p>/topics/<t>" — the permissive token
    # charset covers the slashes (#1897).
    "GOOGLE_GMAIL_PUBSUB_TOPIC": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "STRAVA_CLIENT_ID": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "STRAVA_CLIENT_SECRET": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "SPOTIFY_CLIENT_ID": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "SPOTIFY_CLIENT_SECRET": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "TELEGRAM_BOT_TOKEN": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "SECRET_KEY": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "INTERNAL_SECRET": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "AUTH_PASSWORD": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "POSTGRES_PASSWORD": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "GRAFANA_ADMIN_PASSWORD": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    # OBSIDIAN_WEBHOOK_SECRET is the deprecated name — kept on the same
    # validator during the transition (#2492).
    "VAULT_WEBHOOK_SECRET": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "OBSIDIAN_WEBHOOK_SECRET": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "VAPID_PUBLIC_KEY": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    "VAPID_PRIVATE_KEY": _regex_validator(_TOKEN_RE, _TOKEN_DESC),
    # Names & identifiers
    "GITHUB_USERNAME": _regex_validator(_NAME_RE, "letters, digits, '-' and '_' only"),
    "POSTGRES_USER": _regex_validator(_NAME_RE, "letters, digits, '-' and '_' only"),
    "POSTGRES_DB": _regex_validator(_NAME_RE, "letters, digits, '-' and '_' only"),
    "LLM_MODEL": _regex_validator(_MODEL_RE, "a 'provider:model' reference"),
    "EMBEDDING_MODEL": _regex_validator(_MODEL_RE, "a 'provider:model' reference"),
    "DOCKER_REGISTRY": _regex_validator(_MODEL_RE, "a registry/repository reference"),
    "POSTGRES_IMAGE": _regex_validator(_MODEL_RE, "an image:tag reference"),
    "IMAGE_TAG": _regex_validator(_MODEL_RE, "an image tag"),
    # Numeric / enum-like
    "TELEGRAM_ALLOWED_USER_ID": _regex_validator(_INT_RE, "digits only"),
    "DOCKER_GID": _regex_validator(_INT_RE, "digits only"),
    "LLM_MAX_TOKENS": _regex_validator(_INT_RE, "digits only"),
    "BCRYPT_ROUNDS": _regex_validator(_INT_RE, "digits only"),
    "BACKUP_RETENTION_DAYS": _regex_validator(_INT_RE, "digits only"),
    "BACKUP_RETENTION_WEEKS": _regex_validator(_INT_RE, "digits only"),
    "BACKUP_WEEKLY_DAY": _regex_validator(_INT_RE, "digits only"),
    "JOIDY_IDLE_TIMEOUT": _regex_validator(_INT_RE, "digits only"),
    "JOIDY_IDLE_POLL_SECONDS": _regex_validator(_INT_RE, "digits only"),
    "ESBUILD_WORKERS": _regex_validator(_INT_RE, "digits only"),
    "RITUAL_DAY_CUTOFF_HOUR": _validate_hour_value,
    "FRONTEND_PORT": _validate_port_value,
    "API_PORT": _validate_port_value,
    "AI_SERVICE_PORT": _validate_port_value,
    "WORKER_PORT": _validate_port_value,
    "AI_SERVICE_ENABLED": _regex_validator(_BOOL_RE, "true/false"),
    "BACKUP_ENABLED": _regex_validator(_BOOL_RE, "true/false"),
    "BACKUP_ON_START": _regex_validator(_BOOL_RE, "true/false"),
    "APP_ENV": _regex_validator(_APP_ENV_RE, "a lowercase environment name"),
    "USER_TIMEZONE": _regex_validator(_TZ_RE, "an IANA timezone name"),
    "BACKUP_SCHEDULE": _regex_validator(_CRON_RE, "a cron expression"),
    "CORS_ALLOWED_ORIGINS": _regex_validator(_CORS_ORIGINS_RE, "a comma-separated origin list"),
    "VAPID_CLAIM_EMAIL": _regex_validator(_EMAIL_RE, "an email or mailto: address"),
    "XP_TABLE_JSON": _validate_json_value,
}


def validate_env_value(key: str, value: str) -> str:
    """Validate a single value destined for the .env file; return what to store.

    Raises ``ValueError`` when the value could forge extra ``KEY=`` lines or
    execute under shell sourcing (#1312). May normalize (e.g. paths via
    ``os.path.normpath``). Empty values mean "cleared" and are always allowed.
    Routers map the error to HTTP 400.
    """
    if not isinstance(value, str):
        value = str(value)
    if value == "":
        return value
    _assert_safe_chars(key, value)
    validator = _KEY_VALIDATORS.get(key)
    if validator is not None:
        return validator(key, value)
    return value


# ── Atomic, serialized writes (#2142) ───────────────────────────────────
# write_env() used to os.open(..., O_TRUNC) the live .env: a kill mid-write
# left a truncated file missing SECRET_KEY/AUTH_PASSWORD (complete lockout,
# no backup), and concurrent POST /config handlers on sibling uvicorn
# workers each rebuilt the file from the same stale snapshot — the loser's
# keys silently dropped (lost update). Now:
#   * the whole read-modify-write runs under an exclusive flock(2) on a
#     sibling ``.env.lock`` so every process serializes (threads AND the
#     other uvicorn workers). The lock lives on its own file so deleting or
#     recreating .env never strands the lock;
#   * the .env inode itself is flocked too (#2350): ``./.env`` is a
#     single-file bind mount to ``/app/.env`` in the api container, so the
#     host's ``./.env.lock`` and the container's ``/app/.env.lock`` are
#     different inodes — the env file is the ONLY lock target the CLI
#     (scripts/joidy.sh) and this process share. Acquisition order is fixed
#     (.env.lock first, then .env) to match the CLI and avoid deadlock;
#   * the previous contents are copied to ``.env.bak`` for rollback before
#     anything mutates (project rule: backup before touching critical
#     files);
#   * the new contents go to ``.env.tmp`` + fsync, then ``os.replace()``
#     swaps it in atomically — a crash can only leave the old file or the
#     new one, never a partial write;
#   * callers pass only the keys they mean to change: lines for keys not in
#     ``env_vars`` are preserved verbatim, so two concurrent writers editing
#     disjoint keys both land.


def _env_dir_is_writable(env_file: Path) -> bool:
    """Whether sibling artifacts can be created next to ``env_file``.

    A single-file bind mount (``./.env:/app/.env`` on installs whose compose
    project dir is read-only, e.g. the AUR package) leaves the parent
    directory unwritable for the container user: the env file itself stays
    writable through the mount, but ``.env.lock``/``.env.tmp``/``.env.bak``
    cannot be created and the atomic write path cannot run (#2255). Probing
    with ``mkstemp`` exercises exactly the create+unlink permission the
    artifacts need; it runs on every call so a chmod fix takes effect
    without a restart.
    """
    try:
        fd, probe = tempfile.mkstemp(dir=env_file.parent, prefix=env_file.name + ".", suffix=".probe")
    except OSError:
        return False
    os.close(fd)
    try:
        os.unlink(probe)
    except OSError:
        pass
    return True


def _merge_env_output(lines: list[str], env_vars: dict) -> list[str]:
    """Merge ``env_vars`` updates into the file's existing lines.

    Keys present in the file but absent from ``env_vars`` keep their line
    verbatim; keys in ``env_vars`` replace their line or are appended.
    """
    remaining = dict(env_vars)
    output: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in remaining:
                output.append(f"{key}={remaining.pop(key)}")
                continue
        output.append(line)

    if remaining:
        if output and output[-1].strip():
            output.append("")
        output.extend(f"{key}={value}" for key, value in remaining.items())
    return output


def _render_env(lines: list[str]) -> str:
    return "\n".join(lines).rstrip("\n") + "\n"


def write_env(env_vars: dict) -> None:
    """Persist ``env_vars`` while keeping the file's comments and layout.

    ``env_vars`` is a set of *updates*: keys present in the file but absent
    from ``env_vars`` keep their current line verbatim; keys in ``env_vars``
    replace their line (or are appended when new). Keys can never be deleted
    through this function.

    Raises ``ValueError`` — before touching the file — if any value could
    forge extra ``KEY=`` lines or execute under shell sourcing (#1312). This
    is the universal character check; the stricter per-key validators run at
    the API boundary via ``validate_env_value``.
    """
    for key, value in env_vars.items():
        _assert_safe_chars(key, str(value))

    env_file = get_env_file()
    if _env_dir_is_writable(env_file):
        _write_env_atomic(env_file, env_vars)
    else:
        _write_env_in_place(env_file, env_vars)
    # The signature check already invalidates on the next read; dropping the
    # entry eagerly also covers the same-mtime/same-size corner (#1518).
    _drop_env_cache(str(env_file))


def _write_env_atomic(env_file: Path, env_vars: dict) -> None:
    lock_file = env_file.with_name(env_file.name + ".lock")
    tmp_file = env_file.with_name(env_file.name + ".tmp")
    bak_file = env_file.with_name(env_file.name + ".bak")

    lock_fd = os.open(lock_file, os.O_RDWR | os.O_CREAT, ENV_FILE_MODE)
    # Second lock target: the .env inode itself. .env reaches the api
    # container as a single-file bind mount (``./.env:/app/.env``), so the
    # host's ``./.env.lock`` is a different inode from ``/app/.env.lock`` and
    # can never serialize host↔container writes. joidy.sh flocks the .env
    # inode around every mutation (#2350); locking it here too makes the CLI
    # and the API mutually exclusive. Order matches the CLI everywhere:
    # ``.env.lock`` first, then ``.env`` — no lock-ordering deadlock.
    env_lock_fd = os.open(env_file, os.O_RDWR | os.O_CREAT, ENV_FILE_MODE)
    with os.fdopen(lock_fd, "r+") as lock, os.fdopen(env_lock_fd) as env_lock:
        # Held across the entire read-modify-write so a second writer (in
        # this or another uvicorn worker) re-reads the file only after our
        # update is fully in place (#2142).
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        fcntl.flock(env_lock.fileno(), fcntl.LOCK_EX)

        lines: list[str] = []
        if env_file.is_file():
            # Rollback snapshot first — if anything below fails, the prior
            # file is recoverable from .env.bak.
            bak_fd = os.open(bak_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, ENV_FILE_MODE)
            with os.fdopen(bak_fd, "wb") as bak, open(env_file, "rb") as src:
                shutil.copyfileobj(src, bak)
            _secure_env_file(bak_file)
            with open(env_file) as f:
                lines = f.read().splitlines()

        output = _merge_env_output(lines, env_vars)

        # os.open with mode 0o600 so a *new* file is never readable by other
        # users even under a permissive umask (umask can only strip bits),
        # then chmod to tighten files that predate this fix or were created
        # by hand with a loose mode (#1281).
        try:
            tmp_fd = os.open(tmp_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, ENV_FILE_MODE)
            with os.fdopen(tmp_fd, "w") as f:
                f.write(_render_env(output))
                f.flush()
                os.fsync(f.fileno())
            _secure_env_file(tmp_file)
            try:
                os.replace(tmp_file, env_file)
            except OSError as exc:
                if exc.errno != errno.EBUSY:
                    raise
                # env_file is a single-file bind mount (docker-compose
                # `./.env:/app/.env`): rename(2) cannot replace a mount point
                # and fails EBUSY, turning every POST /config into a 500.
                # Fall back to an in-place write — still serialized by the
                # flock above and fsynced; only atomicity is lost, which a
                # mount point makes impossible by construction.
                with open(env_file, "w") as f:
                    f.write(_render_env(output))
                    f.flush()
                    os.fsync(f.fileno())
        finally:
            tmp_file.unlink(missing_ok=True)
        _secure_env_file(env_file)
        # fsync the directory so the rename itself survives a crash.
        try:
            dir_fd = os.open(env_file.parent, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass


def _write_env_in_place(env_file: Path, env_vars: dict) -> None:
    """Fallback writer for env files whose directory rejects siblings (#2255).

    flock(2) on the env file itself is still sound here: an unwritable
    directory means the inode can never be unlinked or renamed, so the lock
    cannot be stranded the way a lock on a replaceable file could be. The
    merge keeps comments and untouched keys identical to the atomic path.
    Atomicity and the ``.env.bak`` snapshot are impossible without a
    writable directory — a kill mid-write can truncate the file — so every
    use is logged loudly.
    """
    logger.warning(
        "env file directory %s is not writable; writing %s in place (no atomic rename, no .env.bak snapshot)",
        env_file.parent,
        env_file,
    )
    fd = os.open(env_file, os.O_RDWR | os.O_CREAT, ENV_FILE_MODE)
    with os.fdopen(fd, "r+") as env_f:
        fcntl.flock(env_f.fileno(), fcntl.LOCK_EX)
        output = _merge_env_output(env_f.read().splitlines(), env_vars)
        env_f.seek(0)
        env_f.write(_render_env(output))
        env_f.truncate()
        env_f.flush()
        os.fsync(env_f.fileno())
    _secure_env_file(env_file)


def unescape_env_value(value: str) -> str:
    """Collapse docker-compose ``$$`` escapes to a literal ``$`` (#1456).

    The deployment ``.env`` is dual-purpose: compose reads it for ``${VAR}``
    interpolation — where ``$$`` is the documented escape for a literal
    ``$`` — AND the API reads the same file raw through this module (the
    secrets below are never passed via compose ``environment:``). A secret
    written ``$$``-escaped for interpolation would otherwise be consumed
    verbatim: ``AUTH_PASSWORD=$$2b$$…`` failed the ``$2b$`` bcrypt prefix
    check, silently degraded to the plaintext-compare path, and made the
    literal escaped string the working password.

    ``read_env()`` intentionally stays raw (``update_config`` round-trips it
    through ``write_env()``); the unescape belongs to the *effective value*
    read path used by secret consumers. A ``$$`` in a file-consumed key is
    only ever authored as a compose escape, so collapsing it always yields
    the value the user meant.
    """
    if "$$" not in value:
        return value
    return value.replace("$$", "$")


def get_persisted(key: str) -> str:
    """Read a single key straight from disk.

    Needed because uvicorn runs with ``--workers``: a value written by the
    worker that handled a request is invisible to its siblings, whose in-memory
    ``settings`` object still holds the value loaded at startup.
    """
    return unescape_env_value(str(read_env().get(key, "")))


# ── Shipped placeholder values (#1393) ────────────────────────────────────
# .env.example publishes placeholder values for its secret keys
# (``SECRET_KEY=change_this_to_a_random_secret_key``). A deployment created by
# ``cp .env.example .env`` bypasses every write-path filter — the settings UI
# refuses the SECRET_KEY placeholder, but nothing intercepts a manual copy —
# so consumers must check at *use* time. A value on this list is treated as
# "not configured" everywhere: signing/encryption with a key published in the
# repository would be forgeable by anyone.
PLACEHOLDER_ENV_VALUES = frozenset(
    {
        "",  # empty or whitespace-only values count as unset
        "change_this_to_a_random_secret_key",  # shipped verbatim in .env.example
        "dev_secret_change_me",  # legacy config.py default
        "your_gemini_api_key_here",
        "changeme",
        "secret",
    }
)


def is_placeholder_env_value(value: str | None) -> bool:
    """True when ``value`` is empty or matches a known placeholder.

    Comparison is case-insensitive and ignores surrounding whitespace. Callers
    should treat a ``True`` result as "not configured" and fail closed.
    """
    if not value:
        return True
    return value.strip().lower() in PLACEHOLDER_ENV_VALUES


def get_effective_secret(env_key: str, fallback: str = "") -> str:
    """Effective value of a secret env key: persisted .env first, then ``fallback``.

    ``settings`` is loaded once at startup, so the persisted file (which
    ``POST /config/setup`` writes) is consulted first via :func:`get_persisted`
    — this keeps every uvicorn worker consistent after setup without a restart.
    A placeholder in the persisted file must not shadow a real ``fallback``
    value, and a placeholder in either source counts as "not configured"
    (returns ``""``) so callers fail closed (#1393).
    """
    for candidate in (get_persisted(env_key), fallback):
        if not is_placeholder_env_value(candidate):
            return candidate
    return ""
