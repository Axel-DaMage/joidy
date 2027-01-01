import os
import re
import sys
import tempfile
import types
import warnings
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

# sqlite_vec is only needed for the local SQLite fallback. Stub it before
# importing app modules so pgvector's Vector type doesn't blow up on SQLite.
# In CI we run against real PostgreSQL + pgvector (see .github/workflows/ci.yml,
# #409), so this stub is a no-op there.
if "sqlite_vec" not in sys.modules:
    _stub = types.ModuleType("sqlite_vec")
    _stub.__dict__["load"] = lambda _conn: None
    sys.modules["sqlite_vec"] = _stub

# Hermeticity against a populated .env (#991): services.env_file re-reads the
# deployment's .env from disk on every get_persisted()/read_env() call, and
# auth_service._effective_auth_password()/_effective_secret_key() consult it
# before env vars — so a developer's real .env (AUTH_PASSWORD, SECRET_KEY,
# VAULT_WEBHOOK_SECRET) used to leak into the suite where fixtures could not
# override it. Point JOIDY_ENV_FILE at an isolated empty file BEFORE importing
# app modules: config.Settings reads it at import time and env_file resolves it
# dynamically on every call. Tests that need persisted values opt in via the
# `persisted_env` fixture below.
_TEST_ENV_FILE = Path(tempfile.mkdtemp(prefix="joidy-test-env-")) / ".env"
_TEST_ENV_FILE.write_text("")
os.environ["JOIDY_ENV_FILE"] = str(_TEST_ENV_FILE)

# Mark every test process as APP_ENV=test BEFORE any app module (config,
# main, ...) is imported. Forced (not setdefault) and placed above every
# other import on purpose: the dev compose overlay exports APP_ENV=development
# and `docker compose run` passes service env down, which used to win over
# setdefault — Settings() was then constructed with app_env="development" and
# the lifespan's vault auto-restore (#1158) seeded REAL goals from the
# mounted /vault into the test DB, failing test_list_goals_empty and
# test_get_system_stats locally while CI (which exports APP_ENV=test)
# stayed green.
os.environ["APP_ENV"] = "test"

# INTERNAL_SECRET is injected by the compose `environment:` block (from the
# developer's real .env) into `docker compose run api` shells — same leak
# class as APP_ENV above. A real value makes internal service-to-service
# routers (collaboration, internal agent tools) demand credentials the
# loopback dev bypass exists to replace (#1277), and every unauthenticated
# internal-endpoint test 401s locally while CI (no compose env) stays green.
# Tests that need a configured secret opt in by monkeypatching
# settings.internal_secret or writing the persisted env file.
os.environ.pop("INTERNAL_SECRET", None)

# Vault confinement (#1362) resolves source_path against
# settings.vault_path; webhook/sync tests use ``/vault/...``
# paths, so the suite needs a configured vault root. In the dev stack
# /vault is a bind mount of the user's REAL vault, so vault-bound
# writes (write_to_vault, /vault/write-*) used to leak files into real user
# data and leave residue that failed the next run — the notes router
# rejects a create whose target file exists but is owned by no note
# (#1463). CI has no /vault mount so writes simply no-op'd there, masking
# the coupling. FORCED (not setdefault) because compose injects
# JOIDY_VAULT_PATH=/vault into the container. The canonical
# ``/vault/...`` source_path domain still works: the autouse
# ``_isolated_vault`` fixture below aliases it onto each test's root.
os.environ["JOIDY_VAULT_PATH"] = tempfile.mkdtemp(prefix="joidy-test-vault-")

# Test-only bcrypt cost (#996). Hash strength is irrelevant under test and
# bcrypt's default (12 rounds) made auth tests the slowest single test in the
# suite. Must be set before app modules import `config.settings`, which reads
# BCRYPT_ROUNDS once at Settings construction time. Overridable by exporting
# BCRYPT_ROUNDS explicitly.
os.environ.setdefault("BCRYPT_ROUNDS", "4")

# SECRET_KEY backs every EncryptedText column: the Fernet key is derived from
# it at write/read time. CI exports SECRET_KEY; the dev containers only carry
# it inside the bind-mounted /app/.env — which the JOIDY_ENV_FILE override
# above deliberately isolates away — so without a fallback every encrypted
# write raised "SECRET_KEY not configured" (#1463). setdefault keeps a
# deliberate export (e.g. CI's ci-secret-not-for-production) winning.
os.environ.setdefault("SECRET_KEY", "joidy-test-secret-key-not-for-production")

