"""Tests for the event-table retention pruning service (#2279).

Covers the per-table windows in ``services.event_retention``: rows older
than each window are deleted, recent rows survive, ``xp_events`` is never
touched (authoritative XP ledger, #1828), and the once-per-day gate
persisted in ``system_config`` is honored.

Isolation note: marker values (event types, message text, repo full_name)
are unique per run so committed residue from the local SQLite fallback
cannot skew the filtered assertions — same convention as
``test_telegram_service.py``.
"""

import contextlib
import uuid
from datetime import UTC, datetime, timedelta
from unittest import mock

import database
from models.config import SystemConfig
from models.gamification import XPEvent
from models.github import GitHubEvent, GitHubEventType, GitHubRepo
from models.telegram_event import TelegramEvent
from models.usage_event import UsageEvent
from services import event_retention as er
from services import goal_service
from sqlalchemy.orm import Session


def _marker() -> str:
    return f"retention-{uuid.uuid4().hex[:8]}"


def _clear_gate(db_session: Session) -> None:
    """Force the daily gate open regardless of residue from earlier tests."""
    db_session.query(SystemConfig).filter(SystemConfig.key == er.LAST_RUN_CONFIG_KEY).delete(synchronize_session=False)
    db_session.commit()


def _make_repo(db_session: Session) -> GitHubRepo:
    repo = GitHubRepo(name="retention", full_name=f"test/{_marker()}", url="https://example.test")
    db_session.add(repo)
    db_session.flush()
    return repo


def test_prune_deletes_only_rows_older_than_each_window(db_session):
    now = datetime.now(UTC).replace(tzinfo=None)
    old = now - timedelta(days=400)
    recent = now - timedelta(days=1)
    marker = _marker()
    repo = _make_repo(db_session)

    db_session.add_all(
        [
            TelegramEvent(command=marker, message_text="old", created_at=old),
            TelegramEvent(command=marker, message_text="new", created_at=recent),
            UsageEvent(user_id=1, event_type=marker, created_at=old),
            UsageEvent(user_id=1, event_type=marker, created_at=recent),
            GitHubEvent(
                repo_id=repo.id,
                event_type=GitHubEventType.PUSH,
                action=marker,
                sender="old",
                created_at=old,
            ),
            GitHubEvent(
                repo_id=repo.id,
                event_type=GitHubEventType.PUSH,
                action=marker,
                sender="new",
                created_at=recent,
            ),
        ]
    )
    db_session.commit()

    deleted = er.prune_event_tables(db_session, now=now)

    assert deleted == {"telegram_events": 1, "github_events": 1, "usage_events": 1}
    tg_left = {e.message_text for e in db_session.query(TelegramEvent).filter_by(command=marker)}
    assert tg_left == {"new"}
    ue_left = db_session.query(UsageEvent).filter_by(event_type=marker).count()
    assert ue_left == 1
    gh_left = {e.sender for e in db_session.query(GitHubEvent).filter_by(action=marker)}
    assert gh_left == {"new"}


def test_prune_respects_per_table_windows(db_session):
    """A row between two windows must survive in the longer-window table."""
    now = datetime.now(UTC).replace(tzinfo=None)
    age = now - timedelta(days=60)  # past telegram (30d), inside github/usage (90d)
    marker = _marker()
    repo = _make_repo(db_session)

    db_session.add_all(
        [
            TelegramEvent(command=marker, created_at=age),
            UsageEvent(user_id=1, event_type=marker, created_at=age),
            GitHubEvent(
                repo_id=repo.id,
                event_type=GitHubEventType.PUSH,
                action=marker,
                sender="x",
                created_at=age,
            ),
        ]
    )
    db_session.commit()

    deleted = er.prune_event_tables(db_session, now=now)

    assert deleted["telegram_events"] == 1
    assert deleted["usage_events"] == 0
    assert deleted["github_events"] == 0


def test_prune_never_touches_xp_events(db_session):
    """xp_events is the XP-reversal ledger (#1828) — exempt from pruning."""
    now = datetime.now(UTC).replace(tzinfo=None)
    marker = _marker()
    db_session.add(XPEvent(event_type=marker, xp=10, created_at=now - timedelta(days=3650)))
    db_session.commit()

    er.prune_event_tables(db_session, now=now)

    assert db_session.query(XPEvent).filter_by(event_type=marker).count() == 1
    assert "xp_events" not in er.RETENTION_DAYS


def test_daily_prune_runs_at_most_once_per_day(db_session):
    _clear_gate(db_session)
    today = datetime.now(UTC).date().isoformat()

    first = er.run_daily_retention_prune(db_session)
    assert first is not None
    assert set(first) == set(er.RETENTION_DAYS)

    stored = db_session.query(SystemConfig).filter(SystemConfig.key == er.LAST_RUN_CONFIG_KEY).one()
    assert stored.value == today

    # Same day → gated out.
    assert er.run_daily_retention_prune(db_session) is None


def test_daily_prune_runs_again_next_day(db_session):
    _clear_gate(db_session)
    yesterday = (datetime.now(UTC).date() - timedelta(days=1)).isoformat()
    db_session.add(SystemConfig(key=er.LAST_RUN_CONFIG_KEY, value=yesterday))
    db_session.commit()

    assert er.run_daily_retention_prune(db_session) is not None
    stored = db_session.query(SystemConfig).filter(SystemConfig.key == er.LAST_RUN_CONFIG_KEY).one()
    assert stored.value == datetime.now(UTC).date().isoformat()


def test_goal_eval_pass_survives_retention_failure(db_session, monkeypatch):
    """A retention error must not propagate and fail the goal pass (#2279)."""
    monkeypatch.setattr(database, "SessionLocal", lambda: contextlib.nullcontext(db_session))
    monkeypatch.setattr(er, "run_daily_retention_prune", mock.Mock(side_effect=RuntimeError("boom")))

    goal_service.run_goal_evaluation_pass()  # must not raise
    er.run_daily_retention_prune.assert_called_once()
