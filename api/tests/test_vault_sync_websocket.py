"""Tests for real-time vault sync broadcasting via WebSocket (#73).

Covers:
- Creating a note with source="obsidian" triggers a `vault_synced` broadcast.
- Updating a note from the vault triggers a `vault_synced` broadcast.
- Creating a note with a non-obsidian source does NOT trigger `vault_synced`.
- The ``GET /sync/status`` endpoint returns last_sync_time, pending_conflicts,
  and total_synced.
"""

import sys
import types
import unittest
from datetime import UTC, datetime
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

if "sqlite_vec" not in sys.modules:
    _stub = types.ModuleType("sqlite_vec")
    _stub.__dict__["load"] = lambda _conn: None
    sys.modules["sqlite_vec"] = _stub

import main as main_module
from config import settings
from database import Base, get_db
from main import app
from middleware.rate_limit import _default_limiter
from models.note import Note
from models.sync_state import SyncState
from services.auth_service import get_current_user

# Prevent lifespan migrations during tests.
main_module.init_db = lambda: None

# The vault worker authenticates with INTERNAL_API_TOKEN — X-From-Vault is a
# trust header honored only alongside that credential (#1332).
_WORKER_TOKEN = "test-internal-token"
_WORKER_HEADERS = {"Authorization": f"Bearer {_WORKER_TOKEN}", "X-From-Vault": "1"}


def _build_client(db_session):
    """Build a TestClient wired to an isolated DB session."""

    def override_get_db():
        yield db_session

    def override_get_current_user():
        return 1

    original_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user
    client = TestClient(app, client=("127.0.0.1", 50000))
    client._original_overrides = original_overrides
    return client


def _teardown_client(client):
    app.dependency_overrides.clear()
    app.dependency_overrides.update(client._original_overrides)


class VaultSyncBroadcastTestBase(unittest.TestCase):
    """Base class with in-memory SQLite + write_to_vault patched out."""

    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        with self.engine.begin() as conn:
            try:
                conn.execute(
                    text(
                        "CREATE TABLE IF NOT EXISTS tag_cooccurrences "
                        "(tag_a_id INTEGER, tag_b_id INTEGER, weight INTEGER, "
                        "updated_at DATETIME DEFAULT CURRENT_TIMESTAMP)"
                    )
                )
            except Exception:
                pass
        self.Session = sessionmaker(bind=self.engine)

        self._vault_patcher = patch("services.note_service.write_to_vault", return_value=False)
        self._vault_patcher.start()
        # Give the worker trust headers a credential to check against (#1332).
        self._prev_iat = settings.internal_api_token
        settings.internal_api_token = _WORKER_TOKEN
        # Disable rate limits for tests.
        _default_limiter.requests_per_minute = 10_000
        _default_limiter.auth_requests_per_minute = 10_000
        _default_limiter.strict_requests_per_minute = 10_000
        _default_limiter.login_max_failures = 10_000

    def tearDown(self) -> None:
        settings.internal_api_token = self._prev_iat
        self._vault_patcher.stop()
        self.engine.dispose()


