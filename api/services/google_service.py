"""Google OAuth and Calendar/Tasks API helpers."""

import base64
import hashlib
import json
import secrets
from typing import Any

import httpx
from config import settings
from services.http_client import http_client
from services.oauth_tokens import decrypt_token, encrypt_token

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 — OAuth endpoint URL, not a password
GOOGLE_CALENDAR_API = "https://www.googleapis.com/calendar/v3"
GOOGLE_TASKS_API = "https://tasks.googleapis.com/tasks/v1"
GOOGLE_GMAIL_API = "https://gmail.googleapis.com/gmail/v1"
GOOGLE_PEOPLE_API = "https://people.googleapis.com/v1"

# Shared public OAuth client (#2235): a Google "Desktop app" client_id is a
# public identifier — safe to ship. When set, installs need zero Google Cloud
# setup: testers only authorize against Joidy's consent screen. An explicit
# GOOGLE_CLIENT_ID env var always wins (self-hosters can bring their own).
# Empty until the shared client is provisioned; per-instance config unchanged.
SHARED_GOOGLE_CLIENT_ID = "31408290149-2bcfj7ijm4a20tuodq8fq7tn7fu1o96m.apps.googleusercontent.com"


def effective_client_id() -> str:
    """Configured client_id, falling back to the shared public client."""
    return settings.google_client_id or SHARED_GOOGLE_CLIENT_ID


GOOGLE_SCOPES = " ".join(
    [
        "https://www.googleapis.com/auth/calendar.events",
        "https://www.googleapis.com/auth/calendar.readonly",
        "https://www.googleapis.com/auth/tasks.readonly",
        "https://www.googleapis.com/auth/gmail.readonly",
        # Gmail send/modify (#42): archive/trash/unread act on labels
        # (gmail.modify); messages.send needs gmail.send. Tokens granted
        # before this change keep read access; write endpoints answer 403
        # until the user reconnects — same re-consent pattern as contacts.
        "https://www.googleapis.com/auth/gmail.send",
        "https://www.googleapis.com/auth/gmail.modify",
        # `contacts` (read+write) supersedes `contacts.readonly` — the
        # dedicated /integrations/contacts CRUD endpoints need write (#43).
        # Tokens granted before this change keep working for reads; write
        # endpoints answer 403 until the user reconnects.
        "https://www.googleapis.com/auth/contacts",
    ]
)

# Scopes for the SHARED public client (#2235): an unverified published app
# cannot serve RESTRICTED scopes (gmail.*) to regular users — Google
# hard-blocks them. The shared client therefore requests only SENSITIVE
# scopes (Calendar, Tasks, Contacts); Gmail keeps working for installs with
# their own OAuth client. The capability checks in the Gmail router already
# surface the missing scope as a reconnect/advanced prompt.
PUBLIC_GOOGLE_SCOPES = " ".join(
    [
        "https://www.googleapis.com/auth/calendar.events",
        "https://www.googleapis.com/auth/calendar.readonly",
        "https://www.googleapis.com/auth/tasks.readonly",
        "https://www.googleapis.com/auth/contacts",
    ]
)


def _is_shared_client() -> bool:
    """True when the effective client_id is the shipped public client."""
    return bool(SHARED_GOOGLE_CLIENT_ID) and effective_client_id() == SHARED_GOOGLE_CLIENT_ID


def _scopes_for_client() -> str:
    return PUBLIC_GOOGLE_SCOPES if _is_shared_client() else GOOGLE_SCOPES


def generate_pkce() -> tuple[str, str]:
    """Return ``(code_verifier, code_challenge)`` for the OAuth PKCE flow.

    PKCE lets a public OAuth client (e.g. a Google "Desktop app" client,
    which has no client_secret) prove at token exchange that it is the same
    party that started the flow (#2235).
    """
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def seal_flow_params(verifier: str, redirect_uri: str) -> str:
    """Encrypt the per-flow OAuth params for embedding in the signed state.

    The PKCE verifier and the exact ``redirect_uri`` used in the auth URL
    must reach the callback intact; sealing them inside the HMAC-signed
    ``state`` keeps the flow stateless (no DB/worker affinity) while the
    verifier never appears in cleartext in URLs or logs (#2235).
    """
    return encrypt_token(json.dumps({"v": verifier, "r": redirect_uri}))


