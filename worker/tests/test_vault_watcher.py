"""Integration tests for vault watcher sync logic."""

import asyncio
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

# Make worker sources importable from repo root during CI.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from watchers import vault_watcher
from watchers.vault_watcher import (
    PersistentEventLog,
    _extract_tags_from_content,
    _Fingerprint,
    _fingerprint,
    _is_generated_file,
    _is_safe_vault_file,
    _parse_frontmatter,
    delete_note_by_path,
    import_or_update_note,
)
from watchfiles import Change


class FakeResponse:
    def __init__(self, status_code, json_data=None, raise_error=False):
        self.status_code = status_code
        self._json = json_data or {}
        self.raise_error = raise_error

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.raise_error:
            raise Exception("HTTP error")


class TestVaultParsing(unittest.TestCase):
    def test_parse_frontmatter_and_body(self):
        content = "---\ntitle: My Note\ntags: [work, idea]\n---\n\n#body\n"
        fm, body = _parse_frontmatter(content)
        assert fm["title"] == "My Note"
        assert fm["tags"] == "[work, idea]"
        assert body == "#body"

    def test_parse_frontmatter_missing(self):
        content = "#just body\n"
        fm, body = _parse_frontmatter(content)
        assert fm == {}
        assert body == content

    def test_extract_tags(self):
        content = "---\ntags: [work, idea]\n---\nReunion #meeting con el equipo"
        fm, body = _parse_frontmatter(content)
        tags = _extract_tags_from_content(content, fm)
        assert "work" in tags
        assert "idea" in tags
        assert "meeting" in tags

    def test_is_generated_file(self):
        assert _is_generated_file({"joidy_generated": "true"})
        assert not _is_generated_file({"joidy_managed": "true"})
        assert not _is_generated_file({})

    def test_fingerprint_stable_and_distinct(self):
        assert _fingerprint("abc") == _fingerprint("abc")
        assert _fingerprint("abc") != _fingerprint("abd")


class TestVaultFileSafety(unittest.TestCase):
    """Reject symlinks, vault escapes and non-regular files before any
    read_text() call — a ``vault/leak.md -> /app/.env`` link would otherwise
    exfiltrate secrets into a note readable via the API (#1293)."""

    def test_regular_file_inside_vault_accepted(self):
        with tempfile.TemporaryDirectory() as vault:
            md = Path(vault) / "note.md"
            md.write_text("content", encoding="utf-8")
            with patch.object(vault_watcher.settings, "vault_path", vault):
                assert _is_safe_vault_file(md)

    def test_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as vault, tempfile.TemporaryDirectory() as outside:
            secret = Path(outside) / ".env"
            secret.write_text("SECRET_KEY=x", encoding="utf-8")
            link = Path(vault) / "leak.md"
            link.symlink_to(secret)
            with patch.object(vault_watcher.settings, "vault_path", vault):
                assert not _is_safe_vault_file(link)

    def test_symlink_inside_vault_also_rejected(self):
        """Symlinks are skipped unconditionally — even one pointing at a
        legit vault file is not a regular vault file itself."""
        with tempfile.TemporaryDirectory() as vault:
            real = Path(vault) / "real.md"
            real.write_text("real", encoding="utf-8")
            link = Path(vault) / "alias.md"
            link.symlink_to(real)
            with patch.object(vault_watcher.settings, "vault_path", vault):
                assert not _is_safe_vault_file(link)

    def test_symlinked_parent_escape_rejected(self):
        """A file reached through a symlinked directory inside the vault
        resolves outside the vault root and must be skipped, even though the
        path itself is not a symlink."""
        with tempfile.TemporaryDirectory() as vault, tempfile.TemporaryDirectory() as outside:
            secret = Path(outside) / "escaped.md"
            secret.write_text("SECRET", encoding="utf-8")
            (Path(vault) / "linkdir").symlink_to(outside, target_is_directory=True)
            with patch.object(vault_watcher.settings, "vault_path", vault):
                assert not _is_safe_vault_file(Path(vault) / "linkdir" / "escaped.md")

    def test_non_regular_file_rejected(self):
        """FIFOs, sockets and devices must never be read as notes (#1293)."""
        with tempfile.TemporaryDirectory() as vault:
            fifo = Path(vault) / "pipe.md"
            os.mkfifo(fifo)
            with patch.object(vault_watcher.settings, "vault_path", vault):
                assert not _is_safe_vault_file(fifo)


