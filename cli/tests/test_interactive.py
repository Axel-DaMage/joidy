"""Interactive picker (``joidy`` bare on a TTY): menu dispatch and error paths.

``interactive._input`` is the documented patch point — tests script its
return queue instead of touching real stdin. Direct ``_dispatch`` tests use
an ``ApiClient`` bound to ``httpx.MockTransport``; full ``run()`` tests go
through the shared ``api`` fixture which patches ``client_mod.create``.
"""

from __future__ import annotations

import json

import httpx
import pytest
import typer
from joidy_cli import client as client_mod
from joidy_cli import config, interactive, output, stack


def _api_client(handler=None) -> tuple[client_mod.ApiClient, list[httpx.Request]]:
    """ApiClient wired to a MockTransport; returns ``(client, recorded_requests)``."""
    records: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        records.append(request)
        return (handler or (lambda req: httpx.Response(200, json={})))(request)

    client = client_mod.ApiClient("http://test", "tok", transport=httpx.MockTransport(_handler))
    return client, records


@pytest.fixture
def feed(monkeypatch):
    """Script ``interactive._input``: replays queued lines, then raises EOFError."""

    def _feed(*lines: str) -> None:
        queue = iter(lines)

        def fake_input(prompt: str) -> str:
            try:
                return next(queue)
            except StopIteration:
                raise EOFError from None

        monkeypatch.setattr(interactive, "_input", fake_input)

    return _feed


@pytest.fixture(autouse=True)
def plain_errors():
    """Deterministic stderr assertions: plain-text errors, not the JSON envelope."""
    output.configure(json_errors=False, no_color=True)


# ---------------------------------------------------------------------------
# run() — the loop itself
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("alias", ["q", "quit", "exit", ""])
def test_run_quit_aliases(feed, api, capsys, alias):
    feed(alias)
    interactive.run()
    assert "== Joidy ==" in capsys.readouterr().out
    assert api.records == []


def test_run_eof_at_prompt_exits(feed, api, capsys):
    feed()  # first _input raises EOFError
    interactive.run()
    assert "== Joidy ==" in capsys.readouterr().out


def test_run_keyboard_interrupt_at_prompt_exits(api, monkeypatch):
    def _boom(prompt: str) -> str:
        raise KeyboardInterrupt

    monkeypatch.setattr(interactive, "_input", _boom)
    interactive.run()  # must return, not propagate


def test_run_unknown_choice_warns_and_continues(feed, api, capsys):
    feed("bogus", "q")
    interactive.run()
    assert "unknown choice 'bogus'" in capsys.readouterr().out


def test_run_api_error_reported_and_loop_continues(feed, api, capsys):
    api.respond["fn"] = lambda req: httpx.Response(401, json={"detail": "expired token"})
    feed("2", "q")  # '2' → ApiError → err() on stderr; loop must still reach 'q'
    interactive.run()
    captured = capsys.readouterr()
    assert "401" in captured.err
    assert len(api.records) == 1


def test_run_eof_inside_dispatch_returns(feed, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json=[{"id": 1, "title": "g"}])
    feed("5")  # _complete_goal → _pick → _input → EOFError → run() returns
    interactive.run()


def test_run_keyboard_interrupt_inside_dispatch_returns(feed, api):
    def _boom(request: httpx.Request) -> httpx.Response:
        raise KeyboardInterrupt

    api.respond["fn"] = _boom
    feed("2")
    interactive.run()


# ---------------------------------------------------------------------------
# _dispatch — routing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("choice", ["0", "10", "x", "zz", "L", "S", "-1"])
def test_dispatch_rejects_unknown_choices(choice):
    client, records = _api_client()
    assert interactive._dispatch(choice, client) is False
    assert records == []


def test_dispatch_question_mark_reprints_menu(capsys):
    client, _ = _api_client()
    assert interactive._dispatch("?", client) is True
    assert "== Joidy ==" in capsys.readouterr().out


