"""Stack-management delegation.

The data-plane CLI does not reimplement Docker orchestration — ``joidy
up/down/status/logs/...`` forwards to the existing ``scripts/joidy.sh``
stack CLI, resolved the same way that script resolves its project dir:

1. ``$JOIDY_STACK_CLI`` — explicit path to a stack script/binary
2. ``$JOIDY_DIR/scripts/joidy.sh``
3. ``~/.config/joidy/path`` → ``<dir>/scripts/joidy.sh``
4. ``/etc/joidy/path`` → ``<dir>/scripts/joidy.sh`` (system/AUR install)
5. ``/usr/share/joidy/scripts/joidy.sh`` (AUR layout)
6. A ``joidy`` shell script on PATH (the bash CLI coexisting with this one)

``joidy status --json`` (or piped status) bypasses the delegate and emits
``docker compose ps --format json`` as a JSON array for agents.

Global flags are never forwarded verbatim — ``joidy.sh`` would silently drop
or misparse them (#2367). ``dispatch()`` maps the ones the stack layer can
honor and fails with ``EXIT_USAGE`` on the rest:

- ``--json`` / ``--output json`` → JSON path (``status``, ``doctor``) or
  usage error for commands without a JSON envelope
- ``--no-color`` → ``NO_COLOR=1`` in the delegated process environment
- ``--yes`` / ``-y`` → ``JOIDY_YES=1`` (auto-accepts the image-pull prompt
  and the ``restore --force`` overwrite guard)
- ``--output table|plain``, ``--jq``, ``--api-url``, ``--token`` → no stack
  equivalent → ``EXIT_USAGE``
"""

from __future__ import annotations

import json as _json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import output

STACK_COMMANDS = (
    "up",
    "update",
    "down",
    "restart",
    "sleep",
    "wake",
    "status",
    "logs",
    "backup",
    "restore",
    "idle",
    "doctor",
    "pull",
)

# Deadline (seconds) for the Python-side ``docker compose ps`` in
# ``status_json`` — a wedged daemon must fail fast, not hang ``joidy
# status --json`` forever (#2349).
STATUS_PS_TIMEOUT = 15.0

# Per-command ceilings (seconds) for delegated stack commands that must
# terminate (#2349). Deliberately absent — kept unbounded:
#   * ``logs``        always tails (``dc logs -f``)
#   * ``idle``        ``idle run`` is a foreground watchdog loop (systemd)
#   * ``up``/``update``/``restart``/``pull``  wait on image pulls and the
#     interactive pull prompt — network-bound, not engine-bound
# ``backup``/``restore`` exceed joidy.sh's own pg_dump/pg_restore deadline
# (JOIDY_BACKUP_TIMEOUT / JOIDY_RESTORE_TIMEOUT, default 300s) so the inner
# timeout fires first and reports the clearer message.
STACK_RUN_TIMEOUTS: dict[str, float] = {
    "status": 30.0,
    "doctor": 120.0,
    "down": 300.0,
    "sleep": 120.0,
    "wake": 120.0,
    "backup": 360.0,
    "restore": 360.0,
}


def _project_dir_candidates() -> list[Path]:
    candidates: list[Path] = []
    joidy_dir = os.environ.get("JOIDY_DIR")
    if joidy_dir:
        candidates.append(Path(joidy_dir))
    for pointer in (Path.home() / ".config" / "joidy" / "path", Path("/etc/joidy/path")):
        try:
            if pointer.is_file():
                candidates.append(Path(pointer.read_text(encoding="utf-8").strip()))
        except OSError:
            continue
    return candidates


def project_dir() -> Path | None:
    for candidate in _project_dir_candidates():
        if (candidate / "docker-compose.yml").is_file():
            return candidate
    return None


def find_stack_cli() -> Path | None:
    """Locate the stack CLI (joidy.sh on POSIX, joidy.ps1 on Windows)."""
    explicit = os.environ.get("JOIDY_STACK_CLI")
    if explicit:
        return Path(explicit) if Path(explicit).exists() else None

    script_names = ("joidy.ps1", "joidy.sh") if sys.platform == "win32" else ("joidy.sh",)

    for candidate in _project_dir_candidates():
        for sname in script_names:
            script = candidate / "scripts" / sname
            if script.is_file():
                return script

    if sys.platform == "win32":
        local_ps1 = Path.home() / ".local" / "bin" / "joidy.ps1"
        if local_ps1.is_file():
            return local_ps1

    aur = Path("/usr/share/joidy/scripts/joidy.sh")
    if aur.is_file():
        return aur

    for name in ("joidy", "joidy.sh"):
        found = shutil.which(name)
        if found and _looks_like_shell_script(Path(found)):
            return Path(found)
    return None


