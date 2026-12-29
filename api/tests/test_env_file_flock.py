"""Cross-writer .env serialization between write_env() and joidy.sh (#2350).

The api container receives ``./.env`` as a *single-file* bind mount at
``/app/.env``: the host's ``./.env.lock`` and the container's
``/app/.env.lock`` are different inodes, so the sibling lock file alone can
never serialize a host-side writer against an in-container one. The .env
inode itself is the only lock target both sides share — joidy.sh flocks it
(via ``env_lock_acquire``) for every mutation and rewrites in place so the
mount is never detached by a rename.

These tests simulate exactly that CLI writer (flock on ``.env.lock`` then on
the .env inode, same order, then an in-place append) and pin two things:

* write_env() waits for an externally held .env-inode flock instead of
  reading/writing past it;
* heavily interleaved CLI-style and API-style writes lose no keys.
"""

import fcntl
import os
import threading

from services.env_file import read_env, write_env


def _cli_style_locked_append(env_path, text: str) -> None:
    """Mirror of joidy.sh ``env_lock_acquire`` + in-place mutation.

    Same lock order as write_env(): ``.env.lock`` first, then the .env
    inode — then an in-place append (never a rename, which would swap the
    inode and detach the container's bind mount).
    """
    lock_path = env_path.with_name(env_path.name + ".lock")
    lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    env_fd = os.open(env_path, os.O_RDWR)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        fcntl.flock(env_fd, fcntl.LOCK_EX)
        with open(env_path, "a") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
    finally:
        os.close(env_fd)
        os.close(lock_fd)


def test_write_env_waits_for_env_inode_flock(persisted_env):
    """While a CLI-style writer holds the .env inode flock, write_env() must
    block rather than build its update on a stale snapshot."""
    persisted_env.write_text("BASE=keep\n")
    fd = os.open(persisted_env, os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX)
    done = threading.Event()
    errors: list[Exception] = []

    def writer() -> None:
        try:
            write_env({"NEW_KEY": "v"})
            done.set()
        except Exception as exc:  # noqa: BLE001 — collect, assert below
            errors.append(exc)

    t = threading.Thread(target=writer)
    t.start()
    t.join(timeout=2)
    try:
        assert not done.is_set()  # still blocked on the inode lock
        assert read_env().get("NEW_KEY") is None
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
    t.join(timeout=10)
    assert done.is_set()
    assert errors == []
    env = read_env()
    assert env["BASE"] == "keep"
    assert env["NEW_KEY"] == "v"


def test_interlocked_cli_and_api_writes_lose_no_keys(persisted_env):
    """Acceptance: a /config write racing `joidy up` env mutations cannot
    drop keys in either direction.

    Both writers serialize on the same two locks in the same order, so every
    appended CLI key and every merged API key must survive the interleave.
    """
    persisted_env.write_text("BASE=keep\n")
    n = 30
    barrier = threading.Barrier(2)
    errors: list[Exception] = []

    def api_writer() -> None:
        try:
            barrier.wait()
            for i in range(n):
                write_env({f"API_KEY_{i}": f"a{i}"})
        except Exception as exc:  # noqa: BLE001 — collect, assert below
            errors.append(exc)

    def cli_writer() -> None:
        try:
            barrier.wait()
            for i in range(n):
                _cli_style_locked_append(persisted_env, f"CLI_KEY_{i}=c{i}\n")
        except Exception as exc:  # noqa: BLE001 — collect, assert below
            errors.append(exc)

    t1 = threading.Thread(target=api_writer)
    t2 = threading.Thread(target=cli_writer)
    t1.start()
    t2.start()
    t1.join(timeout=60)
    t2.join(timeout=60)

    assert errors == []
    env = read_env()
    assert env["BASE"] == "keep"
    for i in range(n):
        assert env[f"API_KEY_{i}"] == f"a{i}", f"API_KEY_{i} lost"
        assert env[f"CLI_KEY_{i}"] == f"c{i}", f"CLI_KEY_{i} lost"


def test_interlocked_writes_with_in_place_fallback_lose_no_keys(persisted_env, monkeypatch):
    """Same interleave against the in-place writer path (#2255): the env dir
    rejects siblings, so write_env flocks only the .env inode — the lock the
    CLI shares."""
    import services.env_file as env_file_module

    persisted_env.write_text("BASE=keep\n")
    monkeypatch.setattr(env_file_module, "_env_dir_is_writable", lambda _p: False)
    n = 20
    barrier = threading.Barrier(2)
    errors: list[Exception] = []

    def api_writer() -> None:
        try:
            barrier.wait()
            for i in range(n):
                write_env({f"API_KEY_{i}": f"a{i}"})
        except Exception as exc:  # noqa: BLE001 — collect, assert below
            errors.append(exc)

    def cli_writer() -> None:
        try:
            barrier.wait()
            for i in range(n):
                _cli_style_locked_append(persisted_env, f"CLI_KEY_{i}=c{i}\n")
        except Exception as exc:  # noqa: BLE001 — collect, assert below
            errors.append(exc)

    t1 = threading.Thread(target=api_writer)
    t2 = threading.Thread(target=cli_writer)
    t1.start()
    t2.start()
    t1.join(timeout=60)
    t2.join(timeout=60)

    assert errors == []
    env = read_env()
    for i in range(n):
        assert env[f"API_KEY_{i}"] == f"a{i}", f"API_KEY_{i} lost"
        assert env[f"CLI_KEY_{i}"] == f"c{i}", f"CLI_KEY_{i} lost"