def open_flow_params(sealed: str) -> tuple[str | None, str | None]:
    """Inverse of ``seal_flow_params`` → ``(code_verifier, redirect_uri)``.

    Returns ``(None, None)`` for missing/undecryptable/malformed payloads —
    callers then fall back to the configured ``google_redirect_uri`` and a
    non-PKCE exchange (legacy web-client flows).
    """
    raw = decrypt_token(sealed)
    if not raw:
        return None, None
    try:
        data = json.loads(raw)
        verifier, redirect_uri = data.get("v"), data.get("r")
    except (ValueError, AttributeError):
        return None, None
    if not isinstance(verifier, str) or not isinstance(redirect_uri, str):
        return None, None
    return verifier, redirect_uri


def get_auth_url(
    state: str = "",
    *,
    redirect_uri: str | None = None,
    code_challenge: str | None = None,
) -> str:
    """Build the Google OAuth consent URL.

    ``redirect_uri`` defaults to ``settings.google_redirect_uri``; public
    clients (no secret) pass a derived loopback URI instead. ``code_challenge``
    adds PKCE parameters (S256) — supported for every Google client type.
    """
    redirect_uri = redirect_uri or settings.google_redirect_uri
    if not effective_client_id() or not redirect_uri:
        raise RuntimeError("Google OAuth is not configured")

    params = {
        "client_id": effective_client_id(),
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": _scopes_for_client(),
        "access_type": "offline",
        "prompt": "consent",
    }
    if code_challenge:
        params["code_challenge"] = code_challenge
        params["code_challenge_method"] = "S256"
    if state:
        params["state"] = state

    query = httpx.QueryParams(params)
    return f"{GOOGLE_AUTH_URL}?{query}"


async def exchange_code(
    code: str,
    *,
    redirect_uri: str | None = None,
    code_verifier: str | None = None,
) -> dict[str, Any]:
    """Exchange an OAuth authorization code for tokens.

    ``client_secret`` is sent only when configured: Google "Desktop app"
    (installed-app) clients are public clients that authenticate the token
    request with PKCE alone (#2235). ``redirect_uri``/``code_verifier``
    default to the configured values / no PKCE for legacy flows.
    """
    redirect_uri = redirect_uri or settings.google_redirect_uri
    if not effective_client_id() or not redirect_uri:
        raise RuntimeError("Google OAuth is not configured")

    payload = {
        "client_id": effective_client_id(),
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": redirect_uri,
    }
    if settings.google_client_secret:
        payload["client_secret"] = settings.google_client_secret
    if code_verifier:
        payload["code_verifier"] = code_verifier

    async with http_client(timeout=30.0) as client:
        r = await client.post(GOOGLE_TOKEN_URL, data=payload)
        r.raise_for_status()
        return dict(r.json())