class TestPersistentEventLog(unittest.TestCase):
    def test_add_remove_and_pending_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = PersistentEventLog(Path(tmp) / "events.db")
            log.add("/vault/a.md", Change.added)
            log.add("/vault/b.md", Change.deleted)
            pending = log.pending()
            paths = {p for p, _ in pending}
            assert paths == {"/vault/a.md", "/vault/b.md"}

            log.remove("/vault/a.md")
            pending = log.pending()
            assert len(pending) == 1
            assert pending[0][0] == "/vault/b.md"
            assert pending[0][1] == Change.deleted
            log.close()

    def test_reopen_recovers_pending_events(self):
        """Crash recovery: events persisted before a crash are replayed (#371)."""
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "events.db"
            log = PersistentEventLog(log_path)
            log.add("/vault/unsynced.md", Change.modified)
            log.close()
            # Simulate a crash by opening a fresh instance against the same file.
            log2 = PersistentEventLog(log_path)
            pending = log2.pending()
            assert len(pending) == 1
            assert pending[0] == ("/vault/unsynced.md", Change.modified)
            log2.close()

    def test_fingerprints_survive_reopen(self):
        """Rename fingerprints persist across restarts (#1302), including the
        recorded file size used to gate rename candidates (#1537)."""
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "events.db"
            log = PersistentEventLog(log_path)
            log.set_fingerprint("/vault/a.md", "deadbeef", 1234)
            log.close()

            log2 = PersistentEventLog(log_path)
            assert log2.fingerprints() == {"/vault/a.md": _Fingerprint("deadbeef", 1234)}
            log2.remove_fingerprint("/vault/a.md")
            assert log2.fingerprints() == {}
            log2.close()

    def test_fingerprints_table_migrates_size_column(self):
        """Databases written before the size column existed (#1537) are
        migrated in place: their rows keep size=NULL and still match renames
        on hash alone."""
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "events.db"
            # Simulate a pre-#1537 database: fingerprints table without size.
            conn = sqlite3.connect(log_path)
            conn.execute("CREATE TABLE fingerprints (path TEXT PRIMARY KEY, fingerprint TEXT NOT NULL)")
            conn.execute("INSERT INTO fingerprints (path, fingerprint) VALUES ('/vault/legacy.md', 'cafef00d')")
            conn.commit()
            conn.close()

            log = PersistentEventLog(log_path)
            columns = {row[1] for row in log._conn.execute("PRAGMA table_info(fingerprints)")}
            assert "size" in columns
            assert log.fingerprints() == {"/vault/legacy.md": _Fingerprint("cafef00d", None)}
            # And the migrated table accepts sized writes.
            log.set_fingerprint("/vault/new.md", "hash", 42)
            assert log.fingerprints()["/vault/new.md"] == _Fingerprint("hash", 42)
            log.close()

    def test_wal_mode_and_normal_synchronous(self):
        """The event log uses WAL + synchronous=NORMAL so commits append a
        WAL frame without a per-event fsync (#1536)."""
        with tempfile.TemporaryDirectory() as tmp:
            log = PersistentEventLog(Path(tmp) / "events.db")
            mode = log._conn.execute("PRAGMA journal_mode").fetchone()[0]
            synchronous = log._conn.execute("PRAGMA synchronous").fetchone()[0]
            log.close()
            assert mode == "wal"
            assert synchronous == 1  # NORMAL (0=OFF, 2=FULL, 3=EXTRA)

    def test_remove_is_staged_until_commit(self):
        """remove() no longer commits per event — a second connection sees
        the rows until commit() flushes the staged deletes (#1536)."""
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "events.db"
            log = PersistentEventLog(log_path)
            log.add("/vault/a.md", Change.added)
            log.add("/vault/b.md", Change.deleted)
            log.remove("/vault/a.md")

            # Uncommitted on conn1: still visible to a fresh connection.
            check = PersistentEventLog(log_path)
            assert {p for p, _ in check.pending()} == {"/vault/a.md", "/vault/b.md"}

            log.commit()
            assert check.pending() == [("/vault/b.md", Change.deleted)]

            check.close()
            log.close()

    def test_staged_removes_survive_reopen_after_commit(self):
        """Batched removals are durable once commit() ran (#1536)."""
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "events.db"
            log = PersistentEventLog(log_path)
            log.add("/vault/a.md", Change.added)
            log.remove("/vault/a.md")
            log.commit()
            log.close()

            log2 = PersistentEventLog(log_path)
            assert log2.pending() == []
            log2.close()

    class _RecordingConn:
        """sqlite3.Connection delegate that records PRAGMA synchronous
        statements, used to prove which commits run at FULL (#1536)."""

        def __init__(self, conn):
            self._conn = conn
            self.sync_pragmas: list[str] = []

        def execute(self, sql, parameters=()):
            if sql.strip().upper().startswith("PRAGMA SYNCHRONOUS"):
                self.sync_pragmas.append(sql)
            return self._conn.execute(sql, parameters)

        def commit(self):
            return self._conn.commit()

        def __getattr__(self, name):
            return getattr(self._conn, name)

    def test_add_commit_toggles_full_synchronous(self):
        """add() commits at synchronous=FULL — a lost ADD event for a
        deleted file is unrecoverable (the file no longer exists, so
        initial_scan cannot rediscover it) — then restores NORMAL (#1536)."""
        with tempfile.TemporaryDirectory() as tmp:
            log = PersistentEventLog(Path(tmp) / "events.db")
            rec = self._RecordingConn(log._conn)
            log._conn = rec

            log.add("/vault/x.md", Change.deleted)

            assert rec.sync_pragmas == ["PRAGMA synchronous=FULL", "PRAGMA synchronous=NORMAL"]
            # Resting mode back to NORMAL and the row actually persisted.
            assert rec.execute("PRAGMA synchronous").fetchone()[0] == 1
            assert log.pending() == [("/vault/x.md", Change.deleted)]
            log._conn = rec._conn
            log.close()

    def test_set_fingerprint_commit_is_durable(self):
        """set_fingerprint() uses the same durable commit — fingerprints
        record unprocessed-work state that must survive an OS crash (#1536)."""
        with tempfile.TemporaryDirectory() as tmp:
            log = PersistentEventLog(Path(tmp) / "events.db")
            rec = self._RecordingConn(log._conn)
            log._conn = rec

            log.set_fingerprint("/vault/x.md", "deadbeef")

            assert rec.sync_pragmas == ["PRAGMA synchronous=FULL", "PRAGMA synchronous=NORMAL"]
            assert log.fingerprints() == {"/vault/x.md": _Fingerprint("deadbeef")}
            log._conn = rec._conn
            log.close()

    def test_removal_flush_stays_normal_synchronous(self):
        """Staged removals of already-processed events flush at NORMAL —
        losing one only replays idempotent work, so no FULL toggle (#1536)."""
        with tempfile.TemporaryDirectory() as tmp:
            log = PersistentEventLog(Path(tmp) / "events.db")
            log.add("/vault/x.md", Change.added)

            rec = self._RecordingConn(log._conn)
            log._conn = rec
            log.remove("/vault/x.md")
            log.commit()

            assert rec.sync_pragmas == []
            assert rec.execute("PRAGMA synchronous").fetchone()[0] == 1
            log._conn = rec._conn
            log.close()


