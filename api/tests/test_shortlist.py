"""#1810 — deterministic daily shortlist + adaptive secondary-goal limit.

Two layers under test:

* pure limit/ranking logic (``base_secondary_limit``, ``adaptive_adjustment``,
  ``resolve_secondary_limit``) — the same-input/same-output table of cases;
* ``GET /ritual/shortlist`` and ``build_shortlist`` on seeded DB state —
  candidate reasons (carried_over / due_today / overdue / assigned_today /
  priority / context_match), the degradable daily_sessions fallback, and the
  #1519 read contract: no evaluator, no vault writes, no AI calls.
"""

from datetime import UTC, date, datetime, time, timedelta

import pytest
from models.config import SystemConfig
from models.goal import Goal, GoalContext, GoalState, GoalTemporality
from models.planning import PlanningAssignment
from services import shortlist_service as svc
from services.timezone_utils import get_ritual_day

MODULE_NOW = svc.get_local_now()
TODAY = get_ritual_day(MODULE_NOW)


@pytest.fixture(autouse=True)
def _freeze_shortlist_clock(monkeypatch):
    monkeypatch.setattr(svc, "get_local_now", lambda: MODULE_NOW)


def _goal(db, **kwargs) -> Goal:
    goal = Goal(title=kwargs.pop("title", "goal"), **kwargs)
    db.add(goal)
    db.flush()
    return goal


def _active(db, n: int, **kwargs) -> list[Goal]:
    return [_goal(db, title=f"g{i}", **kwargs) for i in range(n)]


# ─── Pure limit table ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("active", "expected"),
    [
        (0, 2),  # 0 active goals still yields a valid structure
        (1, 2),
        (5, 2),
        (9, 2),  # ceil(9/5) = 2
        (10, 2),
        (11, 3),
        (25, 5),
        (26, 6),
        (30, 6),  # clamp ceiling
        (60, 6),  # 60+ goals stay at the cap
        (120, 6),
    ],
)
def test_base_secondary_limit(active, expected):
    assert svc.base_secondary_limit(active) == expected
    assert 2 <= svc.base_secondary_limit(active) <= 6


@pytest.mark.parametrize(
    ("rate", "expected"),
    [
        (None, 0),  # no history → adaptive step disengaged
        (1.0, 1),
        (0.95, 1),
        (0.91, 1),
        (0.9, 0),  # strictly above 90% only
        (0.75, 0),
        (0.6, 0),  # strictly below 60% only
        (0.59, -1),
        (0.0, -1),
    ],
)
def test_adaptive_adjustment(rate, expected):
    assert svc.adaptive_adjustment(rate) == expected


_K = {"manual_override": None, "completion_rate": None, "capacity_limit": None}


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        # Manual override always wins — even against capacity and history.
        (
            {"active_goal_count": 30, **_K, "manual_override": 4, "completion_rate": 1.0, "capacity_limit": 1},
            (4, "manual"),
        ),
        ({"active_goal_count": 30, **_K, "manual_override": 0}, (0, "manual")),
        # Base stands with no history and no calendar.
        ({"active_goal_count": 0, **_K}, (2, "base")),
        ({"active_goal_count": 1, **_K}, (2, "base")),
        ({"active_goal_count": 60, **_K}, (6, "base")),
        ({"active_goal_count": 25, **_K, "completion_rate": 0.75}, (5, "base")),
        # Adaptive adjusts and stays inside the clamp.
        ({"active_goal_count": 11, **_K, "completion_rate": 0.95}, (4, "adaptive")),
        ({"active_goal_count": 11, **_K, "completion_rate": 0.5}, (2, "adaptive")),
        ({"active_goal_count": 2, **_K, "completion_rate": 0.2}, (2, "adaptive")),  # floor
        ({"active_goal_count": 30, **_K, "completion_rate": 0.95}, (6, "adaptive")),  # ceiling
        # Capacity cap only binds below the running limit.
        ({"active_goal_count": 25, **_K, "capacity_limit": 3}, (3, "capacity")),
        ({"active_goal_count": 25, **_K, "completion_rate": 1.0, "capacity_limit": 2}, (2, "capacity")),
        ({"active_goal_count": 25, **_K, "capacity_limit": 10}, (5, "base")),
        ({"active_goal_count": 25, **_K, "capacity_limit": 0}, (0, "capacity")),
    ],
)
def test_resolve_secondary_limit(kwargs, expected):
    assert svc.resolve_secondary_limit(**kwargs) == expected


