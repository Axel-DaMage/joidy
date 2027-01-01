"""Focus Mode v2 service (#1912, Phase 1).

Sessions are client-keyed (``client_session_id``) so start is idempotent;
distraction events append to a bounded JSON ledger; finishing a clean
(0-distraction) session awards the configurable ``focus_clean_session`` XP
event via the gamification engine with a per-session dedup key.

The ruleset is a deterministic filter — no AI anywhere on this path. It is
default-allow: in ``blocklist`` mode nothing is blocked unless a rule matches;
``allowlist`` inverts it (block unless a rule matches). The backend only
stores and validates rules; enforcement belongs to the desktop shell (#1911).
"""

import logging
import re
from datetime import UTC, date, datetime, timedelta
from math import ceil
from typing import Any

from config import settings
from models.focus import (
    FOCUS_ABANDONED,
    FOCUS_ACTIVE,
    FOCUS_COMPLETED,
    MODE_ALLOWLIST,
    MODE_BLOCKLIST,
    RULE_TYPE_DOMAIN,
    RULE_TYPE_REGEX,
    RULE_TYPE_URL_PREFIX,
    RULE_TYPES,
    RULESET_MODES,
    FocusRuleSet,
    FocusSession,
)
from services.timezone_utils import get_logical_today, get_user_tz
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# Distraction event types accepted by POST /focus/sessions/{id}/events.
# blur/nav/idle count as distractions and trigger the nag; return/heartbeat
# are recorded (heartbeat only updates the ledger tail) but never counted.
EVENT_BLUR = "blur"
EVENT_NAV = "nav"
EVENT_IDLE = "idle"
EVENT_RETURN = "return"
EVENT_HEARTBEAT = "heartbeat"
DISTRACTION_EVENT_TYPES = frozenset({EVENT_BLUR, EVENT_NAV, EVENT_IDLE})
EVENT_TYPES = frozenset({EVENT_BLUR, EVENT_NAV, EVENT_IDLE, EVENT_RETURN, EVENT_HEARTBEAT})

# Bound the JSON ledger so a misbehaving client cannot grow a row unbounded.
MAX_DISTRACTION_EVENTS = 200
MAX_EVENT_METADATA_BYTES = 2000

# Ruleset bounds (#1321-style input discipline): an importable file is a
# bounded object, never arbitrary JSON.
MAX_RULES = 100
MAX_RULE_PATTERN_LEN = 200
MAX_RULESET_NAME_LEN = 64
MAX_IMPORT_BYTES = 64 * 1024

# Best-effort nag throttling + clean-session XP floor (#1912 review): nags are
# attempts, not guarantees — one per cooldown window per session; clean XP
# requires at least 90% of the planned duration (30s floor for tiny sessions).
NAG_MIN_INTERVAL_SECONDS = 60
# Small allowance for client timer quantization/round-trip latency. The comparison
# uses two server timestamps, so clock skew between devices is irrelevant.
MAX_ELAPSED_EXCESS_SECONDS = 30
CLEAN_SESSION_MIN_ELAPSED_RATIO = 0.9
CLEAN_SESSION_MIN_ELAPSED_SECONDS = 30

# Deterministic presets — the GET /focus/rules/presets contract.
_RULE_PRESETS: dict[str, dict[str, Any]] = {
    "deep-work": {
        "name": "Deep Work",
        "mode": MODE_ALLOWLIST,
        # Strict allowlist: nothing but the linked note is allowed.
        "rules": [],
    },
    "study": {
        "name": "Study",
        "mode": MODE_BLOCKLIST,
        "rules": [
            {"pattern": domain, "type": RULE_TYPE_DOMAIN}
            for domain in (
                "x.com",
                "twitter.com",
                "facebook.com",
                "instagram.com",
                "tiktok.com",
                "reddit.com",
                "youtube.com",
                "twitch.tv",
                "discord.com",
                "netflix.com",
                "steampowered.com",
                "store.steampowered.com",
                "epicgames.com",
            )
        ],
    },
    "open-work": {
        "name": "Open Work",
        "mode": MODE_BLOCKLIST,
        "rules": [],
    },
}