class TestVaultSync(unittest.IsolatedAsyncioTestCase):
    def _client(self, responses):
        client = AsyncMock()

        async def side_effect(*args, **kwargs):
            return responses.pop(0)

        client.get.side_effect = side_effect
        client.post.side_effect = side_effect
        client.put.side_effect = side_effect
        client.delete.side_effect = side_effect
        return client

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_import_or_update_note_creates_new_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / "meeting.md"
            md.write_text("---\ntitle: Sync Test\ntags: [work]\n---\nContenido #demo", encoding="utf-8")

            responses = [
                FakeResponse(200, []),  # no existing note
                FakeResponse(201),  # create new note
            ]
            client = self._client(responses)

            with patch.object(vault_watcher.settings, "vault_path", tmp):
                await import_or_update_note(md, client, "token")

            assert client.post.call_count == 1
            payload = client.post.call_args.kwargs["json"]
            assert payload["title"] == "Sync Test"
            assert payload["source_path"] == str(md)

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_import_or_update_note_updates_existing_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / "existing.md"
            md.write_text("Nuevo contenido #update", encoding="utf-8")

            responses = [
                FakeResponse(200, [{"id": 7, "source_path": str(md)}]),
                FakeResponse(200),  # update
            ]
            client = self._client(responses)

            with patch.object(vault_watcher.settings, "vault_path", tmp):
                await import_or_update_note(md, client, "token")

            assert client.put.call_count == 1
            assert client.put.call_args.args[0].endswith("/notes/7")

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_import_or_update_note_skips_symlink(self):
        """``vault/leak.md -> /app/.env`` must never reach the API (#1293)."""
        with tempfile.TemporaryDirectory() as vault, tempfile.TemporaryDirectory() as outside:
            secret = Path(outside) / ".env"
            secret.write_text("SECRET_KEY=abc\nGEMINI_API_KEY=x", encoding="utf-8")
            link = Path(vault) / "leak.md"
            link.symlink_to(secret)

            client = self._client([])
            with patch.object(vault_watcher.settings, "vault_path", vault):
                await import_or_update_note(link, client, "token")

            assert client.get.call_count == 0
            assert client.post.call_count == 0
            assert client.put.call_count == 0

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_initial_scan_skips_symlink(self):
        """initial_scan filters symlinks before importing (#1293)."""
        with tempfile.TemporaryDirectory() as vault, tempfile.TemporaryDirectory() as outside:
            real = Path(vault) / "real.md"
            real.write_text("real content", encoding="utf-8")
            secret = Path(outside) / "secret.md"
            secret.write_text("SECRET", encoding="utf-8")
            link = Path(vault) / "leak.md"
            link.symlink_to(secret)

            responses = [
                FakeResponse(200, []),  # source-paths bulk lookup: API holds nothing
                FakeResponse(200, []),  # no existing note for real.md
                FakeResponse(201),  # create real.md
                FakeResponse(200),  # rebuild-derived
            ]
            client = self._client(responses)
            with patch.object(vault_watcher.settings, "vault_path", vault):
                await vault_watcher.initial_scan(Path(vault), client, "token")

            posted = [c.kwargs["json"]["source_path"] for c in client.post.call_args_list if "json" in c.kwargs]
            assert str(real) in posted
            assert str(link) not in posted

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_delete_note_by_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / "delete.md"
            md.write_text("x", encoding="utf-8")

            responses = [
                FakeResponse(200, [{"id": 9, "source_path": str(md)}]),
                FakeResponse(204),
            ]
            client = self._client(responses)

            await delete_note_by_path(str(md), client, "token")

            assert client.delete.call_count == 1

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_debounce_accumulates_events(self):
        queue = asyncio.Queue()

        async def producer():
            await queue.put(vault_watcher.VaultEvent(path="/vault/a.md", change_type=vault_watcher.Change.added))
            await queue.put(vault_watcher.VaultEvent(path="/vault/a.md", change_type=vault_watcher.Change.modified))
            return True

        with (
            patch("watchers.vault_watcher.QUEUE_FLUSH_INTERVAL", 0.05),
            patch("watchers.vault_watcher.DEBOUNCE_SECONDS", 0.05),
        ):
            pass

        # The consumer test below is heavy on IO; here we only ensure the
        # queue can hold repeated events for the same file and that the loop
        # can be cancelled cleanly.
        producer_task = asyncio.create_task(producer())
        await producer_task
        assert queue.qsize() == 2
        # Drain queue manually since we are not running the consumer.
        while not queue.empty():
            queue.get_nowait()


