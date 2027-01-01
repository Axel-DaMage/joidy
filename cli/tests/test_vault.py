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


def test_vault_provision(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(
        200, json={"status": "provisioned", "provisioned": True, "vault": "/vault", "seeded": ["0 - Inbox"]}
    )
    result = invoke("vault", "provision")
    assert result.exit_code == 0, combined(result)
    req = api.records[-1]
    assert req.method == "POST"
    assert req.url.path == "/vault/provision"
    assert output_json(result)["status"] == "provisioned"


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


GITIGNORE_RESP = {"content": ".obsidian/\n*.tmp\n", "exists": True}


def test_vault_gitignore_get(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json=GITIGNORE_RESP)
    result = invoke("vault", "gitignore", "get")
    assert result.exit_code == 0, combined(result)
    req = api.records[-1]
    assert req.method == "GET"
    assert req.url.path == "/vault/git/gitignore"
    assert output_json(result)["content"] == ".obsidian/\n*.tmp\n"


def test_vault_gitignore_set_from_stdin(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json=GITIGNORE_RESP)
    result = invoke("vault", "gitignore", "set", "--content", "-", stdin=".obsidian/\n*.tmp\n")
    assert result.exit_code == 0, combined(result)
    req = api.records[-1]
    assert req.method == "PUT"
    assert req.url.path == "/vault/git/gitignore"
    assert last_body(api) == {"content": ".obsidian/\n*.tmp\n"}


def test_vault_gitignore_set_requires_content(invoke):
    result = invoke("vault", "gitignore", "set", stdin="")
    assert result.exit_code == 2


def test_vault_init_repo(invoke, api):
    resp_payload = {
        "ok": True,
        "partial": False,
        "repoUrl": "https://github.com/alice/my-vault",
        "branch": "main",
        "commitSha": "deadbeef",
        "pushed": True,
    }
    api.respond["fn"] = lambda req: httpx.Response(200, json=resp_payload)
    result = invoke("vault", "init-repo", "--name", "my-vault", "--description", "My notes")
    assert result.exit_code == 0, combined(result)
    req = api.records[-1]
    assert req.method == "POST"
    assert req.url.path == "/integrations/github/vault/init-repo"
    body = last_body(api)
    assert body == {
        "name": "my-vault",
        "description": "My notes",
        "private": True,
        "branch": "main",
        "commit_message": "Initial commit from Joidy",
        "auto_push": True,
    }
    assert output_json(result)["repoUrl"] == "https://github.com/alice/my-vault"


def test_vault_init_repo_org_and_no_auto_push(invoke, api):
    resp_payload = {
        "ok": True,
        "partial": False,
        "repoUrl": "https://github.com/acme/team-vault",
        "branch": "notes",
        "commitSha": "1234567",
        "pushed": False,
    }
    api.respond["fn"] = lambda req: httpx.Response(200, json=resp_payload)
    result = invoke(
        "vault",
        "init-repo",
        "--name",
        "team-vault",
        "--org",
        "acme",
        "--public",
        "--branch",
        "notes",
        "--commit-message",
        "Bootstrap",
        "--no-auto-push",
    )
    assert result.exit_code == 0, combined(result)
    body = last_body(api)
    assert body["org"] == "acme"
    assert body["private"] is False
    assert body["branch"] == "notes"
    assert body["commit_message"] == "Bootstrap"
    assert body["auto_push"] is False


def test_vault_init_repo_requires_name_non_tty(invoke):
    result = invoke("vault", "init-repo", stdin="")
    assert result.exit_code == 2


# ─── vault doctor (#2496) ────────────────────────────────────────────────────

DOCTOR_RESP = {
    "status": "ok",
    "vault_path": "/vault",
    "folders": [
        {
            "name": "inbox",
            "setting": "system_config:vault_inbox_folder",
            "configured": None,
            "resolved": "0 - Inbox",
            "valid": True,
            "exists": True,
        }
    ],
    "files": {
        "markdown_total": 3,
        "watcher_importable": 2,
        "skipped_hidden": 0,
        "skipped_symlink": 0,
        "skipped_non_regular": 0,
        "skipped_oversized": 0,
        "skipped_generated": 1,
        "managed": 1,
        "unreadable": 0,
    },
    "issues": [],
    "issue_count": 0,
    "issues_truncated": False,
}


def test_vault_doctor_ok(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json=DOCTOR_RESP)
    result = invoke("vault", "doctor", "--json")
    assert result.exit_code == 0, combined(result)
    req = api.records[-1]
    assert req.method == "GET"
    assert req.url.path == "/vault/doctor"
    assert output_json(result)["files"]["watcher_importable"] == 2


def test_vault_doctor_warn_exits_nonzero_but_emits(invoke, api):
    warn_resp = {
        **DOCTOR_RESP,
        "status": "warn",
        "issues": [{"severity": "warn", "code": "unmarked_managed_sections", "path": "stray.md", "detail": "x"}],
        "issue_count": 1,
    }
    api.respond["fn"] = lambda req: httpx.Response(200, json=warn_resp)
    result = invoke("vault", "doctor", "--json")
    assert result.exit_code == 1
    # The report is still emitted for agents/scripts to inspect.
    assert output_json(result)["issues"][0]["code"] == "unmarked_managed_sections"


def test_vault_doctor_no_vault_exits_nonzero(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={**DOCTOR_RESP, "status": "no_vault"})
    result = invoke("vault", "doctor")
    assert result.exit_code == 1


def test_vault_doctor_error_propagates(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(503, json={"detail": "Vault not ready"})
    result = invoke("vault", "doctor")
    assert result.exit_code != 0


TEMPLATES_RESP = {
    "folder": "Templates",
    "templates": [
        {"name": "daily", "content": "# {{date}}\n"},
        {"name": "meeting", "content": "# Meeting {{title}}\n"},
    ],
}


def test_vault_templates(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json=TEMPLATES_RESP)
    result = invoke("vault", "templates")
    assert result.exit_code == 0, combined(result)
    req = api.records[-1]
    assert req.method == "GET"
    assert req.url.path == "/vault/templates"
    out = output_json(result)
    assert out["folder"] == "Templates"
    assert [t["name"] for t in out["templates"]] == ["daily", "meeting"]


def test_vault_templates_error_propagates(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(401, json={"detail": "unauthorized"})
    result = invoke("vault", "templates")
    assert result.exit_code != 0
