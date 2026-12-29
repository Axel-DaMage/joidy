"""Shared CLI option declarations and per-invocation flag bundle.

Every data-plane command accepts the same trailing options so agents can
rely on a uniform surface:

    joidy notes new --title T --content - --json --yes
    joidy goals ls --output plain

The same flags also work at the root level (``joidy --json notes ls``) via
``ctx.obj``; command-level flags win when both are given.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Annotated, Any

import typer

from . import client as client_mod
from . import output

JSONOpt = Annotated[bool, typer.Option("--json", help="Emit raw JSON output (shorthand for --output json).")]
OutputOpt = Annotated[
    str | None,
    typer.Option("--output", "-o", help="Output format: json, table, or plain."),
]
JQOpt = Annotated[
    str | None,
    typer.Option("--jq", help="JMESPath expression applied to the output (e.g. '[].id')."),
]
YesOpt = Annotated[
    bool,
    typer.Option("--yes", "-y", help="Skip confirmation prompts (required for destructive ops when non-interactive)."),
]
NoColorOpt = Annotated[
    bool,
    typer.Option("--no-color", help="Disable ANSI colors (also honors NO_COLOR env var)."),
]
ApiUrlOpt = Annotated[
    str | None,
    typer.Option("--api-url", help="Joidy API base URL (overrides JOIDY_API_URL and stored config)."),
]
TokenOpt = Annotated[
    str | None,
    typer.Option("--token", help="Bearer token (overrides JOIDY_TOKEN and stored credentials)."),
]


@dataclass
class Flags:
    json: bool = False
    output_format: str | None = None
    jq: str | None = None
    yes: bool = False
    no_color: bool = False
    api_url: str | None = None
    token: str | None = None

    @classmethod
    def make(
        cls,
        ctx: typer.Context,
        *,
        json: bool = False,
        output_format: str | None = None,
        jq: str | None = None,
        yes: bool = False,
        no_color: bool = False,
        api_url: str | None = None,
        token: str | None = None,
    ) -> Flags:
        global_opts: dict[str, Any] = ctx.obj or {}
        eff_json = json or global_opts.get("json", False)
        eff_output = output_format if output_format is not None else global_opts.get("output_format")
        eff_jq = jq if jq is not None else global_opts.get("jq")
        eff_no_color = no_color or global_opts.get("no_color", False)
        # Piped stdout implies JSON data output (resolve_format), so stderr
        # must emit the structured error envelope too — never human text.
        json_errors = (
            eff_json
            or (eff_output is not None and eff_output.strip().lower() == "json")
            or eff_jq is not None
            or not sys.stdout.isatty()
        )
        output.configure(json_errors=json_errors, no_color=eff_no_color)
        # Validate --output eagerly before any API request or mutation runs.
        output.resolve_format(json_mode=eff_json, output_format=eff_output)
        return cls(
            json=eff_json,
            output_format=eff_output,
            jq=eff_jq,
            yes=yes or global_opts.get("yes", False),
            no_color=eff_no_color,
            api_url=api_url or global_opts.get("api_url"),
            token=token or global_opts.get("token"),
        )

    def emit(self, data: Any) -> None:
        output.emit(data, json_mode=self.json, jq=self.jq, output_format=self.output_format)

    def client(self) -> client_mod.ApiClient:
        return client_mod.create(api_url=self.api_url, token=self.token)