def test_limits_stay_bounded():
    """Adaptive step never leaves [2, 6] — sweep the space."""
    for active in range(0, 200, 7):
        for rate in (None, 0.0, 0.59, 0.75, 0.91, 1.0):
            limit, _ = svc.resolve_secondary_limit(
                active_goal_count=active, manual_override=None, completion_rate=rate, capacity_limit=None
            )
            assert 2 <= limit <= 6


# ─── Endpoint behaviour ──────────────────────────────────────────────────────


def test_shortlist_empty(client, db_session):
    """0 active goals returns a valid result."""
    resp = client.get("/ritual/shortlist")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["candidates"] == []
    assert body["primary"] is None
    assert body["secondary"] == []
    assert body["light"] == []
    assert body["limit"] == 2
    assert body["limit_source"] == "base"
    assert body["signals"]["active_goals"] == 0
    assert body["signals"]["calendar_connected"] is False


def test_shortlist_deterministic(client, db_session):
    _active(db_session, 6)
    db_session.commit()
    first = client.get("/ritual/shortlist").json()
    second = client.get("/ritual/shortlist").json()
    # generated_at is the request timestamp — everything else is identical.
    first.pop("generated_at")
    second.pop("generated_at")
    assert first == second


def test_shortlist_reasons_and_order(client, db_session):
    """Reason chain order: carried > due/overdue > assigned > priority."""
    stale = _goal(
        db_session,
        title="overdue-daily",
        temporality=GoalTemporality.DAILY,
        created_at=datetime.now(UTC) - timedelta(days=3),
    )
    assigned = _goal(db_session, title="assigned-today", priority=1)
    db_session.add(PlanningAssignment(date=TODAY, goal_id=assigned.id))
    _goal(db_session, title="due-today", temporality=GoalTemporality.DAILY)
    _goal(db_session, title="plain-priority", priority=9)
    _goal(db_session, title="plain-no-priority")
    _goal(db_session, title="completed-not-listed", state=GoalState.COMPLETED, is_completed=True)
    _goal(db_session, title="inbox-not-listed", state=GoalState.INBOX)
    db_session.commit()

    resp = client.get("/ritual/shortlist")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    by_title = {c["title"]: c for c in body["candidates"]}

    assert "overdue" in by_title["overdue-daily"]["reasons"]
    assert "due_today" in by_title["due-today"]["reasons"]
    assert "assigned_today" in by_title["assigned-today"]["reasons"]
    assert "priority" in by_title["plain-priority"]["reasons"]
    assert "priority" not in by_title["plain-no-priority"]["reasons"]
    assert "completed-not-listed" not in by_title
    assert "inbox-not-listed" not in by_title

    # Ranking: overdue (rank 2) > assigned > priority > nothing.
    titles = [c["title"] for c in body["candidates"]]
    assert titles.index("overdue-daily") < titles.index("assigned-today")
    assert titles.index("assigned-today") < titles.index("plain-priority")
    assert titles.index("plain-priority") < titles.index("plain-no-priority")
    # Day structure: 1 primary + limit secondary + the rest light.
    assert body["primary"]["goal_id"] == stale.id
    assert len(body["secondary"]) == body["limit"]
    assert len(body["light"]) == len(body["candidates"]) - 1 - body["limit"]


def test_shortlist_context_filter(client, db_session):
    """Same context rule as the execution queue: resolved slot + ANY only."""
    _goal(db_session, title="morning-goal", context=GoalContext.MORNING)
    _goal(db_session, title="night-goal", context=GoalContext.NIGHT)
    _goal(db_session, title="any-goal", context=GoalContext.ANY)
    db_session.commit()

    morning = client.get("/ritual/shortlist?context=morning").json()
    titles = {c["title"] for c in morning["candidates"]}
    assert titles == {"morning-goal", "any-goal"}
    assert morning["context"] == "MORNING"
    morning_reasons = {c["title"]: c["reasons"] for c in morning["candidates"]}
    assert "context_match" in morning_reasons["morning-goal"]
    assert "context_match" not in morning_reasons["any-goal"]

    night = client.get("/ritual/shortlist?context=night").json()
    assert {c["title"] for c in night["candidates"]} == {"night-goal", "any-goal"}

    assert client.get("/ritual/shortlist?context=bogus").status_code == 422


def test_shortlist_carries_over_nothing_without_sessions(client, db_session):
    """daily_sessions does not exist on this branch — graceful no-carry-over."""
    _active(db_session, 3)
    db_session.commit()
    body = client.get("/ritual/shortlist").json()
    assert body["signals"]["carry_over"] == 0
    assert all("carried_over" not in c["reasons"] for c in body["candidates"])


