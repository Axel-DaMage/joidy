#!/usr/bin/env python3
"""XP economy simulator (#1828) — DB-free pacing check.

Simulates 12 months of parameterized personas against the *same* pure math
the engine runs (``api/services/xp_curve.py``): geometric 1–100 level curve,
within-day per-type diminishing returns, first-meaningful-event daily bonus,
substance floors, meaningful-action streak with grace + freeze mechanics and
scaled milestone XP. Nothing touches a database — the persona day functions
emit the event stream ``process_event`` would see and the sim replays the
economy rules over it.

Run:  ``python3 scripts/xp_economy_sim.py``

Exit code is non-zero when the economy drifts out of its pacing targets:

- the genuine ``median`` persona must reach level 100 in 6–12 months;
- the ``power`` persona must NOT reach it faster than ~5 months (the whole
  point of the curve + decay is that raw volume cannot buy the endgame);
- every ``farmer_*`` persona must gain <= 5% of what the median gains.
"""

import sys
from dataclasses import dataclass, field
from pathlib import Path

# Import the pure economy math — identical functions the engine calls.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "api"))
from services.xp_curve import (  # noqa: E402
    DEFAULT_CURVE_BASE_XP,
    DEFAULT_CURVE_GROWTH,
    DEFAULT_DECAY_FACTOR,
    DEFAULT_DECAY_FREE_AFTER,
    DEFAULT_MIN_NOTE_CHARS,
    MAX_LEVEL,
    cumulative_xp_for_level,
    level_for_xp,
    weighted_xp,
)

DAYS = 365

# Mirror of gamification_engine.DEFAULT_XP_TABLE — kept as a literal so the
# script runs with zero app imports. api/tests/test_xp_economy.py asserts
# this copy cannot drift from the real table (when the tree is available).
XP_TABLE = {
    "note_created": 10,
    "note_edited": 5,
    "tag_added": 3,
    "pomodoro_completed": 15,
    "goal_completed": 50,
    "calendar_task_completed": 5,
    # The app-open ping awards 0 on its own (#1828): xp_daily_activity=15 is
    # only paid as the first-meaningful-event bonus below (DAILY_BONUS_XP).
    "daily_activity": 0,
    "day_fully_planned": 15,
    "ritual_startup_completed": 10,
    "ritual_startup_fast": 5,
    "ritual_primary_completed": 40,
    "ritual_day_closed": 10,
}
DAILY_BONUS_XP = 15  # first meaningful event of the day (xp_daily_activity)
STREAK_MILESTONE_XP = {7: 75, 30: 300, 100: 1000, 365: 4000}
GRACE_PERIOD_DAYS = 1
FREEZE_PER_MILESTONE = 1
FREEZE_MAX_STOCK = 3

STREAK_ADVANCING = frozenset(
    {
        "note_created",
        "note_edited",
        "tag_added",
        "pomodoro_completed",
        "goal_completed",
        "calendar_task_completed",
        "day_fully_planned",
        "ritual_startup_completed",
        "ritual_startup_fast",
        "ritual_primary_completed",
        "ritual_day_closed",
    }
)

# Once-per-period/deduped/ledger awards that do not decay (mirrors
# WEIGHTING_EXEMPT_EVENTS for the event types the personas use).
WEIGHTING_EXEMPT = frozenset(
    {
        "daily_activity",
        "day_fully_planned",
        "ritual_startup_completed",
        "ritual_startup_fast",
        "ritual_primary_completed",
        "ritual_day_closed",
    }
)


@dataclass
class SimState:
    total_xp: float = 0.0
    streak: int = 0
    last_active_day: int | None = None
    freezes: int = 0
    freezes_earned: int = 0
    freezes_used: int = 0
    milestones_hit: list[int] = field(default_factory=list)
    first_level_100_day: int | None = None
    # Per-note ledger: (create_xp, attributed_xp) where attributed covers the
    # daily bonus / milestone XP / freeze grants the note's creation unlocked
    # — delete_note reconciles all of it (#1828 attribution).
    note_awards: list[tuple[int, int]] = field(default_factory=list)