async def _request(token: str, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    async with http_client(timeout=30.0) as client:
        r = await client.get(url, headers=headers, params=params or {})
        r.raise_for_status()
        return dict(r.json())


async def list_calendars(token: str) -> list[dict[str, Any]]:
    """List the user's Google Calendars."""
    data = await _request(token, f"{GOOGLE_CALENDAR_API}/users/me/calendarList")
    return list(data.get("items", []))


async def list_events(token: str, calendar_id: str = "primary") -> list[dict[str, Any]]:
    """List upcoming events from a calendar."""
    data = await _request(token, f"{GOOGLE_CALENDAR_API}/calendars/{calendar_id}/events")
    return list(data.get("items", []))


async def list_events_raw(token: str, calendar_id: str, params: dict[str, Any]) -> dict[str, Any]:
    """Raw events.list call with custom params (pagination, syncToken, ...)."""
    return await _request(token, f"{GOOGLE_CALENDAR_API}/calendars/{calendar_id}/events", params)


async def _mutating_request(
    token: str,
    method: str,
    url: str,
    json: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    async with http_client(timeout=30.0) as client:
        r = await client.request(method, url, headers=headers, json=json, params=params or {})
        r.raise_for_status()
        if r.status_code == 204 or not r.content:
            return {}
        return dict(r.json())


async def create_event(
    token: str, calendar_id: str, event: dict[str, Any], send_updates: str = "none"
) -> dict[str, Any]:
    """Create a Google Calendar event; returns the created event resource."""
    return await _mutating_request(
        token,
        "POST",
        f"{GOOGLE_CALENDAR_API}/calendars/{calendar_id}/events",
        json=event,
        params={"sendUpdates": send_updates},
    )


async def patch_event(
    token: str, calendar_id: str, google_event_id: str, patch: dict[str, Any], send_updates: str = "none"
) -> dict[str, Any]:
    """Patch a Google Calendar event; returns the updated event resource."""
    return await _mutating_request(
        token,
        "PATCH",
        f"{GOOGLE_CALENDAR_API}/calendars/{calendar_id}/events/{google_event_id}",
        json=patch,
        params={"sendUpdates": send_updates},
    )


async def delete_event(token: str, calendar_id: str, google_event_id: str, send_updates: str = "none") -> None:
    """Delete a Google Calendar event."""
    await _mutating_request(
        token,
        "DELETE",
        f"{GOOGLE_CALENDAR_API}/calendars/{calendar_id}/events/{google_event_id}",
        params={"sendUpdates": send_updates},
    )


async def list_task_lists(token: str) -> list[dict[str, Any]]:
    """List the user's Google Tasks lists."""
    data = await _request(token, f"{GOOGLE_TASKS_API}/users/@me/lists")
    return list(data.get("items", []))


async def list_gmail_messages(token: str, max_results: int = 10) -> list[dict[str, Any]]:
    """List recent Gmail message headers."""
    data = await _request(
        token,
        f"{GOOGLE_GMAIL_API}/users/me/messages",
        params={"maxResults": max_results},
    )
    return list(data.get("messages", []))


async def get_gmail_profile(token: str) -> dict[str, Any]:
    """users.getProfile — ``{emailAddress, historyId, messagesTotal, …}``.

    Used to resolve the real mailbox address after OAuth connect and to seed
    the initial historyId sync cursor for an email account (#1659)."""
    return await _request(token, f"{GOOGLE_GMAIL_API}/users/me/profile")


async def list_contacts(token: str, page_size: int = 50) -> list[dict[str, Any]]:
    """List the user's Google Contacts."""
    data = await _request(
        token,
        f"{GOOGLE_PEOPLE_API}/people/me/connections",
        params={"personFields": "names,emailAddresses", "pageSize": page_size},
    )
    return list(data.get("connections", []))


# ---------------------------------------------------------------------------
# People API — dedicated contacts surface (#43). Raw dict passthroughs; the
# business logic (normalization, scope checks, update merge) lives in
# services/google_contacts_service.py.
# ---------------------------------------------------------------------------


async def get_person(token: str, resource_name: str, person_fields: str) -> dict[str, Any]:
    """people.get — fetch one Person resource (``people/{id}``)."""
    return await _request(
        token,
        f"{GOOGLE_PEOPLE_API}/{resource_name}",
        params={"personFields": person_fields},
    )


async def search_contacts(token: str, query: str, read_mask: str, page_size: int = 30) -> dict[str, Any]:
    """people:searchContacts — prefix search over names/emails/phones/orgs.

    The endpoint is a GET with query params; ``pageSize`` is capped at 30 by
    Google and the response carries no pagination token.
    """
    return await _request(
        token,
        f"{GOOGLE_PEOPLE_API}/people:searchContacts",
        params={"query": query, "pageSize": min(page_size, 30), "readMask": read_mask},
    )


async def list_connections(
    token: str,
    person_fields: str,
    page_size: int = 100,
    page_token: str | None = None,
    sort_order: str | None = None,
) -> dict[str, Any]:
    """people.connections.list — one page of contacts (raw, keeps nextPageToken)."""
    params: dict[str, Any] = {"personFields": person_fields, "pageSize": page_size}
    if page_token:
        params["pageToken"] = page_token
    if sort_order:
        params["sortOrder"] = sort_order
    return await _request(token, f"{GOOGLE_PEOPLE_API}/people/me/connections", params)


async def create_contact(token: str, person: dict[str, Any], person_fields: str) -> dict[str, Any]:
    """people:createContact — returns the created Person resource."""
    return await _mutating_request(
        token,
        "POST",
        f"{GOOGLE_PEOPLE_API}/people:createContact",
        json=person,
        params={"personFields": person_fields},
    )


async def update_contact(
    token: str,
    resource_name: str,
    person: dict[str, Any],
    update_person_fields: str,
    person_fields: str,
) -> dict[str, Any]:
    """people:updateContact — PATCH; ``updatePersonFields`` is a required
    comma-separated field mask naming the top-level Person fields to replace.
    """
    return await _mutating_request(
        token,
        "PATCH",
        f"{GOOGLE_PEOPLE_API}/{resource_name}:updateContact",
        json=person,
        params={"updatePersonFields": update_person_fields, "personFields": person_fields},
    )


async def delete_contact(token: str, resource_name: str) -> None:
    """people:deleteContact."""
    await _mutating_request(token, "DELETE", f"{GOOGLE_PEOPLE_API}/{resource_name}:deleteContact")


async def list_contact_groups(token: str, page_size: int = 100, page_token: str | None = None) -> dict[str, Any]:
    """contactGroups.list — one page of the user's contact groups."""
    params: dict[str, Any] = {"pageSize": page_size}
    if page_token:
        params["pageToken"] = page_token
    return await _request(token, f"{GOOGLE_PEOPLE_API}/contactGroups", params)


async def get_contact_group(token: str, resource_name: str, max_members: int = 10000) -> dict[str, Any]:
    """contactGroups.get — includes ``memberResourceNames`` up to ``maxMembers``."""
    return await _request(
        token,
        f"{GOOGLE_PEOPLE_API}/{resource_name}",
        params={"maxMembers": max_members},
    )


# ---------------------------------------------------------------------------
# Gmail API — raw dict passthroughs for the dedicated /integrations/gmail
# surface (#42). Business logic (normalization, scope checks, RFC822 building,
# watch state) lives in services/gmail_service.py. All paths hang off
# users/me — message ids are validated upstream before reaching here.
# ---------------------------------------------------------------------------


async def list_gmail_messages_raw(token: str, params: dict[str, Any]) -> dict[str, Any]:
    """users.messages.list — one page of message stubs (id/threadId/snippet)."""
    return await _request(token, f"{GOOGLE_GMAIL_API}/users/me/messages", params)


async def list_gmail_labels(token: str) -> list[dict[str, Any]]:
    """users.labels.list — mailbox labels (system + user) with counts."""
    data = await _request(token, f"{GOOGLE_GMAIL_API}/users/me/labels")
    labels: list[dict[str, Any]] = data.get("labels", [])
    return labels


async def get_gmail_message_raw(token: str, message_id: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """users.messages.get — full message resource (format=full by default)."""
    return await _request(
        token,
        f"{GOOGLE_GMAIL_API}/users/me/messages/{message_id}",
        params or {"format": "full"},
    )


async def modify_gmail_message_labels(
    token: str,
    message_id: str,
    add_label_ids: list[str],
    remove_label_ids: list[str],
) -> dict[str, Any]:
    """users.messages.modify — add/remove label ids (archive, trash, unread…)."""
    return await _mutating_request(
        token,
        "POST",
        f"{GOOGLE_GMAIL_API}/users/me/messages/{message_id}/modify",
        json={"addLabelIds": add_label_ids, "removeLabelIds": remove_label_ids},
    )


async def send_gmail_message(token: str, raw_rfc822: str) -> dict[str, Any]:
    """users.messages.send — ``raw`` is base64url-encoded RFC822 (no padding)."""
    return await _mutating_request(
        token,
        "POST",
        f"{GOOGLE_GMAIL_API}/users/me/messages/send",
        json={"raw": raw_rfc822},
    )


async def get_gmail_attachment(token: str, message_id: str, attachment_id: str) -> dict[str, Any]:
    """users.messages.attachments.get — returns ``{size, data}`` (base64url)."""
    return await _request(
        token,
        f"{GOOGLE_GMAIL_API}/users/me/messages/{message_id}/attachments/{attachment_id}",
    )


async def list_gmail_history(token: str, params: dict[str, Any]) -> dict[str, Any]:
    """users.history.list — incremental mailbox changes since ``startHistoryId``."""
    return await _request(token, f"{GOOGLE_GMAIL_API}/users/me/history", params)


async def watch_gmail_mailbox(token: str, topic_name: str, label_ids: list[str] | None = None) -> dict[str, Any]:
    """users.watch — register a Pub/Sub topic for push notifications."""
    body: dict[str, Any] = {"topicName": topic_name}
    if label_ids:
        body["labelIds"] = label_ids
    return await _mutating_request(token, "POST", f"{GOOGLE_GMAIL_API}/users/me/watch", json=body)


async def stop_gmail_watch(token: str) -> dict[str, Any]:
    """users.stop — stop push notifications for the mailbox."""
    return await _mutating_request(token, "POST", f"{GOOGLE_GMAIL_API}/users/me/stop")
