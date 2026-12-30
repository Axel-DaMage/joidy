"""``joidy integrations gmail`` — Gmail data plane (#2308).

Mailbox operations beyond connect/status: accounts, labels, message
list/read/send, label mutations (archive/trash/read/star), attachment
download, Pub/Sub watch and history polling. Most commands accept
``--account <id>`` to scope the call to one connected mailbox (#1659).
"""

from __future__ import annotations

import base64
import mimetypes
import sys
from pathlib import Path
from typing import Annotated, Any

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

gmail_app = typer.Typer(help="Gmail data plane: messages, labels, watch, history.", no_args_is_help=True)
watch_app = typer.Typer(help="Gmail Pub/Sub push watch (requires GOOGLE_GMAIL_PUBSUB_TOPIC).", no_args_is_help=True)
gmail_app.add_typer(watch_app, name="watch")

AccountOpt = Annotated[
    int | None,
    typer.Option("--account", help="email_accounts id — scope the call to one connected mailbox."),
]


def _account_params(account: int | None) -> dict[str, Any]:
    return {"account_id": account} if account is not None else {}


def _message_action(flags: Flags, action: str, message_id: str, account: int | None) -> None:
    flags.emit(
        client_mod.call(
            flags.client(),
            "POST",
            f"/integrations/gmail/messages/{message_id}/{action}",
            params=_account_params(account),
        )
    )


# ── Accounts ─────────────────────────────────────────────────────────────────


@gmail_app.command("accounts")
def gmail_accounts(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List connected Gmail mailboxes."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/integrations/gmail/accounts"))