def _decayed(events: list[str], decay: float, free_after: int) -> list[tuple[str, int]]:
    """(event_type, effective_xp) pairs for one logical day."""
    counts: dict[str, int] = {}
    out = []
    for et in events:
        base = XP_TABLE.get(et, 0)
        if et in WEIGHTING_EXEMPT:
            xp = base
        else:
            counts[et] = counts.get(et, 0) + 1
            xp = weighted_xp(base, counts[et], decay, free_after)
        out.append((et, xp))
    return out


def _first_meaningful_of_day(state: SimState, day: int, trigger_note: int | None) -> None:
    """Apply the is_new_day block of process_event: daily bonus + streak +
    milestone XP, all attributed to the triggering note when there is one —
    and applied *at award time*, so a same-day deletion reconciles them."""
    state.total_xp += DAILY_BONUS_XP
    if trigger_note is not None:
        create_xp, attributed = state.note_awards[trigger_note]
        state.note_awards[trigger_note] = (create_xp, attributed + DAILY_BONUS_XP)

    gap = day - state.last_active_day if state.last_active_day is not None else None
    if gap is None:
        state.streak = 1
    elif gap == 1:
        state.streak += 1
    else:
        missed = gap - 1
        uncovered = missed - GRACE_PERIOD_DAYS
        if uncovered <= 0:
            pass  # grace preserves the streak
        elif state.freezes >= uncovered:
            state.freezes -= uncovered
            state.freezes_used += uncovered
        else:
            state.streak = 1
    state.last_active_day = day

    # Engine parity: a streak that *reaches* a milestone pays it — including
    # re-earning after a break+rebuild (same as process_event).
    if state.streak in STREAK_MILESTONE_XP:
        state.milestones_hit.append(state.streak)
        milestone_xp = STREAK_MILESTONE_XP[state.streak]
        state.total_xp += milestone_xp
        if trigger_note is not None:
            create_xp, attributed = state.note_awards[trigger_note]
            state.note_awards[trigger_note] = (create_xp, attributed + milestone_xp)
        granted = min(FREEZE_PER_MILESTONE, FREEZE_MAX_STOCK - state.freezes)
        state.freezes += granted
        state.freezes_earned += granted


def simulate(
    persona, days: int = DAYS, decay: float = DEFAULT_DECAY_FACTOR, free_after: int = DEFAULT_DECAY_FREE_AFTER
) -> SimState:
    """Replay ``days`` logical days of a persona through the economy rules."""
    state = SimState()
    for day in range(1, days + 1):
        events = persona(day, state)
        meaningful_today = False
        for et, xp in _decayed(events, decay, free_after):
            if et == "note_deleted":
                # Ledger-reconciled reversal: removes the note's recorded
                # award plus whatever its creation unlocked (daily bonus,
                # attributed milestone XP).
                create_xp, attributed = state.note_awards.pop() if state.note_awards else (0, 0)
                state.total_xp -= create_xp + attributed
                continue
            if xp <= 0:
                continue
            state.total_xp += xp
            if et == "note_created":
                state.note_awards.append((xp, 0))
            if et in STREAK_ADVANCING and not meaningful_today:
                meaningful_today = True
                trigger_note = len(state.note_awards) - 1 if et == "note_created" else None
                _first_meaningful_of_day(state, day, trigger_note)

        if state.first_level_100_day is None and state.total_xp >= cumulative_xp_for_level(MAX_LEVEL):
            state.first_level_100_day = day
    return state


# ── Personas ───────────────────────────────────────────────────────────────

_RITUAL_DAY = [
    "ritual_startup_completed",
    "ritual_startup_fast",
    "ritual_primary_completed",
    "ritual_day_closed",
]


def median_persona(day: int, state: SimState) -> list[str]:
    """Regular user: ~6 active days/week (one rest day, covered by grace)."""
    if day % 7 == 0:
        return []
    return [
        "note_created",
        "note_created",
        "note_edited",
        "note_edited",
        "note_edited",
        "pomodoro_completed",
        "calendar_task_completed",
        *_RITUAL_DAY,
    ]


def active_persona(day: int, state: SimState) -> list[str]:
    """Engaged user: active every day, broader mix."""
    return [
        "note_created",
        "note_created",
        "note_created",
        "note_edited",
        "note_edited",
        "note_edited",
        "note_edited",
        "note_edited",
        "tag_added",
        "tag_added",
        "pomodoro_completed",
        "pomodoro_completed",
        "calendar_task_completed",
        "calendar_task_completed",
        *_RITUAL_DAY,
    ]