RULESET_PRESET_KEYS = tuple(_RULE_PRESETS)


class FocusError(Exception):
    """Domain error — the router maps it to the appropriate HTTP status."""

    def __init__(self, detail: str, status_code: int = 400):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _as_utc(dt: datetime) -> datetime:
    """Normalize a stored (possibly naive) datetime to aware UTC."""
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


# ── Sessions ──────────────────────────────────────────────────────────


def get_session(db: Session, user_id: int, session_id: int) -> FocusSession | None:
    return db.query(FocusSession).filter(FocusSession.id == session_id, FocusSession.user_id == user_id).first()


def _require_session(db: Session, user_id: int, session_id: int) -> FocusSession:
    session = get_session(db, user_id, session_id)
    if session is None:
        raise FocusError("Focus session not found", 404)
    return session


def start_session(
    db: Session,
    user_id: int,
    client_session_id: str,
    note_id: int | None,
    planned_minutes: int,
    concept_id: int | None = None,
) -> tuple[FocusSession, bool]:
    """Get-or-create a session by (user_id, client_session_id).

    Returns ``(session, created)``. The unique constraint is the backstop:
    a racing insert loses to IntegrityError and re-reads the winner's row.

    ``concept_id`` (Learning Paths, #2720) binds the session to a study
    concept. The link is server-verified — the concept must be visible to
    the user and not ``locked`` — so linked sessions can never be minted for
    unreachable concepts.
    """
    existing = (
        db.query(FocusSession)
        .filter(
            FocusSession.user_id == user_id,
            FocusSession.client_session_id == client_session_id,
        )
        .first()
    )
    if existing is not None:
        return existing, False

    if concept_id is not None:
        # Lazy import: learn_service consults this module's study-evidence
        # predicate; resolving both at call time keeps the modules acyclic.
        from services import learn_service

        learn_service.ensure_concept_study_linkable(db, user_id, concept_id)

    session = FocusSession(
        user_id=user_id,
        note_id=note_id,
        concept_id=concept_id,
        client_session_id=client_session_id,
        planned_minutes=planned_minutes,
        status=FOCUS_ACTIVE,
        elapsed_seconds=0,
        pomodoros_done=0,
        distraction_count=0,
        distraction_events=[],
    )
    db.add(session)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        winner = (
            db.query(FocusSession)
            .filter(
                FocusSession.user_id == user_id,
                FocusSession.client_session_id == client_session_id,
            )
            .first()
        )
        if winner is None:  # pragma: no cover — constraint guarantees a row
            raise
        return winner, False
    db.refresh(session)
    return session, True


def record_event(
    db: Session,
    user_id: int,
    session_id: int,
    event_type: str,
    occurred_at: datetime | None = None,
    metadata: dict | None = None,
) -> tuple[FocusSession, bool]:
    """Append one event to the session ledger.

    Returns ``(session, is_distraction)`` — the router fires the nag only for
    distraction types. ``blur``/``nav``/``idle`` increment the counter;
    ``return``/``heartbeat`` are ledger-only so the client can heartbeat
    without inflating distraction stats.
    """
    if event_type not in EVENT_TYPES:
        raise FocusError(f"Unknown focus event type: {event_type!r}", 422)
    session = _require_session(db, user_id, session_id)
    if session.status != FOCUS_ACTIVE:
        raise FocusError("Focus session is already finished", 409)

    is_distraction = event_type in DISTRACTION_EVENT_TYPES
    events = list(session.distraction_events or [])
    if event_type != EVENT_HEARTBEAT and len(events) < MAX_DISTRACTION_EVENTS:
        recorded_at = _utcnow()
        occurred = _as_utc(occurred_at) if occurred_at is not None else recorded_at
        events.append(
            {
                "type": event_type,
                "occurred_at": occurred.isoformat(),
                "recorded_at": recorded_at.isoformat(),
                "metadata": metadata or {},
            }
        )
    if is_distraction:
        session.distraction_count = (session.distraction_count or 0) + 1
    session.distraction_events = events
    db.commit()
    db.refresh(session)
    return session, is_distraction


