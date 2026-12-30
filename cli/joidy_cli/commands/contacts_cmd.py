"""``joidy integrations contacts`` — Google Contacts data plane (#2308).

Contact groups, list/search, detail, create/update/delete. Resource names
are the Google People API ``people/{id}`` form (pass them verbatim — slashes
are fine). Update follows PUT semantics: only the sections set via flags are
sent; the API replaces those sections wholesale.
"""

from __future__ import annotations

from typing import Annotated, Any

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

contacts_app = typer.Typer(
    help="Google Contacts data plane: groups, list/search, get, create, edit, delete.",
    no_args_is_help=True,
)

ResourceArg = Annotated[
    str,
    typer.Argument(help="Contact resource name, e.g. people/c1234567890."),
]


def _flags(ctx: typer.Context, **kw: Any) -> Flags:
    return Flags.make(ctx, **kw)


def _contact_body(
    *,
    given_name: str | None,
    family_name: str | None,
    middle_name: str | None,
    name: str | None,
    email: list[str] | None,
    phone: list[str] | None,
    org: str | None,
    title: str | None,
    address: list[str] | None,
    birthday: str | None,
    note: str | None,
    url: list[str] | None,
    group: list[str] | None,
    etag: str | None,
) -> dict[str, Any]:
    """Build a ContactWriteIn-shaped dict with only explicitly-set sections."""
    body: dict[str, Any] = {}
    if given_name is not None:
        body["given_name"] = given_name
    if family_name is not None:
        body["family_name"] = family_name
    if middle_name is not None:
        body["middle_name"] = middle_name
    if name is not None:
        body["unstructured_name"] = name
    if email is not None:
        body["emails"] = [{"value": v} for v in email]
    if phone is not None:
        body["phones"] = [{"value": v} for v in phone]
    if org is not None or title is not None:
        entry: dict[str, Any] = {}
        if org is not None:
            entry["name"] = org
        if title is not None:
            entry["title"] = title
        body["organizations"] = [entry]
    if address is not None:
        body["addresses"] = [{"formatted_value": v} for v in address]
    if birthday is not None:
        body["birthdays"] = [{"text": birthday}]
    if note is not None:
        body["note"] = note
    if url is not None:
        body["urls"] = [{"value": v} for v in url]
    if group is not None:
        body["memberships"] = group
    if etag is not None:
        body["etag"] = etag
    return body


def _contact_options(
    given_name: str | None,
    family_name: str | None,
    middle_name: str | None,
    name: str | None,
    email: list[str] | None,
    phone: list[str] | None,
    org: str | None,
    title: str | None,
    address: list[str] | None,
    birthday: str | None,
    note: str | None,
    url: list[str] | None,
    group: list[str] | None,
    etag: str | None,
) -> dict[str, Any]:
    body = _contact_body(
        given_name=given_name,
        family_name=family_name,
        middle_name=middle_name,
        name=name,
        email=email,
        phone=phone,
        org=org,
        title=title,
        address=address,
        birthday=birthday,
        note=note,
        url=url,
        group=group,
        etag=etag,
    )
    if not body:
        output.die("nothing to send — pass at least one field flag (--given-name, --email, …)", output.EXIT_USAGE)
    return body


