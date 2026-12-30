"""Engine pool sizing (#2276): the API engine must carry explicit QueuePool
bounds because every sync endpoint competes for connections on FastAPI's
threadpool — the defaults (5+10) queued bursts for the 30s default timeout.
"""

import pytest
from config import settings
from database import _pool_kwargs, engine
from sqlalchemy.engine import make_url
from sqlalchemy.pool import QueuePool

_IS_SQLITE = make_url(settings.database_url).get_backend_name() == "sqlite"


def test_pool_kwargs_are_queuepool_only_for_postgres():
    """SQLite test engines use StaticPool/SingletonThreadPool and reject these."""
    if _IS_SQLITE:
        assert _pool_kwargs == {}
    else:
        assert _pool_kwargs == {"pool_size": 20, "max_overflow": 20, "pool_timeout": 10}


@pytest.mark.skipif(_IS_SQLITE, reason="SQLite fallback engine is not a QueuePool")
def test_engine_pool_covers_threadpool_ceiling():
    """anyio's default limiter is 40 threads/worker; the pool must cover it."""
    assert isinstance(engine.pool, QueuePool)
    assert engine.pool.size() == 20
    assert engine.pool._max_overflow == 20
    assert engine.pool.timeout() == 10