def _event_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return _as_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return None


def _nag_recently_attempted(session: FocusSession) -> bool:
    last_attempt: datetime | None = None
    for event in session.distraction_events or []:
        if not isinstance(event, dict):
            continue
        attempted_at = _event_timestamp(event.get("nagged_at"))
        if attempted_at is not None and (last_attempt is None or attempted_at > last_attempt):
            last_attempt = attempted_at
    return last_attempt is not None and (_utcnow() - last_attempt).total_seconds() < NAG_MIN_INTERVAL_SECONDS


def _mark_nag_attempt(db: Session, session: FocusSession) -> None:
    events = list(session.distraction_events or [])
    if not events or not isinstance(events[-1], dict):
        return
    events[-1] = {**events[-1], "nagged_at": _utcnow().isoformat()}
    session.distraction_events = events
    db.commit()


async def send_distraction_nag(db: Session, user_id: int, session: FocusSession) -> bool:
    """Best-effort "you left focus mode" nag over every configured channel.

    Web Push (all subscriptions) + Telegram (when the bot is configured and
    restricted to a known user id, which doubles as the private chat id).
    Never raises — a notification outage must not fail the event request.
    Server-side throttling lives in the JSON ledger so retried/offline events
    cannot spam push/Telegram channels.
    """
    if _nag_recently_attempted(session):
        return False
    _mark_nag_attempt(db, session)

    sent = False
    body = (
        f"You left focus mode ({session.distraction_count} distraction"
        f"{'s' if session.distraction_count != 1 else ''} this session). "
        "Get back to it — your streak is at risk."
    )

    if settings.vapid_private_key:
        try:
            from services.push_service import send_push_to_user
            from starlette.concurrency import run_in_threadpool

            await run_in_threadpool(send_push_to_user, db, user_id, "Focus Mode", body)
            sent = True
        except Exception:
            logger.warning("Focus nag: web push failed", exc_info=True)

    try:
        from services import telegram_service

        # Per-user Telegram routing (#2594): the nag goes to the user's
        # claimed link chat; the env allowlist stays the fallback.
        chat_id = telegram_service.chat_id_for_user(db, user_id)
        if telegram_service.is_configured() and chat_id is not None:
            try:
                sent = await telegram_service.send_message(chat_id, f"⚠️ {body}") or sent
            except Exception:
                logger.warning("Focus nag: telegram send failed", exc_info=True)
    except Exception:
        logger.warning("Focus nag: telegram channel unavailable", exc_info=True)

    return sent


def _focus_dedup_key(session_id: int) -> str:
    return f"focus_clean:{session_id}"


def _clean_session_min_elapsed(session: FocusSession) -> int:
    planned_seconds = max(0, session.planned_minutes or 0) * 60
    return max(
        CLEAN_SESSION_MIN_ELAPSED_SECONDS,
        ceil(planned_seconds * CLEAN_SESSION_MIN_ELAPSED_RATIO),
    )


def _study_session_dedup_key(session_id: int) -> str:
    return f"learn:concept_study_session:{session_id}"


def session_is_study_evidence(session: FocusSession) -> bool:
    """True when a session is substantial enough to count as study evidence.

    Shared predicate for Learning Paths gamification (#2720): the same
    elapsed floor governs the ``concept_study_session`` award at finish time
    and the mastery-evidence count in ``learn_service`` — a session that ran
    for less than ~90% of its planned duration (30s floor) is not real study
    evidence either way. Distraction count is NOT part of the predicate:
    study happened even when the clean-session bonus did not apply.
    """
    return session.status == FOCUS_COMPLETED and (session.elapsed_seconds or 0) >= _clean_session_min_elapsed(session)