# Deterministic feature flags for the shared `app` imported below. These are
# FORCED (not setdefault) because docker compose injects the same env vars
# into the dev containers — where setdefault would lose to the deployment's
# values and leave the suite coupled to live-stack state (#1463):
# - POWER_MANAGEMENT_ENABLED: registers the real /system/power routes in the
#   route table at `import main` (#1278); the disabled-mode stub is exercised
#   standalone on a throwaway app in test_routers_system.py.
# - AI_SERVICE_URL: the suite must never depend on a live ai-service.
#   Unmocked calls (e.g. trigger_embedding's health probe fired by note
#   creates) fail fast against a dead address instead of hitting the real
#   service; tests that exercise AI behaviour mock the service's
#   http_client explicitly.
os.environ["POWER_MANAGEMENT_ENABLED"] = "true"
os.environ["AI_SERVICE_URL"] = "http://127.0.0.1:1"
os.environ["YJS_URL"] = "http://127.0.0.1:1"

# The dev container exports UPLOAD_DIR=/data/uploads — a root-owned dir the
# uid-1000 test process cannot write, so every upload endpoint 500'd
# (#1463). Redirect to a writable tmpdir before `import main` resolves
# settings.upload_dir and mounts the StaticFiles route.
os.environ["UPLOAD_DIR"] = tempfile.mkdtemp(prefix="joidy-test-uploads-")

# Safety: only allow destructive TRUNCATE on databases whose name contains
# "test" to prevent accidentally wiping a shared dev/production database (#503).
from urllib.parse import urlparse, urlunparse

_DATABASE_URL = os.getenv("DATABASE_URL", "")
_USE_POSTGRES = _DATABASE_URL.startswith("postgresql")
_DB_NAME = urlparse(_DATABASE_URL).path.lstrip("/") if _USE_POSTGRES else ""

# pytest-xdist sets PYTEST_XDIST_WORKER ("gw0", "gw1", ...) inside each worker
# process; it is unset for the controller and for non-xdist runs.
_WORKER_ID = os.getenv("PYTEST_XDIST_WORKER", "")


def _ensure_database(admin_url: str, db_name: str) -> str:
    """Create ``db_name`` on the server if missing; return a URL pointing at it.

    CREATE DATABASE cannot run inside a transaction, hence AUTOCOMMIT. We
    connect to the database already present in ``admin_url`` purely as an
    entry point to the server.
    """
    # ``db_name`` comes from the env-derived DATABASE_URL path and is
    # interpolated into a CREATE DATABASE below — reject anything that is
    # not a plain identifier so a crafted URL cannot break out of the
    # quoted name (CI-trusted, but cheap to enforce, #1332).
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", db_name):
        raise ValueError(f"Refusing to create database with non-identifier name: {db_name!r}")
    parsed = urlparse(admin_url)
    new_url = urlunparse(parsed._replace(path=f"/{db_name}"))
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as conn:
            exists = conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": db_name}).scalar()
            if not exists:
                try:
                    conn.execute(text(f'CREATE DATABASE "{db_name}"'))
                except Exception:
                    # Tolerate a concurrent CREATE DATABASE raced by another
                    # pytest process; only re-raise if the DB still isn't there.
                    exists = conn.execute(
                        text("SELECT 1 FROM pg_database WHERE datname = :name"),
                        {"name": db_name},
                    ).scalar()
                    if not exists:
                        raise
    finally:
        admin_engine.dispose()
    return new_url


# Must run before importing app modules: database.py builds its engine from
# settings.database_url at import time, so redirecting afterwards would leave
# every SessionLocal() (background tasks, services) pointed at the live DB.
#
# Two derivations from the incoming DATABASE_URL (#996):
# 1. If it doesn't name a test database, redirect to a sibling ``<db>_test``
#    database (created on demand) so isolation holds for `make test-api`,
#    `docker compose run` and bare `pytest` alike — without this the #503
#    guard below refuses to wipe, leaving tests both failing on accumulated
#    state and writing fixtures into real user data (#626).
# 2. Under pytest-xdist each worker gets its own database
#    (``joidy_test_gw0``, ``joidy_test_gw1``, ...) so `-n auto` runs in
#    parallel without workers truncating each other's tables.
if _USE_POSTGRES and _DB_NAME:
    _target_db = _DB_NAME if "test" in _DB_NAME.lower() else f"{_DB_NAME}_test"
    if _WORKER_ID:
        _target_db = f"{_target_db}_{_WORKER_ID}"
    if _target_db != _DB_NAME:
        _DATABASE_URL = _ensure_database(_DATABASE_URL, _target_db)
        _DB_NAME = _target_db
        os.environ["DATABASE_URL"] = _DATABASE_URL

