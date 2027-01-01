"""Tests for all newly added CLI domain command groups."""

from __future__ import annotations

import json

import httpx

from tests.conftest import combined, output_json


def test_tags_commands(invoke, api):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/tags/" and req.method == "GET":
            return httpx.Response(
                200,
                json=[
                    {"id": 1, "name": "dev", "parent_id": None, "note_count": 3},
                    {"id": 2, "name": "python", "parent_id": 1, "note_count": 2},
                ],
            )
        if req.url.path == "/tags/" and req.method == "POST":
            return httpx.Response(200, json={"id": 3, "name": "rust", "parent_id": 1})
        if req.url.path == "/tags/2/parent" and req.method == "PUT":
            return httpx.Response(200, json={"id": 2, "parent_id": None})
        if req.url.path == "/tags/graph":
            return httpx.Response(200, json={"nodes": [], "edges": []})
        return httpx.Response(404)

    api.respond["fn"] = handler
    assert len(output_json(invoke("tags", "ls"))) == 2
    assert output_json(invoke("tags", "new", "--name", "rust", "--parent-id", "1"))["name"] == "rust"
    assert output_json(invoke("tags", "set-parent", "2"))["id"] == 2
    tree = output_json(invoke("tags", "tree"))
    assert len(tree) == 1 and tree[0]["children"][0]["name"] == "python"
    assert output_json(invoke("tags", "graph")) == {"nodes": [], "edges": []}


def test_skills_commands(invoke, api):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/skills/":
            return httpx.Response(200, json=[{"id": 1, "name": "Python", "level": 3}])
        if req.url.path == "/skills/tree":
            return httpx.Response(200, json=[{"id": 1, "children": []}])
        if req.url.path == "/skills/sync" and req.method == "POST":
            return httpx.Response(200, json={"synced": 5})
        return httpx.Response(404)

    api.respond["fn"] = handler
    assert output_json(invoke("skills", "ls"))[0]["name"] == "Python"
    assert output_json(invoke("skills", "tree"))[0]["id"] == 1
    assert output_json(invoke("skills", "sync"))["synced"] == 5


def test_ai_commands(invoke, api):
    posted_bodies: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/ai/chat" and req.method == "POST":
            body = json.loads(req.content)
            posted_bodies.append(body)
            return httpx.Response(200, json={"reply": "hi", "session_id": 1})
        if req.url.path == "/ai/chat/history" and req.method == "GET":
            return httpx.Response(
                200,
                json={
                    "session_id": 1,
                    "messages": [{"role": "user", "content": "hello"}, {"role": "assistant", "content": "hi"}],
                },
            )
        if req.url.path == "/ai/chat/history" and req.method == "DELETE":
            return httpx.Response(200, json={"cleared": True})
        if req.url.path == "/ai/classify":
            return httpx.Response(200, json={"tags": ["python"]})
        if req.url.path == "/ai/cluster":
            return httpx.Response(200, json={"clusters": []})
        if req.url.path == "/ai/daily-recap":
            return httpx.Response(200, json={"recap": "Good day"})
        if req.url.path == "/ai/usage":
            return httpx.Response(200, json={"status": "ok", "tokens": 120})
        return httpx.Response(404)

    api.respond["fn"] = handler
    assert output_json(invoke("ai", "chat", "hello"))["reply"] == "hi"
    assert posted_bodies[-1]["messages"] == [{"role": "user", "content": "hello"}]
    assert output_json(invoke("ai", "chat", "follow-up", "--session-id", "1"))["reply"] == "hi"
    assert [m["content"] for m in posted_bodies[-1]["messages"]] == ["hello", "hi", "follow-up"]
    assert invoke("ai", "chat", "stale", "--session-id", "999").exit_code == 2
    assert output_json(invoke("ai", "history"))["session_id"] == 1
    assert invoke("ai", "clear-history").exit_code == 2
    assert output_json(invoke("ai", "clear-history", "--yes"))["cleared"] is True
    assert output_json(invoke("ai", "classify", "--note-id", "1", "--content", "python code"))["tags"] == ["python"]
    assert output_json(invoke("ai", "cluster")) == {"clusters": []}
    assert output_json(invoke("ai", "daily-recap"))["recap"] == "Good day"
    assert output_json(invoke("ai", "usage"))["tokens"] == 120