def test_shortlist_manual_override(client, db_session):
    _active(db_session, 30)
    db_session.add(SystemConfig(key="user_settings:ritual_secondary_limit", value="4"))
    db_session.commit()
    body = client.get("/ritual/shortlist").json()
    assert body["limit"] == 4
    assert body["limit_source"] == "manual"
    assert len(body["secondary"]) == 4


def test_shortlist_manual_override_invalid_falls_back(client, db_session):
    _active(db_session, 11)  # base = 3
    db_session.add(SystemConfig(key="user_settings:ritual_secondary_limit", value='"unbounded"'))
    db_session.commit()
    body = client.get("/ritual/shortlist").json()
    assert body["limit"] == 3
    assert body["limit_source"] == "base"


def test_shortlist_adaptive_raise(db_session):
    """All 5 goals assigned in the window completed → rate 1.0 → +1."""
    for i in range(5):
        g = _goal(
            db_session,
            title=f"done-{i}",
            state=GoalState.COMPLETED,
            is_completed=True,
            completed_at=datetime.combine(TODAY - timedelta(days=1), time(12), tzinfo=UTC),
        )
        db_session.add(PlanningAssignment(date=TODAY - timedelta(days=1), goal_id=g.id))
    _active(db_session, 11)  # base 3
    db_session.commit()

    body = svc.build_shortlist(db_session, user_id=1)
    assert body["signals"]["chosen_7d"] == 5
    assert body["signals"]["completed_7d"] == 5
    assert body["signals"]["completion_rate"] == 1.0
    assert body["limit"] == 4
    assert body["limit_source"] == "adaptive"


def test_shortlist_adaptive_lower(db_session):
    """5 assigned, none completed → rate 0 → −1, bounded at the floor."""
    for i in range(5):
        g = _goal(db_session, title=f"unfinished-{i}")
        db_session.add(PlanningAssignment(date=TODAY - timedelta(days=2), goal_id=g.id))
    _active(db_session, 10)  # 5 unfinished + 10 = 15 active → base 3
    db_session.commit()

    body = svc.build_shortlist(db_session, user_id=1)
    assert body["signals"]["completion_rate"] == 0.0
    assert body["limit"] == 2
    assert body["limit_source"] == "adaptive"


def test_shortlist_capacity_cap(db_session, monkeypatch):
    """Calendar connected + a day-size event → free time caps the limit."""
    _active(db_session, 30)  # base 6
    db_session.commit()
    monkeypatch.setattr("services.shortlist_service.google_token_service.is_connected", lambda db, user_id=1: True)

    # Freeze the clock inside the workday (same pattern as
    # test_shortlist_capacity_partial_day below): the event spans the frozen
    # "now", so the 08:00–20:00 window is always fully covered. With the old
    # wall-clock event (now-6h → now+12h) a run before 08:00 local left the
    # window's tail uncovered and free_minutes came back > 0 — a time-of-day
    # flake that failed CI runs in the 00:00–08:00 local window.
    real_now = svc.get_local_now()
    fixed_now = real_now.replace(hour=svc.WORKDAY_END_HOUR - 2, minute=0, second=0, microsecond=0)
    monkeypatch.setattr(svc, "get_local_now", lambda: fixed_now)

    from models.google_calendar_event import GoogleCalendarEvent

    # One event covering the rest of the day → zero free minutes.
    event = GoogleCalendarEvent(
        user_id=1,
        calendar_id="primary",
        google_id="evt1",
        all_day=False,
        start_at=(fixed_now - timedelta(hours=6)).astimezone(UTC),
        end_at=(fixed_now + timedelta(hours=12)).astimezone(UTC),
    )
    db_session.add(event)
    db_session.commit()

    body = svc.build_shortlist(db_session, user_id=1)
    assert body["signals"]["calendar_connected"] is True
    assert body["signals"]["free_minutes"] == 0
    assert body["limit"] == 0
    assert body["limit_source"] == "capacity"