class TestInitialScanShortCircuit(unittest.IsolatedAsyncioTestCase):
    """#1535: initial_scan must not re-import files whose stored content
    fingerprint already matches the current file content."""

    def tearDown(self):
        # Module-global fingerprint/event-log state must not leak between tests.
        vault_watcher._unbind_event_log()
        vault_watcher._fingerprints.clear()

    def _client(self, responses, source_paths=None):
        """AsyncMock httpx client; ``responses`` is a list of
        (method, FakeResponse) tuples popped in order. Any call whose method
        has no queued response falls back to a 200 default (``[]`` for GET).

        ``source_paths`` controls the GET /notes/source-paths bulk lookup:
        a list/str iterable is returned as the JSON body, a FakeResponse is
        returned as-is (e.g. a failing one), an exception is raised. None
        returns an empty list — the API holds no paths, so nothing is
        skipped on fingerprints alone.
        """
        client = AsyncMock()
        queue = list(responses)

        def _next(method):
            for i, (m, _resp) in enumerate(queue):
                if m == method:
                    return queue.pop(i)[1]
            return FakeResponse(200, [] if method == "GET" else {})

        async def _get(url, *args, **kwargs):
            if str(url).endswith("/notes/source-paths"):
                if isinstance(source_paths, BaseException):
                    raise source_paths
                if isinstance(source_paths, FakeResponse):
                    return source_paths
                return FakeResponse(200, list(source_paths or []))
            return _next("GET")

        async def _post(*args, **kwargs):
            return _next("POST")

        async def _put(*args, **kwargs):
            return _next("PUT")

        async def _delete(*args, **kwargs):
            return _next("DELETE")

        client.get.side_effect = _get
        client.post.side_effect = _post
        client.put.side_effect = _put
        client.delete.side_effect = _delete
        return client

    @staticmethod
    def _write(path: Path, content: str) -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return content

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_second_scan_skips_unchanged_files(self):
        """A restart of a healthy worker is a no-op: files whose stored
        fingerprint matches their content make zero per-note HTTP calls."""
        with tempfile.TemporaryDirectory() as vault:
            root = Path(vault)
            md_a = root / "a.md"
            md_b = root / "b.md"
            content_a = self._write(md_a, "content A")
            content_b = self._write(md_b, "content B")

            # Simulate fingerprints recorded by the previous run's syncs —
            # and the API still holding both source_paths.
            vault_watcher._fingerprints[str(md_a)] = _Fingerprint(_fingerprint(content_a))
            vault_watcher._fingerprints[str(md_b)] = _Fingerprint(_fingerprint(content_b))

            client = self._client([], source_paths=[str(md_a), str(md_b)])
            with patch.object(vault_watcher.settings, "vault_path", vault):
                await vault_watcher.initial_scan(root, client, "token")

            # No per-note lookup/create/update — only the one bulk
            # source-paths GET and the rebuild-derived POST.
            assert client.get.call_count == 1
            assert client.get.call_args.args[0].endswith("/notes/source-paths")
            assert client.put.call_count == 0
            assert client.post.call_count == 1
            assert "json" not in client.post.call_args.kwargs  # rebuild-derived, no payload

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_changed_and_new_files_are_synced(self):
        """Only files with a matching fingerprint are skipped: a file whose
        content changed since the recorded fingerprint, and a file with no
        fingerprint at all, are both synced."""
        with tempfile.TemporaryDirectory() as vault:
            root = Path(vault)
            unchanged = root / "same.md"
            changed = root / "edited.md"
            new = root / "new.md"
            same_content = self._write(unchanged, "same content")
            self._write(changed, "edited content")
            self._write(new, "brand new")

            vault_watcher._fingerprints[str(unchanged)] = _Fingerprint(_fingerprint(same_content))
            vault_watcher._fingerprints[str(changed)] = _Fingerprint(_fingerprint("stale content"))

            # The API holds both fingerprinted paths — but a matching
            # fingerprint only skips when the content still matches.
            client = self._client(
                [
                    ("GET", FakeResponse(200, [])),  # edited.md: no existing note
                    ("GET", FakeResponse(200, [])),  # new.md: no existing note
                ],
                source_paths=[str(unchanged), str(changed)],
            )
            with patch.object(vault_watcher.settings, "vault_path", vault):
                await vault_watcher.initial_scan(root, client, "token")

            # The unchanged file was never looked up (per-file GETs carry a
            # ``source_path`` param; the bulk lookup does not).
            looked_up = {c.kwargs["params"]["source_path"] for c in client.get.call_args_list if "params" in c.kwargs}
            assert str(unchanged) not in looked_up
            assert looked_up == {str(changed), str(new)}

            # Both out-of-sync files were created (no existing note).
            created = {c.kwargs["json"]["source_path"] for c in client.post.call_args_list if "json" in c.kwargs}
            assert created == {str(changed), str(new)}

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_pending_event_forces_resync_despite_matching_fingerprint(self):
        """Crash-recovery conservatism: a path with a pending event in the
        persistent log is never skipped — its last sync may have failed."""
        with tempfile.TemporaryDirectory() as vault:
            root = Path(vault)
            md = root / "flaky.md"
            content = self._write(md, "content")

            log = PersistentEventLog(root / "events.db")
            log.set_fingerprint(str(md), _fingerprint(content), len(content.encode("utf-8")))
            log.add(str(md), Change.modified)
            vault_watcher._bind_event_log(log)
            try:
                client = self._client(
                    [
                        ("GET", FakeResponse(200, [{"id": 7, "source_path": str(md)}])),
                        ("PUT", FakeResponse(200)),
                    ],
                    source_paths=[str(md)],
                )
                with patch.object(vault_watcher.settings, "vault_path", vault):
                    await vault_watcher.initial_scan(root, client, "token")

                # One per-file lookup (the bulk source-paths GET has no params).
                per_file = [c for c in client.get.call_args_list if "params" in c.kwargs]
                assert len(per_file) == 1
                assert client.put.call_count == 1
                assert client.put.call_args.args[0].endswith("/notes/7")
            finally:
                log.close()

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_recreated_file_after_successful_delete_is_resynced(self):
        """A file deleted at the API and then recreated with identical
        content must not be skipped — a successful delete drops the stored
        fingerprint, so the scan sees it as out-of-sync."""
        with tempfile.TemporaryDirectory() as vault:
            root = Path(vault)
            md = root / "phoenix.md"
            content = "same body"
            vault_watcher._fingerprints[str(md)] = _Fingerprint(_fingerprint(content))

            # Delete event processed while the file is absent.
            log = PersistentEventLog(root / "events.db")
            try:
                log.add(str(md), Change.deleted)
                client = self._client(
                    [
                        ("GET", FakeResponse(200, [{"id": 9, "source_path": str(md), "updated_at": "t0"}])),
                        ("DELETE", FakeResponse(200)),
                    ]
                )
                with patch.object(vault_watcher.settings, "vault_path", vault):
                    await vault_watcher._process_batch({str(md): Change.deleted}, client, "token", log)

                assert client.delete.call_count == 1
                assert str(md) not in vault_watcher._fingerprints

                # File recreated with identical content → scan resyncs it.
                self._write(md, content)
                client = self._client([("GET", FakeResponse(200, []))], source_paths=[str(md)])
                with patch.object(vault_watcher.settings, "vault_path", vault):
                    await vault_watcher.initial_scan(root, client, "token")

                created = {c.kwargs["json"]["source_path"] for c in client.post.call_args_list if "json" in c.kwargs}
                assert str(md) in created
            finally:
                log.close()

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_api_missing_path_resyncs_despite_matching_fingerprint(self):
        """Dev-reset scenario: the sqlite fingerprint store survives a
        Postgres wipe, so a matching fingerprint alone must NOT skip a file
        whose source_path the API no longer holds."""
        with tempfile.TemporaryDirectory() as vault:
            root = Path(vault)
            md = root / "ghost.md"
            content = self._write(md, "survived the reset")

            vault_watcher._fingerprints[str(md)] = _Fingerprint(_fingerprint(content))

            # API holds no source_paths (wiped DB) — the matching fingerprint
            # is stale state, not proof of sync.
            client = self._client(
                [
                    ("GET", FakeResponse(200, [])),  # per-file lookup: absent
                    ("POST", FakeResponse(201)),  # create
                ],
                source_paths=[],
            )
            with patch.object(vault_watcher.settings, "vault_path", vault):
                await vault_watcher.initial_scan(root, client, "token")

            per_file = [c for c in client.get.call_args_list if "params" in c.kwargs]
            assert [c.kwargs["params"]["source_path"] for c in per_file] == [str(md)]
            created = {c.kwargs["json"]["source_path"] for c in client.post.call_args_list if "json" in c.kwargs}
            assert created == {str(md)}

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_source_paths_lookup_failure_resyncs_everything(self):
        """If the bulk existence check fails, the scan must not skip on
        unverified fingerprints — fall back to a conservative full resync."""
        with tempfile.TemporaryDirectory() as vault:
            root = Path(vault)
            md_a = root / "a.md"
            md_b = root / "b.md"
            vault_watcher._fingerprints[str(md_a)] = _Fingerprint(_fingerprint(self._write(md_a, "content A")))
            vault_watcher._fingerprints[str(md_b)] = _Fingerprint(_fingerprint(self._write(md_b, "content B")))

            # Every source-paths attempt answers 500 → lookup returns None.
            client = self._client(
                [
                    ("GET", FakeResponse(200, [{"id": 1, "source_path": str(md_a)}])),
                    ("GET", FakeResponse(200, [])),
                ],
                source_paths=FakeResponse(500, raise_error=True),
            )
            with (
                patch.object(vault_watcher.settings, "vault_path", vault),
                patch("asyncio.sleep", new=AsyncMock()),
            ):
                await vault_watcher.initial_scan(root, client, "token")

            # Both files were resynced despite matching fingerprints.
            looked_up = {c.kwargs["params"]["source_path"] for c in client.get.call_args_list if "params" in c.kwargs}
            assert looked_up == {str(md_a), str(md_b)}
            synced = {
                c.kwargs["json"]["source_path"]
                for c in client.put.call_args_list + client.post.call_args_list
                if "json" in c.kwargs
            }
            assert synced == {str(md_a), str(md_b)}


