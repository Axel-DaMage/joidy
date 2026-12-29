"""Coverage for atomic + serialized .env writes (#2142).

write_env() used to truncate the live file in place: a kill mid-write left a
truncated .env missing SECRET_KEY/AUTH_PASSWORD (complete lockout), and two
concurrent writers each rebuilt the file from the same stale snapshot so the
loser's keys silently dropped. These tests pin the new contract:

* the payload lands via a sibling ``.env.tmp`` + ``os.replace()`` — a crash
  mid-write can only leave the OLD or the NEW file, never a partial one;
* a ``.env.bak`` snapshot is kept for rollback;
* a sibling ``.env.lock`` serializes the whole read-modify-write across
  threads/processes so concurrent updates to disjoint keys both land;
* write-side artifacts never read back as config keys.
"""

import errno
import os
import stat
import threading
from unittest.mock import patch

import pytest
import services.env_file as env_file_module
from services.env_file import read_env, write_env


def test_write_env_leaves_no_tmp_and_creates_bak(persisted_env):
    persisted_env.write_text("FOO=old\n")
    write_env({"FOO": "new"})

    assert read_env()["FOO"] == "new"
    assert not persisted_env.with_name("joidy.env.tmp").exists()
    bak = persisted_env.with_name("joidy.env.bak")
    assert bak.read_text() == "FOO=old\n"


def test_write_env_bak_is_owner_only(persisted_env):
    """The .bak holds the same secrets — it must stay 0600."""
    persisted_env.write_text("SECRET_KEY=abc\n")
    write_env({"FOO": "bar"})
    bak = persisted_env.with_name("joidy.env.bak")
    assert stat.S_IMODE(bak.stat().st_mode) == 0o600


def test_write_env_crash_mid_write_keeps_old_file(persisted_env):
    """A kill between the tmp write and os.replace leaves .env intact."""
    persisted_env.write_text("SECRET_KEY=original\nFOO=old\n")

    with patch.object(env_file_module.os, "replace", side_effect=RuntimeError("simulated crash")):
        try:
            write_env({"FOO": "new"})
        except RuntimeError:
            pass

    # The original file is untouched — no truncation, no partial content.
    assert persisted_env.read_text() == "SECRET_KEY=original\nFOO=old\n"
    # The tmp payload is cleaned up, not left for the next write to trip on.
    assert not persisted_env.with_name("joidy.env.tmp").exists()
    # …and the rollback snapshot holds the pre-write contents.
    assert persisted_env.with_name("joidy.env.bak").read_text() == "SECRET_KEY=original\nFOO=old\n"


def test_write_env_falls_back_to_in_place_write_on_busy_mount(persisted_env):
    """A bind-mounted .env (docker-compose ``./.env:/app/.env``) makes
    ``os.replace`` fail with EBUSY — rename(2) cannot replace a mount point.
    The write must still land via an in-place rewrite instead of 500ing every
    POST /config."""
    persisted_env.write_text("FOO=old\nKEEP=me\n")

    def busy_replace(src, dst):
        raise OSError(errno.EBUSY, "Device or resource busy")

    with patch.object(env_file_module.os, "replace", side_effect=busy_replace):
        write_env({"FOO": "new"})

    assert read_env()["FOO"] == "new"
    assert read_env()["KEEP"] == "me"
    assert persisted_env.read_text() == "FOO=new\nKEEP=me\n"
    assert not persisted_env.with_name("joidy.env.tmp").exists()


def test_write_env_non_ebusy_replace_error_still_raises(persisted_env):
    """Only EBUSY gets the in-place fallback — other replace failures must
    propagate so the caller can fail closed."""
    persisted_env.write_text("FOO=old\n")

    def denied_replace(src, dst):
        raise OSError(errno.EACCES, "Permission denied")

    with patch.object(env_file_module.os, "replace", side_effect=denied_replace):
        try:
            write_env({"FOO": "new"})
            raised = False
        except OSError:
            raised = True

    assert raised
    assert persisted_env.read_text() == "FOO=old\n"


def test_write_env_failure_during_payload_write_keeps_old_file(persisted_env):
    """A failure while writing the tmp payload also leaves .env intact."""
    persisted_env.write_text("FOO=old\n")

    with patch.object(env_file_module.os, "fsync", side_effect=OSError("disk full")):
        try:
            write_env({"FOO": "new"})
        except OSError:
            pass

    assert persisted_env.read_text() == "FOO=old\n"
    assert not persisted_env.with_name("joidy.env.tmp").exists()