@contacts_app.command("groups")
def contacts_groups(
    ctx: typer.Context,
    page_size: Annotated[int, typer.Option("--page-size", "-n", help="Page size (1-1000).")] = 100,
    page_token: Annotated[str | None, typer.Option("--page-token", help="nextPageToken from a previous page.")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List Google contact groups."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    params: dict[str, Any] = {"page_size": page_size}
    if page_token is not None:
        params["page_token"] = page_token
    flags.emit(client_mod.call(flags.client(), "GET", "/integrations/contacts/groups", params=params))


@contacts_app.command("ls")
def contacts_ls(
    ctx: typer.Context,
    q: Annotated[str | None, typer.Option("--q", "-q", help="Search query (people:searchContacts).")] = None,
    group: Annotated[str | None, typer.Option("--group", help="Filter by contactGroups/{id}.")] = None,
    page_size: Annotated[int, typer.Option("--page-size", "-n", help="Page size (1-1000).")] = 100,
    page_token: Annotated[str | None, typer.Option("--page-token", help="nextPageToken from a previous page.")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List contacts, optionally filtered by search query or contact group."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    params: dict[str, Any] = {"page_size": page_size}
    if q is not None:
        params["q"] = q
    if group is not None:
        params["group"] = group
    if page_token is not None:
        params["page_token"] = page_token
    flags.emit(client_mod.call(flags.client(), "GET", "/integrations/contacts/", params=params))


@contacts_app.command("get")
def contacts_get(
    ctx: typer.Context,
    resource: ResourceArg,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Contact detail."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", f"/integrations/contacts/{resource}"))


@contacts_app.command("new")
def contacts_new(
    ctx: typer.Context,
    given_name: Annotated[str | None, typer.Option("--given-name", help="First/given name.")] = None,
    family_name: Annotated[str | None, typer.Option("--family-name", help="Last/family name.")] = None,
    middle_name: Annotated[str | None, typer.Option("--middle-name", help="Middle name.")] = None,
    name: Annotated[
        str | None, typer.Option("--name", help="Unstructured display name (use when no name split is known).")
    ] = None,
    email: Annotated[list[str] | None, typer.Option("--email", help="Email address (repeatable).")] = None,
    phone: Annotated[list[str] | None, typer.Option("--phone", help="Phone number (repeatable).")] = None,
    org: Annotated[str | None, typer.Option("--org", help="Organization name (with --title for the role).")] = None,
    title: Annotated[str | None, typer.Option("--title", help="Job title inside --org.")] = None,
    address: Annotated[
        list[str] | None, typer.Option("--address", help="Formatted postal address (repeatable).")
    ] = None,
    birthday: Annotated[str | None, typer.Option("--birthday", help="Free-text birthday, e.g. '1990-05-12'.")] = None,
    note: Annotated[str | None, typer.Option("--note", help="Free-text note.")] = None,
    url: Annotated[list[str] | None, typer.Option("--url", help="Website URL (repeatable).")] = None,
    group: Annotated[
        list[str] | None, typer.Option("--group", help="Membership: contactGroups/{id} (repeatable).")
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Create a Google contact (requires the contacts write scope)."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body = _contact_options(
        given_name,
        family_name,
        middle_name,
        name,
        email,
        phone,
        org,
        title,
        address,
        birthday,
        note,
        url,
        group,
        etag=None,
    )
    flags.emit(client_mod.call(flags.client(), "POST", "/integrations/contacts/", body=body))


@contacts_app.command("edit")
def contacts_edit(
    ctx: typer.Context,
    resource: ResourceArg,
    given_name: Annotated[str | None, typer.Option("--given-name", help="First/given name.")] = None,
    family_name: Annotated[str | None, typer.Option("--family-name", help="Last/family name.")] = None,
    middle_name: Annotated[str | None, typer.Option("--middle-name", help="Middle name.")] = None,
    name: Annotated[str | None, typer.Option("--name", help="Unstructured display name.")] = None,
    email: Annotated[
        list[str] | None, typer.Option("--email", help="Email address (repeatable — replaces the whole section).")
    ] = None,
    phone: Annotated[
        list[str] | None, typer.Option("--phone", help="Phone number (repeatable — replaces the whole section).")
    ] = None,
    org: Annotated[str | None, typer.Option("--org", help="Organization name (with --title for the role).")] = None,
    title: Annotated[str | None, typer.Option("--title", help="Job title inside --org.")] = None,
    address: Annotated[
        list[str] | None, typer.Option("--address", help="Formatted postal address (repeatable).")
    ] = None,
    birthday: Annotated[str | None, typer.Option("--birthday", help="Free-text birthday.")] = None,
    note: Annotated[str | None, typer.Option("--note", help="Free-text note.")] = None,
    url: Annotated[list[str] | None, typer.Option("--url", help="Website URL (repeatable).")] = None,
    group: Annotated[
        list[str] | None,
        typer.Option("--group", help="Membership: contactGroups/{id} (repeatable — replaces memberships)."),
    ] = None,
    etag: Annotated[
        str | None, typer.Option("--etag", help="etag from a previous read (optimistic concurrency).")
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Update a contact — provided sections fully replace stored ones."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body = _contact_options(
        given_name,
        family_name,
        middle_name,
        name,
        email,
        phone,
        org,
        title,
        address,
        birthday,
        note,
        url,
        group,
        etag=etag,
    )
    flags.emit(client_mod.call(flags.client(), "PUT", f"/integrations/contacts/{resource}", body=body))


@contacts_app.command("rm")
def contacts_rm(
    ctx: typer.Context,
    resource: ResourceArg,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Delete a contact (asks for confirmation unless --yes)."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    output.confirm(f"Delete contact {resource}?", yes=flags.yes)
    client_mod.call(flags.client(), "DELETE", f"/integrations/contacts/{resource}")
    flags.emit({"status": "deleted", "resource_name": resource})


contacts_app.command("list", hidden=True)(contacts_ls)
contacts_app.command("create", hidden=True)(contacts_new)
contacts_app.command("delete", hidden=True)(contacts_rm)
