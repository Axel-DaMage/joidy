import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC
from pathlib import Path
from time import perf_counter
from typing import Any

from config import settings
from database import init_db
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from logging_config import setup_logging
from middleware.body_size_limit import BodySizeLimitMiddleware
from middleware.metrics import MetricsMiddleware
from middleware.rate_limit import RateLimitMiddleware
from middleware.request_id import RequestIdMiddleware
from middleware.security_headers import SecurityHeadersMiddleware
from routers import (
    achievements,
    agent_docs,
    agent_memories,
    agent_tools,
    ai,
    analytics,
    auth,
    calendar_tasks,
    collaboration,
    config,
    diagnostics,
    export,
    focus,
    folders,
    gamification,
    goals,
    inbox,
    internal_tools,
    learn,
    metrics,
    mood,
    notes,
    pairing,
    personal_streaks,
    planning,
    push,
    ritual,
    sessions,
    share_tunnel,
    shortlist,
    skills,
    stats,
    sync,
    system,
    tags,
    telegram,
    upload,
    user_settings,
    users,
    vault,
    vault_webhook,
    websocket,
)
from routers.integrations import contacts, github, gmail, google, spotify, strava
from routers.integrations import health as integration_health
from services import telegram_service
from services.auth_service import (
    _connection_host,
    _effective_auth_password,
    _enforce_active_user,
    _is_loopback,
    db_session_from_scope,
    get_current_user,
    get_current_user_or_internal,
    verify_token,
    warn_if_unusable_auth_password,
)
from services.env_file import env_file_permissions, get_env_file, get_persisted
from services.exceptions import (
    AuthenticationError,
    ConflictError,
    DomainError,
    ForbiddenError,
    GoalNotFound,
    GoalParentCycleError,
    GoalParentNotFoundError,
    GoalSelfParentError,
    InvalidGoalParent,
    ResourceNotFoundError,
    RitualFutureDayCloseError,
    RitualPlanGoalNotFound,
    RitualPlanGoalNotPlannable,
    RitualPlanTaskNotFound,
    RitualSessionNotFound,
    UnprocessableDomainError,
    ValidationError,
)
from services.http_client import aclose_http_clients, http_client
from services.response_cache import get_cache_stats
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

logger = logging.getLogger(__name__)

# Goal state evaluation cadence (#1519). The evaluator used to run inline
# inside GET /goals and /goals/execution-queue, so every read paid for the
# full pass — active-goal scan, bulk progress join, per-expired-goal vault
# writes and a commit. It now runs on this periodic task; reads serve
# persisted state only. 60s bounds state-transition staleness (expiry,
# rollover/snowball, ONEOFF auto-complete) while staying cheap: an idle
# pass is one indexed query plus a no-op commit. Single-worker uvicorn
# (WEB_CONCURRENCY=1, see Dockerfile) keeps this a single scheduler.
GOAL_EVALUATION_INTERVAL_SECONDS = 60.0

# How long shutdown waits for an in-flight worker-thread pass to finish
# before giving up (#2355). A pass writes vault files, so it needs real
# time; a wedged pass must not stall shutdown either.
GOAL_EVALUATION_SHUTDOWN_TIMEOUT = 30.0

# Handle to the shielded in-flight pass while one runs. eval_task.cancel()
# unwinds the loop's awaiter but the worker thread — holding a SessionLocal
# session and writing vault files — keeps going; lifespan teardown joins it
# through this handle so shutdown cannot tear a mid-write file (#2355).
_eval_pass_in_flight: asyncio.Task[None] | None = None

# Integration connection-health sweep cadence (#2515). Each pass probes the
# configured integrations (at most one provider call each — a token refresh
# or a single GET), diffs the persisted snapshot and broadcasts
# connected → degraded transitions over the WebSocket so a dead grant
# surfaces as a notification instead of a silently broken feature. 300s
# matches the frontend's existing googleSession poll cadence: detection
# latency is bounded by the interval plus the provider's access-token TTL.
INTEGRATION_HEALTH_INTERVAL_SECONDS = 300.0


async def _integration_health_loop() -> None:
    """Periodically sweep integration connection health (#2515).

    Runs one pass at startup — a grant that died while the API was down is
    caught immediately — then sleeps between passes. A failed pass is logged
    and retried next tick; per-provider probe failures degrade to ``error``
    state inside the sweep and never reach here.
    """
    from services import integration_health_service

    while True:
        try:
            await integration_health_service.run_health_sweep()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception(
                "Integration health sweep failed; retrying in %.0fs",
                INTEGRATION_HEALTH_INTERVAL_SECONDS,
            )
        await asyncio.sleep(INTEGRATION_HEALTH_INTERVAL_SECONDS)


async def _await_in_flight_eval_pass() -> None:
    """Join the shielded in-flight eval pass on shutdown, bounded (#2355)."""
    in_flight = _eval_pass_in_flight
    if in_flight is None or in_flight.done():
        return
    _, pending = await asyncio.wait({in_flight}, timeout=GOAL_EVALUATION_SHUTDOWN_TIMEOUT)
    if pending:
        logger.warning(
            "Goal evaluation pass still running after %.0fs; shutdown proceeds",
            GOAL_EVALUATION_SHUTDOWN_TIMEOUT,
        )