def test_ai_memory_commands(invoke, api):
    """``joidy ai memory`` — the #2551 memory-management surface."""
    posted: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path == "/ai/memories" and req.method == "GET":
            return httpx.Response(
                200,
                json={
                    "memories": [{"id": 1, "kind": "fact", "content": "Lives in Madrid"}],
                    "settings": {"enabled": True, "extraction_enabled": True, "categories": {"fact": True}},
                },
            )
        if path == "/ai/memories" and req.method == "POST":
            posted.append(json.loads(req.content))
            return httpx.Response(201, json={"id": 2, "kind": posted[-1]["kind"], "content": posted[-1]["content"]})
        if path == "/ai/memories/1" and req.method == "PATCH":
            posted.append(json.loads(req.content))
            return httpx.Response(200, json={"id": 1, "content": posted[-1].get("content")})
        if path == "/ai/memories/1" and req.method == "DELETE":
            return httpx.Response(200, json={"status": "deleted", "id": 1})
        if path == "/ai/memories" and req.method == "DELETE":
            return httpx.Response(200, json={"status": "deleted", "deleted": 3})
        if path == "/ai/memories/export":
            return httpx.Response(200, json={"memories": [], "exported_at": "t"})
        if path == "/ai/memories/settings" and req.method == "PUT":
            posted.append(json.loads(req.content))
            return httpx.Response(200, json={"settings": {"enabled": False}})
        if path == "/ai/memories/distill":
            return httpx.Response(200, json={"status": "success", "created": 1})
        return httpx.Response(404)

    api.respond["fn"] = handler
    assert output_json(invoke("ai", "memory", "ls"))["memories"][0]["content"] == "Lives in Madrid"
    assert output_json(invoke("ai", "memory", "ls", "--kind", "fact"))["memories"][0]["id"] == 1
    assert invoke("ai", "memory", "ls", "--kind", "bogus").exit_code == 2
    assert output_json(invoke("ai", "memory", "add", "--kind", "preference", "-c", "prefers tea"))["id"] == 2
    assert posted[-1] == {"kind": "preference", "content": "prefers tea"}
    assert output_json(invoke("ai", "memory", "edit", "1", "-c", "updated"))["content"] == "updated"
    assert invoke("ai", "memory", "edit", "1").exit_code == 2
    assert invoke("ai", "memory", "rm", "1").exit_code == 2
    assert output_json(invoke("ai", "memory", "rm", "1", "--yes"))["status"] == "deleted"
    assert invoke("ai", "memory", "clear").exit_code == 2
    assert output_json(invoke("ai", "memory", "clear", "--yes"))["deleted"] == 3
    assert output_json(invoke("ai", "memory", "export"))["exported_at"] == "t"
    # settings: read-only default, PATCH on flags
    assert output_json(invoke("ai", "memory", "settings"))["settings"]["enabled"] is True
    assert (
        output_json(invoke("ai", "memory", "settings", "--disable", "--disable-category", "person"))["settings"][
            "enabled"
        ]
        is False
    )
    assert posted[-1] == {"enabled": False, "categories": {"person": False}}
    assert output_json(invoke("ai", "memory", "distill", "--note-id", "7"))["created"] == 1


def test_config_and_user_settings_commands(invoke, api):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/config" and req.method == "GET":
            return httpx.Response(200, json={"AI_PROVIDER": "gemini", "THEME": "dark"})
        if req.url.path == "/config" and req.method == "POST":
            return httpx.Response(200, json={"status": "saved"})
        if req.url.path == "/config/keys":
            return httpx.Response(200, json={"keys": [{"key": "AI_PROVIDER"}, {"key": "THEME"}]})
        if req.url.path == "/config/gamification":
            return httpx.Response(200, json={"max_level": 100})
        if req.url.path == "/user-settings/theme" and req.method == "GET":
            return httpx.Response(200, json={"key": "theme", "value": "dark"})
        if req.url.path == "/user-settings/theme" and req.method == "PUT":
            return httpx.Response(200, json={"key": "theme", "value": "light"})
        return httpx.Response(404)

    api.respond["fn"] = handler
    assert output_json(invoke("config", "list"))["AI_PROVIDER"] == "gemini"
    assert output_json(invoke("config", "get", "AI_PROVIDER")) == {"key": "AI_PROVIDER", "value": "gemini"}
    assert invoke("config", "get", "NOPE").exit_code == 4
    assert output_json(invoke("config", "set", "THEME", "light"))["status"] == "saved"
    assert output_json(invoke("config", "keys"))["keys"][0]["key"] == "AI_PROVIDER"
    assert output_json(invoke("config", "gamification"))["max_level"] == 100
    assert output_json(invoke("config", "get", "theme", "--user"))["value"] == "dark"
    assert output_json(invoke("config", "set", "theme", "light", "--user"))["value"] == "light"