class TestVaultSyncedBroadcast(VaultSyncBroadcastTestBase):
    """Creating/updating notes from Obsidian should broadcast vault_synced."""

    def test_create_obsidian_note_broadcasts_vault_synced(self) -> None:
        with self.Session() as db:
            client = _build_client(db)
            try:
                with (
                    patch("routers.websocket.broadcast_vault_synced") as mock_broadcast,
                    patch("routers.websocket.broadcast_note_created") as mock_note_created,
                ):
                    response = client.post(
                        "/notes/",
                        json={
                            "title": "Vault Note",
                            "content": "From Obsidian",
                            "tags": ["vault"],
                            "source": "obsidian",
                            "source_path": "/vault/note.md",
                        },
                        headers=_WORKER_HEADERS,
                    )
                    self.assertEqual(response.status_code, 201)
                    mock_broadcast.assert_called_once()
                    call_args = mock_broadcast.call_args
                    self.assertEqual(call_args.args[1], "Vault Note")
                    # vault_synced carries a payload superset of note_created
                    # and drives the same frontend refetch, so the generic
                    # frame is deduped away for vault-sourced notes (#1525).
                    mock_note_created.assert_not_called()
            finally:
                _teardown_client(client)

    def test_create_non_obsidian_note_does_not_broadcast_vault_synced(self) -> None:
        with self.Session() as db:
            client = _build_client(db)
            try:
                with (
                    patch("routers.websocket.broadcast_vault_synced") as mock_broadcast,
                    patch("routers.websocket.broadcast_note_created") as mock_note_created,
                ):
                    response = client.post(
                        "/notes/",
                        json={
                            "title": "Manual Note",
                            "content": "Typed by hand",
                            "tags": [],
                            "source": "joidy",
                        },
                    )
                    self.assertEqual(response.status_code, 201)
                    mock_broadcast.assert_not_called()
                    # Non-vault creates keep the generic note_created frame.
                    mock_note_created.assert_called_once()
            finally:
                _teardown_client(client)

    def test_update_obsidian_note_broadcasts_vault_synced(self) -> None:
        with self.Session() as db:
            client = _build_client(db)
            try:
                # Create an obsidian note first.
                create_res = client.post(
                    "/notes/",
                    json={
                        "title": "Original Vault",
                        "content": "v1",
                        "tags": [],
                        "source": "obsidian",
                        "source_path": "/vault/update.md",
                    },
                    headers=_WORKER_HEADERS,
                )
                note_id = create_res.json()["id"]

                with (
                    patch("routers.websocket.broadcast_vault_synced") as mock_broadcast,
                    patch("routers.websocket.broadcast_note_updated") as mock_note_updated,
                ):
                    update_res = client.put(
                        f"/notes/{note_id}",
                        json={
                            "title": "Updated Vault",
                            "content": "v2 with more text to trigger edit event",
                            "source": "obsidian",
                            "source_path": "/vault/update.md",
                        },
                        headers=_WORKER_HEADERS,
                    )
                    self.assertEqual(update_res.status_code, 200)
                    mock_broadcast.assert_called_once()
                    self.assertEqual(mock_broadcast.call_args.args[1], "Updated Vault")
                    # Same dedupe as create: vault_synced supersedes the
                    # generic note_updated frame on vault writes (#1525).
                    mock_note_updated.assert_not_called()
            finally:
                _teardown_client(client)

    def test_update_non_obsidian_note_broadcasts_note_updated(self) -> None:
        """Manual edits still emit note_updated and no vault_synced (#1525)."""
        with self.Session() as db:
            client = _build_client(db)
            try:
                create_res = client.post(
                    "/notes/",
                    json={
                        "title": "Manual Note",
                        "content": "v1",
                        "tags": [],
                        "source": "joidy",
                    },
                )
                note_id = create_res.json()["id"]

                with (
                    patch("routers.websocket.broadcast_note_updated") as mock_note_updated,
                    patch("routers.websocket.broadcast_vault_synced") as mock_vault,
                ):
                    update_res = client.put(
                        f"/notes/{note_id}",
                        json={"title": "Manual Note v2", "content": "v2 with different text"},
                    )
                    self.assertEqual(update_res.status_code, 200)
                    mock_note_updated.assert_called_once()
                    self.assertEqual(mock_note_updated.call_args.args[1], "Manual Note v2")
                    mock_vault.assert_not_called()
            finally:
                _teardown_client(client)


