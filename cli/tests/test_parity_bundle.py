"""CLI parity coverage for the #2309 bundle.

Covers the API endpoints that previously had no ``joidy`` command:

- ``notes``: rebuild-derived, bulk-delete, bulk-tag, bulk-untag, rm --path
  (DELETE /notes/by-path), accept-tag, source-paths, embeddings *.
- ``goals``: sort, review *, content get|set, resolve-removal.
- ``config``: setup-status, setup.
"""

from __future__ import annotations

import httpx

from tests.conftest import combined, last_body, output_json

# ─── A. notes bulk / admin / embeddings ──────────────────────────────────────


def test_notes_rebuild_derived(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(202, json={"status": "ok"})
    result = invoke("notes", "rebuild-derived", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/notes/rebuild-derived"
    assert output_json(result) == {"status": "ok"}


def test_notes_bulk_delete_requires_yes_non_tty(invoke, api):
    result = invoke("notes", "bulk-delete", "1", "2", "3")
    assert result.exit_code == 2
    assert api.records == []


def test_notes_bulk_delete(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"deleted": 3, "total": 3})
    result = invoke("notes", "bulk-delete", "1", "2", "3", "--yes", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/notes/bulk-delete"
    assert last_body(api) == {"ids": [1, 2, 3]}
    assert output_json(result) == {"deleted": 3, "total": 3}


def test_notes_bulk_tag_and_untag(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"added": 4, "notes": 2, "tags": ["a", "b"]})
    result = invoke("notes", "bulk-tag", "10", "11", "--tag", "a", "--tag", "b", "--json")
    assert result.exit_code == 0, combined(result)
    assert api.records[-1].url.path == "/notes/bulk-tag"
    assert last_body(api) == {"ids": [10, 11], "tags": ["a", "b"]}
    assert output_json(result) == {"added": 4, "notes": 2, "tags": ["a", "b"]}

    api.respond["fn"] = lambda req: httpx.Response(200, json={"removed": 2, "notes": 2, "tags": ["a"]})
    result = invoke("notes", "bulk-untag", "10", "11", "--tag", "a")
    assert result.exit_code == 0
    assert api.records[-1].url.path == "/notes/bulk-untag"
    assert last_body(api) == {"ids": [10, 11], "tags": ["a"]}


def test_notes_bulk_tag_requires_tag(invoke, api):
    result = invoke("notes", "bulk-tag", "10")
    assert result.exit_code == 2
    assert api.records == []


def test_notes_rm_by_path(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"deleted": 9, "source_path": "Inbox/a.md"})
    result = invoke(
        "notes",
        "rm",
        "--path",
        "Inbox/a.md",
        "--expected-updated-at",
        "2026-01-01T00:00:00Z",
        "--yes",
        "--json",
    )
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "DELETE"
    assert request.url.path == "/notes/by-path"
    assert request.url.params["source_path"] == "Inbox/a.md"
    assert request.url.params["expected_updated_at"] == "2026-01-01T00:00:00Z"
    assert output_json(result) == {"deleted": 9, "source_path": "Inbox/a.md"}


def test_notes_rm_path_conflicts_and_requires_confirm(invoke, api):
    both = invoke("notes", "rm", "5", "--path", "a.md", "--yes")
    assert both.exit_code == 2

    etag_without_path = invoke("notes", "rm", "5", "--expected-updated-at", "t", "--yes")
    assert etag_without_path.exit_code == 2

    no_confirm = invoke("notes", "rm", "--path", "a.md")
    assert no_confirm.exit_code == 2
    assert api.records == []

    nothing = invoke("notes", "rm")
    assert nothing.exit_code == 2