class TestProcessBatch(unittest.IsolatedAsyncioTestCase):
    """_process_batch must bound concurrent API calls (#1536): a mass-change
    event used to fire hundreds of parallel syncs and exhaust the httpx
    pool. The same Semaphore limit as initial_scan now applies."""

    async def test_process_batch_bounds_concurrency(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp)
            pending = {}
            # Added/modified events on real files.
            for i in range(12):
                p = vault / f"note{i}.md"
                p.write_text(f"content {i}", encoding="utf-8")
                pending[str(p)] = Change.added
            # Delete events on paths already gone.
            for i in range(6):
                pending[str(vault / f"gone{i}.md")] = Change.deleted
            # A rename pair: deleted old path whose fingerprint matches the
            # content of the added file.
            renamed = vault / "renamed.md"
            renamed.write_text("moved content", encoding="utf-8")
            old_path = str(vault / "old.md")
            vault_watcher._fingerprints[old_path] = _Fingerprint(_fingerprint("moved content"), len(b"moved content"))
            pending[old_path] = Change.deleted
            pending[str(renamed)] = Change.added

            running = 0
            peak = 0
            calls = {"import": 0, "delete": 0, "rename": 0}

            async def tracked(kind):
                nonlocal running, peak
                running += 1
                peak = max(peak, running)
                calls[kind] += 1
                await asyncio.sleep(0.01)
                running -= 1
                return True

            async def fake_import(filepath, client, token, **kwargs):
                return await tracked("import")

            async def fake_delete(path, client, token, **kwargs):
                return await tracked("delete")

            async def fake_rename(old, new, client, token, **kwargs):
                return await tracked("rename")

            log_path = vault / "events.db"
            log = PersistentEventLog(log_path)
            for path, ct in pending.items():
                log.add(path, ct)

            try:
                with (
                    patch.object(vault_watcher.settings, "vault_path", str(vault)),
                    patch.object(vault_watcher, "import_or_update_note", new=fake_import),
                    patch.object(vault_watcher, "delete_note_by_path", new=fake_delete),
                    patch.object(vault_watcher, "rename_note_path", new=fake_rename),
                ):
                    await vault_watcher._process_batch(dict(pending), AsyncMock(), "token", log)

                # 20 events, semaphore of BATCH_CONCURRENCY: real parallelism
                # but never more than the cap.
                assert peak <= vault_watcher.BATCH_CONCURRENCY
                assert peak > 1
                assert calls == {"import": 12, "delete": 6, "rename": 1}

                # The batch flushed staged event-log removals — a fresh
                # connection sees the log fully drained.
                check = PersistentEventLog(log_path)
                assert check.pending() == []
                check.close()
            finally:
                log.close()
                vault_watcher._fingerprints.pop(old_path, None)


class TestAsyncReadsAndRenameSizeGate(unittest.IsolatedAsyncioTestCase):
    """#1537: vault file reads run off the event loop, and rename detection
    gates candidates on st_size before paying a full read."""

    def tearDown(self):
        # Module-global fingerprint/event-log state must not leak between tests.
        vault_watcher._unbind_event_log()
        vault_watcher._fingerprints.clear()

    @staticmethod
    def _read_spy(record: list):
        """Wrap the real _read_vault_file, recording the calling thread id
        and the path of every file actually read."""
        real_read = vault_watcher._read_vault_file

        def spy(path):
            record.append((threading.get_ident(), path))
            return real_read(path)

        return spy

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_import_reads_file_off_the_event_loop(self):
        """_read_vault_file used to slurp up to 5 MiB on the event loop —
        it must now run in a worker thread via asyncio.to_thread (#1537)."""
        main_tid = threading.get_ident()
        reads: list = []
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / "note.md"
            md.write_text("content", encoding="utf-8")
            client = AsyncMock()
            client.get.return_value = FakeResponse(200, [])
            client.post.return_value = FakeResponse(201)

            with (
                patch.object(vault_watcher.settings, "vault_path", tmp),
                patch.object(vault_watcher, "_read_vault_file", self._read_spy(reads)),
            ):
                await import_or_update_note(md, client, "token")

            assert len(reads) == 1
            assert reads[0][1] == md
            assert reads[0][0] != main_tid
            assert client.post.call_count == 1

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_size_mismatched_rename_candidates_are_not_read(self):
        """A delete × adds batch used to fully read every added file to
        compare hashes — O(D×A) full reads (#1537). A candidate whose byte
        size differs from the deleted file's recorded size can never match;
        it must be skipped on stat() alone."""
        main_tid = threading.get_ident()
        reads: list = []
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp)
            decoy = vault / "decoy.md"  # different size — must never be read
            decoy.write_text("entirely different, much longer content", encoding="utf-8")
            moved = vault / "moved.md"
            content = "the moved note body"
            moved.write_text(content, encoding="utf-8")
            old_path = str(vault / "old.md")

            vault_watcher._fingerprints[old_path] = _Fingerprint(_fingerprint(content), len(content.encode("utf-8")))

            renames: list = []

            async def fake_rename(old, new, client, token, **kwargs):
                renames.append((old, str(new)))
                return True

            log = PersistentEventLog(vault / "events.db")
            pending = {
                old_path: Change.deleted,
                str(decoy): Change.added,
                str(moved): Change.added,
            }
            for path, ct in pending.items():
                log.add(path, ct)
            try:
                with (
                    patch.object(vault_watcher.settings, "vault_path", str(vault)),
                    patch.object(vault_watcher, "_read_vault_file", self._read_spy(reads)),
                    patch.object(vault_watcher, "rename_note_path", new=fake_rename),
                    patch.object(vault_watcher, "import_or_update_note", new=AsyncMock(return_value=True)),
                    patch.object(vault_watcher, "delete_note_by_path", new=AsyncMock(return_value=True)),
                ):
                    await vault_watcher._process_batch(dict(pending), AsyncMock(), "token", log)
            finally:
                log.close()

            # The decoy was rejected by the stat() gate before any read; only
            # the size-matching candidate was read — off the event loop.
            assert [path for _tid, path in reads] == [moved]
            assert all(tid != main_tid for tid, _path in reads)
            assert renames == [(old_path, str(moved))]

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_fingerprint_without_size_still_detects_rename(self):
        """Fingerprints persisted before the size column existed carry no
        size — they must still pair delete+add on hash alone (#1537)."""
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp)
            moved = vault / "moved.md"
            content = "legacy fingerprinted body"
            moved.write_text(content, encoding="utf-8")
            old_path = str(vault / "old.md")

            # Legacy entry: hash only, no size (pre-#1537 persisted row).
            vault_watcher._fingerprints[old_path] = _Fingerprint(_fingerprint(content))

            renames: list = []

            async def fake_rename(old, new, client, token, **kwargs):
                renames.append((old, str(new)))
                return True

            log = PersistentEventLog(vault / "events.db")
            pending = {old_path: Change.deleted, str(moved): Change.added}
            for path, ct in pending.items():
                log.add(path, ct)
            try:
                with (
                    patch.object(vault_watcher.settings, "vault_path", str(vault)),
                    patch.object(vault_watcher, "rename_note_path", new=fake_rename),
                ):
                    await vault_watcher._process_batch(dict(pending), AsyncMock(), "token", log)

                assert renames == [(old_path, str(moved))]
            finally:
                log.close()