def test_config_set_unknown_key_exits_usage(invoke, api):
    """`config set` must not silently no-op on a key the API does not know (#2368)."""

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/config/keys":
            return httpx.Response(200, json={"keys": [{"key": "AI_PROVIDER"}, {"key": "THEME"}]})
        if req.url.path == "/config" and req.method == "POST":
            return httpx.Response(200, json={"status": "saved"})
        return httpx.Response(404)

    api.respond["fn"] = handler
    result = invoke("config", "set", "bogus", "x")
    assert result.exit_code == 2
    # The invalid POST must never reach the API.
    assert all(not (r.url.path == "/config" and r.method == "POST") for r in api.records)


def test_sync_trigger_unreachable_api_exits_5(invoke, api):
    """`sync trigger` must not report success when the API is down (#2368)."""

    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    api.respond["fn"] = handler
    result = invoke("sync", "trigger")
    assert result.exit_code == 5


def test_sync_trigger_vault_pull_missing_degrades(invoke, api):
    """A 404 on /vault/git/pull (not configured on this API) still skips cleanly."""

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/vault/git/pull":
            return httpx.Response(404, json={"detail": "Not Found"})
        if req.url.path == "/skills/sync":
            return httpx.Response(200, json={"synced": 2})
        return httpx.Response(404)

    api.respond["fn"] = handler
    result = invoke("sync", "trigger")
    assert result.exit_code == 0, combined(result)
    data = output_json(result)
    assert data["vault_pull"]["skipped"] is True
    assert data["skills_sync"]["synced"] == 2


def test_sync_trigger_vault_pull_server_error_exits_5(invoke, api):
    """A 5xx on /vault/git/pull is a real failure, not a skip (#2368)."""

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/vault/git/pull":
            return httpx.Response(500, json={"detail": "boom"})
        if req.url.path == "/skills/sync":
            return httpx.Response(200, json={"synced": 2})
        return httpx.Response(404)

    api.respond["fn"] = handler
    result = invoke("sync", "trigger")
    assert result.exit_code == 5


def test_sync_commands(invoke, api):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/sync/status":
            return httpx.Response(200, json={"pending_conflicts": 1, "total_notes": 10})
        if req.url.path == "/sync/conflicts":
            return httpx.Response(200, json=[{"note_id": 4}])
        if req.url.path == "/sync/resolve/4":
            return httpx.Response(200, json={"resolved": True})
        if req.url.path == "/vault/git/pull":
            return httpx.Response(200, json={"pulled": True})
        if req.url.path == "/skills/sync":
            return httpx.Response(200, json={"synced": 2})
        return httpx.Response(404)

    api.respond["fn"] = handler
    assert output_json(invoke("sync", "status"))["pending_conflicts"] == 1
    assert output_json(invoke("sync", "conflicts"))[0]["note_id"] == 4
    assert output_json(invoke("sync", "resolve", "4", "--resolution", "keep_local"))["resolved"] is True
    trig = output_json(invoke("sync", "trigger"))
    assert trig["vault_pull"]["pulled"] is True and trig["skills_sync"]["synced"] == 2


def test_gamification_commands(invoke, api):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/gamification/stats":
            return httpx.Response(200, json={"xp": 420, "level": 5})
        if req.url.path == "/gamification/recent-events":
            return httpx.Response(200, json=[{"event_type": "note_created", "xp": 10}])
        if req.url.path == "/gamification/streak-history":
            return httpx.Response(200, json=[{"date": "2026-01-01", "xp": 15}])
        if req.url.path == "/gamification/ping":
            return httpx.Response(200, json={"awarded": 15})
        if req.url.path == "/gamification/pomodoro":
            return httpx.Response(200, json={"xp": 25})
        if req.url.path == "/gamification/streak/freeze":
            return httpx.Response(200, json={"frozen": True})
        if req.url.path == "/achievements/":
            return httpx.Response(200, json=[{"key": "first_note"}])
        if req.url.path == "/achievements/unlock":
            return httpx.Response(200, json={"key": "first_note", "unlocked": True})
        return httpx.Response(404)

    api.respond["fn"] = handler
    assert output_json(invoke("gamification", "status"))["level"] == 5
    assert output_json(invoke("gamification", "xp"))[0]["xp"] == 10
    assert output_json(invoke("gamification", "history"))[0]["xp"] == 15
    assert output_json(invoke("gamification", "ping"))["awarded"] == 15
    assert output_json(invoke("gamification", "pomodoro", "--minutes", "25"))["xp"] == 25
    assert output_json(invoke("gamification", "freeze"))["frozen"] is True
    assert output_json(invoke("gamification", "achievements"))[0]["key"] == "first_note"
    assert output_json(invoke("gamification", "unlock", "first_note"))["unlocked"] is True


