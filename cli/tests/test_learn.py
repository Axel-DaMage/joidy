"""Tests for ``joidy learn`` — Learning Paths CLI parity (#2721)."""

from __future__ import annotations

import json

import httpx
import pytest

from tests.conftest import combined, last_body, output_json

PATHS = [
    {
        "id": 1,
        "slug": "javascript",
        "title": "JavaScript",
        "domain": "programming",
        "icon": "code",
        "description": None,
        "sort_order": 0,
        "is_custom": False,
        "total_concepts": 3,
        "mastered_count": 1,
        "available_count": 1,
        "progress_pct": 33,
    },
    {
        "id": 9,
        "slug": "custom-path",
        "title": "Custom Path",
        "domain": None,
        "icon": None,
        "description": None,
        "sort_order": 10,
        "is_custom": True,
        "total_concepts": 1,
        "mastered_count": 0,
        "available_count": 1,
        "progress_pct": 0,
    },
]

CONCEPTS_JS = [
    {
        "id": 1,
        "slug": "variables",
        "title": "Variables",
        "state": "mastered",
        "progress_pct": 100,
        "done_items": [0, 1],
        "total_items": 2,
        "study_items": ["Declare with let", "Prefer const"],
        "is_custom": False,
        "note_path": "learn/javascript/variables.md",
        "mastered_at": "2026-01-01T00:00:00",
        "reset_count": 0,
    },
    {
        "id": 2,
        "slug": "functions",
        "title": "Functions",
        "state": "available",
        "progress_pct": 0,
        "done_items": [],
        "total_items": 2,
        "study_items": ["Write a function", "Understand closures"],
        "is_custom": False,
        "note_path": None,
        "mastered_at": None,
        "reset_count": 0,
    },
    {
        "id": 3,
        "slug": "closures",
        "title": "Closures",
        "state": "locked",
        "progress_pct": 0,
        "done_items": [],
        "total_items": 0,
        "study_items": [],
        "is_custom": False,
        "note_path": None,
        "mastered_at": None,
        "reset_count": 0,
    },
]

# Same slug as the catalog's `functions` on purpose — drives the ambiguity path.
CONCEPTS_CUSTOM = [
    {
        "id": 10,
        "slug": "functions",
        "title": "Functions (custom)",
        "state": "available",
        "progress_pct": 0,
        "done_items": [],
        "total_items": 0,
        "study_items": [],
        "is_custom": True,
        "note_path": None,
        "mastered_at": None,
        "reset_count": 0,
    },
]

GRAPH_JS = {
    "path": {**PATHS[0]},
    "nodes": [{k: v for k, v in c.items() if k != "study_items"} for c in CONCEPTS_JS],
    "edges": [{"source": 2, "target": 1}, {"source": 3, "target": 2}],
}

GLOBAL_GRAPH = {
    "paths": PATHS,
    "totals": {"paths": 2, "concepts": 4, "mastered": 1, "available": 2},
}

FRONTIER = [
    {
        "id": 2,
        "slug": "functions",
        "title": "Functions",
        "state": "available",
        "path_slug": "javascript",
        "path_title": "JavaScript",
    }
]


def _handler(req: httpx.Request) -> httpx.Response:
    path, method = req.url.path, req.method
    if path == "/learn/paths" and method == "GET":
        return httpx.Response(200, json=PATHS)
    if path == "/learn/paths" and method == "POST":
        return httpx.Response(201, json={"id": 11, **json.loads(req.content)})
    if path == "/learn/paths/javascript" and method == "GET":
        return httpx.Response(200, json={**PATHS[0], "concepts": CONCEPTS_JS})
    if path == "/learn/paths/custom-path" and method == "GET":
        return httpx.Response(200, json={**PATHS[1], "concepts": CONCEPTS_CUSTOM})
    if path == "/learn/paths/javascript/graph" and method == "GET":
        return httpx.Response(200, json=GRAPH_JS)
    if path == "/learn/graph" and method == "GET":
        return httpx.Response(200, json=GLOBAL_GRAPH)
    if path == "/learn/next" and method == "GET":
        return httpx.Response(200, json=FRONTIER)
    if path == "/learn/paths/9" and method == "PATCH":
        return httpx.Response(200, json={**PATHS[1], **json.loads(req.content)})
    if path == "/learn/paths/9" and method == "DELETE":
        return httpx.Response(204)
    if path == "/learn/paths/9/concepts" and method == "POST":
        return httpx.Response(201, json={"id": 12, **json.loads(req.content)})
    if path == "/learn/concepts/10" and method == "PATCH":
        return httpx.Response(200, json={**CONCEPTS_CUSTOM[0], **json.loads(req.content)})
    if path == "/learn/concepts/10" and method == "DELETE":
        return httpx.Response(204)
    if path == "/learn/concepts/3/requires" and method == "POST":
        return httpx.Response(200, json={"id": 3, "prerequisite_ids": [1]})
    if path == "/learn/concepts/2/open" and method == "POST":
        return httpx.Response(200, json={**CONCEPTS_JS[1], "note_path": "learn/javascript/functions.md"})
    if path == "/learn/concepts/2/items" and method == "PUT":
        return httpx.Response(200, json={**CONCEPTS_JS[1], "done_items": json.loads(req.content)["done"]})
    if path == "/learn/concepts/1/items" and method == "PUT":
        return httpx.Response(200, json={**CONCEPTS_JS[0], "done_items": json.loads(req.content)["done"]})
    if path == "/learn/concepts/2/master" and method == "POST":
        return httpx.Response(200, json={**CONCEPTS_JS[1], "state": "mastered"})
    if path == "/learn/concepts/2/reset" and method == "POST":
        return httpx.Response(200, json={**CONCEPTS_JS[1], "reset_count": 1})
    if path == "/learn/concepts/1/progress" and method == "DELETE":
        return httpx.Response(204)
    return httpx.Response(404, json={"detail": f"unmocked {method} {path}"})