class TestHiddenDirRejection(unittest.IsolatedAsyncioTestCase):
    """#2303: markdown under dot-dirs (.obsidian/, .trash/, .git/, plugin
    dirs) is vault internals, never user notes — events and scan entries
    under them must produce zero note sync calls."""

    def tearDown(self):
        # Module-global fingerprint/event-log state must not leak between tests.
        vault_watcher._unbind_event_log()
        vault_watcher._fingerprints.clear()

    @staticmethod
    def _client(responses):
        client = AsyncMock()

        async def side_effect(*args, **kwargs):
            return responses.pop(0)

        client.get.side_effect = side_effect
        client.post.side_effect = side_effect
        client.put.side_effect = side_effect
        client.delete.side_effect = side_effect
        return client

    @staticmethod
    def _write(path: Path, content: str) -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return content

    def test_valid_vault_path_rejects_dot_dirs(self):
        """_is_valid_vault_path refuses every change type under a hidden
        segment — including deleted, which skips the existence checks."""
        with tempfile.TemporaryDirectory() as vault:
            root = Path(vault)
            keep = root / "notes" / "keep.md"
            self._write(keep, "real note")
            hidden = [
                root / ".obsidian" / "plugins" / "dataview" / "README.md",
                root / ".trash" / "deleted-note.md",
                root / ".git" / "info" / "note.md",
                root / "sub" / ".hidden" / "nested.md",
                root / ".hidden-file.md",
            ]
            for p in hidden:
                self._write(p, "vault internals")

            for p in hidden:
                for ct in (Change.added, Change.modified, Change.deleted):
                    assert not vault_watcher._is_valid_vault_path(str(p), ct, root), f"{p} ({ct})"
            # A .trash path already gone from disk is refused too.
            assert not vault_watcher._is_valid_vault_path(str(root / ".trash" / "gone.md"), Change.deleted, root)
            # Sanity: normal notes still pass for every change type.
            for ct in (Change.added, Change.modified, Change.deleted):
                assert vault_watcher._is_valid_vault_path(str(keep), ct, root)
            assert vault_watcher._is_valid_vault_path(str(root / "gone.md"), Change.deleted, root)

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_initial_scan_skips_dot_dir_markdown(self):
        """initial_scan filters .obsidian/, .trash/ and .git/ markdown
        before importing (#2303)."""
        with tempfile.TemporaryDirectory() as vault:
            root = Path(vault)
            real = root / "real.md"
            real.write_text("real note", encoding="utf-8")
            for p in [
                root / ".obsidian" / "plugins" / "dataview" / "README.md",
                root / ".trash" / "old.md",
                root / ".git" / "info" / "note.md",
            ]:
                self._write(p, "vault internals")

            responses = [
                FakeResponse(200, []),  # source-paths bulk lookup: API holds nothing
                FakeResponse(200, []),  # no existing note for real.md
                FakeResponse(201),  # create real.md
                FakeResponse(200),  # rebuild-derived
            ]
            client = self._client(responses)
            with patch.object(vault_watcher.settings, "vault_path", vault):
                await vault_watcher.initial_scan(root, client, "token")

            posted = [c.kwargs["json"]["source_path"] for c in client.post.call_args_list if "json" in c.kwargs]
            assert posted == [str(real)]

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_trash_move_does_not_reimport_deleted_note(self):
        """Editor 'delete' = move to .trash/: it fires deleted on the
        note and added on .trash/note.md. The trash add must produce zero
        sync calls — and must not pair with the delete as a rename (#2303)."""
        with tempfile.TemporaryDirectory() as vault:
            root = Path(vault)
            note = root / "note.md"
            trash = root / ".trash" / "note.md"
            content = "the deleted note body"
            self._write(note, content)
            # note.md was synced before → fingerprint recorded; then the editor
            # moved it to .trash/ — same content and size, a perfect naive
            # rename candidate for the delete+add pairing.
            vault_watcher._fingerprints[str(note)] = _Fingerprint(_fingerprint(content), len(content.encode("utf-8")))
            self._write(trash, content)
            note.unlink()

            deleted: list = []
            imported: list = []
            renamed: list = []

            async def fake_delete(path, client, token, **kwargs):
                deleted.append(path)
                return True

            async def fake_import(filepath, client, token, **kwargs):
                imported.append(str(filepath))
                return True

            async def fake_rename(old, new, client, token, **kwargs):
                renamed.append((old, str(new)))
                return True

            log = PersistentEventLog(root / "events.db")
            pending = {
                str(note): Change.deleted,
                str(trash): Change.added,
                str(root / ".obsidian" / "workspace.md"): Change.modified,
                str(root / ".git" / "hooks" / "x.md"): Change.deleted,
            }
            for path, ct in pending.items():
                log.add(path, ct)
            try:
                with (
                    patch.object(vault_watcher.settings, "vault_path", vault),
                    patch.object(vault_watcher, "import_or_update_note", new=fake_import),
                    patch.object(vault_watcher, "delete_note_by_path", new=fake_delete),
                    patch.object(vault_watcher, "rename_note_path", new=fake_rename),
                ):
                    await vault_watcher._process_batch(dict(pending), AsyncMock(), "token", log)

                # The real delete still goes through; every dot-dir event
                # is refused before any import/delete/rename API call.
                assert deleted == [str(note)]
                assert imported == []
                assert renamed == []
            finally:
                log.close()