def _looks_like_shell_script(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            shebang = fh.readline(200)
    except OSError:
        return False
    return b"/sh" in shebang or b"/bash" in shebang or b"/zsh" in shebang


# Stack commands with a documented JSON output path (#2367): `status` via the
# Python-side compose-ps JSON array, `doctor` via joidy.sh's own --json.
STACK_JSON_COMMANDS = ("status", "doctor")


def run(argv: list[str], *, env: dict[str, str] | None = None) -> int:
    """Forward ``argv`` to the stack CLI; returns its exit code.

    ``env`` holds translated global flags (``NO_COLOR``, ``JOIDY_YES``) that
    override the inherited environment for the delegated process.
    """
    script = find_stack_cli()
    if script is None:
        output.die(
            "stack CLI not found — set JOIDY_STACK_CLI or JOIDY_DIR, or create ~/.config/joidy/path",
            output.EXIT_USAGE,
        )
    if script.suffix.lower() == ".ps1":
        shell = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
        cmd = [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), *argv]
    else:
        cmd = [str(script), *argv]
    # Bounded commands get a ceiling so a wedged engine fails with
    # EXIT_SERVER instead of hanging forever (#2349); streaming/pulling
    # commands get timeout=None and stay unbounded.
    timeout = STACK_RUN_TIMEOUTS.get(argv[0]) if argv else None
    try:
        proc = subprocess.run(  # noqa: S603
            cmd,
            check=False,
            env={**os.environ, **env} if env else None,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        output.die(
            f"`joidy {argv[0]}` timed out after {timeout:g}s — the container engine is not responding",
            output.EXIT_SERVER,
            hint="Check `docker info` — a wedged daemon makes every compose call block.",
        )
        return output.EXIT_SERVER  # unreachable
    except OSError as exc:
        output.die(f"failed to run stack CLI {script}: {exc}", output.EXIT_ERROR)
        return output.EXIT_ERROR  # unreachable
    return proc.returncode


def _flag_not_supported(command: str, flag: str) -> None:
    output.die(
        f"`joidy {command}` does not support {flag} — it applies to the Joidy API, not the stack",
        output.EXIT_USAGE,
    )


def _output_flag_json(command: str, value: str, flag: str) -> bool:
    """True when an --output value selects JSON; die(EXIT_USAGE) otherwise."""
    if value.strip().lower() == "json":
        return True
    _flag_not_supported(command, f"{flag} {value}")
    return False  # unreachable


def _translate(command: str, args: list[str], obj: dict) -> tuple[list[str], dict[str, str], bool]:
    """Split passthrough args + root flags into stack-forwardable pieces.

    Returns ``(forwarded_args, env_overrides, want_json)``. Flags without a
    stack equivalent die with ``EXIT_USAGE`` (#2367).
    """
    env: dict[str, str] = {}
    forwarded: list[str] = []
    want_json = False
    positional_only = False
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if positional_only:
            forwarded.append(arg)
        elif arg == "--":
            positional_only = True
        elif arg == "--json":
            want_json = True
        elif arg == "--no-color":
            env["NO_COLOR"] = "1"
        elif arg in ("--yes", "-y"):
            env["JOIDY_YES"] = "1"
        elif arg in ("--output", "-o"):
            if i >= len(args):
                output.die(f"{arg} requires a value", output.EXIT_USAGE)
            want_json = _output_flag_json(command, args[i], arg)
            i += 1
        elif arg.startswith("--output=") or arg.startswith("-o="):
            want_json = _output_flag_json(command, arg.split("=", 1)[1], arg.split("=", 1)[0])
        elif arg == "--jq" or arg.startswith("--jq="):
            _flag_not_supported(command, "--jq")
        elif arg == "--api-url" or arg.startswith("--api-url="):
            _flag_not_supported(command, "--api-url")
        elif arg == "--token" or arg.startswith("--token="):
            _flag_not_supported(command, "--token")
        else:
            forwarded.append(arg)

    # Same mapping for globals given before the subcommand (`joidy --json up`)
    # — typer consumed them into the root callback's ctx.obj.
    fmt = (obj.get("output_format") or "").strip().lower() or None
    if fmt == "json":
        want_json = True
    elif fmt is not None:
        _flag_not_supported(command, f"--output {fmt}")
    if obj.get("json"):
        want_json = True
    for flag, key in (("--jq", "jq"), ("--api-url", "api_url"), ("--token", "token")):
        if obj.get(key):
            _flag_not_supported(command, flag)
    if obj.get("no_color"):
        env["NO_COLOR"] = "1"
    if obj.get("yes"):
        env["JOIDY_YES"] = "1"
    return forwarded, env, want_json


def dispatch(command: str, args: list[str], obj: dict | None = None) -> int:
    """Forward ``joidy <command>`` to the stack CLI after flag translation.

    ``args`` are the passthrough leftovers (ctx.args); ``obj`` the root
    callback's parsed global flags. Commands without a JSON envelope die with
    ``EXIT_USAGE`` on ``--json`` instead of silently ignoring it (#2367).
    """
    forwarded, env, want_json = _translate(command, args, obj or {})
    if command == "status" and (want_json or not output.is_interactive()):
        if forwarded:
            output.die(f"unexpected arguments for `joidy status`: {' '.join(forwarded)}", output.EXIT_USAGE)
        status_json()
        return output.EXIT_OK
    if want_json:
        if command == "doctor":
            forwarded.append("--json")
        else:
            output.die(
                f"`joidy {command}` does not support --json",
                output.EXIT_USAGE,
                hint="JSON output is available for `joidy status --json` and `joidy doctor --json`.",
            )
    return run([command, *forwarded], env=env)


def _resolve_env_file(proj: Path) -> Path | None:
    """Locate the compose ``.env`` file, matching ``scripts/joidy.sh`` resolution."""
    if (proj / ".env").is_file():
        return proj / ".env"
    cfg_dir = os.environ.get("JOIDY_CONFIG_DIR")
    if cfg_dir and (Path(cfg_dir) / ".env").is_file():
        return Path(cfg_dir) / ".env"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    user_cfg = Path(xdg) / "joidy" if xdg else Path.home() / ".config" / "joidy"
    if (user_cfg / ".env").is_file():
        return user_cfg / ".env"
    return None


def status_json() -> None:
    """Emit ``docker compose ps`` as a JSON array (agent-facing ``joidy status --json``)."""
    proj = project_dir()
    if proj is None:
        output.die(
            "Joidy project dir not found — set JOIDY_DIR or create ~/.config/joidy/path",
            output.EXIT_USAGE,
        )
    cmd = ["docker", "compose"]
    env_file = _resolve_env_file(proj)
    if env_file is not None and env_file != proj / ".env":
        cmd.extend(["--env-file", str(env_file)])
    cmd.extend(["ps", "--format", "json"])
    try:
        proc = subprocess.run(  # noqa: S603
            cmd,
            cwd=proj,
            check=False,
            capture_output=True,
            text=True,
            timeout=STATUS_PS_TIMEOUT,
        )
    except FileNotFoundError:
        output.die("docker is not installed or not on PATH", output.EXIT_SERVER)
        return  # unreachable
    except subprocess.TimeoutExpired:
        output.die(
            f"docker compose ps timed out after {STATUS_PS_TIMEOUT:g}s — the container engine is not responding",
            output.EXIT_SERVER,
            hint="Check `docker info` — a wedged daemon makes every compose call block.",
        )
    if proc.returncode != 0:
        output.die(f"docker compose ps failed: {proc.stderr.strip()}", output.EXIT_SERVER)
    # `compose ps --format json` emits one JSON object per line; compose plugin
    # noise can leak non-JSON lines, so malformed lines are skipped (#2310).
    services = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            services.append(_json.loads(line))
        except _json.JSONDecodeError:
            continue
    output.emit(services, json_mode=True)


def status_tty() -> int:
    """Interactive ``joidy status`` — human output via the stack CLI."""
    return run(["status"])


def status(*, json_mode: bool) -> int | None:
    if json_mode or not sys.stdout.isatty():
        status_json()
        return None
    return status_tty()