async def _goal_evaluation_loop() -> None:
    """Periodically evaluate active goals off the request path (#1519).

    Runs one pass immediately at startup — covering expirations that
    accrued while the API was down — then sleeps between passes. The
    sync DB + vault-write work happens in a worker thread so the event
    loop is never blocked; a failed pass is logged and retried next tick.
    The pass is shielded so a shutdown cancel unwinds this awaiter without
    interrupting the thread mid-write — teardown joins it via
    ``_eval_pass_in_flight`` (#2355).
    """
    global _eval_pass_in_flight
    from services.goal_service import run_goal_evaluation_pass

    while True:
        try:
            _eval_pass_in_flight = asyncio.ensure_future(asyncio.to_thread(run_goal_evaluation_pass))
            await asyncio.shield(_eval_pass_in_flight)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception(
                "Scheduled goal evaluation failed; retrying in %.0fs",
                GOAL_EVALUATION_INTERVAL_SECONDS,
            )
        finally:
            if _eval_pass_in_flight is not None and _eval_pass_in_flight.done():
                _eval_pass_in_flight = None
        await asyncio.sleep(GOAL_EVALUATION_INTERVAL_SECONDS)


class RequestTimingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        start = perf_counter()
        response: Response = await call_next(request)
        duration_ms = (perf_counter() - start) * 1000
        response.headers["X-Process-Time"] = f"{duration_ms:.2f}ms"
        if duration_ms >= 500:
            logger.warning(
                "[api] slow_request path=%s duration_ms=%.2f status=%s",
                request.url.path,
                duration_ms,
                response.status_code,
            )
        return response


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    setup_logging()

    # Security guard (#647): refuse to boot in production without an
    # AUTH_PASSWORD. An empty password previously caused get_current_user()
    # to bypass auth entirely, leaving every authenticated endpoint open.
    # Failing fast at startup is safer than silently running an open server.
    if settings.app_env == "production" and not settings.auth_password:
        logger.critical(
            "AUTH_PASSWORD is not set in production. Refusing to start with "
            "authentication disabled. Set AUTH_PASSWORD in your .env."
        )
        raise RuntimeError(
            "AUTH_PASSWORD must be set when APP_ENV=production. "
            "Authentication is disabled without it — refusing to start."
        )

    # Security guard (#1332): SECRET_KEY signs every JWT. .env.example ships
    # the placeholder "change_this_to_a_random_secret_key" — manual
    # `docker compose` deploys can boot with it, making every token forgeable.
    # Refuse to start in production; warn loudly elsewhere (the CLI generates
    # a real key, so this should never fire in managed installs).
    _secret_key = get_persisted("SECRET_KEY") or settings.secret_key
    _placeholder_secrets = {
        "",
        "change_this_to_a_random_secret_key",
        "dev_secret_change_me",
        "changeme",
        "secret",
    }
    if _secret_key.strip().lower() in _placeholder_secrets:
        _msg = (
            "SECRET_KEY is unset or still the .env.example placeholder — JWTs "
            "signed with it are forgeable. Generate one with "
            "'openssl rand -hex 32'."
        )
        if settings.app_env in ("production", "desktop"):
            logger.critical("%s Refusing to start.", _msg)
            raise RuntimeError(_msg)
        logger.warning("%s Fix it before exposing this instance.", _msg)

    # Loud warning when the dev auth bypass is active (#1282). The bypass is
    # restricted to loopback clients, but an operator publishing ports on
    # 0.0.0.0 must still know the API is running unauthenticated for local
    # callers.
    if not _effective_auth_password():
        logger.warning(
            "AUTH_PASSWORD is not set — dev auth bypass is ACTIVE. "
            "Unauthenticated requests are accepted from loopback clients "
            "(127.0.0.0/8, ::1) only; every other client must present a valid "
            "Bearer token. Set AUTH_PASSWORD to require authentication."
        )

    # Startup warning (#1281): the .env file holds every deployment secret.
    # Flag permissions looser than owner-only so files created by hand or
    # under a permissive umask get noticed — the CLI (`joidy` bootstrap) and
    # write_env() both enforce 0o600, but neither may have run yet.
    env_perms = env_file_permissions()
    if env_perms is not None and env_perms & 0o077:
        logger.warning(
            "%s has mode %04o — readable by other users on this host. It contains secrets; run 'chmod 600 %s'.",
            get_env_file(),
            env_perms,
            get_env_file(),
        )

    # Startup warning (#2246): AUTH_PASSWORD is bcrypt-only — a non-bcrypt
    # value locks everyone out, so flag it at boot instead of at login time.
    warn_if_unusable_auth_password()

    # Startup warning (#2143): a configured Telegram bot with no webhook
    # guards is an unauthenticated write path — the endpoint refuses all
    # deliveries, and this log tells the operator why.
    telegram_service.warn_if_webhook_unguarded()

    # Run on a worker thread: init_db() blocks on pg_advisory_lock +
    # `alembic upgrade head`, and doing it inline froze the event loop for
    # the whole migration window — /health probes and WebSocket accepts
    # stalled on every lock-losing worker (#2355). The loop is only
    # captured afterwards, by websocket.set_main_loop() below.
    await asyncio.to_thread(init_db)
    logger.info("Database initialization complete")

    # Capture the running event loop so sync endpoints (threadpool, no loop)
    # can still schedule WebSocket broadcasts (#992).
    websocket.set_main_loop(asyncio.get_running_loop())

    # Auto-restore goals from vault if DB has none (#504). Skipped under
    # APP_ENV=test: the vault holds real user data on dev machines and would
    # seed the test DB (#1158). CI has no vault, which masked this.
    if settings.app_env != "test":
        try:
            from database import SessionLocal
            from models.goal import Goal
            from services.joidy_vault_writer import restore_goals_from_vault

            with SessionLocal() as db:
                if db.query(Goal).count() == 0:
                    result = restore_goals_from_vault(db)
                    if result["restored"] > 0:
                        logger.info("Restored %d goals from vault", result["restored"])
        except Exception:
            logger.exception("Failed to auto-restore goals from vault")

    # Zero-config vault provisioning (#2491): a missing or completely empty
    # vault dir gets materialized and seeded (managed folder skeleton,
    # README.md, .gitignore, starter daily note). A non-empty vault is an
    # existing user vault and is left untouched. Best-effort like the goal
    # auto-restore above and skipped under APP_ENV=test.
    if settings.app_env != "test":
        try:
            from database import SessionLocal
            from services.vault_provision import provision_vault

            with SessionLocal() as db:
                provision_vault(db)
                # Per-user vault roots (#2595): seed ``{vault}/.users/{id}``
                # for every registered account so a member's first login
                # finds the same managed skeleton as the bootstrap vault.
                # Best-effort per user — one failing root must not skip the
                # rest.
                from models.user import User

                for uid in [row.id for row in db.query(User.id).all() if row.id > 1]:
                    try:
                        provision_vault(db, uid)
                    except Exception:
                        logger.exception("Failed to provision vault for user %s", uid)
        except Exception:
            logger.exception("Failed to provision vault")

    # Managed vault inbox folder (#1811): create it on startup when a vault
    # is configured — never overwrites/empties an existing one. Best-effort
    # like the goal auto-restore above and skipped under APP_ENV=test.
    if settings.app_env != "test":
        try:
            from database import SessionLocal
            from services.inbox_service import ensure_inbox_folder

            with SessionLocal() as db:
                if ensure_inbox_folder(db):
                    logger.info("Vault inbox folder ensured")
        except Exception:
            logger.exception("Failed to ensure vault inbox folder")

    # Learning Paths seed catalog (#2715): upsert the bundled curricula
    # (api/seed_data/learning_paths/*.toml) into system rows. Best-effort
    # like the blocks above — the docs-check gate
    # (scripts/check_learning_paths.py) and the api test suite already make
    # a bad seed unmergeable, but a corrupt image must never take the API
    # down. Skipped under APP_ENV=test so tests own their catalog state.
    if settings.app_env != "test":
        try:
            from database import SessionLocal
            from services.learn_seed_service import sync_learning_path_seeds

            with SessionLocal() as db:
                summary = sync_learning_path_seeds(db)
                if summary["paths_created"] or summary["concepts_created"]:
                    logger.info("Learning-path seed sync: %s", summary)
        except Exception:
            logger.exception("Failed to sync learning-path seeds")

    # Periodic goal evaluation (#1519): expirations, rollovers, snowball
    # spawns and the vault-file sync they trigger happen here instead of
    # inside GET /goals. Skipped under APP_ENV=test like the vault
    # auto-restore above — tests drive evaluate_active_goals directly.
    eval_task: asyncio.Task | None = None
    health_task: asyncio.Task | None = None
    if settings.app_env != "test":
        eval_task = asyncio.create_task(_goal_evaluation_loop())
        # Integration connection-health sweep (#2515): skipped under
        # APP_ENV=test like the goal loop — tests drive run_health_sweep
        # directly so probes never hit real providers.
        health_task = asyncio.create_task(_integration_health_loop())

    yield

    if health_task is not None:
        health_task.cancel()
        with suppress(asyncio.CancelledError):
            await health_task
    if eval_task is not None:
        eval_task.cancel()
        with suppress(asyncio.CancelledError):
            await eval_task
        # The shielded worker-thread pass survives the cancel — join it
        # (bounded) so shutdown cannot tear a mid-write vault file (#2355).
        await _await_in_flight_eval_pass()
    # Drain tracked WebSocket broadcast sends so a SIGTERM does not abandon
    # one mid-frame (#2353).
    await websocket.drain_broadcasts()
    # Drain in-flight Google-sync flushes so a SIGTERM does not kill one
    # mid-write against Google/DB (#2355).
    from services import task_google_sync

    await task_google_sync.aclose_pending_sync()
    await aclose_http_clients()
    # Release pooled DB connections instead of leaving them to die by TCP
    # timeout on restart (#2355). Runs off-loop and last, after every
    # session-owning drain above has settled.
    from database import engine

    await asyncio.to_thread(engine.dispose)