class TestRebuildDerivedFailure(unittest.IsolatedAsyncioTestCase):
    """#2305: a failing /notes/rebuild-derived is non-critical — it must be
    logged and swallowed inside initial_scan so watch_vault still reaches
    the live awatch loop instead of dying before it starts."""

    def tearDown(self):
        # Module-global fingerprint/event-log state must not leak between tests.
        vault_watcher._unbind_event_log()
        vault_watcher._fingerprints.clear()

    @staticmethod
    def _client(post_response):
        """Client whose bulk source-paths GET answers an empty list and whose
        POST (rebuild-derived) returns ``post_response`` — or raises it when
        an exception instance is passed."""
        client = AsyncMock()

        async def _get(url, *args, **kwargs):
            assert str(url).endswith("/notes/source-paths")
            return FakeResponse(200, [])

        async def _post(*args, **kwargs):
            if isinstance(post_response, BaseException):
                raise post_response
            return post_response

        client.get.side_effect = _get
        client.post.side_effect = _post
        return client

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_rebuild_http_error_is_logged_not_raised(self):
        """rebuild-derived answering 500 used to propagate out of
        watch_vault, so awatch never started (#2305)."""
        with tempfile.TemporaryDirectory() as vault:
            client = self._client(FakeResponse(500))
            with (
                patch.object(vault_watcher.settings, "vault_path", vault),
                self.assertLogs("watchers.vault_watcher", level="WARNING") as logs,
            ):
                await vault_watcher.initial_scan(Path(vault), client, "token")

            assert any("rebuild-derived" in line and "500" in line for line in logs.output)

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_rebuild_timeout_is_logged_not_raised(self):
        """A transport-level failure (timeout) on rebuild-derived must also
        be swallowed — only the exception type is logged, never str(e)
        (#1299, #1301)."""
        with tempfile.TemporaryDirectory() as vault:
            client = self._client(httpx.TimeoutException("timeout"))
            with (
                patch.object(vault_watcher.settings, "vault_path", vault),
                self.assertLogs("watchers.vault_watcher", level="WARNING") as logs,
            ):
                await vault_watcher.initial_scan(Path(vault), client, "token")

            assert any("rebuild-derived" in line and "TimeoutException" in line for line in logs.output)

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_watch_vault_reaches_awatch_and_processes_events(self):
        """End-to-end for #2305: rebuild-derived returning 500 no longer
        aborts watch_vault — awatch starts and the live event it yields is
        synced."""
        with tempfile.TemporaryDirectory() as vault:
            root = Path(vault)
            md = root / "live.md"
            md.write_text("live note", encoding="utf-8")

            client = self._client(FakeResponse(500))
            fake_httpx = MagicMock()
            fake_httpx.AsyncClient.return_value.__aenter__.return_value = client

            awatch_calls: list = []

            async def fake_awatch(*args, **kwargs):
                awatch_calls.append(args[0])
                yield {(Change.modified, str(md))}
                # Stream ends after one batch; the watcher breaks its retry
                # loop and drains the consumer.

            with (
                patch.object(vault_watcher.settings, "vault_path", vault),
                patch.object(vault_watcher.settings, "event_log_path", str(root / "events.db")),
                patch("watchers.vault_watcher.httpx", fake_httpx),
                patch("watchers.vault_watcher.awatch", fake_awatch),
                patch.object(vault_watcher, "import_or_update_note", new=AsyncMock(return_value=True)) as mock_import,
                patch.object(vault_watcher, "SHUTDOWN_TIMEOUT", 3.0),
                patch.object(vault_watcher, "DEBOUNCE_SECONDS", 0.05),
                patch.object(vault_watcher, "QUEUE_FLUSH_INTERVAL", 0.05),
            ):
                await vault_watcher.watch_vault()

            # The live watch loop was reached despite the failed rebuild.
            assert awatch_calls == [str(root)]
            # …and the event it produced was processed: live calls carry no
            # bulk_import kwarg (initial_scan's import does).
            live_calls = [c for c in mock_import.await_args_list if not c.kwargs.get("bulk_import")]
            assert any(c.args[0] == md for c in live_calls)


class TestWatcherRetryDefects(unittest.IsolatedAsyncioTestCase):
    """#2357: two retry-counter defects in watch_vault — an awatch crash that
    exhausts max_retries must cancel the consumer task instead of orphaning
    it, and the attempt counter must reset on every delivered batch so
    intermittent failures separated by healthy periods never accumulate."""

    def tearDown(self):
        # Module-global fingerprint/event-log state must not leak between tests.
        vault_watcher._unbind_event_log()
        vault_watcher._fingerprints.clear()

    @staticmethod
    def _fast_sleep():
        """Collapse exponential retry backoff (1→60s) to a single event-loop
        yield so retries still let the consumer task get scheduled."""
        real_sleep = asyncio.sleep

        async def fast_sleep(_delay):
            await real_sleep(0)

        return fast_sleep

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_awatch_exhaustion_cancels_consumer_and_closes_log(self):
        """#2357A: when awatch raises max_retries times consecutively the error
        propagates to the supervisor, but the consumer must be cancelled — not
        orphaned awaiting queue.get() — and queued-but-unprocessed events must
        remain in the closed persistent log for the next startup."""
        with tempfile.TemporaryDirectory() as vault:
            root = Path(vault)
            md = root / "queued.md"
            md.write_text("queued", encoding="utf-8")

            client = AsyncMock()
            fake_httpx = MagicMock()
            fake_httpx.AsyncClient.return_value.__aenter__.return_value = client

            consumer_tasks: list[asyncio.Task] = []

            async def idle_consume(*args):
                consumer_tasks.append(asyncio.current_task())
                # Never drains the queue: the queued event stays unprocessed
                # so the crash path must leave it in the persistent log.
                await asyncio.Event().wait()

            awatch_calls = 0

            async def scripted_awatch(*args, **kwargs):
                nonlocal awatch_calls
                awatch_calls += 1
                if awatch_calls == 1:
                    # First session delivers one event, then dies mid-stream;
                    # every retry after that fails before yielding.
                    yield {(Change.modified, str(md))}
                raise RuntimeError("watcher boom")

            real_log_cls = vault_watcher.PersistentEventLog
            created_logs: list = []

            def log_factory(*args, **kwargs):
                inst = real_log_cls(*args, **kwargs)
                created_logs.append(inst)
                return inst

            with (
                patch.object(vault_watcher.settings, "vault_path", vault),
                patch.object(vault_watcher.settings, "event_log_path", str(root / "events.db")),
                patch("watchers.vault_watcher.httpx", fake_httpx),
                patch("watchers.vault_watcher.awatch", scripted_awatch),
                patch("watchers.vault_watcher.asyncio.sleep", self._fast_sleep()),
                patch.object(vault_watcher, "initial_scan", new=AsyncMock()),
                patch.object(vault_watcher, "_consume_vault_events", idle_consume),
                patch.object(vault_watcher, "PersistentEventLog", log_factory),
                self.assertRaises(RuntimeError),
            ):
                await vault_watcher.watch_vault()

            # One delivered batch, then consecutive failures exhausted the
            # 5-attempt budget and the error propagated.
            assert awatch_calls == 5
            # The consumer was cancelled, not orphaned on the dead queue.
            assert consumer_tasks and consumer_tasks[0].cancelled()
            # The event log was still closed.
            assert created_logs and created_logs[0]._conn is None
            # …and the unprocessed event survived in it — it is replayed on
            # the next startup instead of being stranded in memory.
            reopened = real_log_cls(str(root / "events.db"))
            try:
                assert reopened.pending() == [(str(md), Change.modified)]
            finally:
                reopened.close()

    @patch("watchers.vault_watcher.get_auth_token", new=AsyncMock(return_value="token"))
    async def test_attempt_counter_resets_after_successful_batch(self):
        """#2357B: intermittent awatch failures separated by a delivered batch
        must not accumulate toward max_retries — only 5 CONSECUTIVE failures
        exhaust the retry budget and propagate."""
        with tempfile.TemporaryDirectory() as vault:
            root = Path(vault)
            md = root / "note.md"
            md.write_text("note", encoding="utf-8")

            client = AsyncMock()
            fake_httpx = MagicMock()
            fake_httpx.AsyncClient.return_value.__aenter__.return_value = client

            # fail, fail, healthy-batch-then-fail (counter resets), then four
            # consecutive failures to reach the ceiling again.
            script = ["fail", "fail", "batch_fail", "fail", "fail", "fail", "fail"]
            awatch_calls = 0

            async def scripted_awatch(*args, **kwargs):
                nonlocal awatch_calls
                awatch_calls += 1
                if script.pop(0) == "batch_fail":
                    yield {(Change.modified, str(md))}
                raise RuntimeError("watcher boom")

            with (
                patch.object(vault_watcher.settings, "vault_path", vault),
                patch.object(vault_watcher.settings, "event_log_path", str(root / "events.db")),
                patch("watchers.vault_watcher.httpx", fake_httpx),
                patch("watchers.vault_watcher.awatch", scripted_awatch),
                patch("watchers.vault_watcher.asyncio.sleep", self._fast_sleep()),
                patch.object(vault_watcher, "initial_scan", new=AsyncMock()),
                patch.object(vault_watcher, "import_or_update_note", new=AsyncMock(return_value=True)),
                self.assertLogs("watchers.vault_watcher", level="ERROR") as logs,
                self.assertRaises(RuntimeError),
            ):
                await vault_watcher.watch_vault()

            # With the old `for attempt in range(max_retries)` the run would
            # have died on call 5; the batch-delivered reset stretches it to 7.
            assert awatch_calls == 7
            # The counter visibly restarted at 1 after the healthy batch…
            assert sum("attempt 1/5" in line for line in logs.output) == 2
            # …and still reached the ceiling on consecutive failures.
            assert sum("attempt 5/5" in line for line in logs.output) == 1


