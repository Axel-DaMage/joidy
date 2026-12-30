"""CLI coverage for the #2308 integrations data plane.

Provider sub-groups under ``joidy integrations``: gmail, github, contacts,
strava, spotify — each asserting the HTTP method, path, params and body the
command produces.
"""

from __future__ import annotations

import httpx

from tests.conftest import combined, last_body, output_json

# ─── gmail ───────────────────────────────────────────────────────────────────


def test_gmail_accounts_and_labels(invoke, api):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/integrations/gmail/accounts":
            return httpx.Response(200, json=[{"id": 1, "email_address": "a@b.c", "is_active": True}])
        if req.url.path == "/integrations/gmail/labels":
            return httpx.Response(200, json=[{"id": "INBOX", "name": "Inbox"}])
        return httpx.Response(404)

    api.respond["fn"] = handler
    assert output_json(invoke("integrations", "gmail", "accounts"))[0]["id"] == 1
    assert output_json(invoke("integrations", "gmail", "labels"))[0]["id"] == "INBOX"
    assert api.records[-1].method == "GET"


def test_gmail_account_edit_and_rm(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"id": 3, "display_name": "Work", "is_active": False})
    result = invoke("integrations", "gmail", "account-edit", "3", "--name", "Work", "--inactive", "--json")
    assert result.exit_code == 0, combined(result)
    assert api.records[-1].method == "PATCH"
    assert api.records[-1].url.path == "/integrations/gmail/accounts/3"
    assert last_body(api) == {"display_name": "Work", "is_active": False}

    nothing = invoke("integrations", "gmail", "account-edit", "3")
    assert nothing.exit_code == 2

    refused = invoke("integrations", "gmail", "account-rm", "3")
    assert refused.exit_code == 2
    api.respond["fn"] = lambda req: httpx.Response(204)
    result = invoke("integrations", "gmail", "account-rm", "3", "--yes")
    assert result.exit_code == 0
    assert api.records[-1].method == "DELETE"
    assert api.records[-1].url.path == "/integrations/gmail/accounts/3"


def test_gmail_ls_params(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"messages": [], "next_page_token": "tok"})
    result = invoke(
        "integrations",
        "gmail",
        "ls",
        "--q",
        "is:unread",
        "--label",
        "INBOX",
        "--label",
        "IMPORTANT",
        "--max",
        "10",
        "--account",
        "2",
        "--json",
    )
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "GET"
    assert request.url.path == "/integrations/gmail/messages"
    assert request.url.params["q"] == "is:unread"
    assert request.url.params["label_ids"] == "INBOX,IMPORTANT"
    assert request.url.params["max_results"] == "10"
    assert request.url.params["account_id"] == "2"


def test_gmail_get_and_actions(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"id": "m1", "label_ids": ["INBOX"]})
    result = invoke("integrations", "gmail", "get", "m1", "--account", "4")
    assert result.exit_code == 0
    request = api.records[-1]
    assert request.url.path == "/integrations/gmail/messages/m1"
    assert request.url.params["account_id"] == "4"

    for cmd, suffix in (
        ("archive", "archive"),
        ("trash", "trash"),
        ("untrash", "untrash"),
        ("mark-read", "read"),
        ("mark-unread", "unread"),
        ("star", "star"),
        ("unstar", "unstar"),
    ):
        result = invoke("integrations", "gmail", cmd, "m1")
        assert result.exit_code == 0, f"{cmd}: {combined(result)}"
        request = api.records[-1]
        assert request.method == "POST"
        assert request.url.path == f"/integrations/gmail/messages/m1/{suffix}", cmd


def test_gmail_send(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"id": "s1", "thread_id": "t1"})
    result = invoke(
        "integrations",
        "gmail",
        "send",
        "--to",
        "a@b.c",
        "--subject",
        "Hi",
        "--body",
        "-",
        stdin="body text",
    )
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/integrations/gmail/messages/send"
    body = last_body(api)
    assert body["to"] == "a@b.c"
    assert body["subject"] == "Hi"
    assert body["body"] == "body text"