@gmail_app.command("account-edit")
def gmail_account_edit(
    ctx: typer.Context,
    account_id: Annotated[int, typer.Argument(help="email_accounts id.")],
    name: Annotated[str | None, typer.Option("--name", help="New display name for the mailbox.")] = None,
    active: Annotated[
        bool | None, typer.Option("--active/--inactive", help="Activate or deactivate the mailbox.")
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Rename or activate/deactivate a connected mailbox."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body: dict[str, Any] = {}
    if name is not None:
        body["display_name"] = name
    if active is not None:
        body["is_active"] = active
    if not body:
        output.die("nothing to update — pass --name and/or --active/--inactive", output.EXIT_USAGE)
    flags.emit(client_mod.call(flags.client(), "PATCH", f"/integrations/gmail/accounts/{account_id}", body=body))


@gmail_app.command("account-rm")
def gmail_account_rm(
    ctx: typer.Context,
    account_id: Annotated[int, typer.Argument(help="email_accounts id.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Disconnect one mailbox — drops the account row and credentials (asks unless --yes)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    output.confirm(f"Disconnect Gmail account {account_id}?", yes=flags.yes)
    client_mod.call(flags.client(), "DELETE", f"/integrations/gmail/accounts/{account_id}")
    flags.emit({"status": "disconnected", "account_id": account_id})


# ── Labels & messages ────────────────────────────────────────────────────────


@gmail_app.command("labels")
def gmail_labels(
    ctx: typer.Context,
    account: AccountOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List mailbox labels (system + user) with message/unread counters."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/integrations/gmail/labels", params=_account_params(account)))


@gmail_app.command("ls")
def gmail_ls(
    ctx: typer.Context,
    q: Annotated[str | None, typer.Option("--q", "-q", help="Gmail search syntax (e.g. 'is:unread').")] = None,
    since: Annotated[
        str | None,
        typer.Option("--since", help="Incremental lower bound: epoch seconds or ISO-8601."),
    ] = None,
    label: Annotated[
        list[str] | None,
        typer.Option("--label", help="Label id filter (repeatable)."),
    ] = None,
    max_results: Annotated[int, typer.Option("--max", "-n", help="Page size (1-500).")] = 50,
    page_token: Annotated[
        str | None, typer.Option("--page-token", help="next_page_token from a previous page.")
    ] = None,
    account: AccountOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List message summaries; ``--since`` is the polling-friendly filter."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    params: dict[str, Any] = {"max_results": max_results, **_account_params(account)}
    if q is not None:
        params["q"] = q
    if since is not None:
        params["since"] = since
    if label:
        params["label_ids"] = ",".join(label)
    if page_token is not None:
        params["page_token"] = page_token
    flags.emit(client_mod.call(flags.client(), "GET", "/integrations/gmail/messages", params=params))


@gmail_app.command("get")
def gmail_get(
    ctx: typer.Context,
    message_id: Annotated[str, typer.Argument(help="Gmail message id.")],
    account: AccountOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Full message detail: headers, text/html bodies, attachment metadata."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(
        client_mod.call(
            flags.client(),
            "GET",
            f"/integrations/gmail/messages/{message_id}",
            params=_account_params(account),
        )
    )


@gmail_app.command("attachment")
def gmail_attachment(
    ctx: typer.Context,
    message_id: Annotated[str, typer.Argument(help="Gmail message id.")],
    attachment_id: Annotated[str, typer.Argument(help="Attachment id from the message's attachments[] metadata.")],
    out: Annotated[
        Path | None,
        typer.Option("--out", "-o", help="Decode data_base64 to this file instead of emitting the JSON payload."),
    ] = None,
    account: AccountOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Download one attachment (base64 JSON; ``--out`` writes the decoded file)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    result = client_mod.call(
        flags.client(),
        "GET",
        f"/integrations/gmail/messages/{message_id}/attachments/{attachment_id}",
        params=_account_params(account),
    )
    if out is not None:
        try:
            data = base64.b64decode((result or {}).get("data_base64") or "")
            out.write_bytes(data)
        except (OSError, ValueError) as exc:
            output.die(f"cannot write attachment to '{out}': {exc}", output.EXIT_USAGE)
        flags.emit({"status": "ok", "path": str(out), "bytes": len(data)})
        return
    flags.emit(result)


def _attachment_payload(paths: list[Path] | None) -> list[dict[str, Any]]:
    attachments: list[dict[str, Any]] = []
    for path in paths or []:
        try:
            raw = path.read_bytes()
        except OSError as exc:
            output.die(f"cannot read attachment '{path}': {exc}", output.EXIT_USAGE)
        attachments.append(
            {
                "filename": path.name,
                "content_type": mimetypes.guess_type(path.name)[0] or "application/octet-stream",
                "data_base64": base64.b64encode(raw).decode(),
            }
        )
    return attachments


@gmail_app.command("send")
def gmail_send(
    ctx: typer.Context,
    to: Annotated[str, typer.Option("--to", help="Recipient(s), RFC822 address list.")],
    subject: Annotated[str | None, typer.Option("--subject", "-s", help="Subject line.")] = None,
    body: Annotated[str | None, typer.Option("--body", "-b", help="Plain-text body; '-' reads stdin.")] = None,
    body_html: Annotated[str | None, typer.Option("--body-html", help="HTML body alternative.")] = None,
    cc: Annotated[str | None, typer.Option("--cc", help="CC address list.")] = None,
    bcc: Annotated[str | None, typer.Option("--bcc", help="BCC address list.")] = None,
    attach: Annotated[
        list[Path] | None,
        typer.Option("--attach", help="File to attach (repeatable, max 10 per API limits)."),
    ] = None,
    account: AccountOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Compose and send an email (RFC822 built server-side)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    payload: dict[str, Any] = {"to": to}
    if cc is not None:
        payload["cc"] = cc
    if bcc is not None:
        payload["bcc"] = bcc
    if subject is not None:
        payload["subject"] = subject
    if body is not None:
        payload["body"] = sys.stdin.read() if body == "-" else body
    if body_html is not None:
        payload["body_html"] = body_html
    attachments = _attachment_payload(attach)
    if attachments:
        payload["attachments"] = attachments
    flags.emit(
        client_mod.call(
            flags.client(),
            "POST",
            "/integrations/gmail/messages/send",
            params=_account_params(account),
            body=payload,
        )
    )


# ── Label mutations ──────────────────────────────────────────────────────────


@gmail_app.command("archive")
def gmail_archive(
    ctx: typer.Context,
    message_id: Annotated[str, typer.Argument(help="Gmail message id.")],
    account: AccountOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Archive a message (removes the INBOX label)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    _message_action(flags, "archive", message_id, account)


@gmail_app.command("trash")
def gmail_trash(
    ctx: typer.Context,
    message_id: Annotated[str, typer.Argument(help="Gmail message id.")],
    account: AccountOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Move a message to trash (adds TRASH, drops INBOX)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    _message_action(flags, "trash", message_id, account)


@gmail_app.command("untrash")
def gmail_untrash(
    ctx: typer.Context,
    message_id: Annotated[str, typer.Argument(help="Gmail message id.")],
    account: AccountOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Restore a message from trash."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    _message_action(flags, "untrash", message_id, account)


@gmail_app.command("mark-read")
def gmail_mark_read(
    ctx: typer.Context,
    message_id: Annotated[str, typer.Argument(help="Gmail message id.")],
    account: AccountOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Mark a message as read (removes the UNREAD label)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    _message_action(flags, "read", message_id, account)


@gmail_app.command("mark-unread")
def gmail_mark_unread(
    ctx: typer.Context,
    message_id: Annotated[str, typer.Argument(help="Gmail message id.")],
    account: AccountOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Mark a message as unread."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    _message_action(flags, "unread", message_id, account)


@gmail_app.command("star")
def gmail_star(
    ctx: typer.Context,
    message_id: Annotated[str, typer.Argument(help="Gmail message id.")],
    account: AccountOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Star a message (adds the STARRED label)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    _message_action(flags, "star", message_id, account)


@gmail_app.command("unstar")
def gmail_unstar(
    ctx: typer.Context,
    message_id: Annotated[str, typer.Argument(help="Gmail message id.")],
    account: AccountOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Remove the star from a message."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    _message_action(flags, "unstar", message_id, account)


# ── Watch (Pub/Sub) & history ────────────────────────────────────────────────


@watch_app.command("start")
def gmail_watch_start(
    ctx: typer.Context,
    label: Annotated[
        list[str] | None,
        typer.Option("--label", help="Restrict push to these label ids (repeatable)."),
    ] = None,
    account: AccountOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Register Gmail push notifications on the configured Pub/Sub topic."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    params = _account_params(account)
    if label:
        params["label_ids"] = ",".join(label)
    flags.emit(client_mod.call(flags.client(), "POST", "/integrations/gmail/watch", params=params))


@watch_app.command("status")
def gmail_watch_status(
    ctx: typer.Context,
    account: AccountOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Whether push is configured plus the last watch registration."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/integrations/gmail/watch", params=_account_params(account)))


@watch_app.command("stop")
def gmail_watch_stop(
    ctx: typer.Context,
    account: AccountOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Stop push notifications (users.stop) and clear the stored state."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "DELETE", "/integrations/gmail/watch", params=_account_params(account)))


@gmail_app.command("history")
def gmail_history(
    ctx: typer.Context,
    start_history_id: Annotated[str, typer.Argument(help="historyId cursor to list changes since.")],
    page_token: Annotated[str | None, typer.Option("--page-token", help="nextPageToken from a previous page.")] = None,
    max_results: Annotated[int, typer.Option("--max", "-n", help="Page size (1-500).")] = 100,
    label: Annotated[str | None, typer.Option("--label", help="Only return changes touching this label id.")] = None,
    account: AccountOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Incremental mailbox changes since a historyId — the polling counterpart of watch."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    params: dict[str, Any] = {
        "start_history_id": start_history_id,
        "max_results": max_results,
        **_account_params(account),
    }
    if page_token is not None:
        params["page_token"] = page_token
    if label is not None:
        params["label_id"] = label
    flags.emit(client_mod.call(flags.client(), "GET", "/integrations/gmail/history", params=params))


gmail_app.command("list", hidden=True)(gmail_ls)