class TestVaultEchoSuppression(VaultSyncBroadcastTestBase):
    """Watcher echoes of Joidy's own writes must not broadcast (#2620).

    Every ``write_to_vault`` output round-trips through the watcher ~2s
    later as a ``from_vault`` PUT carrying the same file bytes. An
    identical payload is an echo: it must not broadcast ``vault_synced``
    and must not flip ``note.source`` to "obsidian".
    """

    def _create_joidy_vault_note(self, client, *, content: str = "milk\neggs\n\n# Tags: [[work]]") -> dict:
        """Create a Joidy-authored note backed by a vault file."""
        res = client.post(
            "/notes/",
            json={
                "title": "Joidy Note",
                "content": content,
                "tags": ["work"],
                "source": "joidy",
                "source_path": "/vault/echo-note.md",
            },
        )
        self.assertEqual(res.status_code, 201)
        note: dict = res.json()
        return note

    def test_watcher_echo_broadcasts_nothing_and_flips_nothing(self) -> None:
        with self.Session() as db:
            client = _build_client(db)
            try:
                created = self._create_joidy_vault_note(client)
                note_id = created["id"]

                with (
                    patch("routers.websocket.broadcast_vault_synced") as mock_vault,
                    patch("routers.websocket.broadcast_note_updated") as mock_updated,
                ):
                    # The watcher re-sends the file Joidy just wrote. Its
                    # derived fields legitimately differ from the stored
                    # note — the title falls back to the filename stem and
                    # the ``# Tags: [[work]]`` line is not a ``#tag`` — but
                    # identical content + source_path is still an echo, so
                    # none of it is applied and no frame fires.
                    res = client.put(
                        f"/notes/{note_id}",
                        json={
                            "title": "Echo Note",
                            "content": "milk\neggs\n\n# Tags: [[work]]",
                            "tags": [],
                            "source": "obsidian",
                            "source_path": "/vault/echo-note.md",
                        },
                        headers=_WORKER_HEADERS,
                    )
                    self.assertEqual(res.status_code, 200)
                    mock_vault.assert_not_called()
                    mock_updated.assert_not_called()

                note = db.get(Note, note_id)
                assert note is not None
                self.assertEqual(note.source, "joidy")
                self.assertEqual(note.title, "Joidy Note")
                self.assertEqual([nt.tag.name for nt in note.tags], ["work"])
            finally:
                _teardown_client(client)

    def test_watcher_echo_on_goal_marker_note(self) -> None:
        """Notes carrying ``# Objetivo:`` markers (sync_goals_from_note)
        get the same echo suppression (#2620 AC: objectives)."""
        with self.Session() as db:
            client = _build_client(db)
            try:
                created = self._create_joidy_vault_note(
                    client,
                    content="# Objetivo: Save money\n\nTrack expenses weekly.",
                )
                note_id = created["id"]

                with (
                    patch("routers.websocket.broadcast_vault_synced") as mock_vault,
                    patch("routers.websocket.broadcast_note_updated") as mock_updated,
                ):
                    res = client.put(
                        f"/notes/{note_id}",
                        json={
                            "title": "Joidy Note",
                            "content": "# Objetivo: Save money\n\nTrack expenses weekly.",
                            "tags": ["work"],
                            "source": "obsidian",
                            "source_path": "/vault/echo-note.md",
                        },
                        headers=_WORKER_HEADERS,
                    )
                    self.assertEqual(res.status_code, 200)
                    mock_vault.assert_not_called()
                    mock_updated.assert_not_called()

                note = db.get(Note, note_id)
                assert note is not None
                self.assertEqual(note.source, "joidy")
            finally:
                _teardown_client(client)

    def test_watcher_real_change_still_broadcasts(self) -> None:
        """A genuine external vault change broadcasts vault_synced (#2620)."""
        with self.Session() as db:
            client = _build_client(db)
            try:
                created = self._create_joidy_vault_note(client)
                note_id = created["id"]

                with (
                    patch("routers.websocket.broadcast_vault_synced") as mock_vault,
                    patch("routers.websocket.broadcast_note_updated") as mock_updated,
                ):
                    res = client.put(
                        f"/notes/{note_id}",
                        json={
                            "title": "Joidy Note",
                            "content": "milk\neggs\nbutter — added in Obsidian\n\n# Tags: [[work]]",
                            "tags": ["work"],
                            "source": "obsidian",
                            "source_path": "/vault/echo-note.md",
                        },
                        headers=_WORKER_HEADERS,
                    )
                    self.assertEqual(res.status_code, 200)
                    mock_vault.assert_called_once()
                    mock_updated.assert_not_called()

                # The content changed, but provenance did not: a vault write
                # can never re-provenance a Joidy-authored note, so later
                # Joidy edits still broadcast ``note_updated`` (#2620).
                note = db.get(Note, note_id)
                assert note is not None
                self.assertIn("butter", note.content)
                self.assertEqual(note.source, "joidy")
            finally:
                _teardown_client(client)

    def test_joidy_edit_after_echo_broadcasts_note_updated(self) -> None:
        """End-to-end regression: after a suppressed echo, a normal Joidy
        edit must emit ``note_updated`` — not ``vault_synced`` (#2620)."""
        with self.Session() as db:
            client = _build_client(db)
            try:
                created = self._create_joidy_vault_note(client)
                note_id = created["id"]

                # Watcher echo first — must be suppressed silently.
                client.put(
                    f"/notes/{note_id}",
                    json={
                        "title": "Echo Note",
                        "content": "milk\neggs\n\n# Tags: [[work]]",
                        "tags": [],
                        "source": "obsidian",
                        "source_path": "/vault/echo-note.md",
                    },
                    headers=_WORKER_HEADERS,
                )

                with (
                    patch("routers.websocket.broadcast_vault_synced") as mock_vault,
                    patch("routers.websocket.broadcast_note_updated") as mock_updated,
                ):
                    res = client.put(
                        f"/notes/{note_id}",
                        json={"content": "milk\neggs\nbutter\n\n# Tags: [[work]]"},
                    )
                    self.assertEqual(res.status_code, 200)
                    mock_updated.assert_called_once()
                    mock_vault.assert_not_called()
            finally:
                _teardown_client(client)

    def test_watcher_create_of_managed_file_broadcasts_nothing(self) -> None:
        """A ``joidy_managed`` file is Joidy-authored: its first watcher
        import creates the note without any broadcast (#2620)."""
        with self.Session() as db:
            client = _build_client(db)
            try:
                with (
                    patch("routers.websocket.broadcast_vault_synced") as mock_vault,
                    patch("routers.websocket.broadcast_note_created") as mock_created,
                ):
                    res = client.post(
                        "/notes/",
                        json={
                            "title": "1 my-goal",
                            "content": (
                                "---\ngoal_id: 7\njoidy_managed: true\nstate: ACTIVE\n"
                                "---\n# My Goal\n\nDescription here"
                            ),
                            "tags": [],
                            "source": "obsidian",
                            "source_path": "/vault/Objetivos/7_my-goal.md",
                        },
                        headers=_WORKER_HEADERS,
                    )
                    self.assertEqual(res.status_code, 201)
                    mock_vault.assert_not_called()
                    mock_created.assert_not_called()

                note = db.get(Note, res.json()["id"])
                assert note is not None
                self.assertEqual(note.source, "obsidian")
            finally:
                _teardown_client(client)

    def test_watcher_post_for_known_source_path_dedups_silently(self) -> None:
        """A watcher POST for an already-tracked file hits create_note's
        source_path dedup — returns the note, broadcasts nothing."""
        with self.Session() as db:
            client = _build_client(db)
            try:
                created = self._create_joidy_vault_note(client)
                note_id = created["id"]

                with (
                    patch("routers.websocket.broadcast_vault_synced") as mock_vault,
                    patch("routers.websocket.broadcast_note_created") as mock_created,
                ):
                    res = client.post(
                        "/notes/",
                        json={
                            "title": "Echo Note",
                            "content": "milk\neggs\n\n# Tags: [[work]]",
                            "tags": [],
                            "source": "obsidian",
                            "source_path": "/vault/echo-note.md",
                        },
                        headers=_WORKER_HEADERS,
                    )
                    self.assertEqual(res.status_code, 201)
                    self.assertEqual(res.json()["id"], note_id)
                    mock_vault.assert_not_called()
                    mock_created.assert_not_called()
            finally:
                _teardown_client(client)


