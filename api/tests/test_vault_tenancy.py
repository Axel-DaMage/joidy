"""Per-user vault roots (#2595).

Covers the tenancy layout ``{mount}/.users/{user_id}``: the bootstrap owner
(user_id 1) keeps the mount root untouched while every other user is
confined to their own subdirectory — in ``normalize_source_path`` /
``resolve_confined_source_path`` / ``open_confined_vault_file``, in the
``system_config`` key namespacing, in the worker→API ``X-User-Id``
attribution, and end-to-end through the notes and config routers.
"""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

import pytest
from database import get_db
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient
from main import app
from models.user import User, UserRole
from repositories import scoped_config_key
from services import vault_paths as vp
from services.auth_service import (
    INTERNAL_USER_ID_HEADER,
    get_current_user,
    get_current_user_or_internal,
)
from sqlalchemy.orm import Session
from starlette.requests import Request


@contextmanager
def as_user(db_session: Session, user_id: int) -> Iterator[TestClient]:
    """Yield a TestClient authenticated as ``user_id`` (same pattern as
    test_notes_tenancy.as_user)."""

    def override_db():
        yield db_session

    def override_user():
        return user_id

    original = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    app.dependency_overrides[get_current_user_or_internal] = override_user
    try:
        with TestClient(app, client=("127.0.0.1", 50000)) as other:
            yield other
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original)


@contextmanager
def internal_client(db_session: Session) -> Iterator[TestClient]:
    """Yield a TestClient that exercises the REAL
    ``get_current_user_or_internal`` dependency — so the ``X-User-Id``
    tenancy header is actually honored alongside the service token."""

    def override_db():
        yield db_session

    original = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides.pop(get_current_user_or_internal, None)
    try:
        with TestClient(app, client=("127.0.0.1", 50000)) as c:
            yield c
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original)


def _request(headers: list[tuple[bytes, bytes]] | None = None) -> Request:
    return Request({"type": "http", "method": "GET", "path": "/", "headers": headers or []})


class TestTenancyMapping:
    def test_user_vault_subdir(self):
        assert vp.user_vault_subdir(1) is None
        assert vp.user_vault_subdir(None) is None
        assert vp.user_vault_subdir(0) is None
        assert vp.user_vault_subdir(2) == ".users/2"
        assert vp.user_vault_subdir("bad") is None

    def test_vault_id_round_trip(self):
        assert vp.vault_id_for_user(1) == "default"
        assert vp.vault_id_for_user(None) == "default"
        assert vp.vault_id_for_user(7) == "user:7"
        assert vp.user_id_for_vault_id("default") == 1
        assert vp.user_id_for_vault_id("user:7") == 7
        assert vp.user_id_for_vault_id("weird") == 1
        assert vp.user_id_for_vault_id(None) == 1

    def test_effective_vault_path(self):
        base = vp.get_effective_vault_path(1)
        assert base == vp.get_effective_vault_path()
        assert vp.get_effective_vault_path(2) == f"{base}/.users/2"

    def test_scoped_config_key(self):
        assert scoped_config_key("vault_inbox_folder", 1) == "vault_inbox_folder"
        assert scoped_config_key("vault_inbox_folder", None) == "vault_inbox_folder"
        assert scoped_config_key("vault_inbox_folder", 2) == "user:2:vault_inbox_folder"