def test_inbox_ritual_focus_calendar_planning_mood_folders_analytics_export(invoke, api, tmp_path):
    def handler(req: httpx.Request) -> httpx.Response:
        p = req.url.path
        if p == "/inbox":
            return httpx.Response(200, json=[{"kind": "note", "ref_id": 1}])
        if p == "/inbox/triage":
            return httpx.Response(200, json={"triaged": True})
        if p == "/ritual/today":
            return httpx.Response(200, json={"status": "pending"})
        if p == "/ritual/shortlist":
            return httpx.Response(200, json={"candidates": []})
        if p == "/ritual/startup/complete":
            body = json.loads(req.content)
            return httpx.Response(200, json={"status": "completed", "plan_mode": body["plan"]["plan_mode"]})
        if p == "/ritual/startup/plan":
            return httpx.Response(200, json={"status": "completed", "plan_mode": "committed"})
        if p == "/ritual/startup/skip":
            return httpx.Response(200, json={"status": "skipped"})
        if p == "/ritual/close":
            return httpx.Response(200, json={"closed": True})
        if p == "/focus/sessions" and req.method == "GET":
            return httpx.Response(200, json=[{"id": 1}])
        if p == "/focus/sessions" and req.method == "POST":
            body = json.loads(req.content)
            return httpx.Response(200, json={"id": 2, "planned_minutes": 30, "concept_id": body.get("concept_id")})
        if p == "/focus/sessions/2/finish":
            return httpx.Response(200, json={"id": 2, "status": "completed"})
        if p == "/focus/stats":
            return httpx.Response(200, json={"total_minutes": 90})
        if p == "/focus/rules":
            return httpx.Response(200, json={"blocked": []})
        if p == "/calendar/tasks" and req.method == "GET":
            return httpx.Response(200, json=[{"id": 1, "title": "Standup"}])
        if p == "/calendar/tasks" and req.method == "POST":
            return httpx.Response(200, json={"id": 2, "title": "Ship"})
        if p == "/calendar/tasks/2/done":
            return httpx.Response(200, json={"id": 2, "done": True})
        if p == "/calendar/tasks/2" and req.method == "DELETE":
            return httpx.Response(204)
        if p == "/planning/assignments" and req.method == "GET":
            return httpx.Response(
                200,
                json={"date": "2026-01-01", "goal_ids": [1], "goal_event_ids": {"1": "gcal-evt-1"}},
            )
        if p == "/planning/assignments" and req.method == "POST":
            body = json.loads(req.content)
            assert body["goal_event_ids"] == {"1": "gcal-evt-1"}
            return httpx.Response(
                200,
                json={"date": "2026-01-01", "goal_ids": body["goal_ids"], "goal_event_ids": body["goal_event_ids"]},
            )
        if p == "/mood/today":
            return httpx.Response(200, json={"score": 4})
        if p == "/mood/":
            return httpx.Response(200, json={"score": 5})
        if p == "/mood/history":
            return httpx.Response(200, json=[{"score": 4}])
        if p == "/mood/stats":
            return httpx.Response(200, json={"avg": 4.5})
        if p == "/folders/" and req.method == "GET":
            return httpx.Response(200, json=["Projects", "Daily"])
        if p == "/folders/" and req.method == "POST":
            return httpx.Response(200, json={"path": "Archive"})
        if p == "/folders/rename" and req.method == "POST":
            body = json.loads(req.content)
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "old_path": body["old_path"],
                    "new_path": body["new_path"],
                    "paths_rewritten": 2,
                    "config_keys_updated": ["vault_inbox_folder"],
                },
            )
        if p == "/folders/Archive" and req.method == "DELETE":
            return httpx.Response(200, json={"deleted": "Archive"})
        if req.url.raw_path == b"/folders/Projects%232026" and req.method == "DELETE":
            return httpx.Response(200, json={"deleted": "Projects#2026"})
        if p == "/analytics/dashboard":
            return httpx.Response(200, json={"notes": 10})
        if p == "/analytics/overview":
            return httpx.Response(200, json={"score": 88})
        if p == "/analytics/usage":
            return httpx.Response(200, json={"days": 30})
        if p == "/stats/system":
            return httpx.Response(200, json={"total_notes": 10})
        if p == "/stats/activity":
            return httpx.Response(200, json=[{"date": "2026-01-01", "count": 2}])
        if p == "/export/notes/markdown":
            return httpx.Response(200, content=b"# Export\nHello")
        return httpx.Response(404)

    api.respond["fn"] = handler
    assert output_json(invoke("inbox", "ls"))[0]["kind"] == "note"
    assert output_json(invoke("inbox", "triage", "--kind", "note", "--ref-id", "1", "--action", "keep_note"))["triaged"]
    assert output_json(invoke("ritual", "today"))["status"] == "pending"
    assert output_json(invoke("ritual", "shortlist")) == {"candidates": []}
    assert output_json(invoke("ritual", "complete", "--primary", "1"))["status"] == "completed"
    # #2510: open mode completes without a primary; `ritual plan` commits later.
    assert output_json(invoke("ritual", "complete", "--plan-mode", "open"))["plan_mode"] == "open"
    assert invoke("ritual", "complete").exit_code == 2  # committed mode still requires --primary
    assert invoke("ritual", "complete", "--plan-mode", "later").exit_code == 2
    assert output_json(invoke("ritual", "plan", "--primary", "1"))["plan_mode"] == "committed"
    assert output_json(invoke("ritual", "skip"))["status"] == "skipped"
    assert output_json(invoke("ritual", "close", "--retro", "Solid"))["closed"] is True
    assert output_json(invoke("focus", "ls"))[0]["id"] == 1
    assert output_json(invoke("focus", "start", "--minutes", "30"))["id"] == 2
    # #2719: --concept-id links the session to a Learning Paths concept.
    assert output_json(invoke("focus", "start", "--minutes", "30", "--concept-id", "42"))["concept_id"] == 42
    assert output_json(invoke("focus", "finish", "2", "--elapsed", "1800"))["status"] == "completed"
    assert output_json(invoke("focus", "stats"))["total_minutes"] == 90
    assert output_json(invoke("focus", "rules")) == {"blocked": []}
    assert output_json(invoke("calendar", "ls"))[0]["title"] == "Standup"
    assert output_json(invoke("calendar", "new", "--title", "Ship"))["id"] == 2
    assert output_json(invoke("calendar", "done", "2"))["done"] is True
    assert output_json(invoke("calendar", "rm", "2", "--yes"))["status"] == "deleted"
    assert output_json(invoke("planning", "get", "--date", "2026-01-01"))["goal_ids"] == [1]
    assert output_json(invoke("planning", "set", "--date", "2026-01-01", "--goal-id", "1"))["goal_ids"] == [1]
    assert output_json(invoke("mood", "today"))["score"] == 4
    assert output_json(invoke("mood", "log", "5", "--note", "Great"))["score"] == 5
    assert output_json(invoke("mood", "history"))[0]["score"] == 4
    assert output_json(invoke("mood", "stats"))["avg"] == 4.5
    assert output_json(invoke("folders", "ls")) == ["Projects", "Daily"]
    assert output_json(invoke("folders", "new", "Archive"))["path"] == "Archive"
    assert output_json(invoke("folders", "rm", "Archive", "--yes"))["deleted"] == "Archive"
    assert output_json(invoke("folders", "rm", "Projects#2026", "--yes"))["deleted"] == "Projects#2026"
    assert invoke("folders", "rm", "/Archive", "--yes").exit_code == 2
    renamed = output_json(invoke("folders", "mv", "Old", "New/Deep"))
    assert renamed["new_path"] == "New/Deep" and renamed["paths_rewritten"] == 2
    assert invoke("folders", "mv", "/Old", "New").exit_code == 2
    assert output_json(invoke("analytics", "dashboard"))["notes"] == 10
    assert output_json(invoke("analytics", "overview"))["score"] == 88
    assert output_json(invoke("analytics", "usage"))["days"] == 30
    assert output_json(invoke("analytics", "stats"))["total_notes"] == 10
    assert output_json(invoke("analytics", "activity"))[0]["count"] == 2

    out_file = tmp_path / "notes.md"
    exp = invoke("export", "notes", "--format", "markdown", "--out", str(out_file))
    assert exp.exit_code == 0, combined(exp)
    assert out_file.read_text() == "# Export\nHello"