def test_gmail_send_attachment(invoke, api, tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes(b"hello")
    api.respond["fn"] = lambda req: httpx.Response(200, json={"id": "s1"})
    result = invoke("integrations", "gmail", "send", "--to", "a@b.c", "--attach", str(f), "--json")
    assert result.exit_code == 0, combined(result)
    body = last_body(api)
    assert body["attachments"][0]["filename"] == "a.txt"
    assert body["attachments"][0]["content_type"] == "text/plain"
    assert body["attachments"][0]["data_base64"] == "aGVsbG8="


def test_gmail_watch_and_history(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"historyId": "9", "expiration": "1"})
    result = invoke("integrations", "gmail", "watch", "start", "--label", "INBOX", "--json")
    assert result.exit_code == 0
    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/integrations/gmail/watch"
    assert request.url.params["label_ids"] == "INBOX"

    api.respond["fn"] = lambda req: httpx.Response(200, json={"configured": True, "state": {"historyId": "9"}})
    result = invoke("integrations", "gmail", "watch", "status")
    assert result.exit_code == 0
    assert api.records[-1].method == "GET"

    api.respond["fn"] = lambda req: httpx.Response(200, json={"stopped": True})
    result = invoke("integrations", "gmail", "watch", "stop")
    assert result.exit_code == 0
    assert api.records[-1].method == "DELETE"

    api.respond["fn"] = lambda req: httpx.Response(200, json={"history": [], "historyId": "9"})
    result = invoke("integrations", "gmail", "history", "9", "--max", "10")
    assert result.exit_code == 0
    request = api.records[-1]
    assert request.url.path == "/integrations/gmail/history"
    assert request.url.params["start_history_id"] == "9"
    assert request.url.params["max_results"] == "10"


def test_gmail_attachment_out(invoke, api, tmp_path):
    api.respond["fn"] = lambda req: httpx.Response(
        200, json={"attachment_id": "att1", "size": 5, "data_base64": "aGVsbG8="}
    )
    dest = tmp_path / "out.bin"
    result = invoke("integrations", "gmail", "attachment", "m1", "att1", "--out", str(dest), "--json")
    assert result.exit_code == 0, combined(result)
    assert api.records[-1].url.path == "/integrations/gmail/messages/m1/attachments/att1"
    assert dest.read_bytes() == b"hello"
    assert output_json(result)["path"] == str(dest)


# ─── github ──────────────────────────────────────────────────────────────────


def test_github_user_repos_repo(invoke, api):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/integrations/github/user":
            return httpx.Response(200, json={"login": "octo"})
        if req.url.path == "/integrations/github/repos":
            return httpx.Response(200, json={"repos": [{"name": "joidy"}]})
        if req.url.path == "/integrations/github/repos/o/r":
            return httpx.Response(200, json={"full_name": "o/r"})
        return httpx.Response(404)

    api.respond["fn"] = handler
    assert output_json(invoke("integrations", "github", "user"))["login"] == "octo"
    invoke("integrations", "github", "repos", "--sort", "pushed", "--type", "owner", "--per-page", "5")
    params = api.records[-1].url.params
    assert params["sort"] == "pushed" and params["type"] == "owner" and params["per_page"] == "5"
    assert output_json(invoke("integrations", "github", "repo", "o/r"))["full_name"] == "o/r"

    bad = invoke("integrations", "github", "repo", "nope")
    assert bad.exit_code == 2


def test_github_orgs_and_branches(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"orgs": []})
    assert invoke("integrations", "github", "orgs").exit_code == 0
    assert api.records[-1].url.path == "/integrations/github/orgs"

    api.respond["fn"] = lambda req: httpx.Response(200, json={"org": {"login": "acme"}})
    assert invoke("integrations", "github", "org", "acme").exit_code == 0
    assert api.records[-1].url.path == "/integrations/github/orgs/acme"

    api.respond["fn"] = lambda req: httpx.Response(200, json={"repos": []})
    assert invoke("integrations", "github", "org-repos", "acme", "--type", "public").exit_code == 0
    assert api.records[-1].url.path == "/integrations/github/orgs/acme/repos"
    assert api.records[-1].url.params["type"] == "public"

    api.respond["fn"] = lambda req: httpx.Response(200, json={"branches": [{"name": "main"}]})
    assert output_json(invoke("integrations", "github", "branches", "o/r"))["branches"][0]["name"] == "main"
    assert api.records[-1].url.path == "/integrations/github/orgs/o/repos/r/branches"