@pytest.fixture
def learn_api(api):
    api.respond["fn"] = _handler
    return api


def test_learn_paths_bare_and_ls(invoke, learn_api):
    for args in (("learn", "paths"), ("learn", "paths", "ls"), ("learn", "paths", "list")):
        result = invoke(*args)
        assert result.exit_code == 0, combined(result)
        data = output_json(result)
        assert [p["slug"] for p in data] == ["javascript", "custom-path"]


def test_learn_show_and_graph(invoke, learn_api):
    detail = output_json(invoke("learn", "show", "javascript"))
    assert detail["slug"] == "javascript"
    assert [c["slug"] for c in detail["concepts"]] == ["variables", "functions", "closures"]

    assert output_json(invoke("learn", "graph")) == GLOBAL_GRAPH
    per_path = output_json(invoke("learn", "graph", "javascript"))
    assert per_path["edges"] == [{"source": 2, "target": 1}, {"source": 3, "target": 2}]


def test_learn_next(invoke, learn_api):
    data = output_json(invoke("learn", "next", "--limit", "5"))
    assert data[0]["slug"] == "functions"
    assert learn_api.records[-1].url.params["limit"] == "5"


def test_learn_tree_json_and_render(invoke, learn_api):
    assert output_json(invoke("learn", "tree", "javascript", "--json")) == GRAPH_JS

    rendered = invoke("learn", "tree", "javascript", "-o", "plain")
    assert rendered.exit_code == 0
    lines = rendered.output.strip().splitlines()
    assert len(lines) == 3
    assert "Variables (variables) [mastered]" in lines[0]
    assert "Functions (functions) [available]" in lines[1]
    assert "Closures (closures) [locked]" in lines[2]
    assert lines[1].startswith(("    ", "│   "))
    assert lines[2].startswith(("        ", "│   ", "    "))


def test_learn_open_by_slug_and_id(invoke, learn_api):
    result = invoke("learn", "open", "functions", "--path", "javascript")
    assert result.exit_code == 0, combined(result)
    assert output_json(result)["note_path"] == "learn/javascript/functions.md"
    post = learn_api.records[-1]
    assert post.method == "POST" and post.url.path == "/learn/concepts/2/open"

    learn_api.records.clear()
    result = invoke("learn", "open", "2")
    assert result.exit_code == 0, combined(result)
    # Numeric ids go straight to the endpoint — no resolution GETs.
    assert len(learn_api.records) == 1
    assert learn_api.records[0].url.path == "/learn/concepts/2/open"


def test_learn_items(invoke, learn_api):
    detail = output_json(invoke("learn", "items", "variables", "--path", "javascript"))
    assert detail["study_items"] == ["Declare with let", "Prefer const"]
    assert detail["done_items"] == [0, 1]
    assert detail["path_slug"] == "javascript"


def test_learn_check_toggle(invoke, learn_api):
    # functions: empty checklist state — index 0 gets added.
    result = invoke("learn", "check", "functions", "0", "--path", "javascript")
    assert result.exit_code == 0, combined(result)
    assert last_body(learn_api) == {"done": [0]}
    assert output_json(result)["done_items"] == [0]


def test_learn_check_toggle_off(invoke, learn_api):
    # variables: done_items [0, 1] — index 0 gets removed.
    result = invoke("learn", "check", "variables", "0", "--path", "javascript")
    assert result.exit_code == 0, combined(result)
    assert last_body(learn_api) == {"done": [1]}


