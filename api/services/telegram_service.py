"""Telegram bot quick-capture service (#1132).

Translates Telegram bot commands received on ``POST /telegram/webhook``
into Joidy operations:

- ``/note <text>``    → creates a note persisted to the vault
- ``/goal <text>``    → creates a goal
- ``/checkin <1-5> [note]`` → records today's mood entry
- ``/ask <question>`` → answers via the ai-service ``/rag`` endpoint
- ``/status``         → XP, streaks and today's goals
- ``/link <code>``    → claims a link code minted via ``POST /telegram/link``
- ``/start``, ``/help`` → usage help

Per-user routing (#2594): a shared bot serves every joidy account. The
``telegram_user_links`` table maps a Telegram sender id to a joidy user;
``POST /telegram/link`` (authenticated) mints a short-lived code the sender
claims in-chat with ``/link <code>``. While *no* link exists at all the
legacy single-user behavior holds (an allowed sender acts as user 1); once
any link is claimed, unmapped senders are refused except ``/link``.
Senders holding a claimed link and the ``/link`` claim path itself also
bypass a configured ``TELEGRAM_ALLOWED_USER_ID`` — a restricted allowlist
must not deadlock onboarding or lock linked senders out (#2661).

Every incoming update is persisted to the ``telegram_events`` table for
auditing and webhook retry de-duplication. Replies are sent back through
the Telegram ``sendMessage`` API when ``TELEGRAM_BOT_TOKEN`` is set.

Configuration (all via Pydantic ``Settings`` / ``.env``):
- ``TELEGRAM_BOT_TOKEN`` — required; without it the webhook answers 503.
- ``TELEGRAM_ALLOWED_USER_ID`` — restricts the bot to one user (claimed-link
  senders and ``/link`` still get through so the allowlist cannot deadlock).
- ``TELEGRAM_WEBHOOK_SECRET`` — verified against Telegram's
  ``X-Telegram-Bot-Api-Secret-Token`` header when set.

At least ONE of the two guards must be configured (#2143): with neither set
the webhook is an unauthenticated write path into notes/goals/moods plus the
billable ``/ask`` LLM call, so the router refuses every delivery with 503
instead of failing open.
"""

import asyncio
import hmac
import logging
import os
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from config import settings
from models.gamification import UserStats
from models.goal import Goal, GoalMeasurement, GoalState, GoalTemporality
from models.telegram_event import TelegramEvent
from models.telegram_user_link import TelegramUserLink
from services.ai_status import ai_module_available
from services.gamification_engine import get_plant_stages
from services.goal_service import get_bulk_goal_progress
from services.http_client import http_client, internal_headers
from services.locale_service import get_user_locale, tr
from services.mood_service import create_or_update_mood, get_today_mood
from services.sanitizer import sanitize_title
from services.timezone_utils import get_local_now
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

TELEGRAM_API = "https://api.telegram.org"

# Fallback joidy owner while no telegram_user_links row exists (#2594) —
# the legacy single-user mapping: the bootstrap tenant the linked Telegram
# bot is pinned to (#2592).
TELEGRAM_USER_ID = 1

# Telegram sendMessage hard limit is 4096 chars; stay below it.
MAX_REPLY_CHARS = 4000
MAX_STORED_TEXT_CHARS = 4000

# /link codes: short, human-typable, no ambiguous characters; one pending
# code per joidy user at a time.
LINK_CODE_TTL_MINUTES = 10
_LINK_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_LINK_CODE_LEN = 8

HELP_TEXT = (
    "Joidy quick capture bot. Commands:\n"
    "/note <text> — save a note to your vault\n"
    "/goal <text> — create a goal\n"
    "/checkin <1-5> [note] — record today's mood\n"
    "/ask <question> — ask your notes (RAG)\n"
    "/status — XP, streaks and today's goals\n"
    "/link <code> — link this Telegram account to Joidy\n"
    "/help — this message"
)

# Localized bot replies (#2571) — the resolved user locale comes from the
# synced ``appearance.locale`` pref (``services.locale_service``). ``es`` is
# the product default; ``en`` keeps the historical hardcoded text.
_HELP_TEXT = {
    "en": HELP_TEXT,
    "es": (
        "Bot de captura rápida de Joidy. Comandos:\n"
        "/note <texto> — guarda una nota en tu vault\n"
        "/goal <texto> — crea un objetivo\n"
        "/checkin <1-5> [nota] — registra tu ánimo de hoy\n"
        "/ask <pregunta> — pregunta a tus notas (RAG)\n"
        "/status — XP, rachas y objetivos de hoy\n"
        "/link <código> — vincula esta cuenta de Telegram a Joidy\n"
        "/help — este mensaje"
    ),
}