def power_persona(day: int, state: SimState) -> list[str]:
    """Heavy user: maximal legitimate volume every single day."""
    return [
        *(["note_created"] * 6),
        *(["note_edited"] * 10),
        *(["tag_added"] * 4),
        *(["pomodoro_completed"] * 4),
        *(["calendar_task_completed"] * 3),
        "day_fully_planned",
        *_RITUAL_DAY,
    ]


def farmer_ping(day: int, state: SimState) -> list[str]:
    """Opens the app every day, does nothing else."""
    return ["daily_activity"]


def farmer_trivial(day: int, state: SimState) -> list[str]:
    """20 sub-floor notes/day. The substance floor returns no events at all —
    modelled by emitting nothing (the engine never records them)."""
    return []


def farmer_churn(day: int, state: SimState) -> list[str]:
    """Creates 10 notes and deletes them: the reversal zeroes every award."""
    events = ["note_created"] * 10 + ["note_deleted"] * 10
    return events


def farmer_replay(day: int, state: SimState) -> list[str]:
    """Replays one dedup-keyed pomodoro endlessly: only the first ever lands."""
    return ["pomodoro_completed"] if day == 1 else []


PERSONAS = [
    ("median", median_persona),
    ("active", active_persona),
    ("power", power_persona),
    ("farmer_ping", farmer_ping),
    ("farmer_trivial", farmer_trivial),
    ("farmer_churn", farmer_churn),
    ("farmer_replay", farmer_replay),
]

# Acceptance bounds (months, ~30.4 days per month).
MEDIAN_MIN_MONTHS, MEDIAN_MAX_MONTHS = 6.0, 12.0
POWER_MIN_MONTHS = 4.5  # "~5 months" — below this the economy is too cheap
FARMER_MAX_SHARE = 0.05


def main() -> int:
    print(
        f"XP economy simulation — {DAYS} days, curve base={DEFAULT_CURVE_BASE_XP} "
        f"growth={DEFAULT_CURVE_GROWTH:.4f} (L100 ≈ {cumulative_xp_for_level(MAX_LEVEL):,.0f} XP), "
        f"decay={DEFAULT_DECAY_FACTOR} free_after={DEFAULT_DECAY_FREE_AFTER}, "
        f"min_note_chars={DEFAULT_MIN_NOTE_CHARS}"
    )
    print()
    header = f"{'persona':<16} {'total_xp':>10} {'level':>5} {'streak':>6} {'freezes':>7} {'L100 day':>8} {'months':>7}"
    print(header)
    print("-" * len(header))

    results: dict[str, SimState] = {}
    for name, persona in PERSONAS:
        state = simulate(persona)
        results[name] = state
        months = state.first_level_100_day / 30.4 if state.first_level_100_day else None
        print(
            f"{name:<16} {state.total_xp:>10,.0f} {level_for_xp(state.total_xp):>5} "
            f"{state.streak:>6} {state.freezes:>7} "
            f"{state.first_level_100_day or '—':>8} {f'{months:.1f}' if months else '—':>7}"
        )

    print()
    failures: list[str] = []
    median = results["median"]
    median_months = median.first_level_100_day / 30.4 if median.first_level_100_day else None
    if median_months is None:
        failures.append("median persona never reaches L100 within 12 months")
    elif not (MEDIAN_MIN_MONTHS <= median_months <= MEDIAN_MAX_MONTHS):
        failures.append(
            f"median persona reaches L100 in {median_months:.1f} months "
            f"(target {MEDIAN_MIN_MONTHS}–{MEDIAN_MAX_MONTHS})"
        )

    power = results["power"]
    power_months = power.first_level_100_day / 30.4 if power.first_level_100_day else None
    if power_months is not None and power_months < POWER_MIN_MONTHS:
        failures.append(f"power persona reaches L100 in {power_months:.1f} months — faster than ~{POWER_MIN_MONTHS}")

    for name, state in results.items():
        if not name.startswith("farmer"):
            continue
        share = state.total_xp / median.total_xp if median.total_xp else 0.0
        if share > FARMER_MAX_SHARE:
            failures.append(f"{name} gains {share:.1%} of median progression (cap {FARMER_MAX_SHARE:.0%})")

    if failures:
        print("FAIL:")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("OK: economy pacing within targets (median 6–12mo, power ≥ ~5mo, farmers ≤5%).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