_CAN_DROP = "test" in _DB_NAME.lower() if _DB_NAME else False

# Wiping is safe when the DB is either a *_test postgres schema or the
# throwaway in-memory SQLite fallback — both are test-only by construction.
_CAN_WIPE = _CAN_DROP or not _USE_POSTGRES

import main as main_module
from database import Base, get_db
from fastapi.testclient import TestClient
from main import app
from middleware.rate_limit import _default_limiter
from services.auth_service import get_current_user, get_current_user_or_internal

# Prevent the app lifespan from running Alembic migrations during tests. The
# test fixture creates the schema directly via Base.metadata.create_all(), and
# running migrations on the same DB would conflict (table-already-exists) and
# pull in migration history that isn't relevant to unit/e2e tests.
main_module.init_db = lambda: None


def _wipe_all_tables(engine) -> None:
    """Delete all rows while keeping the schema (cheap drop_all replacement).

    Guards the same accumulated-state protections the old per-test
    drop_all provided (#626): catches writes that escape the per-test
    transaction — ``SessionLocal`` background-task paths, ``real_commit``
    tests, or residue from an aborted previous run.
    """
    if not _CAN_WIPE:
        warnings.warn(
            f"Skipping table wipe for non-test database '{_DB_NAME}'. "
            "Use a database with 'test' in the name for test isolation.",
            RuntimeWarning,
            stacklevel=2,
        )
        return
    if _USE_POSTGRES:
        names = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
        if names:
            with engine.begin() as conn:
                conn.execute(text(f"TRUNCATE TABLE {names} RESTART IDENTITY CASCADE"))
    else:
        with engine.begin() as conn:
            for table in reversed(Base.metadata.sorted_tables):
                conn.execute(table.delete())


def _has_committed_rows(engine) -> bool:
    """True if any table holds committed (i.e. leaked-out-of-transaction) rows.

    ``EXISTS (...) LIMIT 1`` short-circuits on the first non-empty table, so
    the probe costs ~1ms when the suite is clean — unlike a blanket TRUNCATE,
    which takes ~0.5s on all 24 tables and would reintroduce the per-test
    fixture tax (#996).
    """
    clauses = " OR ".join(f'EXISTS (SELECT 1 FROM "{t.name}" LIMIT 1)' for t in Base.metadata.sorted_tables)
    if not clauses:
        return False
    with engine.connect() as conn:
        return bool(conn.execute(text(f"SELECT {clauses}")).scalar())


@pytest.fixture(scope="session")
def _db_engine():
    """Session-scoped engine with the schema created exactly once.

    The previous fixture ran ``Base.metadata.drop_all``/``create_all`` per
    test — ~1.1s of DDL against PostgreSQL for every single test, the
    dominant cost of the suite (#996). The schema is identical for all tests,
    so it is built once here; per-test isolation comes from ``db_session``
    rolling back a SAVEPOINT-scoped transaction instead.

    In CI (DATABASE_URL=postgresql://...) this runs against a real PostgreSQL
    instance with pgvector, so tests catch PG-specific bugs (#409) — the
    SQLite fallback previously masked issues like #398/#399/#400. Locally,
    when no DATABASE_URL is set, it falls back to an in-memory SQLite DB.
    """
    import models  # noqa: F401

    if _USE_POSTGRES:
        engine = create_engine(_DATABASE_URL, pool_pre_ping=True)
        with engine.connect() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            conn.commit()
        if _CAN_DROP:
            # A test DB persisted in a volume keeps tables from an older
            # model state; create_all never alters existing tables, so any
            # schema-changing merge would fail the whole suite with
            # UndefinedColumn errors (#1158). Rebuild once per session — the
            # per-test SAVEPOINT isolation of #996 is unaffected.
            Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        # A crashed earlier run may have left committed rows behind; start
        # the session from a clean slate (probe is ~1ms on empty tables).
        if _has_committed_rows(engine):
            _wipe_all_tables(engine)
    else:
        # SQLAlchemy 2.1+ requires StaticPool's `creator`; use poolclass so
        # create_engine injects the dialect creator itself.
        from sqlalchemy.pool import StaticPool

        engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)

    yield engine
    engine.dispose()


