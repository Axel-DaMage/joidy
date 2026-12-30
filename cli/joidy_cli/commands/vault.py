"""``joidy vault`` — vault git sync and generated-file writes against ``/vault/*``."""

from __future__ import annotations

import sys
from typing import Annotated

import typer

from .. import client as client_mod
from .. import config, output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

vault_app = typer.Typer(
    help="Manage the vault's GitHub git link, sync triggers, and generated vault files.",
    no_args_is_help=True,
)


def _require_repo_url(repo_url: str | None) -> str:
    if repo_url is not None:
        return repo_url
    if output.is_interactive():
        return typer.prompt("Repository URL")
    output.die("--repo-url is required in non-interactive mode", output.EXIT_USAGE)
    raise AssertionError("unreachable")


@vault_app.command("link")
def link(
    ctx: typer.Context,
    repo_url: Annotated[str | None, typer.Option("--repo-url", help="https:// URL of the GitHub repo.")] = None,
    branch: Annotated[str | None, typer.Option("--branch", help="Branch to sync (default: remote default).")] = None,
    vault_id: Annotated[str, typer.Option("--vault-id")] = "default",
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Link a GitHub repo as the vault's git remote (#768)."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    body: dict = {"repo_url": _require_repo_url(repo_url), "vault_id": vault_id}
    if branch is not None:
        body["branch"] = branch
    flags.emit(client_mod.call(flags.client(), "POST", "/vault/git/link", body=body))


@vault_app.command("unlink")
def unlink(
    ctx: typer.Context,
    vault_id: Annotated[str, typer.Option("--vault-id")] = "default",
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Remove the vault's git link (asks for confirmation unless --yes)."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    output.confirm(f"Remove the git link for vault '{vault_id}'?", yes=flags.yes)
    result = client_mod.call(flags.client(), "DELETE", "/vault/git/link", params={"vault_id": vault_id})
    flags.emit(result if result is not None else {"status": "deleted", "vault_id": vault_id})


@vault_app.command("status")
def status(
    ctx: typer.Context,
    vault_id: Annotated[str, typer.Option("--vault-id")] = "default",
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show the vault git-sync state (branch, ahead/behind, dirty, conflict)."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/vault/git/status", params={"vault_id": vault_id}))


def _trigger(path: str, flags: Flags, body: dict | None = None) -> None:
    flags.emit(client_mod.call(flags.client(), "POST", path, body=body if body is not None else {}))


@vault_app.command("pull")
def pull(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Trigger a manual vault pull via the worker."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    _trigger("/vault/git/pull", flags)


@vault_app.command("push")
def push(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Trigger a manual vault push via the worker."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    _trigger("/vault/git/push", flags)


@vault_app.command("commit")
def commit(
    ctx: typer.Context,
    message: Annotated[str | None, typer.Option("--message", "-m", help="Commit message override.")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Trigger a manual vault commit via the worker."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    _trigger("/vault/git/commit", flags, {"message": message})


def _require_repo_name(name: str | None) -> str:
    if name is not None:
        return name
    if output.is_interactive():
        return typer.prompt("Repository name")
    output.die("--name is required in non-interactive mode", output.EXIT_USAGE)
    raise AssertionError("unreachable")


@vault_app.command("init-repo")
def init_repo(
    ctx: typer.Context,
    name: Annotated[
        str | None,
        typer.Option("--name", help="New GitHub repository name (lowercase letters, digits, hyphens)."),
    ] = None,
    description: Annotated[
        str | None,
        typer.Option("--description", "-d", help="Optional repository description."),
    ] = None,
    private: Annotated[
        bool,
        typer.Option("--private/--public", help="Repository visibility (default: --private)."),
    ] = True,
    org: Annotated[
        str | None,
        typer.Option("--org", help="GitHub organization login (defaults to personal account)."),
    ] = None,
    branch: Annotated[
        str,
        typer.Option("--branch", help="Initial branch name (default: main)."),
    ] = "main",
    commit_message: Annotated[
        str,
        typer.Option("--commit-message", "-m", help="Initial commit message."),
    ] = "Initial commit from Joidy",
    auto_push: Annotated[
        bool,
        typer.Option("--auto-push/--no-auto-push", help="Push initial commit to GitHub (default: --auto-push)."),
    ] = True,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Create a GitHub repo, initialize git in the vault, commit, and push (#770)."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    body: dict = {
        "name": _require_repo_name(name),
        "private": private,
        "branch": branch,
        "commit_message": commit_message,
        "auto_push": auto_push,
    }
    if description is not None:
        body["description"] = description
    if org is not None:
        body["org"] = org
    flags.emit(
        client_mod.call(
            flags.client(),
            "POST",
            "/integrations/github/vault/init-repo",
            body=body,
            timeout=config.get_timeout(150.0),
        )
    )


conditions_app = typer.Typer(
    help="Inspect, update, or reset automated git-sync trigger conditions (#772).",
    no_args_is_help=True,
)
vault_app.add_typer(conditions_app, name="conditions")


@conditions_app.command("get")
def conditions_get(
    ctx: typer.Context,
    vault_id: Annotated[str, typer.Option("--vault-id")] = "default",
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show the current automated commit/push/pull trigger conditions."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/vault/git/conditions", params={"vault_id": vault_id}))


@conditions_app.command("set")
def conditions_set(
    ctx: typer.Context,
    vault_id: Annotated[str, typer.Option("--vault-id")] = "default",
    auto_commit: Annotated[
        bool | None, typer.Option("--auto-commit/--no-auto-commit", help="Enable or disable automated commits.")
    ] = None,
    commit_interval_min: Annotated[
        int | None, typer.Option("--commit-interval-min", min=1, help="Auto-commit interval in minutes.")
    ] = None,
    commit_on_changes: Annotated[
        int | None, typer.Option("--commit-on-changes", min=1, help="Commit when N files have changed.")
    ] = None,
    commit_on_save: Annotated[
        bool | None,
        typer.Option("--commit-on-save/--no-commit-on-save", help="Commit immediately on save (debounced)."),
    ] = None,
    commit_on_idle_sec: Annotated[
        int | None, typer.Option("--commit-on-idle-sec", min=1, help="Commit after N seconds of idle.")
    ] = None,
    auto_push: Annotated[
        bool | None, typer.Option("--auto-push/--no-auto-push", help="Enable or disable automated pushes.")
    ] = None,
    push_interval_min: Annotated[
        int | None, typer.Option("--push-interval-min", min=1, help="Auto-push interval in minutes.")
    ] = None,
    push_on_commit: Annotated[
        bool | None, typer.Option("--push-on-commit/--no-push-on-commit", help="Push immediately after each commit.")
    ] = None,
    push_on_commits: Annotated[
        int | None, typer.Option("--push-on-commits", min=1, help="Push after N accumulated commits.")
    ] = None,
    auto_pull: Annotated[
        bool | None, typer.Option("--auto-pull/--no-auto-pull", help="Enable or disable automated pulls.")
    ] = None,
    pull_interval_min: Annotated[
        int | None, typer.Option("--pull-interval-min", min=1, help="Auto-pull interval in minutes.")
    ] = None,
    pull_on_startup: Annotated[
        bool | None, typer.Option("--pull-on-startup/--no-pull-on-startup", help="Pull when the worker starts.")
    ] = None,
    pull_before_push: Annotated[
        bool | None, typer.Option("--pull-before-push/--no-pull-before-push", help="Pull before pushing.")
    ] = None,
    commit_message: Annotated[
        str | None, typer.Option("--commit-message", help="Commit message template (supports {{date}}, {{numFiles}}).")
    ] = None,
    ignore_obsidian_git: Annotated[
        bool | None,
        typer.Option("--ignore-obsidian-git/--no-ignore-obsidian-git", help="Ignore obsidian-git plugin data.json."),
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Update one or more automated git-sync trigger conditions."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    body: dict = {}

    ac: dict = {}
    if auto_commit is not None:
        ac["enabled"] = auto_commit
    if commit_interval_min is not None:
        ac["intervalMin"] = commit_interval_min
    if commit_on_changes is not None:
        ac["onChanges"] = commit_on_changes
    if commit_on_save is not None:
        ac["onSave"] = commit_on_save
    if commit_on_idle_sec is not None:
        ac["onIdleSec"] = commit_on_idle_sec
    if ac:
        body["autoCommit"] = ac

    ap: dict = {}
    if auto_push is not None:
        ap["enabled"] = auto_push
    if push_interval_min is not None:
        ap["intervalMin"] = push_interval_min
    if push_on_commit is not None:
        ap["onCommit"] = push_on_commit
    if push_on_commits is not None:
        ap["onCommits"] = push_on_commits
    if ap:
        body["autoPush"] = ap

    apull: dict = {}
    if auto_pull is not None:
        apull["enabled"] = auto_pull
    if pull_interval_min is not None:
        apull["intervalMin"] = pull_interval_min
    if pull_on_startup is not None:
        apull["onStartup"] = pull_on_startup
    if pull_before_push is not None:
        apull["beforePush"] = pull_before_push
    if apull:
        body["autoPull"] = apull

    if commit_message is not None:
        body["commitMessage"] = commit_message
    if ignore_obsidian_git is not None:
        body["ignoreObsidianGitConfig"] = ignore_obsidian_git

    if not body:
        output.die("Pass at least one condition option to update", output.EXIT_USAGE)

    flags.emit(
        client_mod.call(flags.client(), "PUT", "/vault/git/conditions", params={"vault_id": vault_id}, body=body)
    )


@conditions_app.command("reset")
def conditions_reset(
    ctx: typer.Context,
    vault_id: Annotated[str, typer.Option("--vault-id")] = "default",
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Reset automated git-sync trigger conditions to defaults."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    output.confirm(f"Reset git-sync conditions for vault '{vault_id}' to defaults?", yes=flags.yes)
    flags.emit(
        client_mod.call(flags.client(), "POST", "/vault/git/conditions/reset", params={"vault_id": vault_id}, body={})
    )


gitignore_app = typer.Typer(
    help="Inspect or update the vault-root .gitignore used by git sync.",
    no_args_is_help=True,
)
vault_app.add_typer(gitignore_app, name="gitignore")


@gitignore_app.command("get")
def gitignore_get(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show the vault-root .gitignore content and whether it exists."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/vault/git/gitignore"))


def _require_gitignore_content(content: str | None) -> str:
    if content == "-":
        return sys.stdin.read()
    if content is not None:
        return content
    output.die(
        "--content is required; pass --content - to read it from stdin",
        output.EXIT_USAGE,
    )
    raise AssertionError("unreachable")


@gitignore_app.command("set")
def gitignore_set(
    ctx: typer.Context,
    content: Annotated[
        str | None,
        typer.Option("--content", "-c", help="New .gitignore content; '-' reads it from stdin."),
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Replace the vault-root .gitignore content."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    body = {"content": _require_gitignore_content(content)}
    flags.emit(client_mod.call(flags.client(), "PUT", "/vault/git/gitignore", body=body))


@vault_app.command("provision")
def provision(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Provision the configured vault: root dir + managed skeleton + seed files (#2491).

    Idempotent — seeds only while the vault is missing or completely empty;
    a non-empty vault is reported as "existing" and never modified.
    """
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    _trigger("/vault/provision", flags)


@vault_app.command("write-daily")
def write_daily(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Generate/refresh today's daily note in the vault."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    flags.emit(client_mod.call(flags.client(), "POST", "/vault/write-daily"))


@vault_app.command("write-objectives")
def write_objectives(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Write objectives summary files to the vault."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    flags.emit(client_mod.call(flags.client(), "POST", "/vault/write-objectives"))


@vault_app.command("write-skills")
def write_skills(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Write skill-tree files to the vault."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    flags.emit(client_mod.call(flags.client(), "POST", "/vault/write-skills"))


@vault_app.command("templates")
def templates_list(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List note templates from the configured vault templates folder (#2530).

    Returns ``{"folder": ..., "templates": [{"name", "content"}]}`` read from
    the ``vault_templates_folder`` setting (change it via
    ``joidy config set vault_templates_folder <name>``).
    """
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/vault/templates"))


@vault_app.command("restore-goals")
def restore_goals(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Restore goals from vault objective files."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    flags.emit(client_mod.call(flags.client(), "POST", "/vault/restore-goals"))


@vault_app.command("doctor")
def doctor(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Validate the configured vault against the Joidy vault format spec (#2496).

    Runs the same checks as GET /vault/doctor: managed-folder resolution,
    orphan joidy_managed/joidy_generated markers and managed sections, and
    watcher-importable file counts. Emits the full report; exits 0 only when
    status is "ok" — "warn" (issues found) and "no_vault" (not configured)
    exit 1.
    """
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    report = client_mod.call(flags.client(), "GET", "/vault/doctor")
    flags.emit(report)
    if isinstance(report, dict) and report.get("status") != "ok":
        raise typer.Exit(output.EXIT_ERROR)