def test_github_issues_pulls_activity(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"issues": [], "stats": {}})
    invoke("integrations", "github", "issues", "--state", "all", "--filter", "assigned")
    params = api.records[-1].url.params
    assert api.records[-1].url.path == "/integrations/github/issues"
    assert params["state"] == "all" and params["filter"] == "assigned"

    api.respond["fn"] = lambda req: httpx.Response(200, json={"pulls": []})
    assert invoke("integrations", "github", "pulls").exit_code == 0
    assert api.records[-1].url.path == "/integrations/github/pulls"

    api.respond["fn"] = lambda req: httpx.Response(200, json={"prs": [], "issues": []})
    assert invoke("integrations", "github", "activity", "--since", "2026-01-01T00:00:00Z").exit_code == 0
    assert api.records[-1].url.params["since"] == "2026-01-01T00:00:00Z"


def test_github_repo_issue_lifecycle(invoke, api):
    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path == "/integrations/github/repos/o/r/issues" and req.method == "GET":
            return httpx.Response(200, json={"issues": [{"number": 1}]})
        if path == "/integrations/github/repos/o/r/issues" and req.method == "POST":
            return httpx.Response(200, json={"id": 1, "number": 7, "title": "t", "state": "open"})
        if path == "/integrations/github/repos/o/r/issues/7" and req.method == "GET":
            return httpx.Response(200, json={"number": 7, "title": "t"})
        if path == "/integrations/github/repos/o/r/issues/7" and req.method == "PATCH":
            return httpx.Response(200, json={"number": 7, "state": "closed"})
        if path == "/integrations/github/repos/o/r/issues/7/close":
            return httpx.Response(200, json={"number": 7, "state": "closed"})
        if path == "/integrations/github/repos/o/r/issues/7/comments" and req.method == "GET":
            return httpx.Response(200, json={"comments": []})
        if path == "/integrations/github/repos/o/r/issues/7/comments" and req.method == "POST":
            return httpx.Response(200, json={"id": 2, "body": "hi"})
        return httpx.Response(404, json={"detail": "nope"})

    api.respond["fn"] = handler
    assert output_json(invoke("integrations", "github", "repo-issues", "o/r"))["issues"][0]["number"] == 1

    result = invoke("integrations", "github", "issue-new", "o/r", "--title", "t", "--label", "bug", "--label", "p1")
    assert result.exit_code == 0
    assert last_body(api) == {"title": "t", "labels": ["bug", "p1"]}

    assert output_json(invoke("integrations", "github", "issue", "o/r", "7"))["number"] == 7

    result = invoke("integrations", "github", "issue-edit", "o/r", "7", "--state", "closed", "--title", "n")
    assert result.exit_code == 0
    params = api.records[-1].url.params
    assert api.records[-1].method == "PATCH"
    assert params["state"] == "closed" and params["title"] == "n"

    assert output_json(invoke("integrations", "github", "issue-close", "o/r", "7"))["state"] == "closed"
    assert api.records[-1].method == "POST"

    assert output_json(invoke("integrations", "github", "comments", "o/r", "7")) == {"comments": []}
    result = invoke("integrations", "github", "comment", "o/r", "7", "--body", "hi")
    assert result.exit_code == 0
    assert last_body(api) == {"body": "hi"}

    nothing = invoke("integrations", "github", "issue-edit", "o/r", "7")
    assert nothing.exit_code == 2


