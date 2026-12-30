"""``joidy integrations github`` — GitHub data plane (#2308).

Repos/orgs/issues/pulls/commits read paths, issue CRUD + comments, the
tracked-repo DB (``/repos/db``, ``/db/items``, ``/db/events``), repo sync,
vault repo bootstrap, and the device-flow polling/scopes endpoints.

``<full>`` arguments take the canonical ``owner/repo`` form.
"""

from __future__ import annotations

import sys
from typing import Annotated, Any, Literal

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

github_app = typer.Typer(
    help="GitHub data plane: repos, orgs, issues, pulls, tracked-repo DB, sync.",
    no_args_is_help=True,
)

FullArg = Annotated[str, typer.Argument(help="Repository in owner/repo form.")]
IssueStateOpt = Annotated[
    Literal["open", "closed", "all"],
    typer.Option("--state", help="Issue/PR state filter."),
]
PerPageOpt = Annotated[int, typer.Option("--per-page", "-n", help="Results per page (max 100).")]


def _repo_parts(full_name: str) -> tuple[str, str]:
    parts = full_name.strip().split("/")
    if len(parts) != 2 or not all(parts):
        output.die(f"invalid repository '{full_name}' — expected owner/repo", output.EXIT_USAGE)
    return parts[0], parts[1]


def _flags(ctx: typer.Context, **kw: Any) -> Flags:
    return Flags.make(ctx, **kw)


def _get(flags: Flags, path: str, **params: Any) -> Any:
    return client_mod.call(flags.client(), "GET", path, params={k: v for k, v in params.items() if v is not None})


# ── Identity / repos / orgs ──────────────────────────────────────────────────