def finish_session(
    db: Session,
    user_id: int,
    session_id: int,
    status: str,
    elapsed_seconds: int,
    pomodoros_done: int | None = None,
) -> tuple[FocusSession, list[tuple[str, Any]]]:
    """Close a session; clean completions award ``focus_clean_session`` XP.

    A concept-linked completion (``concept_id`` set at start, #2720) also
    pays ``concept_study_session`` — the awards stack: cleanliness is the
    bonus, the concept link is evidence of studied material. Both are
    dedup-keyed per session id so replays never double-award.

    Idempotent: finishing an already-finished session returns it unchanged
    with no second XP award (the xp_events dedup index is the backstop for
    replays of a different status). Returns ``(session, [(event_type,
    GamificationResult), ...])`` — an empty list when nothing was awarded.
    """
    if status not in (FOCUS_COMPLETED, FOCUS_ABANDONED):
        raise FocusError(f"Invalid finish status: {status!r} (expected completed|abandoned)", 422)
    session = _require_session(db, user_id, session_id)
    if session.status != FOCUS_ACTIVE:
        return session, []

    ended_at = _utcnow()
    if session.started_at is not None:
        server_elapsed = max(0.0, (ended_at - _as_utc(session.started_at)).total_seconds())
        if elapsed_seconds > server_elapsed + MAX_ELAPSED_EXCESS_SECONDS:
            raise FocusError("elapsed_seconds cannot exceed the server-side session duration", 422)

    session.status = status
    session.ended_at = ended_at
    session.elapsed_seconds = max(0, elapsed_seconds)
    if pomodoros_done is not None:
        session.pomodoros_done = max(0, pomodoros_done)
    db.commit()

    awards: list[tuple[str, Any]] = []
    clean_enough = (session.elapsed_seconds or 0) >= _clean_session_min_elapsed(session)
    if status == FOCUS_COMPLETED and clean_enough:
        from services.gamification_engine import process_event

        if (session.distraction_count or 0) == 0:
            awards.append(
                (
                    "focus_clean_session",
                    process_event(
                        db,
                        "focus_clean_session",
                        {"session_id": session.id, "elapsed_seconds": session.elapsed_seconds},
                        dedup_key=_focus_dedup_key(session.id),
                        user_id=session.user_id,
                    ),
                )
            )
        if session.concept_id is not None:
            awards.append(
                (
                    "concept_study_session",
                    process_event(
                        db,
                        "concept_study_session",
                        {
                            "session_id": session.id,
                            "concept_id": session.concept_id,
                            "elapsed_seconds": session.elapsed_seconds,
                        },
                        dedup_key=_study_session_dedup_key(session.id),
                        user_id=session.user_id,
                    ),
                )
            )
    db.refresh(session)
    return session, awards


def list_sessions(db: Session, user_id: int, limit: int, offset: int) -> tuple[list[FocusSession], int]:
    query = db.query(FocusSession).filter(FocusSession.user_id == user_id)
    total = query.count()
    items = query.order_by(FocusSession.started_at.desc(), FocusSession.id.desc()).offset(offset).limit(limit).all()
    return items, total


def _session_logical_day(started_at: datetime | None, ended_at: datetime | None) -> date | None:
    """Logical (cutoff-aware) day a session belongs to, for streaks/heatmap."""
    anchor = ended_at or started_at
    if anchor is None:
        return None
    return get_logical_today(_as_utc(anchor))


def _focus_streak(days: set[date], today: date) -> tuple[int, int]:
    """Strict (current, longest) consecutive-day streak over focus days.

    Same contract as ``compute_system_streak``: the current run must end
    today or yesterday — a day without a completed session breaks it.
    """
    if not days:
        return 0, 0
    cursor = today if today in days else today - timedelta(days=1)
    current = 0
    while cursor in days:
        current += 1
        cursor -= timedelta(days=1)
    longest = run = 1
    sorted_days = sorted(days)
    for prev, cur in zip(sorted_days, sorted_days[1:], strict=False):
        run = run + 1 if (cur - prev).days == 1 else 1
        longest = max(longest, run)
    return current, longest


