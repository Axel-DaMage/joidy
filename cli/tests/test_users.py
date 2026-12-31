"""``joidy users`` — admin account management + self profile (#2590, epic #2554).

Covers the users endpoints from the in-flight backend contract (#2587):
``GET/POST /users/`` (collection — the trailing slash is canonical),
``PATCH/DELETE /users/{id}``, ``GET/PATCH /users/me``,
``DELETE /users/{id}/sessions``.
"""

import json

import httpx

from tests.conftest import combined, last_body, output_json


def test_users_ls(invoke, api):
    rows = [
        {"id": 1, "username": "user", "role": "admin", "is_active": True},
        {"id": 2, "username": "alice", "role": "editor", "is_active": True},
    ]
    api.respond["fn"] = lambda req: httpx.Response(200, json=rows)
    result = invoke("users", "ls", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "GET"
    assert request.url.path == "/users/"
    assert output_json(result) == rows


def test_users_ls_alias(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json=[])
    assert invoke("users", "list").exit_code == 0
    assert api.records[-1].url.path == "/users/"


def test_users_new(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(
        201, json={"id": 2, "username": "alice", "role": "editor", "must_set_password": True}
    )
    result = invoke("users", "new", "--username", "alice", "--role", "editor", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/users/"
    assert last_body(api) == {"username": "alice", "role": "editor"}
    assert output_json(result)["must_set_password"] is True


def test_users_new_omits_role_when_not_given(invoke, api):
    """No --role → the key is absent so the server default applies."""
    api.respond["fn"] = lambda req: httpx.Response(201, json={"id": 2, "username": "bob"})
    result = invoke("users", "new", "--username", "bob")
    assert result.exit_code == 0, combined(result)
    assert last_body(api) == {"username": "bob"}


def test_users_new_requires_username_non_tty(invoke, api):
    result = invoke("users", "new")
    assert result.exit_code == 2
    assert "--username" in combined(result)
    assert api.records == []


def test_users_new_invalid_role(invoke, api):
    result = invoke("users", "new", "--username", "x", "--role", "superadmin")
    assert result.exit_code == 2
    assert "--role" in combined(result)
    assert api.records == []


def test_users_edit_admin_fields(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"id": 5, "role": "admin", "is_active": False})
    result = invoke("users", "edit", "5", "--role", "admin", "--inactive", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "PATCH"
    assert request.url.path == "/users/5"
    # Backend UserUpdateRequest declares ``is_active`` and forbids extras —
    # sending ``active`` is a guaranteed 422.
    assert last_body(api) == {"role": "admin", "is_active": False}


def test_users_edit_me(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"id": 1, "username": "newname"})
    result = invoke("users", "edit", "--me", "--username", "newname", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "PATCH"
    assert request.url.path == "/users/me"
    assert last_body(api) == {"username": "newname"}


def test_users_edit_refusals(invoke, api):
    # Neither id nor --me.
    assert invoke("users", "edit", "--role", "admin").exit_code == 2
    # id and --me together conflict.
    assert invoke("users", "edit", "5", "--me", "--username", "x").exit_code == 2
    # --me rejects admin-only flags.
    assert invoke("users", "edit", "--me", "--role", "admin").exit_code == 2
    assert invoke("users", "edit", "--me", "--active").exit_code == 2
    # Admin edits reject --username (UserUpdateRequest has no slot for it).
    assert invoke("users", "edit", "5", "--username", "x").exit_code == 2
    # Nothing to update.
    assert invoke("users", "edit", "5").exit_code == 2
    # Invalid role value.
    assert invoke("users", "edit", "5", "--role", "owner").exit_code == 2
    assert api.records == []


def test_users_rm_requires_yes_and_deletes(invoke, api):
    refused = invoke("users", "rm", "5")
    assert refused.exit_code == 2
    assert api.records == []

    api.respond["fn"] = lambda req: httpx.Response(204)
    result = invoke("users", "rm", "5", "--yes", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "DELETE"
    assert request.url.path == "/users/5"
    assert output_json(result) == {"status": "deleted", "id": 5}


def test_users_rm_last_admin_refusal_maps_exit_code(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(400, json={"detail": "cannot delete the last admin"})
    result = invoke("users", "rm", "1", "--yes")
    assert result.exit_code == 2


def test_users_me(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(
        200, json={"id": 1, "username": "user", "role": "admin", "must_set_password": False}
    )
    result = invoke("users", "me", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "GET"
    assert request.url.path == "/users/me"
    assert output_json(result)["role"] == "admin"


def test_users_revoke_sessions(invoke, api):
    refused = invoke("users", "revoke-sessions", "5")
    assert refused.exit_code == 2
    assert api.records == []

    api.respond["fn"] = lambda req: httpx.Response(200, json={"revoked": 2})
    result = invoke("users", "revoke-sessions", "5", "--yes", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "DELETE"
    assert request.url.path == "/users/5/sessions"
    assert output_json(result) == {"revoked": 2}


# Mirrors the pydantic ``extra="forbid"`` schemas of the #2587 backend —
# an unknown body key (e.g. ``active`` instead of ``is_active``, or
# ``username`` on an admin edit) is a guaranteed 422, never a silent ignore.
_USER_BODY_KEYS = {
    ("POST", "/users/"): {"username", "role"},
    ("PATCH", "/users/me"): {"username"},
    ("PATCH", "/users/{id}"): {"role", "is_active"},
}


def _backend_contract(req: httpx.Request) -> httpx.Response:
    """Emulate the two #2587 server behaviours the MockTransport skips.

    - Starlette ``redirect_slashes``: the slash-less collection path
      ``/users`` answers 307 → ``/users/``, and the CLI httpx client does not
      follow redirects — a missing slash silently surfaces the redirect body
      as if it were the payload.
    - Pydantic ``extra="forbid"``: a body key outside the request schema is
      rejected with 422.
    """
    path = req.url.path
    if path == "/users":  # slash-less collection twin → Starlette 307
        return httpx.Response(307, headers={"location": "/users/"})
    if req.method in {"POST", "PATCH"}:
        allowed = _USER_BODY_KEYS.get((req.method, path))
        if allowed is None and req.method == "PATCH" and path.startswith("/users/"):
            allowed = _USER_BODY_KEYS[("PATCH", "/users/{id}")]
        if allowed is not None:
            extra = sorted(set(json.loads(req.content or b"{}")) - allowed)
            if extra:
                return httpx.Response(422, json={"detail": [{"msg": f"Extra inputs are not permitted: {extra}"}]})
    return httpx.Response(200, json={"ok": True})


def test_users_backend_contract(invoke, api):
    """Every ``joidy users`` request must satisfy the real API surface (#2587).

    Fails when a collection path loses its trailing slash (307 the client
    cannot follow) or a request body carries a key the schema forbids (422).
    """
    api.respond["fn"] = _backend_contract

    assert invoke("users", "ls").exit_code == 0
    assert api.records[-1].url.path == "/users/"

    assert invoke("users", "new", "--username", "alice", "--role", "editor").exit_code == 0
    assert last_body(api) == {"username": "alice", "role": "editor"}

    assert invoke("users", "edit", "5", "--inactive").exit_code == 0
    assert last_body(api) == {"is_active": False}

    assert invoke("users", "edit", "5", "--role", "viewer", "--active").exit_code == 0
    assert last_body(api) == {"role": "viewer", "is_active": True}

    assert invoke("users", "edit", "--me", "--username", "newname").exit_code == 0
    assert api.records[-1].url.path == "/users/me"
    assert last_body(api) == {"username": "newname"}