def test_dispatch_stack_status_delegates(monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(stack, "run", lambda argv, **kw: calls.append(list(argv)) or 0)
    client, _ = _api_client()
    assert interactive._dispatch("9", client) is True
    assert calls == [["status"]]


# ---------------------------------------------------------------------------
# _dispatch — note capture ("1") and lists ("2", "4", "8")
# ---------------------------------------------------------------------------


def test_dispatch_capture_note(feed, capsys):
    client, records = _api_client(lambda req: httpx.Response(201, json={"id": 7, "title": "T"}))
    feed("T", "line one", "line two", ".")
    assert interactive._dispatch("1", client) is True
    req = records[-1]
    assert req.method == "POST" and req.url.path == "/notes/"
    assert json.loads(req.content) == {"title": "T", "content": "line one\nline two", "source": "api"}
    assert "created note id=7" in capsys.readouterr().out


def test_dispatch_capture_note_empty_title_refuses(feed, capsys):
    client, records = _api_client()
    feed("   ")
    assert interactive._dispatch("1", client) is True
    assert records == []
    assert "title cannot be empty" in capsys.readouterr().err


def test_dispatch_capture_note_dot_only_content(feed):
    client, records = _api_client(lambda req: httpx.Response(201, json={"id": 1, "title": "T"}))
    feed("T", ".")
    interactive._dispatch("1", client)
    assert json.loads(records[-1].content)["content"] == ""


@pytest.mark.parametrize(
    ("choice", "path"),
    [("2", "/notes/"), ("4", "/goals/"), ("8", "/personal-streaks/")],
)
def test_dispatch_lists(choice, path, capsys):
    client, records = _api_client(lambda req: httpx.Response(200, json=[{"id": 1, "title": "A", "name": "A"}]))
    assert interactive._dispatch(choice, client) is True
    assert records[-1].method == "GET" and records[-1].url.path == path
    assert "A" in capsys.readouterr().out


def test_dispatch_list_empty(capsys):
    client, _ = _api_client(lambda req: httpx.Response(200, json=[]))
    interactive._dispatch("2", client)
    assert "(nothing found)" in capsys.readouterr().out


def test_dispatch_list_truncates_over_20_items(capsys):
    items = [{"id": i, "title": f"t{i}", "tags": []} for i in range(25)]
    client, _ = _api_client(lambda req: httpx.Response(200, json=items))
    interactive._dispatch("2", client)
    out = capsys.readouterr().out
    assert "t19" in out
    assert "t20" not in out
    assert "and 5 more" in out


# ---------------------------------------------------------------------------
# _dispatch — goals ("3", "5")
# ---------------------------------------------------------------------------


def test_dispatch_new_goal_defaults(feed, capsys):
    client, records = _api_client(
        lambda req: httpx.Response(201, json={"id": 3, "title": "G", "temporality": "ONEOFF"})
    )
    feed("G", "", "")  # temporality + target default
    assert interactive._dispatch("3", client) is True
    body = json.loads(records[-1].content)
    assert body == {"title": "G", "temporality": "ONEOFF", "target_value": 1.0}
    assert "created goal id=3" in capsys.readouterr().out


def test_dispatch_new_goal_empty_title_refuses(feed, capsys):
    client, records = _api_client()
    feed("")
    interactive._dispatch("3", client)
    assert records == []
    assert "title cannot be empty" in capsys.readouterr().err


def test_dispatch_new_goal_non_numeric_target_warns(feed, capsys):
    # Fixed in #2310: ``float(target)`` no longer propagates ValueError — the
    # REPL reports the bad input inline and returns to the menu.
    client, records = _api_client()
    feed("G", "", "abc")
    assert interactive._dispatch("3", client) is True
    assert records == []
    assert "invalid number 'abc'" in capsys.readouterr().err


def test_dispatch_complete_goal_by_index(feed, capsys):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET":
            return httpx.Response(200, json=[{"id": 1, "title": "A"}, {"id": 2, "title": "B"}])
        return httpx.Response(200, json={"id": 2, "gamification": {"xp_awarded": 50}})

    client, records = _api_client(handler)
    feed("2")  # pick the second goal
    assert interactive._dispatch("5", client) is True
    assert records[-1].method == "POST" and records[-1].url.path == "/goals/2/complete"
    out = capsys.readouterr().out
    assert "completed goal 2" in out and "+50 XP" in out


def test_dispatch_complete_goal_no_active(feed, capsys):
    client, records = _api_client(lambda req: httpx.Response(200, json=[]))
    interactive._dispatch("5", client)
    assert "(no goal)" in capsys.readouterr().out
    assert len(records) == 1  # GET only — no complete POST


def test_dispatch_complete_goal_empty_pick_cancels(feed):
    client, records = _api_client(lambda req: httpx.Response(200, json=[{"id": 1, "title": "A"}]))
    feed("")
    interactive._dispatch("5", client)
    assert len(records) == 1


# ---------------------------------------------------------------------------
# _dispatch — streaks ("6", "7")
# ---------------------------------------------------------------------------


def test_dispatch_checkin_with_note(feed, capsys):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET":
            return httpx.Response(200, json=[{"id": 5, "name": "Read"}])
        return httpx.Response(200, json={"current_streak": 4})

    client, records = _api_client(handler)
    feed("1", "felt good")
    assert interactive._dispatch("6", client) is True
    assert records[-1].method == "POST" and records[-1].url.path == "/personal-streaks/5/checkin"
    assert json.loads(records[-1].content) == {"note": "felt good"}
    assert "streak: 4" in capsys.readouterr().out


def test_dispatch_checkin_empty_note_sends_empty_body(feed):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET":
            return httpx.Response(200, json=[{"id": 5, "name": "Read"}])
        return httpx.Response(200, json={"current_streak": 1})

    client, records = _api_client(handler)
    feed("1", "")
    interactive._dispatch("6", client)
    assert json.loads(records[-1].content) == {}


def test_dispatch_new_streak(feed, capsys):
    client, records = _api_client(lambda req: httpx.Response(201, json={"id": 9, "name": "Read"}))
    feed("Read")
    assert interactive._dispatch("7", client) is True
    assert records[-1].method == "POST" and records[-1].url.path == "/personal-streaks/"
    assert json.loads(records[-1].content) == {"name": "Read"}
    assert "created streak id=9" in capsys.readouterr().out


def test_dispatch_new_streak_empty_name_refuses(feed, capsys):
    client, records = _api_client()
    feed(" ")
    interactive._dispatch("7", client)
    assert records == []
    assert "name cannot be empty" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# _dispatch — auth ("l", "s")
# ---------------------------------------------------------------------------


def test_dispatch_login_stores_token(feed, monkeypatch, capsys):
    seen: dict[str, str] = {}

    def fake_login(api_client, username, password):
        seen.update(username=username, password=password)
        return {"access_token": "jwt-1", "refresh_token": "rt-1"}

    monkeypatch.setattr(interactive, "do_login", fake_login)
    monkeypatch.setattr(typer, "prompt", lambda *a, **k: "pw")
    client, _ = _api_client()
    feed("alice")
    assert interactive._dispatch("l", client) is True
    assert seen == {"username": "alice", "password": "pw"}
    assert client.token == "jwt-1"
    token, _source = config.get_token()
    assert token == "jwt-1"
    assert "logged in" in capsys.readouterr().out


def test_dispatch_login_default_username(feed, monkeypatch):
    seen: dict[str, str] = {}

    def fake_login(api_client, username, password):
        seen.update(username=username, password=password)
        return {"access_token": "jwt-2"}

    monkeypatch.setattr(interactive, "do_login", fake_login)
    monkeypatch.setattr(typer, "prompt", lambda *a, **k: "pw")
    client, _ = _api_client()
    feed("")  # blank → default 'user'
    interactive._dispatch("l", client)
    assert seen["username"] == "user"


def test_dispatch_auth_status_reachable(capsys):
    client, _ = _api_client(lambda req: httpx.Response(200, json={"enabled": True}))
    assert interactive._dispatch("s", client) is True
    out = capsys.readouterr().out
    assert "reachable=yes" in out and "auth_enabled=True" in out


def test_dispatch_auth_status_unreachable(capsys):
    def _boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    client, _ = _api_client(_boom)
    interactive._dispatch("s", client)
    assert "reachable=no" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# _pick — selection helper
# ---------------------------------------------------------------------------

PICK_ITEMS = [{"id": 1, "title": "A"}, {"id": 2, "title": "B"}]


def test_pick_by_index(feed):
    feed("2")
    assert interactive._pick(PICK_ITEMS, "goal", "title") is PICK_ITEMS[1]


def test_pick_empty_input_cancels(feed):
    feed("")
    assert interactive._pick(PICK_ITEMS, "goal", "title") is None


def test_pick_empty_list_short_circuits(capsys):
    assert interactive._pick([], "goal", "title") is None
    assert "(no goal)" in capsys.readouterr().out


@pytest.mark.parametrize("raw", ["0", "3", "-1", "99"])
def test_pick_out_of_range(feed, capsys, raw):
    feed(raw)
    assert interactive._pick(PICK_ITEMS, "goal", "title") is None
    assert "out of range" in capsys.readouterr().err


def test_pick_accepts_raw_resource_id(feed):
    items = [{"id": "note-1"}, {"id": "note-2"}]
    feed("note-2")
    assert interactive._pick(items, "note", "title") is items[1]


def test_pick_invalid_selection(feed, capsys):
    feed("nope")
    assert interactive._pick(PICK_ITEMS, "goal", "title") is None
    assert "invalid selection" in capsys.readouterr().err


def test_pick_display_falls_back_to_id(feed, capsys):
    items = [{"id": 9}]
    feed("1")
    assert interactive._pick(items, "goal", "title") is items[0]
    assert "9" in capsys.readouterr().out