class TestConfinementIsolation:
    def test_user2_accepts_only_own_root(self):
        root = Path(vp.get_effective_vault_path(2))
        inside = vp.resolve_confined_source_path(str(root / "a.md"), user_id=2)
        assert inside is not None
        assert inside == os.path.realpath(str(root / "a.md"))

    def test_user2_rejected_from_bootstrap_root(self):
        mount = vp.get_effective_vault_path(1)
        assert vp.resolve_confined_source_path(f"{mount}/a.md", user_id=2) is None

    def test_user2_rejected_from_sibling_root(self):
        mount = vp.get_effective_vault_path(1)
        assert vp.resolve_confined_source_path(f"{mount}/.users/3/a.md", user_id=2) is None

    def test_user2_rejects_hidden_inner_segments(self):
        root = vp.get_effective_vault_path(2)
        assert vp.resolve_confined_source_path(f"{root}/.trash/b.md", user_id=2) is None

    def test_bootstrap_never_reaches_users_container(self):
        """The ``.users`` segment is hidden to the bootstrap confinement —
        user 1's tooling can never touch a sibling's vault files."""
        mount = vp.get_effective_vault_path(1)
        assert vp.resolve_confined_source_path(f"{mount}/.users/2/a.md", user_id=1) is None

    def test_symlinked_users_container_fails_closed(self, tmp_path):
        mount = Path(vp.get_effective_vault_path(1))
        outside = tmp_path / "outside-root"
        outside.mkdir()
        link = mount / ".users"
        if link.exists() or link.is_symlink():
            pytest.skip("test vault already has a .users container")
        link.symlink_to(outside, target_is_directory=True)
        try:
            assert vp.resolve_confined_source_path(f"{mount}/.users/2/a.md", user_id=2) is None
        finally:
            link.unlink()

    def test_normalize_anchors_under_user_root(self):
        eff2 = vp.get_effective_vault_path(2)
        assert vp.normalize_source_path(f"{eff2}/notes/x.md", user_id=2) == f"{eff2}/notes/x.md"
        # Relative paths anchor under the user's root.
        assert vp.normalize_source_path("notes/x.md", user_id=2) == f"{eff2}/notes/x.md"
        # A bootstrap-root absolute path stays foreign (confinement refuses it).
        mount = vp.get_effective_vault_path(1)
        assert vp.normalize_source_path(f"{mount}/x.md", user_id=2) == f"{mount}/x.md"

    def test_open_confined_write_materializes_user_root(self):
        root = Path(vp.get_effective_vault_path(2))
        resolved = vp.resolve_confined_source_path(str(root / "diary" / "x.md"), user_id=2)
        assert resolved is not None
        with vp.open_confined_vault_file(resolved, "w", create_parents=True, user_id=2) as f:
            f.write("hello")
        assert (root / "diary" / "x.md").read_text(encoding="utf-8") == "hello"


class TestInternalUserIdHeader:
    def _token(self, persisted_env) -> str:
        persisted_env.write_text("INTERNAL_API_TOKEN=test-internal-token\n")
        return "test-internal-token"

    def test_header_selects_tenancy(self, persisted_env):
        cred = HTTPAuthorizationCredentials(scheme="Bearer", credentials=self._token(persisted_env))
        req = _request([(INTERNAL_USER_ID_HEADER.lower().encode(), b"2")])
        assert get_current_user_or_internal(req, cred) == 2

    def test_absent_header_is_bootstrap(self, persisted_env):
        cred = HTTPAuthorizationCredentials(scheme="Bearer", credentials=self._token(persisted_env))
        assert get_current_user_or_internal(_request(), cred) == 1

    @pytest.mark.parametrize("value", [b"0", b"-1", b"abc", b""])
    def test_malformed_header_fails_closed(self, persisted_env, value):
        from services.auth_service import AuthenticationError

        cred = HTTPAuthorizationCredentials(scheme="Bearer", credentials=self._token(persisted_env))
        req = _request([(INTERNAL_USER_ID_HEADER.lower().encode(), value)])
        with pytest.raises(AuthenticationError):
            get_current_user_or_internal(req, cred)

    def test_header_ignored_without_internal_token(self, persisted_env):
        """X-User-Id only counts alongside a valid service token — a user JWT
        ``sub`` always wins (or the request simply isn't internal)."""
        cred = HTTPAuthorizationCredentials(scheme="Bearer", credentials="not-the-internal-token")
        req = _request([(INTERNAL_USER_ID_HEADER.lower().encode(), b"2")])
        # Falls through to JWT validation of "not-the-internal-token" → 401.
        from services.auth_service import AuthenticationError

        with pytest.raises(AuthenticationError):
            get_current_user_or_internal(req, cred)