def test_github_pulls_and_commits(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"pulls": []})
    invoke("integrations", "github", "repo-pulls", "o/r", "--state", "closed")
    assert api.records[-1].url.path == "/integrations/github/repos/o/r/pulls"
    assert api.records[-1].url.params["state"] == "closed"

    api.respond["fn"] = lambda req: httpx.Response(200, json={"commits": [{"sha": "abc"}]})
    invoke("integrations", "github", "commits", "o/r", "--sha", "dev")
    assert api.records[-1].url.path == "/integrations/github/repos/o/r/commits"
    assert api.records[-1].url.params["sha"] == "dev"


def test_github_tracked_db_items_events_sync(invoke, api):
    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path == "/integrations/github/repos/db" and req.method == "POST":
            return httpx.Response(200, json={"id": 5, "full_name": "o/r", "status": "pending"})
        if path == "/integrations/github/repos/db":
            return httpx.Response(200, json={"repos": [{"id": 5}]})
        if path == "/integrations/github/repos/db/5" and req.method == "DELETE":
            return httpx.Response(200, json={"status": "deleted", "repo_id": 5})
        if path == "/integrations/github/db/items":
            return httpx.Response(200, json={"items": [{"id": 9}]})
        if path == "/integrations/github/db/items/9/link-goal" and req.method == "POST":
            return httpx.Response(200, json={"item_id": 9, "goal_id": 4})
        if path == "/integrations/github/db/items/9/link-goal" and req.method == "DELETE":
            return httpx.Response(200, json={"item_id": 9, "goal_id": None})
        if path == "/integrations/github/db/events":
            return httpx.Response(200, json={"events": []})
        if path == "/integrations/github/sync/repo/5":
            return httpx.Response(200, json={"synced": 3})
        return httpx.Response(404)

    api.respond["fn"] = handler
    result = invoke("integrations", "github", "track", "o/r")
    assert result.exit_code == 0
    assert api.records[-1].method == "POST"
    assert api.records[-1].url.params["full_name"] == "o/r"

    assert output_json(invoke("integrations", "github", "tracked", "--limit", "10"))["repos"][0]["id"] == 5
    assert api.records[-1].url.params["limit"] == "10"

    refused = invoke("integrations", "github", "untrack", "5")
    assert refused.exit_code == 2
    assert output_json(invoke("integrations", "github", "untrack", "5", "--yes"))["status"] == "deleted"
    assert api.records[-1].method == "DELETE"

    invoke("integrations", "github", "items", "--repo-id", "5", "--goal-id", "4")
    params = api.records[-1].url.params
    assert params["repo_id"] == "5" and params["goal_id"] == "4"

    invoke("integrations", "github", "link-goal", "9", "--goal", "4")
    assert api.records[-1].method == "POST"
    assert api.records[-1].url.params["goal_id"] == "4"

    assert output_json(invoke("integrations", "github", "unlink-goal", "9"))["goal_id"] is None
    assert api.records[-1].method == "DELETE"

    invoke("integrations", "github", "events", "--repo-id", "5", "--limit", "10")
    assert api.records[-1].url.params["repo_id"] == "5"

    assert output_json(invoke("integrations", "github", "sync", "5"))["synced"] == 3
    assert api.records[-1].method == "POST"


def test_github_init_repo_and_oauth(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"status": "ok", "repo": "x"})
    result = invoke(
        "integrations",
        "github",
        "init-repo",
        "--name",
        "my-vault",
        "--public",
        "--org",
        "acme",
        "--branch",
        "main",
        "--no-push",
    )
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.url.path == "/integrations/github/vault/init-repo"
    body = last_body(api)
    assert body["name"] == "my-vault"
    assert body["private"] is False
    assert body["org"] == "acme"
    assert body["auto_push"] is False

    api.respond["fn"] = lambda req: httpx.Response(200, json={"status": "pending"})
    result = invoke("integrations", "github", "oauth-poll", "--poll-token", "sealed-token")
    assert result.exit_code == 0
    assert api.records[-1].url.path == "/integrations/github/oauth/device/polling"
    assert last_body(api) == {"poll_token": "sealed-token"}

    api.respond["fn"] = lambda req: httpx.Response(200, json={"scopes": ["repo", "read:org"]})
    assert output_json(invoke("integrations", "github", "scopes"))["scopes"] == ["repo", "read:org"]