def test_notes_accept_tag(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"tag": "deep-work", "gamification": {"xp_awarded": 5}})
    result = invoke("notes", "accept-tag", "42", "--tag", "deep-work", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/notes/42/accept-tag"
    assert request.url.params["tag_name"] == "deep-work"
    assert output_json(result)["tag"] == "deep-work"


def test_notes_source_paths(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json=["a.md", "b/c.md"])
    result = invoke("notes", "source-paths", "--json")
    assert result.exit_code == 0
    request = api.records[-1]
    assert request.method == "GET"
    assert request.url.path == "/notes/source-paths"
    assert output_json(result) == ["a.md", "b/c.md"]


def test_notes_embeddings_retry_failed(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"queued": 3, "remaining_failures": 1})
    result = invoke("notes", "embeddings", "retry-failed", "--limit", "5", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/notes/embeddings/retry-failed"
    assert request.url.params["limit"] == "5"
    assert output_json(result) == {"queued": 3, "remaining_failures": 1}


def test_notes_embeddings_dead_letters_lifecycle(invoke, api):
    entry = {"note_id": 7, "note_title": "T", "attempts": 5, "last_error": "boom"}
    api.respond["fn"] = lambda req: httpx.Response(200, json=[entry])
    result = invoke("notes", "embeddings", "dead-letters", "--limit", "10")
    assert result.exit_code == 0
    assert api.records[-1].method == "GET"
    assert api.records[-1].url.path == "/notes/embeddings/dead-letters"
    assert api.records[-1].url.params["limit"] == "10"
    assert output_json(result) == [entry]

    api.respond["fn"] = lambda req: httpx.Response(200, json={"status": "reset", "note_id": 7})
    result = invoke("notes", "embeddings", "reset", "7")
    assert result.exit_code == 0
    assert api.records[-1].method == "POST"
    assert api.records[-1].url.path == "/notes/embeddings/dead-letters/7/reset"
    assert output_json(result) == {"status": "reset", "note_id": 7}

    # Purge is destructive: refuses without --yes in non-interactive mode.
    refused = invoke("notes", "embeddings", "purge")
    assert refused.exit_code == 2

    api.respond["fn"] = lambda req: httpx.Response(200, json={"purged": 4})
    result = invoke("notes", "embeddings", "purge", "--yes", "--json")
    assert result.exit_code == 0
    assert api.records[-1].method == "DELETE"
    assert api.records[-1].url.path == "/notes/embeddings/dead-letters"
    assert output_json(result) == {"purged": 4}


# ─── B. goals sort / review / content / resolve-removal ──────────────────────


def test_goals_sort(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"updated": 3})
    result = invoke("goals", "sort", "12:90", "7:50", "3:10", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "PATCH"
    assert request.url.path == "/goals/sort"
    assert last_body(api) == {
        "items": [
            {"id": 12, "priority": 90},
            {"id": 7, "priority": 50},
            {"id": 3, "priority": 10},
        ]
    }
    assert output_json(result) == {"updated": 3}


def test_goals_sort_invalid_items(invoke, api):
    bad_shape = invoke("goals", "sort", "12")
    assert bad_shape.exit_code == 2

    bad_priority = invoke("goals", "sort", "12:100")
    assert bad_priority.exit_code == 2

    dupes = invoke("goals", "sort", "12:10", "12:20")
    assert dupes.exit_code == 2
    assert api.records == []


def test_goals_review_status_and_settings(invoke, api):
    status = {
        "due": True,
        "scheduled_for": "2026-01-05",
        "last_weekly_review_at": None,
        "review_weekday": 0,
        "ritual_active_goal_cap": 3,
        "active_count": 4,
        "paused_count": 1,
    }
    api.respond["fn"] = lambda req: httpx.Response(200, json=status)
    result = invoke("goals", "review", "status", "--json")
    assert result.exit_code == 0
    assert api.records[-1].url.path == "/goals/review/status"
    assert output_json(result) == status

    api.respond["fn"] = lambda req: httpx.Response(200, json={**status, "review_weekday": 5})
    result = invoke("goals", "review", "settings", "--weekday", "5", "--active-goal-cap", "2")
    assert result.exit_code == 0
    assert api.records[-1].method == "PUT"
    assert api.records[-1].url.path == "/goals/review/settings"
    assert last_body(api) == {"review_weekday": 5, "ritual_active_goal_cap": 2}

    empty = invoke("goals", "review", "settings")
    assert empty.exit_code == 2


def test_goals_review_decision_and_complete(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"due": True})
    result = invoke("goals", "review", "decision", "9", "--json")
    assert result.exit_code == 0
    assert api.records[-1].method == "POST"
    assert api.records[-1].url.path == "/goals/review/decision"
    assert last_body(api) == {"goal_id": 9}

    api.respond["fn"] = lambda req: httpx.Response(200, json={"due": False, "skipped": True})
    result = invoke("goals", "review", "complete", "--skipped")
    assert result.exit_code == 0
    assert api.records[-1].url.path == "/goals/review/complete"
    assert last_body(api) == {"skipped": True}
    assert output_json(result)["skipped"] is True


GOAL_ROW = {
    "id": 5,
    "title": "Read",
    "description": "desc",
    "context": "MORNING",
    "parent_id": 2,
    "pending_removal": False,
}