class TestEndToEndTenancy:
    def _create_at(self, client: TestClient, source_path: str) -> dict[str, Any]:
        res = client.post(
            "/notes/",
            json={"title": "Vault Note", "content": "body", "tags": [], "source_path": source_path},
        )
        assert res.status_code == 201, res.text
        return cast("dict[str, Any]", res.json())

    def test_user2_writes_inside_users_root(self, client: TestClient, db_session: Session):
        from models.note import Note

        with as_user(db_session, 2) as other:
            note = self._create_at(other, "/vault/.users/2/notes/theirs.md")

        assert note["source_path"] == "/vault/.users/2/notes/theirs.md"
        note_row = db_session.get(Note, note["id"])
        assert note_row is not None and note_row.user_id == 2
        written = Path(vp.get_effective_vault_path(2)) / "notes" / "theirs.md"
        assert written.read_text(encoding="utf-8") == "body"

    def test_user2_cannot_write_into_bootstrap_root(self, db_session: Session):
        with as_user(db_session, 2) as other:
            res = other.post(
                "/notes/",
                json={
                    "title": "Escape",
                    "content": "x",
                    "tags": [],
                    "source_path": "/vault/notes/mine.md",
                },
            )
        assert res.status_code == 400

    def test_user2_cannot_write_into_sibling_root(self, db_session: Session):
        with as_user(db_session, 2) as other:
            res = other.post(
                "/notes/",
                json={
                    "title": "Escape",
                    "content": "x",
                    "tags": [],
                    "source_path": "/vault/.users/3/notes/mine.md",
                },
            )
        assert res.status_code == 400

    def test_bootstrap_cannot_address_users_container(self, client: TestClient):
        res = client.post(
            "/notes/",
            json={
                "title": "Escape",
                "content": "x",
                "tags": [],
                "source_path": "/vault/.users/2/notes/mine.md",
            },
        )
        assert res.status_code == 400

    def test_worker_import_attributes_user(self, db_session: Session, worker_headers):
        """A watcher import for ``.users/2/...`` must land on user 2 — the
        ``X-User-Id`` header is what carries the tenancy (#2595)."""
        with internal_client(db_session) as c:
            res = c.post(
                "/notes/",
                headers={**worker_headers, INTERNAL_USER_ID_HEADER: "2", "X-From-Vault": "1"},
                json={
                    "title": "Watcher Note",
                    "content": "from disk",
                    "tags": [],
                    "source_path": "/vault/.users/2/notes/w.md",
                },
            )
        assert res.status_code == 201, res.text
        from models.note import Note

        note_row = db_session.get(Note, res.json()["id"])
        assert note_row is not None and note_row.user_id == 2

    def test_worker_bad_user_id_fails_closed(self, db_session: Session, worker_headers):
        with internal_client(db_session) as c:
            res = c.post(
                "/notes/",
                headers={**worker_headers, INTERNAL_USER_ID_HEADER: "bogus"},
                json={"title": "X", "content": "", "tags": []},
            )
        assert res.status_code == 401


class TestPerUserConfig:
    def test_get_config_reports_users_root(self, db_session: Session, persisted_env):
        persisted_env.write_text("JOIDY_VAULT_PATH=/home/me/Vault\n")
        with as_user(db_session, 2) as other:
            data = other.get("/config").json()
        assert data["vault_path"] == "/home/me/Vault/.users/2"

    def test_per_user_inbox_folder(self, client: TestClient, db_session: Session):
        with as_user(db_session, 2) as other:
            res = other.post("/config", json={"vault_inbox_folder": "Bandeja2"})
            assert res.status_code == 200, res.text
            assert other.get("/config").json()["vault_inbox_folder"] == "Bandeja2"
        # The bootstrap owner's setting is untouched (bare key).
        assert client.get("/config").json()["vault_inbox_folder"] != "Bandeja2"

    def test_global_env_key_rejected_for_plain_member(self, db_session: Session):
        """A non-admin member must not touch deployment-global .env keys."""
        with as_user(db_session, 2) as other:
            res = other.post("/config", json={"vault_path": "/somewhere/else"})
        assert res.status_code == 403

    def test_global_env_key_allowed_for_admin_member(self, db_session: Session):
        db_session.add(User(id=2, username="u2", password_hash="x", role=UserRole.ADMIN))
        db_session.flush()
        with as_user(db_session, 2) as other:
            res = other.post("/config", json={"llm_model": "test-model"})
        assert res.status_code == 200, res.text


class TestProvisionPerUser:
    def test_provision_seeds_user_root(self, db_session: Session):
        from services.vault_provision import provision_vault

        result = provision_vault(db_session, 2)
        assert result["status"] == "provisioned"
        root = Path(vp.get_effective_vault_path(2))
        assert (root / "README.md").exists()
        assert (root / ".gitignore").exists()

    def test_seed_gitignore_tenancy_line_only_for_bootstrap(self):
        from services.vault_provision import seed_gitignore

        assert ".users/" in seed_gitignore(1)
        assert ".users/" not in seed_gitignore(2)

    def test_provision_is_idempotent(self, db_session: Session):
        from services.vault_provision import provision_vault

        provision_vault(db_session, 2)
        second = provision_vault(db_session, 2)
        assert second["status"] == "existing"
        assert second["provisioned"] is False