def get_stats(db: Session, user_id: int) -> dict[str, Any]:
    """Aggregated focus stats: totals, streaks, per-day heatmap, best hours.

    Scalar counters come from SQL ``GROUP BY``/``SUM`` aggregates and the
    day/hour buckets iterate a projected column query — the endpoint no
    longer hydrates every ``FocusSession`` ORM row (#2019).
    """
    user_filter = FocusSession.user_id == user_id
    finished_filter = (user_filter) & (FocusSession.status != FOCUS_ACTIVE)

    status_counts = dict(
        db.query(FocusSession.status, func.count()).filter(user_filter).group_by(FocusSession.status).all()
    )
    total_sessions = sum(status_counts.values())
    completed_n = status_counts.get(FOCUS_COMPLETED, 0)
    abandoned_n = status_counts.get(FOCUS_ABANDONED, 0)
    active_n = total_sessions - sum(n for status, n in status_counts.items() if status != FOCUS_ACTIVE)

    total_seconds = db.query(func.coalesce(func.sum(FocusSession.elapsed_seconds), 0)).filter(finished_filter).scalar()
    total_distractions = (
        db.query(func.coalesce(func.sum(FocusSession.distraction_count), 0)).filter(user_filter).scalar()
    )
    # ``not s.distraction_count`` in Python == NULL or 0.
    clean = (
        db.query(func.count())
        .filter(
            finished_filter,
            FocusSession.status == FOCUS_COMPLETED,
            or_(FocusSession.distraction_count.is_(None), FocusSession.distraction_count == 0),
        )
        .scalar()
    )

    # Only the columns the buckets read — projected rows, not ORM objects.
    finished_rows = (
        db.query(
            FocusSession.status,
            FocusSession.elapsed_seconds,
            FocusSession.distraction_count,
            FocusSession.started_at,
            FocusSession.ended_at,
        )
        .filter(finished_filter)
        .all()
    )

    by_day: dict[str, dict[str, Any]] = {}
    by_hour: dict[int, dict[str, Any]] = {}
    focus_days: set[date] = set()
    for s in finished_rows:
        day = _session_logical_day(s.started_at, s.ended_at)
        if day is None:
            continue
        if s.status == FOCUS_COMPLETED:
            focus_days.add(day)
        bucket = by_day.setdefault(
            day.isoformat(),
            {"day": day.isoformat(), "sessions": 0, "minutes": 0, "distractions": 0},
        )
        bucket["sessions"] += 1
        bucket["minutes"] += round((s.elapsed_seconds or 0) / 60)
        bucket["distractions"] += s.distraction_count or 0

        hour = _as_utc(s.ended_at or s.started_at).astimezone(get_user_tz()).hour
        hb = by_hour.setdefault(hour, {"hour": hour, "sessions": 0, "minutes": 0})
        hb["sessions"] += 1
        hb["minutes"] += round((s.elapsed_seconds or 0) / 60)

    current_streak, longest_streak = _focus_streak(focus_days, get_logical_today())
    decided = completed_n + abandoned_n

    return {
        "total_sessions": total_sessions,
        "active_sessions": active_n,
        "completed_sessions": completed_n,
        "abandoned_sessions": abandoned_n,
        "clean_sessions": clean,
        "total_minutes": round(total_seconds / 60, 1),
        "total_distractions": total_distractions,
        "completion_rate": round(completed_n / decided, 3) if decided else 0.0,
        "current_streak": current_streak,
        "longest_streak": longest_streak,
        "by_day": [by_day[k] for k in sorted(by_day)],
        "by_hour": [by_hour[h] for h in sorted(by_hour)],
    }


# ── Ruleset ───────────────────────────────────────────────────────────


def _quantifier_end(pattern: str, start: int) -> int | None:
    """Return the index after a valid quantifier starting at ``start``."""
    if start >= len(pattern):
        return None
    if pattern[start] in "*+?":
        return start + 1
    if pattern[start] != "{":
        return None
    i = start + 1
    while i < len(pattern) and pattern[i].isdigit():
        i += 1
    if i == start + 1:
        return None
    if i < len(pattern) and pattern[i] == "}":
        return i + 1
    if i < len(pattern) and pattern[i] == ",":
        i += 1
        while i < len(pattern) and pattern[i].isdigit():
            i += 1
        if i < len(pattern) and pattern[i] == "}":
            return i + 1
    return None


