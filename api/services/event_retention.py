"""Retention pruning for append-only event tables (#2279).

Strategy: rows older than each table's window are hard-deleted once per UTC
day on the goal-evaluation cadence (the 60s background loop in ``main.py``
calls ``run_daily_retention_prune`` via ``run_goal_evaluation_pass``). The
last-run date is persisted in ``system_config`` so a restart doesn't re-run
the pass, and each pruned table carries a standalone ``created_at`` index
(migration ``x7y8z9a0b1c2``) so the DELETE is a range scan, not a seq scan.

Windows are conservative defaults — observability/audit value drops fast
while the raw payloads (Telegram message text, GitHub webhook JSON) keep
growing:

- ``telegram_events``: 30 days — webhook audit/retry-dedup log.
- ``github_events``: 90 days — webhook payload mirror used by analytics.
- ``usage_events``: 90 days — in-app analytics events.

``xp_events`` is deliberately NOT pruned: it is the authoritative XP ledger
— note deletion reconciles lifetime awards against it (#1828) and the
within-day decay reads recent rows — so pruning it would break XP reversal
and audit history.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import cast

from models.github import GitHubEvent
from models.telegram_event import TelegramEvent
from models.usage_event import UsageEvent
from repositories import ConfigRepository
from sqlalchemy import delete
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# Retention window per table, in days.
RETENTION_DAYS: dict[str, int] = {
    "telegram_events": 30,
    "github_events": 90,
    "usage_events": 90,
}

# system_config key holding the ISO date of the last completed pass.
LAST_RUN_CONFIG_KEY = "event_retention:last_prune_date"


# Concrete model classes (not bare ``type``) so mypy sees the ``created_at``
# mapped column on each table in the prune loop.
_RetentionModel = type[TelegramEvent] | type[GitHubEvent] | type[UsageEvent]


def _models() -> dict[str, _RetentionModel]:
    return {
        "telegram_events": TelegramEvent,
        "github_events": GitHubEvent,
        "usage_events": UsageEvent,
    }


def prune_event_tables(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    """Delete rows older than each table's retention window.

    ``now`` is the reference instant (defaults to naive UTC, matching the
    ``func.now()``-backed naive ``created_at`` columns); injectable for
    tests — a naive value is read as UTC already. Returns
    ``{table: rows_deleted}`` and commits.
    """
    if now is None:
        now_utc = datetime.now(UTC).replace(tzinfo=None)
    elif now.tzinfo is None:
        now_utc = now
    else:
        now_utc = now.astimezone(UTC).replace(tzinfo=None)
    deleted: dict[str, int] = {}
    for table, model in _models().items():
        cutoff = now_utc - timedelta(days=RETENTION_DAYS[table])
        result = cast(
            CursorResult,
            db.execute(delete(model).where(model.created_at < cutoff)),
        )
        deleted[table] = result.rowcount or 0
    db.commit()
    return deleted


def run_daily_retention_prune(db: Session) -> dict[str, int] | None:
    """Run ``prune_event_tables`` at most once per UTC day.

    The gate lives in ``system_config`` so restarts don't re-trigger the
    pass. Returns the per-table delete counts when a pass ran, ``None``
    when today's pass already completed.
    """
    today = datetime.now(UTC).date().isoformat()
    config = ConfigRepository(db)
    if config.get(LAST_RUN_CONFIG_KEY) == today:
        return None
    deleted = prune_event_tables(db)
    config.set(LAST_RUN_CONFIG_KEY, today)
    db.commit()
    if any(deleted.values()):
        logger.info("event retention prune deleted rows: %s", deleted)
    return deleted