class TestFileLockEviction(unittest.IsolatedAsyncioTestCase):
    """_file_locks entries are refcounted and evicted on last release (#2307)."""

    def setUp(self):
        vault_watcher._file_locks.clear()
        vault_watcher._file_lock_refs.clear()

    def tearDown(self):
        vault_watcher._file_locks.clear()
        vault_watcher._file_lock_refs.clear()

    async def test_lock_evicted_after_last_release(self):
        async with vault_watcher._locked_file("/vault/a.md"):
            assert "/vault/a.md" in vault_watcher._file_locks
        assert "/vault/a.md" not in vault_watcher._file_locks
        assert "/vault/a.md" not in vault_watcher._file_lock_refs

    async def test_waiter_keeps_entry_until_both_release(self):
        order = []

        async def first():
            async with vault_watcher._locked_file("/vault/x.md"):
                order.append("first-in")
                await asyncio.sleep(0.05)
                order.append("first-out")

        async def second():
            async with vault_watcher._locked_file("/vault/x.md"):
                order.append("second")

        await asyncio.gather(first(), second())
        # Mutual exclusion held while the lock lived...
        assert order == ["first-in", "first-out", "second"]
        # ...and the entry was evicted once the last user released it.
        assert vault_watcher._file_locks == {}
        assert vault_watcher._file_lock_refs == {}

    async def test_stale_release_never_evicts_fresh_lock(self):
        lock_v1 = await vault_watcher._get_file_lock("/vault/y.md")
        await vault_watcher._release_file_lock("/vault/y.md", lock_v1)
        lock_v2 = await vault_watcher._get_file_lock("/vault/y.md")
        assert lock_v2 is not lock_v1
        # A late release of the retired lock object must not drop the new entry.
        await vault_watcher._release_file_lock("/vault/y.md", lock_v1)
        assert vault_watcher._file_locks["/vault/y.md"] is lock_v2
        await vault_watcher._release_file_lock("/vault/y.md", lock_v2)
        assert "/vault/y.md" not in vault_watcher._file_locks


class TestFingerprintBound(unittest.TestCase):
    """_fingerprints is LRU-bounded at _MAX_FINGERPRINTS (#2307)."""

    def setUp(self):
        vault_watcher._fingerprints.clear()

    def tearDown(self):
        vault_watcher._fingerprints.clear()
        vault_watcher._unbind_event_log()

    def test_record_fingerprint_evicts_oldest_beyond_cap(self):
        with (
            patch.object(vault_watcher, "_MAX_FINGERPRINTS", 5),
            patch.object(vault_watcher, "_event_log", None),
        ):
            for i in range(7):
                vault_watcher._record_fingerprint(f"/vault/f{i}.md", f"h{i}", i)
        assert len(vault_watcher._fingerprints) == 5
        assert "/vault/f0.md" not in vault_watcher._fingerprints
        assert "/vault/f1.md" not in vault_watcher._fingerprints
        assert "/vault/f6.md" in vault_watcher._fingerprints

    def test_rerecording_refreshes_lru_position(self):
        with (
            patch.object(vault_watcher, "_MAX_FINGERPRINTS", 3),
            patch.object(vault_watcher, "_event_log", None),
        ):
            vault_watcher._record_fingerprint("/vault/a.md", "ha", 1)
            vault_watcher._record_fingerprint("/vault/b.md", "hb", 1)
            vault_watcher._record_fingerprint("/vault/c.md", "hc", 1)
            # Re-recording a.md makes b.md the oldest — it is evicted next.
            vault_watcher._record_fingerprint("/vault/a.md", "ha2", 2)
            vault_watcher._record_fingerprint("/vault/d.md", "hd", 1)
        assert "/vault/b.md" not in vault_watcher._fingerprints
        assert "/vault/a.md" in vault_watcher._fingerprints

    def test_bind_event_log_seeds_only_the_most_recent_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = PersistentEventLog(Path(tmp) / "events.db")
            for i in range(6):
                log.set_fingerprint(f"/vault/f{i}.md", f"h{i}", i)
            try:
                with patch.object(vault_watcher, "_MAX_FINGERPRINTS", 4):
                    vault_watcher._bind_event_log(log)
            finally:
                vault_watcher._unbind_event_log()
                log.close()
        assert len(vault_watcher._fingerprints) == 4
        # Newest persisted rows win: f0/f1 evicted, f5 kept.
        assert "/vault/f5.md" in vault_watcher._fingerprints
        assert "/vault/f0.md" not in vault_watcher._fingerprints