def _has_nested_quantifier(pattern: str) -> bool:
    """Detect ``(x+)+``-style nested quantifiers without running user regexes.

    The ledger is bounded to 200 chars, but deterministic scanning keeps the
    validator linear and avoids handing unbounded user-controlled patterns to
    a backtracking regex engine (CodeQL py/polynomial-redos).
    """
    stack: list[bool] = []
    in_class = False
    i = 0
    while i < len(pattern):
        char = pattern[i]
        if char == "\\":
            i += 2
            continue
        if in_class:
            if char == "]":
                in_class = False
            i += 1
            continue
        if char == "[":
            in_class = True
            i += 1
            continue
        if pattern.startswith("(?#", i):
            end = pattern.find(")", i + 3)
            i = len(pattern) if end == -1 else end + 1
            continue
        if char == "(":
            stack.append(False)
            i += 1
            if i < len(pattern) and pattern[i] == "?":
                i += 1
            continue
        if char == ")":
            if stack:
                inner_has_quantifier = stack.pop()
                quantifier_end = _quantifier_end(pattern, i + 1)
                quantified = quantifier_end is not None
                i = quantifier_end if quantifier_end is not None else i + 1
                if quantified and inner_has_quantifier:
                    return True
                if stack and (inner_has_quantifier or quantified):
                    stack[-1] = True
            else:
                i += 1
            continue
        quantifier_end = _quantifier_end(pattern, i)
        if quantifier_end is not None:
            for idx in range(len(stack)):
                stack[idx] = True
            i = quantifier_end
            continue
        i += 1
    return False


def _is_ascii_alnum(char: str) -> bool:
    return ("0" <= char <= "9") or ("A" <= char <= "Z") or ("a" <= char <= "z")


def _is_valid_domain_rule(pattern: str) -> bool:
    labels = pattern.split(".")
    if len(labels) < 2:
        return False
    for index, label in enumerate(labels):
        if not label or len(label) > 63:
            return False
        if not _is_ascii_alnum(label[0]) or not _is_ascii_alnum(label[-1]):
            return False
        if any(not (_is_ascii_alnum(char) or char == "-") for char in label[1:-1]):
            return False
        if index == len(labels) - 1:
            if len(label) < 2 or not all(char.isascii() and char.isalpha() for char in label):
                return False
    return True


def _validate_pattern(pattern: str, rule_type: str) -> None:
    """Reject malformed or unsafe rule patterns (raises FocusError 422)."""
    if rule_type == RULE_TYPE_REGEX:
        if _has_nested_quantifier(pattern):
            raise FocusError(f"Unsafe regex rule rejected (nested quantifier): {pattern!r}", 422)
        try:
            re.compile(pattern)
        except re.error as exc:
            raise FocusError(f"Invalid regex rule {pattern!r}: {exc}", 422) from exc
    elif rule_type == RULE_TYPE_DOMAIN:
        if not _is_valid_domain_rule(pattern):
            raise FocusError(f"Invalid domain rule: {pattern!r}", 422)
    elif rule_type == RULE_TYPE_URL_PREFIX:
        if not pattern.startswith(("http://", "https://")):
            raise FocusError(f"url_prefix rules must start with http(s)://: {pattern!r}", 422)


def validate_rules(mode: str, rules: Any) -> list[dict[str, str]]:
    """Validate + normalize a rules list; returns the canonical form.

    Raises FocusError(422) on: too many rules, non-list shape, wrong types,
    overlong/malformed patterns, unsafe regexes and duplicate rules.
    """
    if mode not in RULESET_MODES:
        raise FocusError(f"Invalid mode: {mode!r} (expected blocklist|allowlist)", 422)
    if not isinstance(rules, list):
        raise FocusError("rules must be a list", 422)
    if len(rules) > MAX_RULES:
        raise FocusError(f"Too many rules: {len(rules)} > {MAX_RULES}", 422)

    canonical: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for i, rule in enumerate(rules):
        if not isinstance(rule, dict):
            raise FocusError(f"rules[{i}] must be an object with pattern+type", 422)
        pattern = rule.get("pattern")
        rule_type = rule.get("type")
        if not isinstance(pattern, str) or not pattern.strip():
            raise FocusError(f"rules[{i}].pattern must be a non-empty string", 422)
        pattern = pattern.strip()
        if len(pattern) > MAX_RULE_PATTERN_LEN:
            raise FocusError(f"rules[{i}].pattern exceeds {MAX_RULE_PATTERN_LEN} chars", 422)
        if rule_type not in RULE_TYPES:
            raise FocusError(f"rules[{i}].type must be one of {RULE_TYPES}", 422)
        _validate_pattern(pattern, rule_type)
        key = (rule_type, pattern.lower())
        if key in seen:
            raise FocusError(f"Duplicate rule: {rule_type}:{pattern!r}", 422)
        seen.add(key)
        canonical.append({"pattern": pattern, "type": rule_type})
    return canonical


