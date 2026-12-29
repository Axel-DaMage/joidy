"""Output, error, color, spinner, and exit-code conventions shared by every command.

Exit codes (stable, documented — see ``joidy commands --json``):

- ``0`` success
- ``1`` generic error (including 4xx responses not mapped below)
- ``2`` usage error (missing/invalid arguments, API 400/422)
- ``3`` authentication required or rejected (401/403)
- ``4`` resource not found (404)
- ``5`` server error or API unreachable

Output rules:

- ``--json`` or ``--output json`` always emits the raw API payload as pretty JSON.
- ``--output table`` emits terminal-width-aware aligned tables / key-value blocks.
- ``--output plain`` emits tab-separated plain text suitable for Unix pipelines.
- ``--jq <expr>`` applies a JMESPath expression (like ``aws --query`` /
  ``gh --jq``) and emits the result as JSON.
- When stdout is not a TTY and no ``--output`` is given, output defaults to JSON
  so agents never scrape human-formatted text.
- All errors go to stderr; stdout stays machine-readable. When JSON mode is
  active, errors are emitted as structured JSON:
  ``{"error": {"code": "...", "exit_code": N, "message": "...", "hint": "..."}}``.
"""

from __future__ import annotations

import contextlib
import json as _json
import os
import shutil
import sys
import threading
from collections.abc import Iterator
from typing import Any, NoReturn

import typer

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_AUTH = 3
EXIT_NOT_FOUND = 4
EXIT_SERVER = 5

EXIT_CODES: dict[str, str] = {
    "0": "success",
    "1": "generic error / unexpected API failure",
    "2": "usage error (bad arguments, API 400/422)",
    "3": "authentication required or rejected (401/403)",
    "4": "resource not found (404)",
    "5": "server error or API unreachable",
}

_EXIT_TO_ERROR_CODE: dict[int, str] = {
    EXIT_ERROR: "error",
    EXIT_USAGE: "usage_error",
    EXIT_AUTH: "auth_error",
    EXIT_NOT_FOUND: "not_found",
    EXIT_SERVER: "server_error",
}

OUTPUT_MODES = ("json", "table", "plain")

_MAX_COLS = 8
_MIN_COL_WIDTH = 8
_DEFAULT_TERM_WIDTH = 100
# Rows scanned for key discovery / column widths in table & plain renderers.
# Heterogeneous lists can surface keys late, so the bound is generous but
# still bounded to keep rendering O(1) on huge payloads.
_KEY_SCAN_LIMIT = 200

# Per-invocation rendering state, reset by Flags.make / root callback.
_state: dict[str, bool] = {"json_errors": False, "no_color": False}


def configure(*, json_errors: bool = False, no_color: bool = False) -> None:
    """Configure error formatting and color preference for the current command."""
    _state["json_errors"] = json_errors
    _state["no_color"] = no_color


def color_enabled(*, stream: Any = None) -> bool:
    """True when ANSI colors should be emitted (respects NO_COLOR and --no-color)."""
    if _state["no_color"] or os.environ.get("NO_COLOR"):
        return False
    target = stream if stream is not None else sys.stdout
    return bool(getattr(target, "isatty", lambda: False)())


def _use_unicode(stream: Any = None) -> bool:
    target = stream if stream is not None else sys.stdout
    encoding = (getattr(target, "encoding", None) or "").lower()
    return encoding.startswith("utf")