_STRINGS: dict[str, dict[str, str]] = {
    "usage_prefix": {
        "en": "Usage:",
        "es": "Uso:",
    },
    "note_saved": {
        "en": "Note saved: {title}",
        "es": "Nota guardada: {title}",
    },
    "xp_suffix": {
        "en": " (+{xp} XP)",
        "es": " (+{xp} XP)",
    },
    "goal_created": {
        "en": "Goal created: {title}",
        "es": "Objetivo creado: {title}",
    },
    "checkin_range": {
        "en": "Mood score must be between 1 and 5.",
        "es": "El ánimo debe estar entre 1 y 5.",
    },
    "checkin_saved": {
        "en": "Check-in saved: mood {score}/5 for today.",
        "es": "Check-in guardado: ánimo {score}/5 para hoy.",
    },
    "ai_disabled": {
        "en": "AI features are disabled (no AI provider configured or reachable).",
        "es": "Las funciones de IA están deshabilitadas (sin proveedor de IA configurado o accesible).",
    },
    "ai_unavailable": {
        "en": "The AI service is unavailable right now. Try again later.",
        "es": "El servicio de IA no está disponible ahora. Inténtalo más tarde.",
    },
    "no_ai_provider": {
        "en": "No AI provider is configured.",
        "es": "No hay proveedor de IA configurado.",
    },
    "circuit_open": {
        "en": "The AI provider is temporarily unavailable. Try again later.",
        "es": "El proveedor de IA no está disponible temporalmente. Inténtalo más tarde.",
    },
    "no_answer": {
        "en": "I could not generate an answer for that question.",
        "es": "No pude generar una respuesta para esa pregunta.",
    },
    "status_header": {
        "en": "Status",
        "es": "Estado",
    },
    "status_xp": {
        "en": "XP: {xp} (plant: {plant})",
        "es": "XP: {xp} (planta: {plant})",
    },
    "status_streak": {
        "en": "Streak: {current} day(s) — best: {longest}",
        "es": "Racha: {current} día(s) — mejor: {longest}",
    },
    "mood_today": {
        "en": "Mood today: {score}/5",
        "es": "Ánimo hoy: {score}/5",
    },
    "mood_not_recorded": {
        "en": "Mood today: not recorded — /checkin <1-5>",
        "es": "Ánimo hoy: sin registrar — /checkin <1-5>",
    },
    "todays_goals": {
        "en": "Today's goals:",
        "es": "Objetivos de hoy:",
    },
    "no_daily_goals": {
        "en": "No active daily goals.",
        "es": "Sin objetivos diarios activos.",
    },
    "already_linked": {
        "en": "This Telegram account is already linked. Send /help for commands.",
        "es": "Esta cuenta de Telegram ya está vinculada. Envía /help para ver los comandos.",
    },
    "unknown_command": {
        "en": "Unknown command /{command}. Try /help.",
        "es": "Comando desconocido /{command}. Prueba /help.",
    },
    "commands_only": {
        "en": "I only understand commands. Try /help.",
        "es": "Solo entiendo comandos. Prueba /help.",
    },
    "command_error": {
        "en": "Something went wrong processing that command.",
        "es": "Algo salió mal procesando ese comando.",
    },
}


def _t(locale: str | None, key: str, **kwargs: Any) -> str:
    """Localized bot reply fragment — ``str.format`` interpolation."""
    template = tr(locale, _STRINGS[key])
    return template.format(**kwargs) if kwargs else template


def is_configured() -> bool:
    """True when a bot token is configured."""
    return bool(settings.telegram_bot_token)