def test_learn_check_out_of_range(invoke, learn_api):
    result = invoke("learn", "check", "functions", "9", "--path", "javascript")
    assert result.exit_code == 2
    assert "out of range" in combined(result)


def test_learn_done_reset_and_alias(invoke, learn_api):
    assert output_json(invoke("learn", "done", "functions", "--path", "javascript"))["state"] == "mastered"
    assert learn_api.records[-1].url.path == "/learn/concepts/2/master"
    # `master` is the hidden API-symmetric alias of `done`.
    assert invoke("learn", "master", "functions", "--path", "javascript").exit_code == 0
    assert output_json(invoke("learn", "reset", "functions", "--path", "javascript"))["reset_count"] == 1
    assert learn_api.records[-1].url.path == "/learn/concepts/2/reset"


def test_learn_forget_requires_yes(invoke, learn_api):
    assert invoke("learn", "forget", "variables", "--path", "javascript").exit_code == 2
    result = invoke("learn", "forget", "variables", "--path", "javascript", "--yes")
    assert result.exit_code == 0, combined(result)
    assert output_json(result)["status"] == "deleted"
    delete = learn_api.records[-1]
    assert delete.method == "DELETE" and delete.url.path == "/learn/concepts/1/progress"


def test_learn_ambiguous_slug(invoke, learn_api):
    result = invoke("learn", "open", "functions")
    assert result.exit_code == 2
    assert "--path" in combined(result)


def test_learn_concept_not_found(invoke, learn_api):
    assert invoke("learn", "open", "nope", "--path", "javascript").exit_code == 4


def test_learn_paths_create_edit_rm(invoke, learn_api):
    created = output_json(invoke("learn", "paths", "create", "--title", "Rust", "--domain", "programming"))
    assert created["title"] == "Rust"
    assert last_body(learn_api) == {"title": "Rust", "domain": "programming"}

    assert invoke("learn", "paths", "create").exit_code == 2

    edited = output_json(invoke("learn", "paths", "edit", "custom-path", "--title", "Renamed"))
    assert edited["title"] == "Renamed"
    patch = learn_api.records[-1]
    assert patch.method == "PATCH" and patch.url.path == "/learn/paths/9"

    assert invoke("learn", "paths", "edit", "custom-path").exit_code == 2
    assert invoke("learn", "paths", "rm", "custom-path").exit_code == 2
    result = invoke("learn", "paths", "rm", "custom-path", "--yes")
    assert result.exit_code == 0, combined(result)
    assert learn_api.records[-1].method == "DELETE" and learn_api.records[-1].url.path == "/learn/paths/9"


def test_learn_concepts_add_edit_rm(invoke, learn_api):
    created = output_json(
        invoke(
            "learn",
            "concepts",
            "add",
            "custom-path",
            "--title",
            "Traits",
            "--item",
            "Read the book",
            "--item",
            "Write an impl",
        )
    )
    assert created["title"] == "Traits"
    assert last_body(learn_api) == {"title": "Traits", "study_items": ["Read the book", "Write an impl"]}
    assert learn_api.records[-1].url.path == "/learn/paths/9/concepts"

    edited = output_json(
        invoke("learn", "concepts", "edit", "functions", "--path", "custom-path", "--title", "Functions 2")
    )
    assert edited["title"] == "Functions 2"
    patch = learn_api.records[-1]
    assert patch.method == "PATCH" and patch.url.path == "/learn/concepts/10"

    assert invoke("learn", "concepts", "rm", "functions", "--path", "custom-path").exit_code == 2
    result = invoke("learn", "concepts", "rm", "functions", "--path", "custom-path", "--yes")
    assert result.exit_code == 0, combined(result)
    assert learn_api.records[-1].method == "DELETE" and learn_api.records[-1].url.path == "/learn/concepts/10"


def test_learn_requires_add(invoke, learn_api):
    result = invoke("learn", "requires", "add", "closures", "variables", "--path", "javascript")
    assert result.exit_code == 0, combined(result)
    post = learn_api.records[-1]
    assert post.method == "POST" and post.url.path == "/learn/concepts/3/requires"
    assert last_body(learn_api) == {"prerequisite_id": 1}


def test_learn_in_commands_manifest(invoke):
    data = output_json(invoke("--commands-json"))
    commands = {c["command"] for c in data["commands"]}
    for expected in (
        "learn paths ls",
        "learn paths create",
        "learn paths edit",
        "learn paths rm",
        "learn show",
        "learn tree",
        "learn graph",
        "learn next",
        "learn open",
        "learn items",
        "learn check",
        "learn done",
        "learn reset",
        "learn forget",
        "learn concepts add",
        "learn concepts edit",
        "learn concepts rm",
        "learn requires add",
    ):
        assert expected in commands, f"missing {expected} from --commands-json"