class TestSyncStatusEndpoint(VaultSyncBroadcastTestBase):
    """GET /sync/status returns last_sync_time, pending_conflicts, total_synced."""

    def test_status_empty_database(self) -> None:
        with self.Session() as db:
            client = _build_client(db)
            try:
                response = client.get("/sync/status")
                self.assertEqual(response.status_code, 200)
                data = response.json()
                self.assertIsNone(data["last_sync_time"])
                self.assertEqual(data["pending_conflicts"], 0)
                self.assertEqual(data["total_synced"], 0)
                self.assertIsNotNone(data["server_time"])
            finally:
                _teardown_client(client)

    def test_status_counts_obsidian_notes(self) -> None:
        with self.Session() as db:
            db.add(Note(title="A", content="c", source="obsidian", source_path="/v/a.md"))
            db.add(Note(title="B", content="c", source="obsidian", source_path="/v/b.md"))
            db.add(Note(title="C", content="c", source="joidy"))
            db.commit()

            client = _build_client(db)
            try:
                response = client.get("/sync/status")
                self.assertEqual(response.status_code, 200)
                data = response.json()
                self.assertEqual(data["total_synced"], 2)
            finally:
                _teardown_client(client)

    def test_status_reports_pending_conflicts(self) -> None:
        with self.Session() as db:
            note = Note(title="Conflicted", content="c", source="obsidian", source_path="/v/c.md")
            db.add(note)
            db.flush()
            db.add(
                SyncState(
                    note_id=note.id,
                    conflict=True,
                    local_mtime=datetime(2024, 1, 1, tzinfo=UTC),
                    remote_mtime=datetime(2024, 1, 2, tzinfo=UTC),
                )
            )
            db.commit()

            client = _build_client(db)
            try:
                response = client.get("/sync/status")
                self.assertEqual(response.status_code, 200)
                data = response.json()
                self.assertEqual(data["pending_conflicts"], 1)
            finally:
                _teardown_client(client)

    def test_status_reports_last_sync_time(self) -> None:
        with self.Session() as db:
            note = Note(title="Synced", content="c", source="obsidian", source_path="/v/s.md")
            db.add(note)
            db.flush()
            sync_time = datetime(2024, 6, 15, 12, 0, 0, tzinfo=UTC)
            db.add(SyncState(note_id=note.id, conflict=False, last_synced_at=sync_time))
            db.commit()

            client = _build_client(db)
            try:
                response = client.get("/sync/status")
                self.assertEqual(response.status_code, 200)
                data = response.json()
                self.assertIsNotNone(data["last_sync_time"])
                self.assertIn("2024-06-15", data["last_sync_time"])
            finally:
                _teardown_client(client)


class TestWebSocketBroadcastFunctions(unittest.TestCase):
    """The broadcast_* helper functions schedule tasks on the running loop."""

    def test_broadcast_vault_synced_no_running_loop_is_noop(self) -> None:
        # Outside an event loop, broadcast_vault_synced should not raise.
        from routers.websocket import broadcast_vault_synced

        broadcast_vault_synced(1, "Test", "/vault/test.md")  # should not raise

    def test_broadcast_vault_sync_started_no_running_loop_is_noop(self) -> None:
        from routers.websocket import broadcast_vault_sync_started

        broadcast_vault_sync_started()  # should not raise

    def test_broadcast_vault_sync_complete_no_running_loop_is_noop(self) -> None:
        from routers.websocket import broadcast_vault_sync_complete

        broadcast_vault_sync_complete(5)  # should not raise


if __name__ == "__main__":
    unittest.main()