def test_concurrent_writes_preserve_both_updates(persisted_env):
    """Two racing writers updating disjoint keys must both land (#2142).

    Uses many iterations with a start barrier so the threads genuinely
    overlap: without the write lock, each read-modify-write could start from
    a snapshot missing the sibling's keys.
    """
    persisted_env.write_text("BASE=keep\n")
    barrier = threading.Barrier(3)
    errors: list[Exception] = []

    def write(key: str, value: str) -> None:
        try:
            barrier.wait()
            write_env({key: value})
        except Exception as exc:  # noqa: BLE001 — collect, assert below
            errors.append(exc)

    t1 = threading.Thread(target=write, args=("KEY_A", "a"))
    t2 = threading.Thread(target=write, args=("KEY_B", "b"))
    t1.start()
    t2.start()
    barrier.wait()
    t1.join()
    t2.join()

    assert errors == []
    env = read_env()
    assert env["BASE"] == "keep"
    assert env["KEY_A"] == "a"
    assert env["KEY_B"] == "b"


def test_write_env_preserves_unrelated_keys_and_comments(persisted_env):
    persisted_env.write_text("# a comment\nFOO=old\nOTHER=untouched\n")
    write_env({"FOO": "new"})
    text = persisted_env.read_text()
    assert "# a comment" in text
    assert "OTHER=untouched" in text
    assert "FOO=new" in text


def test_write_artifacts_are_not_env_keys(persisted_env):
    """The .lock/.tmp/.bak siblings must never parse as config values."""
    write_env({"FOO": "bar"})
    env = read_env()
    assert env == {"FOO": "bar"}


def test_write_env_lockfile_created_owner_only(persisted_env):
    write_env({"FOO": "bar"})
    lock = persisted_env.with_name("joidy.env.lock")
    assert lock.is_file()
    assert stat.S_IMODE(lock.stat().st_mode) == 0o600
    # The lock file must be next to .env — never the .env itself — so a
    # stale lock can't wedge a deleted/recreated env file.
    assert lock != persisted_env
    assert os.path.dirname(lock) == os.path.dirname(persisted_env)


def test_env_dir_is_writable_probe(persisted_env):
    assert env_file_module._env_dir_is_writable(persisted_env) is True


def test_env_dir_is_writable_probe_rejects_unwritable_dir(persisted_env, monkeypatch):
    def denied(*args, **kwargs):
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(env_file_module.tempfile, "mkstemp", denied)
    assert env_file_module._env_dir_is_writable(persisted_env) is False


def test_write_env_falls_back_to_in_place_when_dir_rejects_siblings(persisted_env, monkeypatch):
    """A single-file bind mount leaves the env dir unwritable (#2255): the
    .env file itself accepts writes but .env.lock/.tmp/.bak cannot be
    created. write_env must degrade to a locked in-place rewrite instead of
    500ing every caller (POST /config, OAuth token persistence, ...)."""
    persisted_env.write_text("# keep me\nFOO=old\nOTHER=untouched\n")
    monkeypatch.setattr(env_file_module, "_env_dir_is_writable", lambda _p: False)

    write_env({"FOO": "new", "NEW_KEY": "added"})

    env = read_env()
    assert env["FOO"] == "new"
    assert env["NEW_KEY"] == "added"
    assert env["OTHER"] == "untouched"
    text = persisted_env.read_text()
    assert "# keep me" in text
    assert "FOO=new" in text
    # No sibling artifacts are created on the degraded path — and none are
    # required for the write to have landed.
    assert not persisted_env.with_name("joidy.env.lock").exists()
    assert not persisted_env.with_name("joidy.env.tmp").exists()
    assert not persisted_env.with_name("joidy.env.bak").exists()


def test_write_env_degraded_mode_serializes_concurrent_writers(persisted_env, monkeypatch):
    """The in-place fallback still flocks the env file itself, so racing
    writers cannot lose each other's updates."""
    persisted_env.write_text("BASE=keep\n")
    monkeypatch.setattr(env_file_module, "_env_dir_is_writable", lambda _p: False)
    barrier = threading.Barrier(3)
    errors: list[Exception] = []

    def write(key: str, value: str) -> None:
        try:
            barrier.wait()
            write_env({key: value})
        except Exception as exc:  # noqa: BLE001 — collect, assert below
            errors.append(exc)

    t1 = threading.Thread(target=write, args=("KEY_A", "a"))
    t2 = threading.Thread(target=write, args=("KEY_B", "b"))
    t1.start()
    t2.start()
    barrier.wait()
    t1.join()
    t2.join()

    assert errors == []
    env = read_env()
    assert env["BASE"] == "keep"
    assert env["KEY_A"] == "a"
    assert env["KEY_B"] == "b"


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root ignores directory permission bits",
)
def test_write_env_real_readonly_env_dir(persisted_env):
    """End-to-end check with a genuinely unwritable directory: chmod the
    env file's parent to read-only, exactly like the container's root-owned
    /app on a single-file bind mount."""
    persisted_env.write_text("FOO=old\n")
    persisted_env.parent.chmod(0o555)
    try:
        write_env({"FOO": "new"})
    finally:
        persisted_env.parent.chmod(0o755)

    assert read_env()["FOO"] == "new"