@pytest.fixture
def db_session(request, _db_engine):
    """Per-test isolated session via a SAVEPOINT-wrapped outer transaction.

    The test runs inside a real transaction that is rolled back at teardown;
    the session joins it with ``join_transaction_mode="create_savepoint"`` so
    ``commit()``/``rollback()`` calls inside tested code release/roll back a
    SAVEPOINT instead of touching the outer transaction — app code that
    commits still works, and nothing persists past the test (#996).

    Tests that genuinely need commits visible to other connections can opt
    out with ``@pytest.mark.real_commit``: they get a plain engine-bound
    session and a full table wipe around the test — before it runs and on
    teardown. The setup wipe matters under xdist: a prior test on the same
    worker can leave committed rows behind (raw ``SessionLocal`` paths like
    the /config/setup user seeding never join a fixture transaction), and a
    blind ``add`` of a seed row would then hit a UniqueViolation (#2595).
    """
    _clear_app_caches()
    if request.node.get_closest_marker("real_commit"):
        _wipe_all_tables(_db_engine)
        session = sessionmaker(bind=_db_engine)()
        try:
            yield session
        finally:
            session.close()
            _wipe_all_tables(_db_engine)
            _clear_app_caches()
        return

    conn = _db_engine.connect()
    outer_txn = conn.begin()
    if not _USE_POSTGRES:
        # pysqlite's ``do_begin`` is a no-op — SQLAlchemy relies on the driver's
        # implicit begin-before-DML, but Python 3.12's statement interception
        # swallows the fixture's SAVEPOINT statements, so every ``commit()``
        # silently autocommits and ``outer_txn.rollback()`` reverts nothing.
        # Open the real outer transaction at the DBAPI level; the session's
        # SAVEPOINT/RELEASE then nest correctly inside it.
        conn.connection.dbapi_connection.execute("BEGIN")
    session = Session(bind=conn, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        if outer_txn.is_active:
            outer_txn.rollback()
        conn.close()
        # Rollback already reverts everything the fixture session wrote; only
        # pay for a table wipe when writes escaped the transaction (SessionLocal
        # background paths) or an earlier run left committed residue.
        if _CAN_WIPE and _has_committed_rows(_db_engine):
            _wipe_all_tables(_db_engine)
        _clear_app_caches()


def _clear_app_caches() -> None:
    """Drop in-process TTL caches between tests (issue #1099 follow-up).

    ``services.response_cache`` caches live for the lifetime of the pytest
    *process* and are NOT invalidated by the per-test savepoint rollback:
    e.g. ``GET /tags/`` decorates the list with ``@ttl_cache``, so a note
    (and tag) created by an earlier test in the same worker surfaced in a
    later ``test_list_tags_empty`` depending on xdist shard order — a
    phantom committed row that never left the DB.
    """
    try:
        from services.response_cache import clear_api_caches

        clear_api_caches()
    except Exception:
        pass


@pytest.fixture(autouse=True, scope="session")
def _disable_rate_limits():
    _default_limiter.requests_per_minute = 10_000
    _default_limiter.auth_requests_per_minute = 10_000
    _default_limiter.strict_requests_per_minute = 10_000
    _default_limiter.login_max_failures = 10_000


@pytest.fixture(autouse=True)
def _restore_mutable_settings(monkeypatch):
    """Restore process-global ``config.settings`` mutated by endpoints under test.

    /config and /config/setup write values into ``settings`` in place; without
    a per-test restore a posted ``vault_path`` poisons vault
    confinement for every later test in the same xdist worker.
    """
    import config as _config

    for attr in (
        "vault_path",
        "auth_password",
        "secret_key",
        "ritual_day_cutoff_hour",
        "daily_notes_folder",
        "vault_objectives_folder",
        "vault_skills_folder",
        "vault_attachments_folder",
        "google_gmail_pubsub_topic",
    ):
        monkeypatch.setattr(_config.settings, attr, getattr(_config.settings, attr))


@pytest.fixture(autouse=True)
def _isolated_env_file(tmp_path, monkeypatch):
    """Give every test its own empty persisted .env (#991).

    Complements the session-level JOIDY_ENV_FILE above: even if a test (or an
    endpoint under test) writes through write_env(), the values land in a
    per-test tmp file and cannot leak into other tests.
    """
    env_path = tmp_path / "joidy.env"
    env_path.write_text("")
    monkeypatch.setenv("JOIDY_ENV_FILE", str(env_path))
    return env_path


@pytest.fixture(autouse=True)
def _ai_service_available(monkeypatch):
    """Report a healthy, fully-configured ai-service to the runtime gate (#1697).

    ``ai_module_available()`` / ``_embeddings_available()`` probe the
    ai-service ``/health`` endpoint through ``services.ai_status``; the test
    suite has no ai-service, so without this stub every AI-gated endpoint
    would answer ``disabled``. Tests exercise the disabled path by
    monkeypatching ``config.settings.ai_service_enabled`` (checked before the
    probe) or the probe itself. Both import sites are patched because
    ``from services.ai_status import ai_service_health`` binds the name in
    each importer.
    """

    async def _healthy() -> dict:
        return {"ai_enabled": True, "llm_available": True, "embedding_available": True}

    monkeypatch.setattr("services.ai_status.ai_service_health", _healthy)
    monkeypatch.setattr("services.embedding_service.ai_service_health", _healthy)


@pytest.fixture(autouse=True)
def _isolated_vault(tmp_path, monkeypatch):
    """Per-test throwaway vault root + ``/vault`` domain alias (#1463).

    Stored ``source_path`` values keep the canonical container domain
    (``/vault/note.md``) — ``normalize_source_path`` is untouched — but
    every filesystem access that goes through ``resolve_confined_source_path``
    is redirected under a fresh tmp_path: note/vault writes never touch a
    mounted real vault, and the "existing file must be owned by a note"
    check in the notes router sees no cross-test residue. The alias is
    installed at each importer because ``from services.vault_paths import
    resolve_confined_source_path`` binds the name at import time.
    """
    # Named distinctly from the ``vault`` tmp dir test_vault_confinement's
    # fixture creates under the same tmp_path.
    vault = tmp_path / "isolated-vault"
    vault.mkdir()
    monkeypatch.setattr("config.settings.vault_path", str(vault))

    import services.vault_paths as _vp

    real_resolve = _vp.resolve_confined_source_path
    vault_prefix = "/vault/"

    def _resolve(path, **kwargs):
        if path:
            s = str(path).strip()
            if s.startswith(vault_prefix):
                return real_resolve(_vp.get_effective_vault_path() + s[len("/vault") :], **kwargs)
        return real_resolve(path, **kwargs)

    for module_name in (
        "routers.notes",
        "routers.vault",
        "services.note_service",
        "services.notion_import",
        "services.sync_service",
        "services.webhook_sync",
    ):
        monkeypatch.setattr(f"{module_name}.resolve_confined_source_path", _resolve)


@pytest.fixture
def persisted_env(_isolated_env_file):
    """Opt-in access to the test's persisted .env file.

    Tests that exercise get_persisted()/read_env()/write_env() behaviour seed
    values by writing ``KEY=value`` lines to the returned Path (or by calling
    write_env(), which resolves the same file). Nothing reads the deployment's
    real .env (#991).
    """
    return _isolated_env_file


@pytest.fixture
def worker_headers(persisted_env):
    """Authorization header the internal services (worker) send.

    Trust headers (``X-From-Vault``, ``X-Bulk-Import``) and vault/import
    note provenance are honored only for requests authenticated with
    INTERNAL_API_TOKEN (#1332), so tests simulating the vault watcher must
    present that credential.
    """
    persisted_env.write_text("INTERNAL_API_TOKEN=test-internal-token\n")
    return {"Authorization": "Bearer test-internal-token"}


@pytest.fixture
def client(db_session):
    def override_get_db():
        yield db_session

    def override_get_current_user():
        return 1  # Fake user ID for tests

    original_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user
    app.dependency_overrides[get_current_user_or_internal] = override_get_current_user

    # The TestClient default peer ("testclient") is NOT a loopback IP — since
    # #1282 the dev auth bypass applies to loopback clients only, so tests
    # that exercise it (dev-mode /ws, /webhook/vault) must present a
    # loopback peer address explicitly.

    with TestClient(app, client=("127.0.0.1", 50000)) as test_client:
        yield test_client

    app.dependency_overrides.clear()
    app.dependency_overrides.update(original_overrides)


@pytest.fixture
def client_no_auth():
    def override_get_current_user():
        from fastapi import HTTPException, status

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    original_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[get_current_user] = override_get_current_user
    app.dependency_overrides[get_current_user_or_internal] = override_get_current_user

    with TestClient(app, client=("127.0.0.1", 50000)) as test_client:
        yield test_client

    app.dependency_overrides.clear()
    app.dependency_overrides.update(original_overrides)


@pytest.fixture
def query_counter():
    """Return the :func:`tests.query_counter.count_queries` context manager."""
    from tests.query_counter import count_queries

    return count_queries


@pytest.fixture
def assert_num_queries():
    """Return the :func:`tests.query_counter.assert_max_queries` context manager."""
    from tests.query_counter import assert_max_queries

    return assert_max_queries