def test_shortlist_capacity_partial_day(db_session, monkeypatch):
    """Some free time left → capacity = free ÷ pomodoro, applied if smaller."""
    _active(db_session, 30)  # base 6
    db_session.commit()
    monkeypatch.setattr("services.shortlist_service.google_token_service.is_connected", lambda db, user_id=1: True)

    # Freeze the clock inside the busy block — the free minutes must be
    # exactly the 50-minute tail after the event ends. Any other "now" flakes
    # by time of day: before the block there is extra free time, inside the
    # tail there is less.
    real_now = svc.get_local_now()
    fixed_now = real_now.replace(hour=svc.WORKDAY_END_HOUR - 2, minute=0, second=0, microsecond=0)
    monkeypatch.setattr(svc, "get_local_now", lambda: fixed_now)

    # Block everything except ~50 minutes at the end of the window.
    now_local = svc.get_local_now()
    window_end = datetime.combine(now_local.date(), time(svc.WORKDAY_END_HOUR), tzinfo=now_local.tzinfo)
    from models.google_calendar_event import GoogleCalendarEvent

    db_session.add(
        GoogleCalendarEvent(
            user_id=1,
            calendar_id="primary",
            google_id="evt2",
            all_day=False,
            start_at=(window_end - timedelta(hours=4)).astimezone(UTC),
            end_at=(window_end - timedelta(minutes=50)).astimezone(UTC),
        )
    )
    db_session.commit()

    body = svc.build_shortlist(db_session, user_id=1)
    # 50 free minutes ÷ 25-minute pomodoro = 2 slots.
    assert body["signals"]["free_minutes"] == 50
    assert body["limit"] == 2
    assert body["limit_source"] == "capacity"


def test_shortlist_no_side_effects(client, db_session, tmp_path, monkeypatch):
    """#1519 contract: the read must not evaluate goals or write the vault."""
    calls: list[str] = []
    monkeypatch.setattr("services.goal_service.evaluate_active_goals", lambda *a, **k: calls.append("evaluate"))
    monkeypatch.setattr("services.joidy_vault_writer.write_goal_file", lambda *a, **k: calls.append("vault-write"))
    monkeypatch.setattr("services.joidy_vault_writer.update_goal_file", lambda *a, **k: calls.append("vault-write"))

    _goal(
        db_session,
        title="expired-daily",
        temporality=GoalTemporality.DAILY,
        created_at=datetime.now(UTC) - timedelta(days=3),
    )
    db_session.commit()

    resp = client.get("/ritual/shortlist")
    assert resp.status_code == 200, resp.text
    assert calls == []

    db_session.expire_all()
    goal = db_session.query(Goal).filter_by(title="expired-daily").one()
    assert goal.state == GoalState.ACTIVE  # reported overdue, not failed
    assert not list((tmp_path / "isolated-vault").glob("**/*.md"))


def test_shortlist_requires_auth(client_no_auth):
    assert client_no_auth.get("/ritual/shortlist").status_code == 401


def test_shortlist_never_calls_ai(client, db_session, monkeypatch):
    """The whole path is deterministic — no http call may leave the process."""
    _active(db_session, 3)
    db_session.commit()

    def _boom(*args, **kwargs):
        raise AssertionError("shortlist must not perform HTTP calls")

    monkeypatch.setattr("services.http_client.http_client", _boom)
    resp = client.get("/ritual/shortlist")
    assert resp.status_code == 200, resp.text


def _make_daily_sessions(db_session, rows: list[tuple[int, str, str]]):
    """Stand up a minimal daily_sessions-shaped table (#1808's columns used
    here: user_id, day, plan_json) so the reflected reader can be tested."""
    from sqlalchemy import text

    # INTEGER PRIMARY KEY auto-assigns rowids on SQLite but NOT on
    # PostgreSQL — there the column must be an IDENTITY or every INSERT
    # without an explicit id violates not-null (this exact divergence hid
    # behind the sqlite fallback before CI ran the real pg suite).
    pk = (
        "INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY"
        if db_session.get_bind().dialect.name == "postgresql"
        else "INTEGER PRIMARY KEY"
    )
    db_session.execute(
        text(
            "CREATE TABLE IF NOT EXISTS daily_sessions ("
            # startup_status mirrors the real #1808 schema (NOT NULL) so
            # this harness also works against databases where the real
            # migration already created the table.
            f"id {pk}, user_id INTEGER NOT NULL, day DATE NOT NULL, plan_json JSON, "
            "startup_status VARCHAR(16) NOT NULL)"
        )
    )
    for user_id, day, plan in rows:
        db_session.execute(
            text("INSERT INTO daily_sessions (user_id, day, plan_json, startup_status) VALUES (:u, :d, :p, 'pending')"),
            {"u": user_id, "d": day, "p": plan},
        )
    db_session.commit()


def test_carry_over_reads_previous_session(db_session):
    """When the table exists, explicit carry_over_goal_ids win; dropped lose."""
    _make_daily_sessions(
        db_session,
        [
            (
                1,
                (TODAY - timedelta(days=1)).isoformat(),
                '{"primary_goal_id": 10, "secondary_goal_ids": [11], "carry_over_goal_ids": [12, 13], '
                '"dropped_goal_ids": [13]}',
            ),
            # An older session must not be picked — only the latest before today.
            (1, (TODAY - timedelta(days=3)).isoformat(), '{"carry_over_goal_ids": [99]}'),
            # Another user's session is not ours.
            (2, (TODAY - timedelta(days=1)).isoformat(), '{"carry_over_goal_ids": [98]}'),
        ],
    )
    assert svc._carry_over_goal_ids(db_session, 1, TODAY) == {12}