@github_app.command("user")
def gh_user(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """The authenticated GitHub user (or the configured username's profile)."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_get(flags, "/integrations/github/user"))


@github_app.command("repos")
def gh_repos(
    ctx: typer.Context,
    page: Annotated[int, typer.Option("--page", "-p", help="Page number.")] = 1,
    per_page: PerPageOpt = 30,
    sort: Annotated[
        Literal["created", "updated", "pushed", "full_name"],
        typer.Option("--sort", help="Sort field."),
    ] = "updated",
    type: Annotated[
        Literal["all", "owner", "public", "private", "member"],
        typer.Option("--type", help="Repo visibility/ownership filter (token mode only)."),
    ] = "all",
    affiliation: Annotated[
        str | None,
        typer.Option("--affiliation", help="Comma-separated owner,collaborator,organization_member."),
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List repositories visible to the configured token/username."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(
        _get(
            flags,
            "/integrations/github/repos",
            page=page,
            per_page=per_page,
            sort=sort,
            type=type,
            affiliation=affiliation,
        )
    )


@github_app.command("repo")
def gh_repo(
    ctx: typer.Context,
    full: FullArg,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Single repository detail."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    owner, repo = _repo_parts(full)
    flags.emit(_get(flags, f"/integrations/github/repos/{owner}/{repo}"))


@github_app.command("orgs")
def gh_orgs(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Organizations the authenticated user belongs to (needs read:org scope)."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_get(flags, "/integrations/github/orgs"))


@github_app.command("org")
def gh_org(
    ctx: typer.Context,
    org: Annotated[str, typer.Argument(help="Organization login.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Single organization details."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_get(flags, f"/integrations/github/orgs/{org}"))


@github_app.command("org-repos")
def gh_org_repos(
    ctx: typer.Context,
    org: Annotated[str, typer.Argument(help="Organization login.")],
    page: Annotated[int, typer.Option("--page", "-p", help="Page number.")] = 1,
    per_page: PerPageOpt = 30,
    type: Annotated[
        Literal["all", "public", "private", "forks", "sources", "member"],
        typer.Option("--type", help="Repo type filter."),
    ] = "all",
    sort: Annotated[
        Literal["created", "updated", "pushed", "full_name"],
        typer.Option("--sort", help="Sort field."),
    ] = "updated",
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Repos of an organization."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(
        _get(flags, f"/integrations/github/orgs/{org}/repos", page=page, per_page=per_page, type=type, sort=sort)
    )


@github_app.command("branches")
def gh_branches(
    ctx: typer.Context,
    full: FullArg,
    page: Annotated[int, typer.Option("--page", "-p", help="Page number.")] = 1,
    per_page: PerPageOpt = 30,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Branch list for a repository."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    owner, repo = _repo_parts(full)
    flags.emit(_get(flags, f"/integrations/github/orgs/{owner}/repos/{repo}/branches", page=page, per_page=per_page))


# ── My issues / pulls / activity ─────────────────────────────────────────────

_FILTER_OPT = typer.Option("--filter", help="Search qualifier: all | created | assigned.")


@github_app.command("issues")
def gh_issues(
    ctx: typer.Context,
    state: IssueStateOpt = "open",
    filter: Annotated[Literal["all", "created", "assigned"], _FILTER_OPT] = "created",
    per_page: PerPageOpt = 30,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Issues involving the authenticated user (search-backed)."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_get(flags, "/integrations/github/issues", state=state, filter=filter, per_page=per_page))


@github_app.command("pulls")
def gh_pulls(
    ctx: typer.Context,
    state: IssueStateOpt = "open",
    filter: Annotated[Literal["all", "created", "assigned"], _FILTER_OPT] = "created",
    per_page: PerPageOpt = 30,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Pull requests involving the authenticated user (search-backed)."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_get(flags, "/integrations/github/pulls", state=state, filter=filter, per_page=per_page))


@github_app.command("activity")
def gh_activity(
    ctx: typer.Context,
    since: Annotated[str, typer.Option("--since", help="ISO-8601 timestamp — items closed/merged at or after it.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """PRs/issues that changed state (closed/merged) at or after --since."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_get(flags, "/integrations/github/activity", since=since))


# ── Per-repo issues ──────────────────────────────────────────────────────────


@github_app.command("repo-issues")
def gh_repo_issues(
    ctx: typer.Context,
    full: FullArg,
    state: IssueStateOpt = "open",
    per_page: PerPageOpt = 30,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List issues of one repository (includes PRs upstream, API-shaped)."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    owner, repo = _repo_parts(full)
    flags.emit(_get(flags, f"/integrations/github/repos/{owner}/{repo}/issues", state=state, per_page=per_page))


@github_app.command("issue")
def gh_issue(
    ctx: typer.Context,
    full: FullArg,
    number: Annotated[int, typer.Argument(help="Issue number.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Single issue detail."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    owner, repo = _repo_parts(full)
    flags.emit(_get(flags, f"/integrations/github/repos/{owner}/{repo}/issues/{number}"))


@github_app.command("issue-new")
def gh_issue_new(
    ctx: typer.Context,
    full: FullArg,
    title: Annotated[str, typer.Option("--title", "-t", help="Issue title.")],
    body: Annotated[str | None, typer.Option("--body", "-b", help="Issue body; '-' reads stdin.")] = None,
    label: Annotated[list[str] | None, typer.Option("--label", help="Label to apply (repeatable).")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Open a new issue on a repository."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    owner, repo = _repo_parts(full)
    payload: dict[str, Any] = {"title": title}
    if body is not None:
        payload["body"] = sys.stdin.read() if body == "-" else body
    if label:
        payload["labels"] = label
    flags.emit(
        client_mod.call(flags.client(), "POST", f"/integrations/github/repos/{owner}/{repo}/issues", body=payload)
    )


@github_app.command("issue-edit")
def gh_issue_edit(
    ctx: typer.Context,
    full: FullArg,
    number: Annotated[int, typer.Argument(help="Issue number.")],
    title: Annotated[str | None, typer.Option("--title", "-t", help="New title.")] = None,
    body: Annotated[str | None, typer.Option("--body", "-b", help="New body; '-' reads stdin.")] = None,
    state: Annotated[
        Literal["open", "closed"] | None,
        typer.Option("--state", help="Reopen or close the issue."),
    ] = None,
    label: Annotated[
        list[str] | None,
        typer.Option("--label", help="Full replacement label set (repeatable)."),
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Edit an issue's title/body/state/labels (all flags optional, PATCH semantics)."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    owner, repo = _repo_parts(full)
    params: dict[str, Any] = {}
    if title is not None:
        params["title"] = title
    if body is not None:
        params["body"] = sys.stdin.read() if body == "-" else body
    if state is not None:
        params["state"] = state
    if label is not None:
        params["labels"] = label
    if not params:
        output.die("nothing to update — pass --title/--body/--state/--label", output.EXIT_USAGE)
    flags.emit(
        client_mod.call(
            flags.client(), "PATCH", f"/integrations/github/repos/{owner}/{repo}/issues/{number}", params=params
        )
    )


@github_app.command("issue-close")
def gh_issue_close(
    ctx: typer.Context,
    full: FullArg,
    number: Annotated[int, typer.Argument(help="Issue number.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Close an issue."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    owner, repo = _repo_parts(full)
    flags.emit(
        client_mod.call(flags.client(), "POST", f"/integrations/github/repos/{owner}/{repo}/issues/{number}/close")
    )


@github_app.command("comments")
def gh_comments(
    ctx: typer.Context,
    full: FullArg,
    number: Annotated[int, typer.Argument(help="Issue number.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List comments on an issue."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    owner, repo = _repo_parts(full)
    flags.emit(_get(flags, f"/integrations/github/repos/{owner}/{repo}/issues/{number}/comments"))


@github_app.command("comment")
def gh_comment(
    ctx: typer.Context,
    full: FullArg,
    number: Annotated[int, typer.Argument(help="Issue number.")],
    body: Annotated[str, typer.Option("--body", "-b", help="Comment text; '-' reads stdin.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Add a comment to an issue."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    owner, repo = _repo_parts(full)
    text = sys.stdin.read() if body == "-" else body
    flags.emit(
        client_mod.call(
            flags.client(),
            "POST",
            f"/integrations/github/repos/{owner}/{repo}/issues/{number}/comments",
            body={"body": text},
        )
    )


# ── Pulls & commits ──────────────────────────────────────────────────────────


@github_app.command("repo-pulls")
def gh_repo_pulls(
    ctx: typer.Context,
    full: FullArg,
    state: IssueStateOpt = "open",
    per_page: PerPageOpt = 30,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List pull requests of one repository."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    owner, repo = _repo_parts(full)
    flags.emit(_get(flags, f"/integrations/github/repos/{owner}/{repo}/pulls", state=state, per_page=per_page))


@github_app.command("commits")
def gh_commits(
    ctx: typer.Context,
    full: FullArg,
    per_page: PerPageOpt = 30,
    sha: Annotated[str | None, typer.Option("--sha", help="Branch/tag/SHA to list commits from.")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List commits of one repository."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    owner, repo = _repo_parts(full)
    flags.emit(_get(flags, f"/integrations/github/repos/{owner}/{repo}/commits", per_page=per_page, sha=sha))


# ── Tracked-repo DB (github_repos / github_items / github_events) ───────────


@github_app.command("track")
def gh_track(
    ctx: typer.Context,
    full: FullArg,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Add a repository to the tracked-repo DB."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    owner, repo = _repo_parts(full)
    flags.emit(
        client_mod.call(
            flags.client(), "POST", "/integrations/github/repos/db", params={"full_name": f"{owner}/{repo}"}
        )
    )


@github_app.command("tracked")
def gh_tracked(
    ctx: typer.Context,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Max rows (1-200).")] = 50,
    offset: Annotated[int, typer.Option("--offset", help="Row offset.")] = 0,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List repositories tracked in the DB."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_get(flags, "/integrations/github/repos/db", limit=limit, offset=offset))


@github_app.command("untrack")
def gh_untrack(
    ctx: typer.Context,
    repo_id: Annotated[int, typer.Argument(help="Tracked repo DB id.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Remove a tracked repo and its synced items (asks for confirmation unless --yes)."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    output.confirm(f"Remove tracked repo {repo_id} and its synced items?", yes=flags.yes)
    flags.emit(client_mod.call(flags.client(), "DELETE", f"/integrations/github/repos/db/{repo_id}"))


@github_app.command("items")
def gh_items(
    ctx: typer.Context,
    repo_id: Annotated[int | None, typer.Option("--repo-id", help="Filter by tracked repo DB id.")] = None,
    goal_id: Annotated[int | None, typer.Option("--goal-id", help="Filter by linked goal id.")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Max rows (1-200).")] = 50,
    offset: Annotated[int, typer.Option("--offset", help="Row offset.")] = 0,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Synced issue/PR items in the DB."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(
        _get(flags, "/integrations/github/db/items", repo_id=repo_id, goal_id=goal_id, limit=limit, offset=offset)
    )


@github_app.command("link-goal")
def gh_link_goal(
    ctx: typer.Context,
    item_id: Annotated[int, typer.Argument(help="github_items DB id.")],
    goal: Annotated[int, typer.Option("--goal", help="Goal id to link.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Link a synced item to a goal."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(
        client_mod.call(
            flags.client(), "POST", f"/integrations/github/db/items/{item_id}/link-goal", params={"goal_id": goal}
        )
    )


@github_app.command("unlink-goal")
def gh_unlink_goal(
    ctx: typer.Context,
    item_id: Annotated[int, typer.Argument(help="github_items DB id.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Remove a synced item's goal link."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "DELETE", f"/integrations/github/db/items/{item_id}/link-goal"))


@github_app.command("events")
def gh_events(
    ctx: typer.Context,
    repo_id: Annotated[int | None, typer.Option("--repo-id", help="Filter by tracked repo DB id.")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Max rows (≤100).")] = 50,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Recorded webhook events (newest first)."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_get(flags, "/integrations/github/db/events", repo_id=repo_id, limit=limit))


@github_app.command("sync")
def gh_sync(
    ctx: typer.Context,
    repo_id: Annotated[int, typer.Argument(help="Tracked repo DB id.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Pull a tracked repo's issues into the DB."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "POST", f"/integrations/github/sync/repo/{repo_id}"))


# ── Vault repo bootstrap + OAuth helpers ────────────────────────────────────


@github_app.command("init-repo")
def gh_init_repo(
    ctx: typer.Context,
    name: Annotated[str, typer.Option("--name", help="Repository name (lowercase alphanumeric and hyphens).")],
    description: Annotated[str | None, typer.Option("--description", "-d", help="Repo description.")] = None,
    public: Annotated[bool, typer.Option("--public", help="Create a public repository (default private).")] = False,
    org: Annotated[str | None, typer.Option("--org", help="Create under this organization login.")] = None,
    branch: Annotated[str, typer.Option("--branch", help="Initial branch name.")] = "main",
    commit_message: Annotated[
        str, typer.Option("--commit-message", help="Initial commit message.")
    ] = "Initial commit from Joidy",
    no_push: Annotated[bool, typer.Option("--no-push", help="Create repo + local commit without pushing.")] = False,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Bootstrap a GitHub repo for the vault (init + gitignore + initial commit)."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body: dict[str, Any] = {
        "name": name,
        "private": not public,
        "branch": branch,
        "commit_message": commit_message,
        "auto_push": not no_push,
    }
    if description is not None:
        body["description"] = description
    if org is not None:
        body["org"] = org
    flags.emit(client_mod.call(flags.client(), "POST", "/integrations/github/vault/init-repo", body=body))


@github_app.command("oauth-poll")
def gh_oauth_poll(
    ctx: typer.Context,
    poll_token: Annotated[
        str,
        typer.Option("--poll-token", help="poll_token returned by `integrations connect github` (device flow)."),
    ],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Poll a device-flow authorization; returns pending/authorized/expired."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(
        client_mod.call(
            flags.client(), "POST", "/integrations/github/oauth/device/polling", body={"poll_token": poll_token}
        )
    )


@github_app.command("scopes")
def gh_scopes(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """OAuth scopes requested during connect (incl. read:org)."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_get(flags, "/integrations/github/oauth/scopes"))
