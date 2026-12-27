"""joidy vault link/unlink/status/pull/push/commit (#768)."""

import httpx

from tests.conftest import combined, last_body, output_json

LINK_RESP = {"ok": True, "detail": "linked", "lastSync": {"branch": "main"}}
STATUS_RESP = {
    "ok": True,
    "linked": True,
    "repo_url": "https://github.com/o/vault.git",
    "detail": "",
    "lastSync": {"branch": "main", "ahead": 2, "behind": 0, "dirty": False, "conflict_state": None},
}


def test_vault_link(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(201, json=LINK_RESP)
    result = invoke("vault", "link", "--repo-url", "https://github.com/o/vault.git", "--branch", "main")
    assert result.exit_code == 0, combined(result)
    req = api.records[-1]
    assert req.method == "POST"
    assert req.url.path == "/vault/git/link"
    body = last_body(api)
    assert body["repo_url"] == "https://github.com/o/vault.git"
    assert body["branch"] == "main"
    assert body["vault_id"] == "default"
    assert output_json(result)["ok"] is True


def test_vault_link_requires_repo_url_non_tty(invoke):
    result = invoke("vault", "link", stdin="")
    assert result.exit_code == 2


def test_vault_unlink_confirmed(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"ok": True, "detail": "unlinked", "lastSync": None})
    result = invoke("vault", "unlink", "--yes")
    assert result.exit_code == 0
    req = api.records[-1]
    assert req.method == "DELETE"
    assert req.url.path == "/vault/git/link"


def test_vault_status(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json=STATUS_RESP)
    result = invoke("vault", "status")
    assert result.exit_code == 0
    assert api.records[-1].url.path == "/vault/git/status"
    assert output_json(result)["lastSync"]["ahead"] == 2


def test_vault_pull(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"ok": True, "detail": "pulled", "lastSync": {}})
    result = invoke("vault", "pull")
    assert result.exit_code == 0
    assert api.records[-1].url.path == "/vault/git/pull"


def test_vault_push(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"ok": True, "detail": "pushed", "lastSync": {}})
    result = invoke("vault", "push")
    assert result.exit_code == 0
    assert api.records[-1].url.path == "/vault/git/push"


def test_vault_commit_with_message(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"ok": True, "detail": "committed", "lastSync": {}})
    result = invoke("vault", "commit", "--message", "manual snapshot")
    assert result.exit_code == 0
    assert api.records[-1].url.path == "/vault/git/commit"
    assert last_body(api) == {"message": "manual snapshot"}


def test_vault_op_error_propagates(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(503, json={"detail": "worker unreachable"})
    result = invoke("vault", "pull")
    assert result.exit_code != 0


CONDITIONS_RESP = {
    "autoCommit": {"enabled": True, "intervalMin": 15, "onChanges": 5, "onSave": False, "onIdleSec": None},
    "autoPush": {"enabled": True, "intervalMin": 60, "onCommit": False, "onCommits": None},
    "autoPull": {"enabled": True, "intervalMin": None, "onStartup": True, "beforePush": True},
    "commitMessage": "vault sync: {{date}}",
    "ignoreObsidianGitConfig": False,
}


def test_vault_conditions_get(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json=CONDITIONS_RESP)
    result = invoke("vault", "conditions", "get")
    assert result.exit_code == 0, combined(result)
    req = api.records[-1]
    assert req.method == "GET"
    assert req.url.path == "/vault/git/conditions"
    assert output_json(result)["autoCommit"]["intervalMin"] == 15


def test_vault_conditions_set(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json=CONDITIONS_RESP)
    result = invoke(
        "vault",
        "conditions",
        "set",
        "--commit-interval-min",
        "10",
        "--commit-on-changes",
        "3",
        "--no-auto-push",
        "--commit-message",
        "backup: {{date}}",
        "--ignore-obsidian-git",
    )
    assert result.exit_code == 0, combined(result)
    req = api.records[-1]
    assert req.method == "PUT"
    assert req.url.path == "/vault/git/conditions"
    body = last_body(api)
    assert body == {
        "autoCommit": {"intervalMin": 10, "onChanges": 3},
        "autoPush": {"enabled": False},
        "commitMessage": "backup: {{date}}",
        "ignoreObsidianGitConfig": True,
    }


def test_vault_conditions_set_requires_option(invoke):
    result = invoke("vault", "conditions", "set")
    assert result.exit_code == 2


def test_vault_conditions_reset(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json=CONDITIONS_RESP)
    result = invoke("vault", "conditions", "reset", "--yes")
    assert result.exit_code == 0, combined(result)
    req = api.records[-1]
    assert req.method == "POST"
    assert req.url.path == "/vault/git/conditions/reset"