def test_carry_over_implicit_plan_when_unresolved(db_session):
    """A session closed without a resolution carries its unplayed plan."""
    _make_daily_sessions(
        db_session,
        [
            (
                1,
                (TODAY - timedelta(days=1)).isoformat(),
                '{"primary_goal_id": 10, "secondary_goal_ids": [11, 12], "light_task_ids": [13]}',
            )
        ],
    )
    assert svc._carry_over_goal_ids(db_session, 1, TODAY) == {10, 11, 12, 13}


def test_carry_over_absent_table(db_session):
    """No daily_sessions table → empty set, no error (the common case today)."""
    assert svc._carry_over_goal_ids(db_session, 1, TODAY) == set()


def test_carry_over_candidate_boost(db_session):
    """A carried-over goal lands in the pool even when paused and off-context."""
    _make_daily_sessions(
        db_session,
        # Valid placeholder JSON — the UPDATE below rewrites it with the
        # real goal id (an invalid literal like __GID__ makes PostgreSQL
        # reject the row before the UPDATE ever runs).
        [(1, (TODAY - timedelta(days=1)).isoformat(), '{"carry_over_goal_ids": [0]}')],
    )
    carried = _goal(
        db_session,
        title="carried",
        state=GoalState.PAUSED,  # not ACTIVE — only reachable via carry-over
        context=GoalContext.NIGHT,  # off-context for a morning shortlist
    )
    # Rewrite the plan_json with the real goal id.
    from sqlalchemy import text

    db_session.execute(
        text("UPDATE daily_sessions SET plan_json = :p WHERE user_id = 1"),
        {"p": f'{{"carry_over_goal_ids": [{carried.id}]}}'},
    )
    _goal(db_session, title="normal", context=GoalContext.MORNING)
    db_session.commit()

    body = svc.build_shortlist(db_session, user_id=1, context="morning")
    titles = [c["title"] for c in body["candidates"]]
    assert titles[0] == "carried"  # carry-over outranks everything
    assert "carried_over" in body["candidates"][0]["reasons"]
    assert body["signals"]["carry_over"] == 1


def test_due_rank_windows():
    """Temporality windows mirror the evaluator, read-only."""
    today = date(2026, 3, 14)

    def g(**kw):
        return Goal(title="t", **kw)

    assert svc._due_rank(g(temporality=GoalTemporality.DAILY, created_at=datetime(2026, 3, 14)), today) == 1
    assert svc._due_rank(g(temporality=GoalTemporality.DAILY, created_at=datetime(2026, 3, 13)), today) == 2
    assert svc._due_rank(g(temporality=GoalTemporality.WEEKLY, created_at=datetime(2026, 3, 10)), today) == 0
    assert svc._due_rank(g(temporality=GoalTemporality.WEEKLY, created_at=datetime(2026, 3, 8)), today) == 1
    assert svc._due_rank(g(temporality=GoalTemporality.WEEKLY, created_at=datetime(2026, 3, 7)), today) == 2
    assert svc._due_rank(g(temporality=GoalTemporality.MONTHLY, created_at=datetime(2026, 2, 20)), today) == 0
    assert svc._due_rank(g(temporality=GoalTemporality.MONTHLY, created_at=datetime(2026, 2, 12)), today) == 2
    assert svc._due_rank(g(temporality=GoalTemporality.ANNUAL, created_at=datetime(2026, 1, 5)), today) == 0
    assert svc._due_rank(g(temporality=GoalTemporality.ANNUAL, created_at=datetime(2025, 6, 1)), today) == 2
    assert svc._due_rank(g(temporality=GoalTemporality.ONEOFF, created_at=datetime(2020, 1, 1)), today) == 0


def test_rank_candidates_reason_order():
    """The reason chain sorts lexicographically, then queue order wins ties."""

    def mk(carried, due, assigned, prio, ts=0):
        return {
            "carried_over": carried,
            "due_rank": due,
            "assigned_today": assigned,
            "priority": prio,
            "created_ts": ts,
        }

    a = mk(False, 0, False, 9)  # plain priority 9
    b = mk(False, 2, False, 0)  # overdue
    c = mk(False, 0, True, 0)  # assigned today
    d = mk(True, 0, False, 0)  # carried over
    e = mk(False, 1, True, 5)  # due today AND assigned
    ranked = svc._rank_candidates([a, b, c, d, e])
    assert ranked == [d, b, e, c, a]