class CorsSafetyMiddleware(BaseHTTPMiddleware):
    """Ensure CORS headers on ALL responses, even during errors.

    Respects the configured CORS origins instead of always using ``*``.
    In production with specific origins, only the request's Origin is
    echoed back if it matches the allowlist.
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("Unhandled exception in request: %s %s", request.method, request.url.path)
            from starlette.responses import JSONResponse

            response = JSONResponse(
                status_code=500,
                content={"detail": "Internal server error"},
            )
        # Only add CORS headers if CORSMiddleware hasn't already set them
        # (CORSMiddleware runs first in the stack, but may skip on error paths).
        if "Access-Control-Allow-Origin" not in response.headers:
            if "*" in _cors_origins:
                response.headers["Access-Control-Allow-Origin"] = "*"
            else:
                request_origin = request.headers.get("origin")
                if request_origin and request_origin in _cors_origins:
                    response.headers["Access-Control-Allow-Origin"] = request_origin
                    response.headers.setdefault(
                        "Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS"
                    )
                    response.headers.setdefault(
                        "Access-Control-Allow-Headers", "Authorization, Content-Type, X-Request-Id"
                    )
        return response


app = FastAPI(
    title="Joidy API",
    version="0.1.0",
    description=(
        "Joidy — Personal Knowledge Management API with gamification.\n\n"
        "Manages notes, tags, goals, skills, gamification (XP/streaks/plant stages), "
        "and integrations (GitHub, vault sync).\n\n"
        "## Key Features\n"
        "- **Notes**: CRUD with WikiLink parsing, tag extraction, and AI embeddings\n"
        "- **Goals**: Temporal goals with rollover/snowball failure modes\n"
        "- **Gamification**: XP events, streaks, plant growth stages\n"
        "- **Skills**: Auto-generated skill tree from tag usage\n"
        "- **Graph**: Tag co-occurrence knowledge graph\n"
    ),
    lifespan=lifespan,
    # Disable auto-docs in production and the bundled desktop app for
    # security (reduces attack surface, #2315). Docs are still available in
    # development via /docs and /redoc.
    docs_url="/docs" if settings.app_env not in ("production", "desktop") else None,
    redoc_url="/redoc" if settings.app_env not in ("production", "desktop") else None,
    openapi_url="/openapi.json" if settings.app_env not in ("production", "desktop") else None,
    openapi_tags=[
        {"name": "notes", "description": "Note CRUD, tags, WikiLinks, and AI embeddings"},
        {"name": "tags", "description": "Tag management and knowledge graph"},
        {"name": "goals", "description": "Goal tracking with temporal and failure modes"},
        {"name": "inbox", "description": "Unified inbox triage and managed vault inbox folder"},
        {"name": "gamification", "description": "XP, streaks, plant stages, and activity tracking"},
        {"name": "skills", "description": "Auto-generated skill tree from tag usage"},
        {"name": "config", "description": "Application configuration management"},
        {"name": "planning", "description": "Planning and scheduling"},
        {"name": "github", "description": "GitHub integration (issues, PRs, OAuth)"},
        {"name": "vault", "description": "Vault sync status, management and webhook"},
        {"name": "ai", "description": "AI classification and RAG endpoints"},
        {"name": "personal_streaks", "description": "Personal streak tracking and analytics"},
        {"name": "mood", "description": "Daily mood tracking and analytics"},
    ],
)

# Transport translation table for service-layer domain exceptions (#2049).
# Resolved along ``type(exc).__mro__`` so specific domain errors win over
# generic semantic bases while keeping ``services/exceptions.py`` HTTP-free.
DOMAIN_EXCEPTION_STATUS_MAP: dict[type[DomainError], int] = {
    # Goal domain (reference implementation, #2049)
    GoalNotFound: 404,
    GoalSelfParentError: 400,
    GoalParentCycleError: 400,
    GoalParentNotFoundError: 400,
    InvalidGoalParent: 400,
    # Ritual domain (#2225)
    RitualSessionNotFound: 404,
    RitualPlanGoalNotFound: 422,
    RitualPlanGoalNotPlannable: 422,
    RitualPlanTaskNotFound: 422,
    RitualFutureDayCloseError: 422,
    # Reusable semantic bases for incremental service migrations
    ResourceNotFoundError: 404,
    ValidationError: 400,
    ConflictError: 409,
    UnprocessableDomainError: 422,
    AuthenticationError: 401,
    ForbiddenError: 403,
}


def resolve_domain_error_status(exc: DomainError) -> int:
    """Map a ``DomainError`` instance to its HTTP status code via MRO lookup."""
    for cls in type(exc).__mro__:
        if issubclass(cls, DomainError) and cls in DOMAIN_EXCEPTION_STATUS_MAP:
            return DOMAIN_EXCEPTION_STATUS_MAP[cls]
    return 500


@app.exception_handler(DomainError)
async def domain_error_exception_handler(request: Request, exc: DomainError) -> Response:
    """Translate transport-agnostic service ``DomainError``s into HTTP responses."""
    status_code = resolve_domain_error_status(exc)
    return JSONResponse(
        status_code=status_code,
        content={"detail": exc.detail},
        headers=exc.headers,
    )


app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(RequestTimingMiddleware)
# Body cap runs ahead of routing/JSON parsing, inside the rate limiter so
# rejected 413s still count against the quota. /upload is exempt — it
# enforces upload_max_*_bytes with a streamed read (#2273); the Notion zip
# import endpoint does the same (#2527).
app.add_middleware(
    BodySizeLimitMiddleware,
    max_bytes=settings.request_max_body_bytes,
    exempt_prefixes=("/upload", "/vault/import/notion/upload"),
)
app.add_middleware(RateLimitMiddleware)
# Metrics must wrap the rate limiter — middleware added later runs further
# out, and 429s returned inside RateLimitMiddleware used to bypass request
# metrics entirely (#1332).
app.add_middleware(MetricsMiddleware)


def _get_cors_origins() -> list[str]:
    """Return allowed CORS origins based on environment."""
    if settings.cors_allowed_origins:
        return [o.strip() for o in settings.cors_allowed_origins.split(",") if o.strip()]
    if settings.app_env in ("production", "desktop"):
        return []
    return ["*"]  # Development fallback: allow all


_cors_origins = _get_cors_origins()
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=settings.app_env in ("production", "desktop"),
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(CorsSafetyMiddleware)
app.add_middleware(RequestIdMiddleware)
# Outermost: security headers must reach every response, including CORS
# preflights, rate-limit 429s and exception-path 500s (#1283).
app.add_middleware(SecurityHeadersMiddleware)

app.include_router(notes.router, dependencies=[Depends(get_current_user_or_internal)])
app.include_router(collaboration.shared_router)
app.include_router(collaboration.router, dependencies=[Depends(get_current_user)])
app.include_router(collaboration.internal_router)
app.include_router(share_tunnel.router, dependencies=[Depends(get_current_user)])
app.include_router(share_tunnel.internal_router)
# Agent tool callbacks for the ai-service agent layer (#2549) — internal
# X-Internal-Secret auth is enforced per-route like /internal/collab.
app.include_router(internal_tools.router)
app.include_router(config.router)
# /metrics is intentionally public (#2321): Prometheus scrapes it without a
# JWT, the same posture as ai-service (#406) and the worker metrics server.
# The trust boundary is the internal compose network — worker and ai-service
# publish no host port, and the api port binds to loopback by default
# (BIND_ADDR, #1277). The payload is aggregate counters/histograms keyed by
# normalized route roots (#1323); it carries no user data.
app.include_router(metrics.router)
app.include_router(mood.router, dependencies=[Depends(get_current_user)])
app.include_router(tags.router, dependencies=[Depends(get_current_user)])
app.include_router(skills.router, dependencies=[Depends(get_current_user)])
app.include_router(learn.router, dependencies=[Depends(get_current_user)])
app.include_router(goals.router, dependencies=[Depends(get_current_user)])
app.include_router(inbox.router, dependencies=[Depends(get_current_user)])
app.include_router(gamification.router, dependencies=[Depends(get_current_user)])
app.include_router(achievements.router, dependencies=[Depends(get_current_user)])
app.include_router(personal_streaks.router, dependencies=[Depends(get_current_user)])
app.include_router(push.router, dependencies=[Depends(get_current_user)])
# GitHub's servers call /integrations/github/webhook without a JWT; the
# endpoint authenticates deliveries via the X-Hub-Signature-256 HMAC itself
# (#1318). Every other GitHub route stays behind the router dependency.
app.include_router(github.webhook_router)
app.include_router(github.router, dependencies=[Depends(get_current_user)])
# Google: per-route auth (the OAuth /callback must be reachable by the bare
# browser redirect; token/status/data routes declare their own deps).
app.include_router(google.router)
# Gmail (#42): dedicated Gmail API surface over the shared Google OAuth
# token — JWT-protected except the /accounts/callback OAuth browser redirect
# (#1659), mounted public like github.webhook_router; its CSRF gate is the
# HMAC-signed state param verified inside the handler.
app.include_router(gmail.callback_router)
app.include_router(gmail.router, dependencies=[Depends(get_current_user)])
# Google Contacts (#43): all routes are JWT-protected; the router proxies the
# shared Google OAuth token to the People API — no public endpoints.
app.include_router(contacts.router, dependencies=[Depends(get_current_user)])
# Connection-health snapshot (#2515): per-route auth — GET for users,
# POST /check also accepts the internal service token for schedulers.
app.include_router(integration_health.router)
# Strava: per-route auth like Google — /callback (browser redirect) and
# /webhook (Strava servers) must be reachable without a user JWT; every
# other route declares get_current_user itself (#44).
app.include_router(strava.router)
# Spotify: per-route auth like Strava/Google — /callback (bare browser
# redirect from accounts.spotify.com) must be reachable without a user JWT;
# every other route declares get_current_user itself (#45).
app.include_router(spotify.router)
app.include_router(vault.router, dependencies=[Depends(get_current_user_or_internal)])
app.include_router(folders.router, dependencies=[Depends(get_current_user)])
app.include_router(ai.router, dependencies=[Depends(get_current_user)])
app.include_router(agent_memories.router, dependencies=[Depends(get_current_user)])
app.include_router(planning.router, dependencies=[Depends(get_current_user)])
app.include_router(ritual.router, dependencies=[Depends(get_current_user)])
app.include_router(focus.router, dependencies=[Depends(get_current_user)])
app.include_router(calendar_tasks.router, dependencies=[Depends(get_current_user)])
# Agent write-tool settings, audit trail and confirmations (#2552) — user
# side of the /internal/agent-tools execution boundary.
app.include_router(agent_tools.router, dependencies=[Depends(get_current_user)])
# /ritual/shortlist lives in its own router while routers/ritual.py (#1808)
# is built in parallel — disjoint routes under the shared /ritual prefix.
app.include_router(shortlist.router, dependencies=[Depends(get_current_user)])
app.include_router(websocket.router)
app.include_router(vault_webhook.router)
# Deprecated /webhook/obsidian alias kept for one release (#2492).
app.include_router(vault_webhook.deprecated_router)
# Telegram's servers call /telegram/webhook without a JWT; the webhook
# verifies the secret header itself and management routes require auth
# at the endpoint level (#1132).
app.include_router(telegram.router)
app.include_router(auth.router)
# Device pairing (#2741): /auth/pair/{start,status} authenticate per-route via
# get_current_user; /auth/pair/redeem is intentionally public — the one-time
# code is the credential — and sits under the strict rate limit + lockout.
app.include_router(pairing.router)
# Sessions API (#2588): self-service routes are JWT-protected at router level;
# the admin revocation route enforces its own role check per endpoint
# (per-route auth, like telegram/google).
app.include_router(sessions.router, dependencies=[Depends(get_current_user)])
app.include_router(sessions.admin_router)
app.include_router(export.router, dependencies=[Depends(get_current_user)])
app.include_router(stats.router, dependencies=[Depends(get_current_user)])
app.include_router(analytics.router, dependencies=[Depends(get_current_user)])
app.include_router(sync.router, dependencies=[Depends(get_current_user)])
app.include_router(user_settings.router, dependencies=[Depends(get_current_user)])
app.include_router(users.router, dependencies=[Depends(get_current_user)])
app.include_router(upload.router, dependencies=[Depends(get_current_user)])
# /diagnostics (#2553): Settings → Developer utilities — whitelisted file-log
# tails, the redacted diagnostics bundle, agent context and log-level control.
# JWT-gated like the rest of the API; reads are confined to the mounted log
# dir, no docker socket.
app.include_router(diagnostics.router, dependencies=[Depends(get_current_user)])
# /vault/files/* serves vault attachments (#2495) and authenticates itself:
# rendered <img>/<a> embeds cannot send Authorization headers, so the handler
# accepts Bearer or ?token= exactly like the /uploads mount below. It must NOT
# get the router-level Bearer-only dependency.
app.include_router(upload.files_router)
# /system/power is opt-in (#1278): the engine socket is only mounted via the
# docker-compose.power.yml overlay. When the feature is off we register a
# status-only stub so GET /system/power/status still answers cleanly
# (docker_available=false → the Settings → Servicios panel shows its CLI hint)
# while the sleep/wake/shutdown routes do not exist at all.
if settings.power_management_enabled:
    app.include_router(system.router, dependencies=[Depends(get_current_user)])
else:
    app.include_router(system.disabled_router, dependencies=[Depends(get_current_user)])
app.include_router(agent_docs.router, dependencies=[Depends(get_current_user_or_internal)])

# Ensure the upload directory exists before serving it. This is best-effort:
# uploads are a non-critical feature, so an unwritable path (read-only mount,
# host/container UID mismatch) must degrade rather than abort startup and take
# down notes, goals and sync with it (#624).
_uploads_available = True
try:
    Path(settings.upload_dir).mkdir(parents=True, exist_ok=True)
except OSError:
    _uploads_available = False
    logger.warning("Uploads disabled — could not create upload_dir '%s'", settings.upload_dir, exc_info=True)


class SafeStaticFiles(StaticFiles):
    """StaticFiles hardened for user-uploaded content (#1279, #2674).

    - **Auth**: requests must carry a valid JWT, either as an
      ``Authorization: Bearer`` header or a ``?token=`` query param — the
      latter so ``<img src>``/``<a href>`` embeds in rendered notes work
      (same pattern as the ``/ws`` endpoint). Mirrors ``get_current_user``:
      bypassed outside production when AUTH_PASSWORD is unset for loopback
      clients only (#1282), fails closed in production, and the users row is
      authoritative once seeded — a deactivated account gets 403, a deleted
      one 401 (#2587, #2674).
    - ``X-Content-Type-Options: nosniff`` on every response.
    - ``Content-Disposition: attachment`` for active-content extensions
      (.svg/.html/.htm/.xhtml/.xml), so stored markup can never render
      inline in the API origin.
    """

    # Extensions allowed to display inline. Matches the stored-extension
    # allowlist in routers/upload.py for validated image/* uploads only.
    _INLINE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".gif", ".webp", ".avif"})

    @staticmethod
    def _enforce_active_row(scope: Scope, user_id: int) -> Response | None:
        """Apply the #2587 users-row check to a resolved ``user_id`` (#2674).

        A still-valid JWT may map to an account the admin deactivated (→ 403,
        the same ``Account disabled`` as ``require_user``) or deleted (→ 401)
        — signature verification alone cannot see those admin actions. An
        empty users table keeps the legacy single-user mode untouched.
        """
        try:
            with db_session_from_scope(scope) as db:
                _enforce_active_user(db, user_id)
        except ForbiddenError as e:
            return JSONResponse({"detail": e.detail}, status_code=403)
        except AuthenticationError as e:
            return JSONResponse(
                {"detail": e.detail},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
        return None

    @staticmethod
    def _unauthorized(scope: Scope) -> Response | None:
        """Return a 401/403 response unless the request carries a valid token
        for an active account."""
        auth_configured = bool(_effective_auth_password())
        if not auth_configured and settings.app_env == "production":
            # Fail closed in production, mirroring get_current_user.
            return JSONResponse(
                {"detail": "Authentication not configured. Set AUTH_PASSWORD in .env."},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )

        request = Request(scope)
        if not auth_configured and _is_loopback(_connection_host(request)):
            # Dev bypass — same loopback-only, user-1 resolution as
            # get_current_user (#1282): a non-loopback client means the dev
            # server is LAN-exposed and must present a token like any
            # authenticated deployment, and a seeded users row stays
            # authoritative even in dev (#2587).
            return SafeStaticFiles._enforce_active_row(scope, 1)

        token = ""
        scheme, _, param = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() == "bearer":
            token = param.strip()
        if not token:
            token = request.query_params.get("token", "")
        payload = verify_token(token) if token else None
        if payload is None:
            return JSONResponse(
                {"detail": "Not authenticated"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
        try:
            user_id = int(payload.get("sub", 0))
        except (TypeError, ValueError):
            user_id = 0
        return SafeStaticFiles._enforce_active_row(scope, user_id)

    async def get_response(self, path: str, scope: Scope) -> Response:
        denied = self._unauthorized(scope)
        if denied is not None:
            return denied
        response = await super().get_response(path, scope)
        response.headers["X-Content-Type-Options"] = "nosniff"
        if Path(path).suffix.lower() not in self._INLINE_EXTENSIONS:
            response.headers["Content-Disposition"] = "attachment"
        return response


# StaticFiles resolves the directory eagerly, so only mount when it exists.
if _uploads_available:
    app.mount("/uploads", SafeStaticFiles(directory=settings.upload_dir), name="uploads")


@app.get("/health")
def health() -> Any:
    """Liveness + basic dependency check.

    Unlike ``/health/ready`` (which performs a full readiness probe including
    the AI service), this endpoint verifies only the core dependency (database)
    so it can be used as a liveness probe that still reflects real outages.
    """
    from database import engine
    from sqlalchemy import text

    checks = {"database": "unknown"}

    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:
        # Fixed reason string — raw exception text must not leak to
        # unauthenticated callers (#1291). Full detail stays in the logs.
        logger.warning("[health] database check failed", exc_info=True)
        checks["database"] = "db_unreachable"

    all_ok = all(v == "ok" for v in checks.values())
    return {
        "status": "ok" if all_ok else "degraded",
        "service": "joidy-api",
        "checks": checks,
    }


@app.get("/health/ready")
async def health_ready() -> Any:
    """Comprehensive health check for orchestration (Kubernetes, Docker).

    Returns only a coarse ``status`` ("ready" / "degraded"): the per-component
    breakdown would leak ai-service reachability and cache internals to
    unauthenticated callers, so it is logged server-side instead (#2280).
    """
    from database import engine
    from sqlalchemy import text

    checks = {"database": "unknown", "cache": "unknown", "ai_service": "unknown"}

    # Database check
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:
        # Fixed reason strings only — no raw exception text is returned to
        # unauthenticated callers (#1291). Full detail stays in the logs.
        logger.warning("[health/ready] database check failed", exc_info=True)
        checks["database"] = "db_unreachable"

    # Cache check (in-memory)
    try:
        from services.response_cache import get_cache_stats

        stats = get_cache_stats()
        checks["cache"] = "ok" if stats.get("initialized") else "degraded"
    except Exception:
        logger.warning("[health/ready] cache check failed", exc_info=True)
        checks["cache"] = "cache_unreachable"

    # AI service check — skipped entirely when AI_SERVICE_ENABLED=false
    # (production without AI). Previously this reported "degraded" when the
    # ai-service was down, which caused Docker healthcheck failures even
    # though the core app was fully functional.
    if not settings.ai_service_enabled:
        checks["ai_service"] = "disabled"
    else:
        try:
            async with http_client(timeout=2.0) as client:
                r = await client.get(f"{settings.ai_service_url}/health")
                if r.status_code == 200:
                    body = r.json()
                    checks["ai_service"] = body.get("status", "ok")
                else:
                    checks["ai_service"] = "ai_unhealthy"
        except Exception:
            logger.warning("[health/ready] ai-service check failed", exc_info=True)
            checks["ai_service"] = "ai_unreachable"

    # "disabled" is a valid state — only "ok" and "disabled" count as healthy
    all_ok = all(v in ("ok", "disabled") for v in checks.values())
    if not all_ok:
        # Per-component detail stays in the logs: the response intentionally
        # exposes only a coarse status so unauthenticated callers cannot
        # probe ai-service reachability or cache internals (#2280).
        logger.warning("[health/ready] degraded — checks: %s", checks)
    return {"status": "ready" if all_ok else "degraded"}


@app.get("/health/cache", dependencies=[Depends(get_current_user)])
def health_cache() -> dict[str, Any]:
    """Cache performance metrics for monitoring.

    Auth-gated (#2280): entry counts and hit/miss/expire counters are internal
    diagnostics, same disclosure class as the auth-gated ``/debug`` endpoint.
    """
    return get_cache_stats()


@app.get("/debug")
def debug_info(user_id: int = Depends(get_current_user)) -> dict[str, Any]:
    """Debug endpoint with safe diagnostic information.

    Disabled in production and the bundled desktop app — exposes internal
    counts and cache stats that are useful for development but not for a
    public-facing deployment.
    """
    if settings.app_env in ("production", "desktop"):
        raise HTTPException(status_code=404, detail="Not Found")
    import sys
    from datetime import datetime

    debug_data: dict[str, Any] = {
        "timestamp": datetime.now(UTC).isoformat(),
        "python_version": sys.version,
    }

    # Database info
    try:
        from database import engine
        from sqlalchemy import text

        with engine.connect() as conn:
            result = conn.execute(
                text("""
                SELECT
                    (SELECT COUNT(*) FROM notes WHERE user_id = :user_id) as notes_count,
                    (SELECT COUNT(*) FROM tags WHERE user_id = :user_id) as tags_count,
                    (SELECT COUNT(*) FROM skills) as skills_count,
                    (SELECT COUNT(*) FROM goals) as goals_count,
                    (SELECT COUNT(*) FROM embedding_failures WHERE user_id = :user_id) as embeddings_failed
            """),
                {"user_id": user_id},
            ).fetchone()

            if result is not None:
                debug_data["database"] = {
                    "notes": result[0],
                    "tags": result[1],
                    "skills": result[2],
                    "goals": result[3],
                    "embedding_failures": result[4],
                }
    except Exception:
        debug_data["database"] = {"error": "unavailable"}

    # Cache stats
    try:
        from services.response_cache import get_cache_stats

        debug_data["cache"] = get_cache_stats()
    except Exception:
        debug_data["cache"] = {"error": "unavailable"}

    # Recent errors
    try:
        from database import SessionLocal
        from models.note import EmbeddingFailure

        with SessionLocal() as db:
            recent_failures = (
                db.query(EmbeddingFailure)
                .filter(EmbeddingFailure.user_id == user_id)
                .order_by(EmbeddingFailure.updated_at.desc())
                .limit(5)
                .all()
            )

            debug_data["recent_failures"] = [
                {
                    "note_id": f.note_id,
                    "attempts": f.attempts,
                    "next_retry": f.next_retry_at.isoformat() if f.next_retry_at else None,
                }
                for f in recent_failures
            ]
    except Exception:
        debug_data["recent_failures"] = {"error": "unavailable"}

    # Gamification stats
    try:
        from database import SessionLocal
        from models.gamification import UserStats

        with SessionLocal() as db:
            stats = db.query(UserStats).filter(UserStats.user_id == 1).first()
            if stats:
                debug_data["gamification"] = {
                    "total_xp": stats.total_xp,
                    "current_streak": stats.current_streak,
                    "plant_stage": stats.plant_stage,
                    "last_activity": stats.last_activity_date.isoformat() if stats.last_activity_date else None,
                }
    except Exception:
        debug_data["gamification"] = {"error": "unavailable"}

    return debug_data


@app.get("/")
def root() -> dict[str, str]:
    return {"name": "Joidy API", "version": "0.1.0", "docs": "/docs"}