GOAL_CONTENT = {
    "title": "Read",
    "content": "old body",
    "temporality": "DAILY",
    "measurement_type": "COUNT",
    "target_value": 30.0,
    "state": "ACTIVE",
    "fail_config": "STATIC",
    "fail_emoji": "🔴",
    "color": "#c8a96e",
    "theme": "solid",
    "note_id": 11,
    "tag_id": 4,
    "max_assignment_days": 7,
}


def test_goals_content_get(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json=GOAL_CONTENT)
    result = invoke("goals", "content", "get", "5", "--json")
    assert result.exit_code == 0
    assert api.records[-1].method == "GET"
    assert api.records[-1].url.path == "/goals/5/content"
    assert output_json(result) == GOAL_CONTENT


def test_goals_content_set_merges_current_values(invoke, api):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/goals/5" and req.method == "GET":
            return httpx.Response(200, json=GOAL_ROW)
        if req.url.path == "/goals/5/content":
            if req.method == "GET":
                return httpx.Response(200, json=GOAL_CONTENT)
            return httpx.Response(200, json={**GOAL_ROW, "title": "Read more"})
        return httpx.Response(404)

    api.respond["fn"] = handler
    result = invoke("goals", "content", "set", "5", "--title", "Read more", "--json")
    assert result.exit_code == 0, combined(result)
    post = api.records[-1]
    assert post.method == "POST"
    assert post.url.path == "/goals/5/content"
    body = last_body(api)
    # Overridden flag + preserved editor fields from GET /content and GET /goals/5.
    assert body["title"] == "Read more"
    assert body["content"] == "old body"
    assert body["temporality"] == "DAILY"
    assert body["context"] == "MORNING"
    assert body["note_id"] == 11
    assert body["parent_id"] == 2
    assert body["fail_emoji"] == "🔴"


def test_goals_content_set_reads_stdin(invoke, api):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/goals/5" and req.method == "GET":
            return httpx.Response(200, json=GOAL_ROW)
        if req.url.path == "/goals/5/content" and req.method == "GET":
            return httpx.Response(200, json=GOAL_CONTENT)
        if req.url.path == "/goals/5/content" and req.method == "POST":
            return httpx.Response(200, json=GOAL_ROW)
        return httpx.Response(404)

    api.respond["fn"] = handler
    result = invoke("goals", "content", "set", "5", "--content", "-", stdin="new body\n")
    assert result.exit_code == 0, combined(result)
    assert last_body(api)["content"] == "new body\n"


def test_goals_resolve_removal(invoke, api):
    # Destructive action requires confirmation in non-interactive mode.
    refused = invoke("goals", "resolve-removal", "5", "delete")
    assert refused.exit_code == 2
    assert api.records == []

    api.respond["fn"] = lambda req: httpx.Response(200, json={"status": "deleted"})
    result = invoke("goals", "resolve-removal", "5", "delete", "--yes", "--json")
    assert result.exit_code == 0
    assert api.records[-1].method == "POST"
    assert api.records[-1].url.path == "/goals/5/resolve-removal"
    assert last_body(api) == {"action": "delete"}
    assert output_json(result) == {"status": "deleted"}

    api.respond["fn"] = lambda req: httpx.Response(200, json=GOAL_ROW)
    result = invoke("goals", "resolve-removal", "5", "cancel")
    assert result.exit_code == 0
    assert last_body(api) == {"action": "cancel"}

    bad = invoke("goals", "resolve-removal", "5", "bogus")
    assert bad.exit_code == 2


# ─── C. config setup-status / setup ──────────────────────────────────────────


def test_config_setup_status(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"needs_setup": True})
    result = invoke("config", "setup-status", "--json")
    assert result.exit_code == 0
    request = api.records[-1]
    assert request.method == "GET"
    assert request.url.path == "/config/setup-status"
    assert output_json(result) == {"needs_setup": True}


def test_config_setup(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(
        200,
        json={"status": "ok", "message": "Setup completed", "requires_restart": False},
    )
    result = invoke(
        "config",
        "setup",
        "--password",
        "s3cret",
        "--vault-path",
        "/vault",
        "--json",
    )
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/config/setup"
    assert last_body(api) == {"auth_password": "s3cret", "obsidian_vault_path": "/vault"}
    assert output_json(result)["status"] == "ok"


def test_config_setup_requires_password_non_tty(invoke, api):
    result = invoke("config", "setup")
    assert result.exit_code == 2
    assert "--password" in combined(result)
    assert api.records == []


def test_config_setup_short_password(invoke, api):
    result = invoke("config", "setup", "--password", "abc")
    assert result.exit_code == 2
    assert api.records == []