def get_ruleset(db: Session, user_id: int) -> FocusRuleSet | None:
    return db.query(FocusRuleSet).filter(FocusRuleSet.user_id == user_id).first()


def get_or_create_ruleset(db: Session, user_id: int) -> FocusRuleSet:
    """Read the user's ruleset, seeding the open-work default when absent."""
    ruleset = get_ruleset(db, user_id)
    if ruleset is not None:
        return ruleset
    preset = _RULE_PRESETS["open-work"]
    ruleset = FocusRuleSet(
        user_id=user_id,
        mode=preset["mode"],
        rules=preset["rules"],
        enabled=True,
        name=preset["name"],
        preset="open-work",
    )
    db.add(ruleset)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        winner = get_ruleset(db, user_id)
        if winner is None:  # pragma: no cover — unique(user_id) guarantees it
            raise
        return winner
    db.refresh(ruleset)
    return ruleset


def replace_ruleset(
    db: Session,
    user_id: int,
    *,
    mode: str,
    rules: Any,
    enabled: bool = True,
    name: str = "Default",
    preset: str | None = None,
) -> FocusRuleSet:
    """Replace the user's ruleset with a validated one (full update)."""
    canonical = validate_rules(mode, rules)
    ruleset = get_or_create_ruleset(db, user_id)
    ruleset.mode = mode
    ruleset.rules = canonical
    ruleset.enabled = enabled
    ruleset.name = (name or "Default")[:MAX_RULESET_NAME_LEN]
    ruleset.preset = preset if preset in _RULE_PRESETS else None
    db.commit()
    db.refresh(ruleset)
    return ruleset


def get_presets() -> list[dict[str, Any]]:
    """Deterministic presets for GET /focus/rules/presets."""
    return [
        {"preset": key, **preset, "rules": [dict(r) for r in preset["rules"]]} for key, preset in _RULE_PRESETS.items()
    ]


def export_ruleset(db: Session, user_id: int) -> dict[str, Any]:
    """Portable ruleset document for GET /focus/rules/export."""
    ruleset = get_or_create_ruleset(db, user_id)
    return {
        "version": 1,
        "name": ruleset.name,
        "mode": ruleset.mode,
        "enabled": ruleset.enabled,
        "rules": ruleset.rules or [],
    }


def import_ruleset(db: Session, user_id: int, payload: Any) -> FocusRuleSet:
    """Validate + apply an exported ruleset document (bounded JSON import)."""
    if not isinstance(payload, dict):
        raise FocusError("Import payload must be a JSON object", 422)
    if payload.get("version", 1) != 1:
        raise FocusError(f"Unsupported ruleset version: {payload.get('version')!r}", 422)
    mode = payload.get("mode")
    if not isinstance(mode, str):
        raise FocusError("Import payload must declare a mode (blocklist|allowlist)", 422)
    name = payload.get("name", "Imported")
    if not isinstance(name, str) or len(name) > MAX_RULESET_NAME_LEN:
        raise FocusError(f"Invalid ruleset name (max {MAX_RULESET_NAME_LEN} chars)", 422)
    enabled = payload.get("enabled", True)
    if not isinstance(enabled, bool):
        raise FocusError("enabled must be a boolean", 422)
    preset = payload.get("preset")
    return replace_ruleset(
        db,
        user_id,
        mode=mode,
        rules=payload.get("rules"),
        enabled=enabled,
        name=name,
        preset=preset if isinstance(preset, str) else None,
    )