# ─── contacts ────────────────────────────────────────────────────────────────


def test_contacts_groups_ls_get(invoke, api):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/integrations/contacts/groups":
            return httpx.Response(200, json={"groups": [{"resource_name": "contactGroups/1"}]})
        if req.url.path == "/integrations/contacts/":
            return httpx.Response(200, json={"contacts": [{"resource_name": "people/c1"}], "next_page_token": None})
        if req.url.path == "/integrations/contacts/people/c1":
            return httpx.Response(200, json={"resource_name": "people/c1", "display_name": "Ada"})
        return httpx.Response(404)

    api.respond["fn"] = handler
    assert output_json(invoke("integrations", "contacts", "groups"))["groups"][0]["resource_name"] == "contactGroups/1"

    invoke("integrations", "contacts", "ls", "--q", "ada", "--group", "contactGroups/1", "--page-size", "10")
    params = api.records[-1].url.params
    assert params["q"] == "ada" and params["group"] == "contactGroups/1" and params["page_size"] == "10"

    assert output_json(invoke("integrations", "contacts", "get", "people/c1"))["display_name"] == "Ada"
    assert api.records[-1].url.path == "/integrations/contacts/people/c1"


def test_contacts_new_edit_rm(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"resource_name": "people/c9"})
    result = invoke(
        "integrations",
        "contacts",
        "new",
        "--given-name",
        "Ada",
        "--family-name",
        "Lovelace",
        "--email",
        "a@b.c",
        "--phone",
        "+123",
        "--org",
        "Acme",
        "--title",
        "Eng",
        "--group",
        "contactGroups/friends",
        "--json",
    )
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/integrations/contacts/"
    body = last_body(api)
    assert body["given_name"] == "Ada"
    assert body["family_name"] == "Lovelace"
    assert body["emails"] == [{"value": "a@b.c"}]
    assert body["phones"] == [{"value": "+123"}]
    assert body["organizations"] == [{"name": "Acme", "title": "Eng"}]
    assert body["memberships"] == ["contactGroups/friends"]

    api.respond["fn"] = lambda req: httpx.Response(200, json={"resource_name": "people/c9", "etag": "e1"})
    result = invoke("integrations", "contacts", "edit", "people/c9", "--note", "met at conf", "--etag", "e1")
    assert result.exit_code == 0
    assert api.records[-1].method == "PUT"
    assert last_body(api) == {"note": "met at conf", "etag": "e1"}

    empty = invoke("integrations", "contacts", "new")
    assert empty.exit_code == 2

    refused = invoke("integrations", "contacts", "rm", "people/c9")
    assert refused.exit_code == 2
    api.respond["fn"] = lambda req: httpx.Response(200, json={"status": "deleted"})
    assert output_json(invoke("integrations", "contacts", "rm", "people/c9", "--yes"))["status"] == "deleted"
    assert api.records[-1].method == "DELETE"
    assert api.records[-1].url.path == "/integrations/contacts/people/c9"


# ─── strava ──────────────────────────────────────────────────────────────────