def _allowed_user_id() -> int | None:
    """Configured ``TELEGRAM_ALLOWED_USER_ID`` as int, or None when unset/invalid."""
    raw = (settings.telegram_allowed_user_id or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        logger.warning("TELEGRAM_ALLOWED_USER_ID is not a valid integer: %r", raw)
        return None


def is_user_restricted() -> bool:
    """True when ``TELEGRAM_ALLOWED_USER_ID`` restricts the bot to one user."""
    return _allowed_user_id() is not None


def is_authorized(telegram_user_id: int | None) -> bool:
    """True when the sender may use the bot.

    Without ``TELEGRAM_ALLOWED_USER_ID`` the bot answers anyone — useful for
    first-time setup (send any message, read your id from the logs/events).
    """
    allowed = _allowed_user_id()
    if allowed is None:
        return True
    return telegram_user_id == allowed


def verify_webhook_secret(header_value: str | None) -> bool:
    """Verify Telegram's ``X-Telegram-Bot-Api-Secret-Token`` header.

    Only enforced when ``TELEGRAM_WEBHOOK_SECRET`` is configured — the same
    value must be passed as ``secret_token`` to Telegram's ``setWebhook``.
    Callers must check :func:`webhook_guards_configured` first: a deployment
    with no guards at all is refused upstream, never let through by this
    permissive path (#2143).
    """
    expected = settings.telegram_webhook_secret
    if not expected:
        return True
    return hmac.compare_digest(header_value or "", expected)


def webhook_guards_configured() -> bool:
    """True when at least one webhook guard is configured (#2143).

    ``TELEGRAM_WEBHOOK_SECRET`` authenticates the delivery itself;
    ``TELEGRAM_ALLOWED_USER_ID`` restricts which sender the bot answers.
    With neither set, ``POST /telegram/webhook`` is an open unauthenticated
    write path and must be refused, not served.
    """
    return bool(settings.telegram_webhook_secret) or _allowed_user_id() is not None


# ── Telegram ↔ joidy user links (#2594) ───────────────────────────────


def _utc_now_naive() -> datetime:
    """Naive UTC — the ``DateTime`` columns in this codebase are naive."""
    return datetime.now(UTC).replace(tzinfo=None)


def get_link_by_telegram_id(db: Session, telegram_user_id: int | None) -> TelegramUserLink | None:
    """Claimed link for a Telegram sender, if one exists."""
    if telegram_user_id is None:
        return None
    return db.query(TelegramUserLink).filter(TelegramUserLink.telegram_user_id == telegram_user_id).first()


def get_link(db: Session, user_id: int) -> TelegramUserLink | None:
    """The joidy user's claimed Telegram link, if any."""
    return (
        db.query(TelegramUserLink)
        .filter(TelegramUserLink.user_id == user_id, TelegramUserLink.telegram_user_id.is_not(None))
        .first()
    )


def _any_links(db: Session) -> bool:
    """True once at least one sender claimed a link — the point where
    per-user routing starts enforcing itself on unmapped senders."""
    return db.query(TelegramUserLink.id).filter(TelegramUserLink.telegram_user_id.is_not(None)).first() is not None


def create_link_code(db: Session, user_id: int) -> TelegramUserLink:
    """Mint a pending ``/link`` code for ``user_id`` (``POST /telegram/link``).

    Replaces any previous unclaimed pending row for the user so at most one
    code is live at a time; a claimed link is never touched.
    """
    db.query(TelegramUserLink).filter(
        TelegramUserLink.user_id == user_id,
        TelegramUserLink.telegram_user_id.is_(None),
    ).delete(synchronize_session=False)
    link = TelegramUserLink(
        user_id=user_id,
        link_code="".join(secrets.choice(_LINK_CODE_ALPHABET) for _ in range(_LINK_CODE_LEN)),
        code_expires_at=_utc_now_naive() + timedelta(minutes=LINK_CODE_TTL_MINUTES),
    )
    db.add(link)
    db.commit()
    db.refresh(link)
    return link


def claim_link_code(db: Session, code: str, telegram_user_id: int, chat_id: int | None) -> TelegramUserLink | None:
    """Redeem a pending ``/link`` code for a Telegram sender.

    Returns the activated link, or ``None`` when the code is unknown,
    expired, or the sender is already linked to a joidy account.
    """
    code = (code or "").strip().upper()
    if not code:
        return None
    link = db.query(TelegramUserLink).filter(TelegramUserLink.link_code == code).first()
    if link is None or link.telegram_user_id is not None:
        return None
    if link.code_expires_at is not None and link.code_expires_at < _utc_now_naive():
        db.delete(link)
        db.commit()
        return None
    if get_link_by_telegram_id(db, telegram_user_id) is not None:
        return None
    link.telegram_user_id = telegram_user_id
    link.chat_id = chat_id
    link.link_code = None
    link.code_expires_at = None
    db.commit()
    db.refresh(link)
    return link


def delete_link(db: Session, user_id: int) -> bool:
    """Remove the joidy user's claimed link (``DELETE /telegram/link``)."""
    link = get_link(db, user_id)
    if link is None:
        return False
    db.delete(link)
    db.commit()
    return True


def chat_id_for_user(db: Session, user_id: int) -> int | None:
    """Telegram chat to reach ``user_id`` on, for proactive sends (#2594).

    The claimed link's last-seen chat wins; without a link the env
    ``TELEGRAM_ALLOWED_USER_ID`` id remains the single-user fallback.
    """
    link = get_link(db, user_id)
    if link is not None and link.chat_id is not None:
        return link.chat_id
    return _allowed_user_id()


def warn_if_webhook_unguarded() -> None:
    """Loud startup warning for the Telegram webhook guard posture (#2143).

    Mirrors ``warn_if_plaintext_auth_password``: an insecure-by-default
    state that still runs (here: only the sender allowlist) gets flagged so
    an operator never runs an unauthenticated webhook unnoticed.
    """
    if not is_configured():
        return
    if not webhook_guards_configured():
        logger.warning(
            "TELEGRAM_BOT_TOKEN is set but neither TELEGRAM_WEBHOOK_SECRET nor "
            "TELEGRAM_ALLOWED_USER_ID is configured — POST /telegram/webhook "
            "refuses every delivery (503) until at least one guard is set."
        )
    elif not settings.telegram_webhook_secret:
        logger.warning(
            "TELEGRAM_WEBHOOK_SECRET is not set — webhook deliveries are gated "
            "only by the TELEGRAM_ALLOWED_USER_ID allowlist, which cannot "
            "authenticate the caller (a forged update can claim any user id). "
            "Register the webhook with a secret_token so Telegram signs each call."
        )


def parse_command(text: str) -> tuple[str, str] | None:
    """Parse a bot command, tolerating the ``/cmd@BotName`` suffix.

    ``"/note@JoidyBot buy milk"`` → ``("note", "buy milk")``.
    Returns ``None`` for non-command messages.
    """
    text = (text or "").strip()
    if not text.startswith("/"):
        return None
    head, _, args = text.partition(" ")
    command = head[1:].split("@", 1)[0].strip().lower()
    if not command:
        return None
    return command, args.strip()


def log_event(
    db: Session,
    *,
    update_id: int | None = None,
    telegram_user_id: int | None = None,
    chat_id: int | None = None,
    command: str = "",
    message_text: str = "",
    status: str = "received",
    response: str = "",
    error: str | None = None,
    user_id: int | None = None,
) -> TelegramEvent:
    """Persist an interaction row in ``telegram_events``."""
    event = TelegramEvent(
        update_id=update_id,
        telegram_user_id=telegram_user_id,
        user_id=user_id,
        chat_id=chat_id,
        command=command[:32],
        message_text=(message_text or "")[:MAX_STORED_TEXT_CHARS],
        status=status,
        response=(response or "")[:MAX_STORED_TEXT_CHARS],
        error=error,
    )
    db.add(event)
    db.commit()
    return event


def _scrub_bot_token(text: str) -> str:
    """Mask the configured bot token inside ``text`` (#2271).

    Every Telegram Bot API URL carries ``/bot<token>/…`` and httpx
    exceptions stringify the full request URL, so any ``str(exc)`` from a
    bot call can embed the live token. Scrub it before the text reaches
    logs or the ``telegram_events.error`` column.
    """
    token = settings.telegram_bot_token
    return text.replace(token, "***") if token else text


def _describe_http_error(exc: httpx.HTTPError) -> str:
    """Token-safe one-line description of an httpx failure (#2271).

    Never log ``str(exc)`` for calls against ``/bot<token>/…`` URLs — the
    exception text embeds the request URL. Keep only the exception type
    and, for HTTPStatusError, the status code (the worker's type-name-only
    convention, #1299).
    """
    if isinstance(exc, httpx.HTTPStatusError):
        return f"{type(exc).__name__}(status={exc.response.status_code})"
    return type(exc).__name__


def _token_free_error(exc: httpx.HTTPError) -> httpx.HTTPError:
    """Return an equivalent httpx error with the bot token masked (#2271).

    ``raise_for_status`` and transport errors raised against
    ``/bot<token>/…`` embed the secret in both ``str(exc)`` and
    ``exc.request.url`` — whatever logs or persists the exception upstream
    would leak it. Rebuild the exception with the token masked so the same
    type, message and status code still propagate safely.
    """
    message = _scrub_bot_token(str(exc))
    try:
        request = httpx.Request(exc.request.method, _scrub_bot_token(str(exc.request.url)))
    except RuntimeError:
        request = httpx.Request("POST", TELEGRAM_API)
    if isinstance(exc, httpx.HTTPStatusError):
        return httpx.HTTPStatusError(message, request=request, response=exc.response)
    if isinstance(exc, httpx.RequestError):
        return type(exc)(message, request=request)
    return httpx.HTTPError(message)


async def send_message(chat_id: int, text: str) -> bool:
    """Send a reply through the Telegram Bot API. Best-effort."""
    if not is_configured() or not chat_id or not text:
        return False
    url = f"{TELEGRAM_API}/bot{settings.telegram_bot_token}/sendMessage"
    payload = {"chat_id": chat_id, "text": text[:MAX_REPLY_CHARS]}
    try:
        async with http_client(timeout=15.0) as client:
            r = await client.post(url, json=payload)
            r.raise_for_status()
            return True
    except httpx.HTTPError as exc:
        logger.warning("Telegram sendMessage failed: %s", _describe_http_error(exc))
        return False


async def set_webhook(url: str) -> dict[str, Any]:
    """Register the webhook URL with Telegram's ``setWebhook`` API."""
    if not is_configured():
        raise RuntimeError("Telegram bot is not configured (TELEGRAM_BOT_TOKEN)")
    payload: dict[str, Any] = {"url": url, "allowed_updates": ["message"]}
    if settings.telegram_webhook_secret:
        payload["secret_token"] = settings.telegram_webhook_secret
    try:
        async with http_client(timeout=15.0) as client:
            r = await client.post(
                f"{TELEGRAM_API}/bot{settings.telegram_bot_token}/setWebhook",
                json=payload,
            )
            r.raise_for_status()
            return dict(r.json())
    except httpx.HTTPError as exc:
        logger.warning("Telegram setWebhook failed: %s", _describe_http_error(exc))
        raise _token_free_error(exc) from None


async def delete_webhook() -> dict[str, Any]:
    """Remove the webhook (fall back to manual polling/getMe debugging)."""
    if not is_configured():
        raise RuntimeError("Telegram bot is not configured (TELEGRAM_BOT_TOKEN)")
    try:
        async with http_client(timeout=15.0) as client:
            r = await client.post(f"{TELEGRAM_API}/bot{settings.telegram_bot_token}/deleteWebhook")
            r.raise_for_status()
            return dict(r.json())
    except httpx.HTTPError as exc:
        logger.warning("Telegram deleteWebhook failed: %s", _describe_http_error(exc))
        raise _token_free_error(exc) from None


# ── Command handlers ──────────────────────────────


def _usage(usage: str, locale: str | None) -> str:
    return f"{_t(locale, 'usage_prefix')} {usage}\n\n{tr(locale, _HELP_TEXT)}"


def _note_source_path(title: str) -> str | None:
    """Build a unique vault path for a quick-capture note.

    Returns ``None`` when no vault is configured — the note is still created
    in the database, just without a backing ``.md`` file.
    """
    vault = (settings.vault_path or "").rstrip("/")
    if not vault:
        return None
    now = get_local_now()
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", title)[:40].strip("-").lower() or "note"
    folder = os.path.join(vault, "Telegram")
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as exc:
        logger.warning("Could not create Telegram vault folder %s: %s", folder, exc)
    return f"{folder}/{now:%Y%m%d}-{now:%H%M%S}-{slug}.md"


def _cmd_note(db: Session, args: str, user_id: int = TELEGRAM_USER_ID, locale: str | None = None) -> str:
    if not args:
        return _usage("/note <text>", locale)
    from services.note_service import create_note  # local import: avoid cycles

    title = args.splitlines()[0].strip()[:80] or "Telegram note"
    note, gami = create_note(
        db,
        title=title,
        content=args,
        tags=["telegram"],
        source="telegram",
        source_path=_note_source_path(title),
        user_id=user_id,
    )
    # The Telegram folder is never the managed objectives folder — guard the
    # skip sentinel anyway so a future skip path degrades to an error reply.
    if note is None:
        return _t(locale, "command_error")
    reply = _t(locale, "note_saved", title=note.title)
    if gami and gami.xp_awarded:
        reply += _t(locale, "xp_suffix", xp=gami.xp_awarded)
    return reply


def _cmd_goal(db: Session, args: str, user_id: int = TELEGRAM_USER_ID, locale: str | None = None) -> str:
    if not args:
        return _usage("/goal <text>", locale)
    goal = Goal(
        user_id=user_id,
        title=sanitize_title(args[:500]),
        temporality=GoalTemporality.ONEOFF,
        measurement_type=GoalMeasurement.BOOLEAN,
        target_value=1.0,
        state=GoalState.ACTIVE,
    )
    db.add(goal)
    db.commit()
    db.refresh(goal)
    return _t(locale, "goal_created", title=goal.title)


def _cmd_checkin(db: Session, args: str, user_id: int = TELEGRAM_USER_ID, locale: str | None = None) -> str:
    if not args:
        return _usage("/checkin <1-5> [note]", locale)
    parts = args.split(None, 1)
    try:
        score = int(parts[0])
    except ValueError:
        return _usage("/checkin <1-5> [note]", locale)
    if score < 1 or score > 5:
        return _t(locale, "checkin_range")
    note = parts[1] if len(parts) > 1 else None
    create_or_update_mood(db, user_id, score, note)
    return _t(locale, "checkin_saved", score=score)


async def _cmd_ask(db: Session, args: str, user_id: int = TELEGRAM_USER_ID, locale: str | None = None) -> str:
    if not args:
        return _usage("/ask <question>", locale)
    if not await ai_module_available():
        return _t(locale, "ai_disabled")
    try:
        async with http_client(timeout=60.0) as client:
            r = await client.post(
                f"{settings.ai_service_url}/rag",
                # ``user_id`` scopes retrieval to the sender's notes (#2594
                # security review) — the ai-service /rag request model
                # accepts it since the notes tenancy wave (#2591). ``locale``
                # steers the prompt language (#2571).
                json={"question": args[:1000], "top_k": 5, "user_id": user_id, "locale": locale},
                headers=internal_headers(),
            )
            r.raise_for_status()
            data = r.json()
    except httpx.HTTPError as exc:
        logger.warning("ai-service /rag call failed: %s", exc)
        return _t(locale, "ai_unavailable")

    status = data.get("status")
    if status == "success" and data.get("answer"):
        return str(data["answer"])
    if status == "disabled":
        return _t(locale, "no_ai_provider")
    if status == "circuit_open":
        return _t(locale, "circuit_open")
    return _t(locale, "no_answer")


def _cmd_status(db: Session, user_id: int = TELEGRAM_USER_ID, locale: str | None = None) -> str:
    stats = db.query(UserStats).filter(UserStats.user_id == user_id).first()
    xp = stats.total_xp if stats else 0
    current_streak = stats.current_streak if stats else 0
    longest_streak = stats.longest_streak if stats else 0

    stages = get_plant_stages(db)
    stage_idx = stats.plant_stage if stats else 0
    stage_idx = max(0, min(stage_idx, len(stages) - 1))
    plant_name = stages[stage_idx][1] if stages else "semilla"

    lines = [
        _t(locale, "status_header"),
        _t(locale, "status_xp", xp=xp, plant=plant_name),
        _t(locale, "status_streak", current=current_streak, longest=longest_streak),
    ]

    mood = get_today_mood(db, user_id)
    if mood:
        lines.append(_t(locale, "mood_today", score=mood.score))
    else:
        lines.append(_t(locale, "mood_not_recorded"))

    # Tenant-scoped (#2592): without the user filter the bot reported every
    # tenant's ACTIVE DAILY goals. The id is the sender-resolved tenant
    # (#2594), not the bootstrap fallback.
    daily_goals = (
        db.query(Goal)
        .filter(
            Goal.user_id == user_id,
            Goal.temporality == GoalTemporality.DAILY,
            Goal.state == GoalState.ACTIVE,
        )
        .order_by(Goal.created_at.asc())
        .limit(20)
        .all()
    )
    if daily_goals:
        progress = get_bulk_goal_progress(daily_goals, db)
        lines.append(_t(locale, "todays_goals"))
        for goal in daily_goals:
            done = goal.is_completed or progress.get(goal.id, 0.0) >= goal.target_value
            mark = "[x]" if done else "[ ]"
            lines.append(f"  {mark} {goal.title} ({goal.current_value:g}/{goal.target_value:g})")
    else:
        lines.append(_t(locale, "no_daily_goals"))
    return "\n".join(lines)


async def _cmd_link(db: Session, args: str, base: dict[str, Any]) -> str:
    """Redeem a ``/link <code>`` minted via ``POST /telegram/link`` (#2594)."""
    if base["telegram_user_id"] is None:
        return "Cannot link: this update carries no sender id."
    link = await asyncio.to_thread(claim_link_code, db, args, base["telegram_user_id"], base["chat_id"])
    if link is None:
        return "Invalid, expired or already-claimed link code. Mint a fresh one with POST /telegram/link."
    base["user_id"] = link.user_id
    return "Linked — commands now write to your Joidy account. Try /status."


async def _dispatch(
    db: Session, command: str, args: str, user_id: int = TELEGRAM_USER_ID, locale: str | None = None
) -> str:
    if command in ("start", "help"):
        return tr(locale, _HELP_TEXT)
    if command == "link":
        # Reaching dispatch means the sender already resolved to a link.
        return _t(locale, "already_linked")
    if command == "note":
        return await asyncio.to_thread(_cmd_note, db, args, user_id, locale)
    if command == "goal":
        return await asyncio.to_thread(_cmd_goal, db, args, user_id, locale)
    if command == "checkin":
        return await asyncio.to_thread(_cmd_checkin, db, args, user_id, locale)
    if command == "ask":
        return await _cmd_ask(db, args, user_id, locale)
    if command == "status":
        return await asyncio.to_thread(_cmd_status, db, user_id, locale)
    return _t(locale, "unknown_command", command=command)


def _try_claim_update(db: Session, base: dict[str, Any]) -> TelegramEvent | None:
    """Insert the ``received`` ledger row that claims ``update_id`` (#2139).

    Telegram retries webhook deliveries until it gets a 200, and parallel
    deliveries can race — the partial unique index
    ``uq_telegram_events_update_id`` (non-``ignored`` rows) is the
    exactly-once backstop: the first delivery wins the insert, every other
    delivery fails it and is deduplicated instead of re-running commands
    (which used to create duplicate notes/XP). Returns the claimed row, or
    ``None`` when the ``update_id`` was already claimed.
    """
    event = TelegramEvent(
        update_id=base["update_id"],
        telegram_user_id=base["telegram_user_id"],
        user_id=base.get("user_id"),
        chat_id=base["chat_id"],
        message_text=(base["message_text"] or "")[:MAX_STORED_TEXT_CHARS],
        status="received",
    )
    db.add(event)
    try:
        db.flush()
    except IntegrityError:
        # Already claimed — the caller logs the delivery as a duplicate.
        db.rollback()
        return None
    return event


def _finish_event(
    db: Session,
    claimed: TelegramEvent | None,
    base: dict[str, Any],
    *,
    command: str = "",
    status: str,
    response: str = "",
    error: str | None = None,
) -> TelegramEvent:
    """Finalize the claimed row, or write a standalone one (no update_id)."""
    if claimed is None:
        return log_event(
            db,
            **base,
            command=command,
            status=status,
            response=response,
            error=error,
        )
    claimed.user_id = base.get("user_id")
    claimed.command = command[:32]
    claimed.status = status
    claimed.response = (response or "")[:MAX_STORED_TEXT_CHARS]
    claimed.error = error
    db.commit()
    return claimed


async def handle_update(db: Session, update: dict[str, Any]) -> dict[str, Any]:
    """Process one Telegram webhook update and persist a ``telegram_events`` row.

    Always returns a JSON-serializable dict; the router answers 200 so
    Telegram does not retry. ``handled`` is False for unsupported updates,
    duplicates and unauthorized senders.
    """
    update_id = update.get("update_id")
    raw_message = update.get("message")
    message = raw_message if isinstance(raw_message, dict) else {}
    text = message.get("text") or ""
    from_user = message.get("from")
    telegram_user_id = from_user.get("id") if isinstance(from_user, dict) else None
    chat = message.get("chat")
    chat_id = chat.get("id") if isinstance(chat, dict) else None

    base: dict[str, Any] = {
        "update_id": update_id if isinstance(update_id, int) else None,
        "telegram_user_id": telegram_user_id if isinstance(telegram_user_id, int) else None,
        "chat_id": chat_id if isinstance(chat_id, int) else None,
        "message_text": text,
    }

    if not isinstance(text, str) or not text:
        await asyncio.to_thread(log_event, db, **base, status="ignored", response="unsupported update type")
        return {"handled": False, "reason": "unsupported_update"}

    # Exactly-once claim BEFORE doing any work (#2139): the unique index on
    # telegram_events.update_id — not a check-then-insert read — decides
    # dedup, so parallel deliveries and webhook retries lose the insert
    # instead of racing past the check and duplicating side effects.
    claimed: TelegramEvent | None = None
    if base["update_id"] is not None:
        claimed = await asyncio.to_thread(_try_claim_update, db, base)
        if claimed is None:
            await asyncio.to_thread(log_event, db, **base, status="ignored", response="duplicate update")
            return {"handled": False, "reason": "duplicate"}

    parsed = parse_command(text)

    # ── Sender → joidy user resolution (#2594) ──────────────────────────
    # A claimed telegram_user_links row decides the tenant. Without one the
    # legacy single-user mapping holds *only* while no link exists at all;
    # once any account is linked, unmapped senders are refused (except
    # ``/link``, which is the claiming path itself). The lookup runs ahead of
    # the allowlist gate so the gate can exempt the link paths below.
    link = await asyncio.to_thread(get_link_by_telegram_id, db, base["telegram_user_id"])

    # Allowlist gate (#2143) with a conservative link-path bypass (PR #2661
    # review): a restricted TELEGRAM_ALLOWED_USER_ID would otherwise deadlock
    # the bot — no unmapped sender could ever reach /link to onboard, and a
    # sender holding a claimed link would be locked out of their own
    # account. A claimed link row or the /link command itself therefore
    # bypasses the allowlist; every other sender/command still requires it.
    link_path = link is not None or (parsed is not None and parsed[0] == "link")
    if not is_authorized(base["telegram_user_id"]) and not link_path:
        await asyncio.to_thread(
            _finish_event,
            db,
            claimed,
            base,
            status="unauthorized",
            response="sender not in TELEGRAM_ALLOWED_USER_ID",
        )
        logger.info("Ignoring Telegram update from unauthorized user %s", base["telegram_user_id"])
        return {"handled": False, "reason": "unauthorized"}

    joidy_user_id: int = TELEGRAM_USER_ID
    if link is not None and link.user_id is not None:
        joidy_user_id = link.user_id
        if base["chat_id"] and link.chat_id != base["chat_id"]:
            link.chat_id = base["chat_id"]
            await asyncio.to_thread(db.commit)
    elif parsed is not None and parsed[0] == "link":
        reply = await _cmd_link(db, parsed[1], base)
        await asyncio.to_thread(_finish_event, db, claimed, base, command="link", status="processed", response=reply)
        if base["chat_id"]:
            await send_message(base["chat_id"], reply)
        return {"handled": True, "command": "link", "reply": reply}
    elif await asyncio.to_thread(_any_links, db):
        reply = (
            "This Telegram account is not linked to a Joidy user. "
            "Mint a code with POST /telegram/link and send /link <code>."
        )
        await asyncio.to_thread(_finish_event, db, claimed, base, status="unlinked", response=reply)
        if base["chat_id"]:
            await send_message(base["chat_id"], reply)
        return {"handled": False, "reason": "unlinked", "reply": reply}

    base["user_id"] = joidy_user_id

    # Replies follow the resolved tenant's synced UI locale (#2571) — resolved
    # once per delivery; defaults to the product default (es) when unset.
    locale = await asyncio.to_thread(get_user_locale, db, joidy_user_id)

    if parsed is None:
        reply = _t(locale, "commands_only")
        await asyncio.to_thread(_finish_event, db, claimed, base, command="message", status="processed", response=reply)
    else:
        command, args = parsed
        try:
            reply = await _dispatch(db, command, args, joidy_user_id, locale)
            await asyncio.to_thread(
                _finish_event, db, claimed, base, command=command, status="processed", response=reply
            )
        except Exception as exc:
            if isinstance(exc, httpx.HTTPError):
                # httpx error text embeds the request URL — a bot-token leak
                # if a /bot<token>/… call ever reaches this handler — so log
                # only the token-safe description (#2271). Everything else
                # keeps its traceback.
                logger.error("Telegram command /%s failed: %s", command, _describe_http_error(exc))
            else:
                logger.exception("Telegram command /%s failed", command)
            reply = _t(locale, "command_error")
            await asyncio.to_thread(
                _finish_event,
                db,
                claimed,
                base,
                command=command,
                status="error",
                response=reply,
                error=_scrub_bot_token(f"{type(exc).__name__}: {exc}")[:1000],
            )

    if base["chat_id"]:
        await send_message(base["chat_id"], reply)

    return {
        "handled": True,
        "command": parsed[0] if parsed else "message",
        "reply": reply,
    }