def is_interactive() -> bool:
    """True only when both stdin and stdout are real terminals."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def _style(text: str, *, fg: str | None = None, bold: bool = False, stream: Any = None) -> str:
    if not color_enabled(stream=stream):
        return text
    return typer.style(text, fg=fg, bold=bold)


def err(
    message: str,
    *,
    code: int = EXIT_ERROR,
    error_code: str | None = None,
    hint: str | None = None,
    status: int | None = None,
) -> None:
    """Write an error message to stderr (structured JSON when in JSON mode)."""
    if _state["json_errors"]:
        payload: dict[str, Any] = {
            "code": error_code or _EXIT_TO_ERROR_CODE.get(code, "error"),
            "exit_code": code,
            "message": message,
        }
        if status is not None:
            payload["status"] = status
        if hint:
            payload["hint"] = hint
        typer.echo(_json.dumps({"error": payload}, ensure_ascii=False), err=True)
        return

    prefix = _style("joidy: error:", fg=typer.colors.RED, bold=True, stream=sys.stderr)
    typer.echo(f"{prefix} {message}", err=True)
    if hint and hint not in message:
        hint_prefix = _style("joidy: hint:", fg=typer.colors.YELLOW, stream=sys.stderr)
        typer.echo(f"{hint_prefix} {hint}", err=True)


def warn(message: str) -> None:
    """Write a non-fatal warning to stderr (stdout stays machine-readable)."""
    prefix = _style("joidy: warning:", fg=typer.colors.YELLOW, bold=True, stream=sys.stderr)
    typer.echo(f"{prefix} {message}", err=True)


def die(
    message: str,
    code: int = EXIT_ERROR,
    *,
    error_code: str | None = None,
    hint: str | None = None,
    status: int | None = None,
) -> NoReturn:
    """Print an error on stderr and exit with a stable exit code."""
    err(message, code=code, error_code=error_code, hint=hint, status=status)
    raise typer.Exit(code)


@contextlib.contextmanager
def spinner(label: str) -> Iterator[None]:
    """Show a lightweight spinner on stderr when running interactively on a TTY."""
    if not sys.stderr.isatty() or _state["json_errors"] or not color_enabled(stream=sys.stderr):
        yield
        return

    frames = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏") if _use_unicode(sys.stderr) else ("|", "/", "-", "\\")
    stop = threading.Event()

    def _run() -> None:
        idx = 0
        while not stop.wait(0.08):
            sys.stderr.write(f"\r{frames[idx % len(frames)]} {label}")
            sys.stderr.flush()
            idx += 1

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=0.5)
        sys.stderr.write("\r\033[K")
        sys.stderr.flush()


def resolve_format(*, json_mode: bool = False, output_format: str | None = None) -> str:
    """Resolve effective output mode: json | table | plain."""
    if json_mode:
        return "json"
    if output_format is not None:
        fmt = output_format.strip().lower()
        if fmt not in OUTPUT_MODES:
            die(
                f"invalid --output '{output_format}' (allowed: {', '.join(OUTPUT_MODES)})",
                EXIT_USAGE,
                hint="Use --output json, --output table, or --output plain.",
            )
        return fmt
    return "table" if sys.stdout.isatty() else "json"


def emit(
    data: Any,
    *,
    json_mode: bool = False,
    jq: str | None = None,
    output_format: str | None = None,
) -> None:
    """Render ``data`` per the output rules above."""
    if jq is not None:
        import jmespath
        from jmespath import exceptions as jmes_exceptions

        try:
            data = jmespath.search(jq, data)
        except jmes_exceptions.JMESPathError as exc:
            die(
                f"invalid --jq expression: {exc}",
                EXIT_USAGE,
                hint="Check JMESPath syntax, e.g. --jq '[].id' or --jq 'items[0].title'.",
            )
        json_mode = True

    mode = resolve_format(json_mode=json_mode, output_format=output_format)
    if mode == "json":
        typer.echo(_json.dumps(data, indent=2, ensure_ascii=False, default=str))
    elif mode == "plain":
        _plain(data)
    else:
        _human(data)


def confirm(prompt: str, *, yes: bool = False) -> None:
    """Gate a destructive action behind a confirmation.

    ``--yes`` skips the prompt. When stdin or stdout is not a TTY the prompt
    cannot be shown without leaking text into the pipe, so the operation
    aborts with a usage error unless ``--yes`` was given — same contract as
    ``gh``/``vercel``.
    """
    if yes:
        return
    if not is_interactive():
        die(
            "confirmation required; pass --yes in non-interactive mode",
            EXIT_USAGE,
            hint="Re-run with --yes / -y to confirm non-interactively.",
        )
    if not typer.confirm(prompt):
        die("aborted", EXIT_ERROR)


def _fmt(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return _json.dumps(value, ensure_ascii=False, default=str)
    if value is None:
        return ""
    return str(value)


def _plain(data: Any) -> None:
    if data is None:
        return
    if isinstance(data, list):
        if not data:
            return
        if all(isinstance(item, dict) for item in data):
            keys: list[str] = []
            for row in data[:_KEY_SCAN_LIMIT]:
                for key in row:
                    if key not in keys:
                        keys.append(key)
            typer.echo("\t".join(keys))
            for row in data:
                typer.echo("\t".join(_fmt(row.get(key)).replace("\t", " ").replace("\n", " ") for key in keys))
        else:
            for item in data:
                typer.echo(_fmt(item))
    elif isinstance(data, dict):
        for key, value in data.items():
            typer.echo(f"{key}\t{_fmt(value).replace(chr(10), ' ')}")
    else:
        typer.echo(_fmt(data))


def _human(data: Any) -> None:
    if data is None:
        return
    if isinstance(data, list):
        if not data:
            typer.echo(_style("(no results)", fg=typer.colors.BRIGHT_BLACK))
            return
        if all(isinstance(item, dict) for item in data):
            _table(data)
        else:
            for item in data:
                typer.echo(_fmt(item))
    elif isinstance(data, dict):
        width = max((len(key) for key in data), default=0)
        for key, value in data.items():
            label = _style(f"{key:<{width}}", bold=True)
            typer.echo(f"{label} : {_fmt(value)}")
    else:
        typer.echo(_fmt(data))


def _table(rows: list[dict[str, Any]]) -> None:
    keys: list[str] = []
    for row in rows[:_KEY_SCAN_LIMIT]:
        for key in row:
            if key not in keys:
                keys.append(key)
    keys = keys[:_MAX_COLS]
    if not keys:
        return

    term_width = shutil.get_terminal_size((_DEFAULT_TERM_WIDTH, 24)).columns
    gap = 2 * max(len(keys) - 1, 0)
    avail = max(term_width - gap, len(keys) * _MIN_COL_WIDTH)
    max_col = max(_MIN_COL_WIDTH, min(40, avail // len(keys)))
    ellipsis = "…" if _use_unicode() else "..."

    def clip(value: str, width: int) -> str:
        clean = value.replace("\n", " ")
        if len(clean) <= width:
            return clean
        keep = max(1, width - len(ellipsis))
        return clean[:keep] + ellipsis

    widths = {
        key: min(max_col, max([len(key)] + [len(_fmt(row.get(key))) for row in rows[:_KEY_SCAN_LIMIT]])) for key in keys
    }
    header = "  ".join(key.ljust(widths[key]) for key in keys)
    sep_char = "─" if _use_unicode() else "-"
    typer.echo(_style(header, bold=True))
    typer.echo(_style("  ".join(sep_char * widths[key] for key in keys), fg=typer.colors.BRIGHT_BLACK))
    for row in rows:
        typer.echo("  ".join(clip(_fmt(row.get(key)), widths[key]).ljust(widths[key]) for key in keys))