def test_strava_commands(invoke, api):
    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path == "/integrations/strava/activities":
            return httpx.Response(200, json=[{"id": 1, "sport_type": "Run"}])
        if path == "/integrations/strava/activities/1":
            return httpx.Response(200, json={"id": 1, "distance": 5000})
        if path == "/integrations/strava/activities/1/streams":
            return httpx.Response(200, json={"time": {"data": [0, 1]}})
        if path == "/integrations/strava/athlete":
            return httpx.Response(200, json={"id": 42})
        if path == "/integrations/strava/stats":
            return httpx.Response(200, json={"all_run_totals": {}})
        if path == "/integrations/strava/routes":
            return httpx.Response(200, json=[])
        if path == "/integrations/strava/sync" and req.method == "POST":
            return httpx.Response(200, json={"activities_processed": 2, "xp_awarded": 10})
        return httpx.Response(404)

    api.respond["fn"] = handler
    result = invoke(
        "integrations", "strava", "activities", "--per-page", "10", "--page", "2", "--sport", "run", "--json"
    )
    assert result.exit_code == 0, combined(result)
    params = api.records[-1].url.params
    assert params["per_page"] == "10" and params["page"] == "2" and params["sport_type"] == "run"

    assert output_json(invoke("integrations", "strava", "activity", "1"))["distance"] == 5000

    invoke("integrations", "strava", "streams", "1", "--keys", "time,heartrate")
    assert api.records[-1].url.params["keys"] == "time,heartrate"

    assert output_json(invoke("integrations", "strava", "athlete"))["id"] == 42
    assert output_json(invoke("integrations", "strava", "stats")) == {"all_run_totals": {}}
    assert output_json(invoke("integrations", "strava", "routes")) == []

    result = invoke("integrations", "strava", "sync", "--json")
    assert result.exit_code == 0
    assert api.records[-1].method == "POST"
    assert api.records[-1].url.path == "/integrations/strava/sync"
    assert output_json(result)["xp_awarded"] == 10


# ─── spotify ─────────────────────────────────────────────────────────────────


def test_spotify_reads(invoke, api):
    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path == "/integrations/spotify/currently-playing":
            return httpx.Response(200, json={"is_playing": True, "item": {"name": "Song"}})
        if path == "/integrations/spotify/recently-played":
            return httpx.Response(200, json={"items": []})
        if path == "/integrations/spotify/top-artists":
            return httpx.Response(200, json={"items": [{"name": "A"}]})
        if path == "/integrations/spotify/top-tracks":
            return httpx.Response(200, json={"items": [{"name": "T"}]})
        if path == "/integrations/spotify/playlists":
            return httpx.Response(200, json={"items": [{"id": "pl1"}]})
        if path == "/integrations/spotify/playlists/pl1":
            return httpx.Response(200, json={"id": "pl1", "name": "Mix"})
        return httpx.Response(404)

    api.respond["fn"] = handler
    assert output_json(invoke("integrations", "spotify", "now"))["is_playing"] is True

    invoke("integrations", "spotify", "recent", "--limit", "5")
    assert api.records[-1].url.params["limit"] == "5"

    invoke("integrations", "spotify", "top-artists", "--time-range", "long_term")
    assert api.records[-1].url.params["time_range"] == "long_term"
    invoke("integrations", "spotify", "top-tracks")
    assert api.records[-1].url.path == "/integrations/spotify/top-tracks"

    invoke("integrations", "spotify", "playlists", "--limit", "10", "--offset", "5")
    params = api.records[-1].url.params
    assert params["limit"] == "10" and params["offset"] == "5"

    assert output_json(invoke("integrations", "spotify", "playlist", "pl1"))["name"] == "Mix"


def test_spotify_playback_control(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"status": "ok"})

    result = invoke(
        "integrations",
        "spotify",
        "play",
        "--context-uri",
        "spotify:playlist:pl1",
        "--position-ms",
        "3000",
        "--device",
        "dev1",
    )
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "PUT"
    assert request.url.path == "/integrations/spotify/play"
    assert last_body(api) == {
        "device_id": "dev1",
        "context_uri": "spotify:playlist:pl1",
        "position_ms": 3000,
    }

    result = invoke("integrations", "spotify", "play")
    assert result.exit_code == 0
    assert api.records[-1].url.path == "/integrations/spotify/play"

    result = invoke("integrations", "spotify", "pause", "--device", "dev1")
    assert result.exit_code == 0
    assert api.records[-1].method == "PUT"
    assert api.records[-1].url.params["device_id"] == "dev1"

    for cmd in ("next", "previous"):
        result = invoke("integrations", "spotify", cmd)
        assert result.exit_code == 0
        request = api.records[-1]
        assert request.method == "POST"
        assert request.url.path == f"/integrations/spotify/{cmd}"
