import asyncio
import hmac
import json
import logging
import time
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Annotated, Any

import tool_registry
from agent_loop import run_agent_loop
from agent_memory import memories_context_block, recall_memories
from agent_memory import router as agent_memory_router
from circuit_breaker import CircuitBreakerError, CircuitState, emb_circuit_breaker, llm_circuit_breaker
from clients import aclose_clients, get_embedding_client, get_llm_client
from clients.factory import LLM_TOOL_CAPABILITIES
from clients.prompts import (
    CHAT_SYSTEM_PROMPT,
    CLASSIFY_PROMPT,
    DAILY_RECAP_PROMPT,
    RAG_PROMPT,
    chat_language_directive,
    language_name,
    message,
    normalize_locale,
)
from config import settings
from cost_tracker import get_monthly_stats, record_usage
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from logging_config import get_correlation_id, set_correlation_id, setup_logging
from plan_suggest import build_plan_prompt, parse_plan_response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from pydantic import BaseModel, Field
from rate_limiter import get_limiter, get_local_limiter
from response_cache import cache_key, get_cache
from sqlalchemy import text
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import JSONResponse, StreamingResponse
from tool_registry import aclose_tool_client

# Prometheus metrics — exposed at /metrics for scraping (#406). Only counters
# with real .inc() call sites are declared; daily-recap gets its own names
# (#1542 — it previously incremented the classify counters, which /classify
# itself never touched).
ai_daily_recap_requests = Counter("ai_daily_recap_requests_total", "Daily-recap requests", ["provider"])
ai_daily_recap_errors = Counter("ai_daily_recap_errors_total", "Daily-recap errors", ["provider"])
ai_plan_requests = Counter("ai_plan_requests_total", "Plan-suggest requests", ["provider"])
ai_plan_errors = Counter("ai_plan_errors_total", "Plan-suggest errors", ["provider"])

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    setup_logging()
    logger = logging.getLogger(__name__)
    logger.info("[ai-service] Starting up")

    # Startup validation: check that the configured model providers are
    # actually available. If not, log a clear error so operators can fix
    # the configuration. The service still starts so /health can report
    # the degraded state (#642).
    available = settings.available_providers
    llm_provider = settings.llm_provider
    emb_provider = settings.embedding_provider

    # Internal auth posture (#1277): without INTERNAL_SECRET the service must
    # never sit unauthenticated on a network. In production — and the bundled
    # desktop runtime (#2315) — the middleware fails closed (refuses every
    # non-/health request); other environments stay permissive for local
    # development.
    if not settings.internal_secret:
        if settings.app_env in ("production", "desktop"):
            logger.error(
                "[ai-service] INTERNAL_SECRET is not set — refusing all "
                "non-/health requests (fail-closed). Generate one with "
                "`openssl rand -hex 32` and set INTERNAL_SECRET in .env."
            )
        else:
            logger.warning(
                "[ai-service] INTERNAL_SECRET is not set — internal auth disabled (permissive non-production mode)"
            )

    if not available:
        logger.info("[ai-service] No AI providers configured — AI features disabled")
    else:
        if not settings.is_llm_configured:
            logger.error(
                f"[ai-service] LLM model '{settings.llm_model}' uses provider "
                f"'{llm_provider}' which is NOT configured. "
                f"Available providers: {available}. "
                f"Set LLM_MODEL to use an available provider (e.g. 'ollama:llama3')."
            )
        if not settings.is_embedding_configured:
            logger.error(
                f"[ai-service] Embedding model '{settings.embedding_model}' uses provider "
                f"'{emb_provider}' which is NOT configured. "
                f"Available providers: {available}. "
                f"Set EMBEDDING_MODEL to use an available provider (e.g. 'ollama:nomic-embed-text')."
            )

        if settings.is_ai_enabled:
            # Ping configured providers and log availability (#568).
            try:
                llm_client = get_llm_client()
                llm_healthy = await llm_client.health_check()
                logger.info(
                    f"[ai-service] LLM provider '{llm_client.provider_name}' health: "
                    f"{'OK' if llm_healthy else 'UNREACHABLE'}"
                )
            except Exception as exc:
                logger.warning(f"[ai-service] LLM health check failed: {exc}")

            try:
                emb_client = get_embedding_client()
                emb_healthy = await emb_client.health_check()
                logger.info(
                    f"[ai-service] Embedding provider '{emb_client.provider_name}' health: "
                    f"{'OK' if emb_healthy else 'UNREACHABLE'}"
                )
            except Exception as exc:
                logger.warning(f"[ai-service] Embedding health check failed: {exc}")
        else:
            logger.warning(
                "[ai-service] AI features disabled — configured model providers are not available. See errors above."
            )

    yield
    logger.info("[ai-service] Shutting down")
    # Close shared provider sessions (aiohttp/httpx) pooled by the client
    # factory — avoids "Unclosed connector" warnings on teardown (#998).
    await aclose_clients()
    # Same for the pooled httpx client used by agent tool callbacks (#2549).
    await aclose_tool_client()


app = FastAPI(title="Joidy AI Service", version="0.2.0", lifespan=lifespan)


class CorrelationMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        set_correlation_id(request.headers.get("X-Request-ID", ""))
        response = await call_next(request)
        cid = get_correlation_id()
        if cid:
            response.headers["X-Request-ID"] = cid
        return response


app.add_middleware(CorrelationMiddleware)


# CORS: restrict to configured origins, or allow all in development
_cors_origins = (
    [o.strip() for o in settings.cors_allowed_origins.split(",") if o.strip()]
    if settings.cors_allowed_origins
    else (["*"] if settings.app_env not in ("production", "desktop") else [])
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=settings.app_env in ("production", "desktop"),
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID", "X-Internal-Secret"],
)


class InternalAuthMiddleware(BaseHTTPMiddleware):
    """Validate internal secret for non-health endpoints.

    All endpoints except /health and /metrics require an X-Internal-Secret
    header matching INTERNAL_SECRET (#1277):
    - secret configured   → header must match, otherwise 403.
    - secret unset + APP_ENV=production/desktop → fail closed (503) so a
      missing secret can never leave the service unauthenticated on a network.
    - secret unset + development/test  → permissive (dev convenience);
      a warning is logged at startup.

    The comparison uses ``hmac.compare_digest`` to avoid leaking the
    secret's length/prefix through response timing (#1288).
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        # /health and /metrics are always public so Prometheus can scrape
        # without needing the internal secret (#406).
        if request.url.path in ("/health", "/metrics"):
            return await call_next(request)
        if not settings.internal_secret:
            if settings.app_env in ("production", "desktop"):
                return JSONResponse(
                    status_code=503,
                    content={"detail": "Service misconfigured: INTERNAL_SECRET is not set"},
                )
            return await call_next(request)
        provided = request.headers.get("X-Internal-Secret", "")
        if not hmac.compare_digest(provided, settings.internal_secret):
            return JSONResponse(
                status_code=403,
                content={"detail": "Forbidden: invalid internal secret"},
            )
        return await call_next(request)


def _internal_secret_valid(request: Request) -> bool:
    """True when INTERNAL_SECRET is configured and the request carries a
    matching ``X-Internal-Secret`` header (constant-time comparison, #1288).

    Returns False when no secret is configured — privileged disclosures
    fail closed rather than becoming unauthenticated by default (#1291).
    """
    if not settings.internal_secret:
        return False
    provided = request.headers.get("X-Internal-Secret", "")
    return hmac.compare_digest(provided, settings.internal_secret)


app.add_middleware(InternalAuthMiddleware)

# Agent memory extraction endpoint (#2551): stateless LLM route kept in
# agent_memory.py so this file's diff stays minimal alongside the tool
# layer. InternalAuthMiddleware covers it like every other route.
app.include_router(agent_memory_router)


# Input bounds (#1324): every string/list field that reaches a paid provider
# or a CPU-bound computation is capped via settings-tunable Field limits so a
# single oversized request is rejected with 422 before any work is done.
_BoundedTag = Annotated[str, Field(max_length=settings.max_tag_chars)]
_BoundedContextItem = Annotated[str, Field(max_length=settings.max_chat_context_item_chars)]
_BoundedRecapTitle = Annotated[str, Field(max_length=settings.max_recap_title_chars)]


class EmbedRequest(BaseModel):
    note_id: int
    content: str = Field(max_length=settings.max_embed_content_chars)
    # The vector is persisted via store_embedding — the primary caller only
    # needs status. Callers that actually consume the vector (e.g. semantic
    # search) opt in with include_vector=true to avoid serializing ~3K floats
    # per request (#1541).
    include_vector: bool = False
    # persist=false embeds without writing note_embeddings — for callers that
    # only need the vector, like api semantic search, which sends a synthetic
    # note_id=0. note_embeddings.note_id is a real FK to notes.id, so writing
    # a synthetic id raises IntegrityError -> 500 (pre-existing bug surfaced
    # by #1541). persist=true with note_id<=0 is rejected with 422 up front:
    # silently skipping would mask a caller bug.
    persist: bool = True


class ClassifyRequest(BaseModel):
    note_id: int
    content: str = Field(max_length=settings.max_classify_content_chars)
    existing_tags: list[_BoundedTag] = Field(default_factory=list, max_length=settings.max_classify_tag_items)


# Optional BCP-47 tag forwarded by the api from the user's synced UI pref
# (#2571) — steers prompt language directives and localized reply strings.
_Locale = Annotated[str | None, Field(default=None, max_length=35)]


class RAGRequest(BaseModel):
    question: str = Field(max_length=settings.max_rag_question_chars)
    top_k: int = Field(default=5, ge=1, le=settings.max_rag_top_k)
    locale: _Locale = None
    # Resolved by the api caller from the requester's JWT; the retrieval
    # query is scoped to this owner's notes (#2591).
    user_id: int = Field(default=1, ge=1)


def _estimate_tokens(text: str) -> int:
    """Rough token estimate (~4 chars/token) for cost tracking."""
    return max(1, len(text) // 4)


class ChatMessage(BaseModel):
    role: str = Field(max_length=20)
    content: str = Field(max_length=settings.max_chat_message_chars)


class ChatContext(BaseModel):
    goals: list[dict] = Field(default_factory=list, max_length=settings.max_chat_context_items)
    streaks: list[dict] = Field(default_factory=list, max_length=settings.max_chat_context_items)
    xp: int | None = Field(default=None, ge=0)
    top_tags: list[_BoundedContextItem] = Field(default_factory=list, max_length=settings.max_chat_context_items)
    recent_notes: list[_BoundedContextItem] = Field(default_factory=list, max_length=settings.max_chat_context_items)


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=settings.max_chat_messages)
    context: ChatContext | None = None
    stream: bool = False
    locale: _Locale = None
    # Resolved by the api caller from the requester's JWT — scopes both RAG
    # retrieval (#2591) and agent-memory recall (#2551) to this owner's data;
    # the default keeps direct/internal callers on the single-user row.
    user_id: int = Field(default=1, ge=1)


def _get_provider_info() -> dict[str, Any]:
    available = settings.available_providers
    llm_provider, llm_model = (
        settings.llm_model.split(":", 1) if ":" in settings.llm_model else ("gemini", settings.llm_model)
    )
    emb_provider, emb_model = (
        settings.embedding_model.split(":", 1)
        if ":" in settings.embedding_model
        else ("gemini", settings.embedding_model)
    )
    return {
        "llm": {"provider": llm_provider, "model": llm_model, "available": llm_provider in available},
        "embedding": {"provider": emb_provider, "model": emb_model, "available": emb_provider in available},
        "available": available,
    }


def _has_fallback() -> bool:
    """True when the LLM failover chain has a configured provider beyond the
    primary one (#1460)."""
    available = settings.available_providers
    llm_provider = settings.llm_model.split(":", 1)[0] if ":" in settings.llm_model else "gemini"
    return any(p != llm_provider for p in available)


# ── Provider reachability probe (#1460, reworked in #1538) ─────────────────
#
# /health used to report configured-ness as availability — it returned
# ``{"ai_enabled": true, "embedding_available": true}`` while every provider
# was unreachable. The probe below health-checks every member of the LLM and
# embedding fallback chains, cached for a short TTL.
#
# #1538: the probe issues real *billable* provider calls (BaseLLMClient's
# default health_check() generates a token), and the Docker HEALTHCHECK hits
# /health every ~10s — so public scrapes must never trigger it. Default
# /health answers from *observed* state instead (see _observed_chain_state);
# a real probe only runs for internal callers that explicitly request it via
# ``GET /health?probe=1`` with a valid X-Internal-Secret.

_HEALTH_PROBE_TTL_SECONDS = 45.0
_HEALTH_PROBE_TIMEOUT = 8.0

_health_probe_cache: dict | None = None
_health_probe_at: float = 0.0
_health_probe_lock = asyncio.Lock()


def reset_health_probe_cache() -> None:
    """Drop the cached /health probe — testing hook (#1460)."""
    global _health_probe_cache, _health_probe_at
    _health_probe_cache = None
    _health_probe_at = 0.0


async def _probe_one(client: Any, timeout: float = _HEALTH_PROBE_TIMEOUT) -> bool:
    try:
        return bool(await asyncio.wait_for(client.health_check(), timeout=timeout))
    except Exception:
        return False


async def _probe_client_chain(kind: str) -> dict:
    """Probe every provider in a client chain (``kind``: "llm"|"embedding").

    Returns ``{"configured", "available", "primary_ok", "active", "providers"}``
    — ``available`` is True when ANY chain member answers; ``active`` is the
    first reachable provider (the one actually serving traffic); ``providers``
    maps provider name → reachability for privileged diagnostics.
    """
    empty: dict[str, Any] = {
        "configured": False,
        "available": False,
        "primary_ok": False,
        "active": None,
        "providers": {},
    }
    get_client = get_llm_client if kind == "llm" else get_embedding_client
    try:
        client = get_client()
    except Exception:
        return empty
    # Fallback wrappers expose ``chain`` (primary first); plain clients are
    # their own single-member chain.
    members = list(getattr(client, "chain", None) or [client])
    if not members:
        return empty
    results = await asyncio.gather(*(_probe_one(c) for c in members))
    return {
        "configured": True,
        "available": any(results),
        "primary_ok": bool(results[0]),
        "active": next((c.provider_name for c, ok in zip(members, results, strict=True) if ok), None),
        "providers": {c.provider_name: bool(ok) for c, ok in zip(members, results, strict=True)},
    }


async def _cached_health_probe() -> dict:
    """Run the provider probe, served from cache within the TTL window.

    Double-checked locking: concurrent /health requests share one probe run
    instead of stampeding the providers.
    """
    global _health_probe_cache, _health_probe_at
    if _health_probe_cache is not None and (time.monotonic() - _health_probe_at) < _HEALTH_PROBE_TTL_SECONDS:
        return _health_probe_cache
    async with _health_probe_lock:
        if _health_probe_cache is not None and (time.monotonic() - _health_probe_at) < _HEALTH_PROBE_TTL_SECONDS:
            return _health_probe_cache
        llm, emb = await asyncio.gather(
            _probe_client_chain("llm"),
            _probe_client_chain("embedding"),
        )
        _health_probe_cache = {"llm": llm, "embedding": emb}
        _health_probe_at = time.monotonic()
        return _health_probe_cache


def _observed_chain_state(kind: str) -> tuple[dict, float]:
    """Last-known provider availability WITHOUT probing (#1538).

    Returns ``(state, observed_at)`` — same state shape as
    ``_probe_client_chain`` but built only from what real traffic already
    observed (no provider calls), plus the monotonic timestamp of the
    *newest* observation feeding it so /health can compare signal freshness
    against the cached probe (#1628):

    - ``available``   — the circuit breaker has not tripped open. The
      breaker wraps every provider call in this process, so an OPEN state
      means the whole chain just failed repeatedly; CLOSED means the last
      call succeeded or none ran yet (optimistic default: configured ⇒
      available until traffic proves otherwise — the breaker flips the
      signal within ``failure_threshold`` failed requests).
    - ``primary_ok``  — the failover wrapper's *active* provider is still
      the chain head. ``provider_name`` reports who served last, so a
      fallback in use (e.g. primary cooling after failures) reads as
      primary-down without a single probe.
    """
    empty: dict[str, Any] = {
        "configured": False,
        "available": False,
        "primary_ok": False,
        "active": None,
        "providers": {},
    }
    breaker = llm_circuit_breaker if kind == "llm" else emb_circuit_breaker
    get_client = get_llm_client if kind == "llm" else get_embedding_client
    # The breaker sees every provider call that reaches it; the failover
    # wrapper additionally timestamps its inner failover/routing decisions
    # (``last_observed_at``), which the breaker never sees — take the newer.
    observed_at = max(breaker.last_failure_time, breaker.last_success_time)
    try:
        client = get_client()
    except Exception:
        return empty, observed_at
    members = list(getattr(client, "chain", None) or [client])
    if not members:
        return empty, observed_at
    observed_at = max(observed_at, getattr(client, "last_observed_at", 0.0))
    available = breaker.state != CircuitState.OPEN
    active = client.provider_name
    return {
        "configured": True,
        "available": available,
        "primary_ok": available and active == members[0].provider_name,
        "active": active,
        "providers": {},
    }, observed_at


def _pick_health_state(fresh_probe: dict[str, dict] | None, observed: dict, observed_at: float, kind: str) -> dict:
    """Probe vs. traffic-observed state — whichever signal is NEWER (#1628).

    A cached probe can be up to ``_HEALTH_PROBE_TTL_SECONDS`` old; traffic
    observed after it ran (e.g. the chain just tripped its breaker, or a
    fallback just took over) is the fresher truth and wins for that kind.
    """
    if fresh_probe is not None and _health_probe_at >= observed_at:
        return fresh_probe[kind]
    return observed


@app.get("/health")
async def health(request: Request, probe: bool = Query(default=False)) -> dict[str, Any]:
    provider_info = _get_provider_info()
    privileged = _internal_secret_valid(request)

    # Provider probes issue real billable calls, so they only run on an
    # explicit privileged request (?probe=1, #1538). Public callers — the
    # Docker HEALTHCHECK scrapes this endpoint every ~10s — are served the
    # observed state below, plus the fresh cached probe when one exists.
    fresh_probe = None
    if privileged and probe:
        fresh_probe = await _cached_health_probe()
    elif _health_probe_cache is not None and (time.monotonic() - _health_probe_at) < _HEALTH_PROBE_TTL_SECONDS:
        fresh_probe = _health_probe_cache

    llm_observed, llm_observed_at = _observed_chain_state("llm")
    emb_observed, emb_observed_at = _observed_chain_state("embedding")
    llm_state = _pick_health_state(fresh_probe, llm_observed, llm_observed_at, "llm")
    emb_state = _pick_health_state(fresh_probe, emb_observed, emb_observed_at, "embedding")

    # Status semantics (#1460):
    # - "ok"          — configured LLM primary reachable; embeddings served
    #   (by the primary or its fallback).
    # - "degraded"    — AI usable but impaired: primary LLM down and a
    #   fallback is serving, embeddings unreachable (RAG degraded), or the
    #   configured providers are not set up at all.
    # - "unavailable" — no LLM provider reachable: chat cannot be served.
    if not settings.is_ai_enabled:
        status = "degraded"
    elif not llm_state["available"]:
        status = "unavailable"
    elif not llm_state["primary_ok"] or not emb_state["available"] or not emb_state["primary_ok"]:
        status = "degraded"
    else:
        status = "ok"

    body = {
        "status": status,
        "service": "joidy-ai",
        "ai_enabled": settings.is_ai_enabled,
        # Minimal booleans the API needs for its availability probes — no
        # provider or model names (#1291). They reflect the last *observed*
        # reachability (or the latest deep probe when fresh), not just
        # configuration (#1460, #1538).
        "embedding_available": emb_state["available"],
        "llm_available": llm_state["available"],
    }
    # The provider/model inventory and per-provider reachability are
    # privileged: only internal callers presenting a valid X-Internal-Secret
    # receive them (#1291).
    if privileged:
        body["provider"] = provider_info
        body["fallback_enabled"] = _has_fallback()
        # Real probe data when one has run; otherwise the observed snapshot
        # flagged as such, so internal consumers keep the same shape (#1538).
        if _health_probe_cache is not None:
            body["reachability"] = _health_probe_cache
            body["probe_age_seconds"] = round(time.monotonic() - _health_probe_at, 1)
        else:
            body["reachability"] = {
                "llm": {**llm_observed, "observed": True},
                "embedding": {**emb_observed, "observed": True},
            }
    return body


@app.get("/metrics")
def metrics() -> Response:
    """Expose Prometheus-compatible metrics for scraping (#406)."""
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/providers")
def providers(request: Request) -> dict[str, Any]:
    """Provider/model inventory — internal callers only (#1291).

    Requires a configured INTERNAL_SECRET presented via X-Internal-Secret.
    With no secret configured the endpoint fails closed (403) instead of
    exposing the full provider config map unauthenticated.
    """
    if not _internal_secret_valid(request):
        raise HTTPException(status_code=403, detail="Forbidden: internal secret required")
    # Per-provider tool-calling capability (#2549): "native" = real function
    # calling, "json_mode" = prompted-contract fallback. ``active_capability``
    # reflects the provider actually serving the chain right now (a fallback
    # in use can be json_mode even when the primary is native).
    active_capability = None
    try:
        active_capability = get_llm_client().tool_capability
    except Exception:
        # Client construction can fail (unconfigured/misconfigured provider) —
        # /providers should still answer the static inventory (#2549).
        logger.debug("Could not resolve active tool capability", exc_info=True)
    return {
        "available": settings.available_providers,
        "configured": dict.fromkeys(settings.provider_config, True),
        "llm_model": settings.llm_model,
        "embedding_model": settings.embedding_model,
        "tools": {
            "capabilities": {p: LLM_TOOL_CAPABILITIES.get(p, "json_mode") for p in LLM_TOOL_CAPABILITIES},
            "active_capability": active_capability,
        },
    }


_AGENT_TOOLS_ADDENDUM = """
You can call tools to read the user's data and propose actions. Write tools
(create_*, update_*, *_send, *_delete, checkin/freeze, issue/calendar/contact
mutations) NEVER execute immediately — they dry-run into a pending action and
the API answers {"status": "pending_confirmation"}. When that happens, tell
the user briefly what you prepared and that they must approve it; do not
claim it was done. A tool result {"status": "error"} means it failed —
explain the failure (e.g. missing OAuth scope → ask to reconnect the
integration) instead of retrying forever.

MOBILE APP SETUP PLAYBOOK — when the user asks to connect/pair their phone,
set up the mobile app or asks how the app can reach this server:
1. Gather context first: call mobile_pairing_status (and
   system_connectivity_hints when you need more signal) BEFORE advising —
   answer from their real state, not assumptions.
2. Explain the connectivity options in the user's language, tailored to what
   the tools report: same-WiFi LAN needs zero config (the app reaches the
   instance at the address the browser already uses); remote access means
   either a configured public_url (domain + port-forward or reverse proxy),
   a mesh VPN like Tailscale/headscale, or the built-in share tunnel. If
   public_url is set or the tunnel is active, say so; if nothing remote is
   configured, present the options without pushing one.
3. Offer to generate the pairing code. Only after the user accepts, call
   mobile_create_pairing_code — it stages a pending action they approve in
   the UI; once approved the app-side QR payload (joidy-pair://v1) is
   produced for them to scan.
4. Afterwards you may offer to document the chosen setup in a note via
   create_note.
You cannot configure the user's router, ISP, DNS or firewall — guide them
through what they must do themselves and never claim you applied a network
change.
"""


def _build_chat_system_prompt(
    ctx: ChatContext | None,
    retrieved_notes: list[dict] | None = None,
    memories: list[dict] | None = None,
    locale: str | None = None,
    for_agent: bool = False,
) -> str:
    """Build a system prompt that includes the user's personal context,
    recalled long-term memories (#2551) and, when RAG retrieval found
    relevant notes, their excerpts (#1131).

    ``locale`` is the BCP-47 tag the api resolved from the user's UI pref
    (#2571): it drives the reply-language directive and the context-block
    labels. ``None`` keeps the historical adaptive rule.
    """
    no_context = (
        "No additional context available." if normalize_locale(locale) == "en" else "Sin contexto adicional disponible."
    )

    if ctx is None:
        personal_context = no_context
    else:
        personal_context = _personal_context_text(ctx, locale)
    prompt = CHAT_SYSTEM_PROMPT.format(
        personal_context=personal_context,
        language_directive=chat_language_directive(locale),
    )
    if memories:
        prompt += (
            "\n\nLONG-TERM MEMORY — things you learned about the user in earlier "
            "conversations. Use them naturally; if a memory conflicts with what "
            "the user just said, the newest statement wins:\n"
            f"<long_term_memory>\n{memories_context_block(memories)}\n</long_term_memory>"
        )

    if for_agent:
        # #2552: the agent loop exposes write tools whose execution is
        # confirmation-gated — the model must not claim unconfirmed writes.
        prompt += _AGENT_TOOLS_ADDENDUM
    if retrieved_notes:
        note_label, content_label = ("Note", "Content") if normalize_locale(locale) == "en" else ("Nota", "Contenido")
        notes_block = "\n\n---\n\n".join(
            f"{note_label}: {n['title']}\n{content_label}: {n['snippet']}" for n in retrieved_notes
        )
        prompt += (
            "\n\nRETRIEVED NOTES — ground your answer in these when relevant. "
            "If the answer is not in them, say so:\n"
            f"<retrieved_notes>\n{notes_block}\n</retrieved_notes>"
        )
    return prompt


def _personal_context_text(ctx: ChatContext, locale: str | None = None) -> str:
    en = normalize_locale(locale) == "en"
    lines: list[str] = []
    if ctx.goals:
        goal_lines = []
        for g in ctx.goals[:10]:
            title = g.get("title", "Goal" if en else "Meta")
            progress = g.get("progress_pct")
            target = g.get("target_value")
            current = g.get("current_value")
            state = g.get("state", "ACTIVE")
            if progress is not None:
                goal_lines.append(f"- {title} ({state}): {progress}% — {current}/{target}")
            else:
                goal_lines.append(f"- {title} ({state})")
        lines.append(("Active goals:" if en else "Metas activas:") + "\n" + "\n".join(goal_lines))
    if ctx.streaks:
        streak_lines = []
        for st in ctx.streaks[:5]:
            name = st.get("name", "Streak" if en else "Racha")
            current = st.get("current_streak", 0)
            streak_lines.append(f"- {name}: {current} {'days' if en else 'días'}")
        lines.append(("Streaks:" if en else "Rachas:") + "\n" + "\n".join(streak_lines))
    if ctx.xp is not None:
        lines.append(f"{'Total XP' if en else 'XP total'}: {ctx.xp}")
    if ctx.top_tags:
        header = "Top tags (interests): " if en else "Tags principales (intereses): "
        lines.append(header + ", ".join(ctx.top_tags[:5]))
    if ctx.recent_notes:
        header = "Recent notes (titles):\n- " if en else "Notas recientes (títulos):\n- "
        lines.append(header + "\n- ".join(ctx.recent_notes[:10]))
    return (
        "\n\n".join(lines)
        if lines
        else ("No additional context available." if en else "Sin contexto adicional disponible.")
    )


# RAG context limits — cap note excerpts to bound PII exposure and token use.
MAX_CONTEXT_NOTES = 5
MAX_NOTE_CHARS = 2000


async def _retrieve_note_context(question: str, top_k: int = 5, user_id: int = 1) -> list[dict]:
    """Embed ``question`` and pull the most similar notes from pgvector (#1131).

    Returns ``[{"note_id", "title", "snippet"}]`` ordered by similarity.
    Raises on provider/DB failure — callers that can degrade gracefully (e.g.
    /chat) catch the error and continue without note context.
    """
    emb_client = get_embedding_client()
    question_vector = await emb_circuit_breaker.call(emb_client.embed, question)

    from database import find_similar_note_chunks

    # One round-trip: the JOIN fetches title+snippet inside the similarity
    # query itself — previously a second connection ran one SELECT per note
    # (#1541 N+1). psycopg2 is synchronous — it runs in a worker thread so it
    # never serializes the event loop (#1533).
    return await asyncio.to_thread(
        find_similar_note_chunks,
        question_vector,
        limit=min(top_k, MAX_CONTEXT_NOTES),
        snippet_chars=MAX_NOTE_CHARS,
        user_id=user_id,
    )


@app.post("/embed")
async def embed(req: EmbedRequest) -> dict[str, Any]:
    if not settings.is_ai_enabled:
        return {"status": "disabled", "note_id": req.note_id, "error": "No AI provider configured"}

    # Reject contract violations before burning a rate-limit slot or a
    # provider call: persisting note_id<=0 can only hit the notes FK.
    if req.persist and req.note_id <= 0:
        raise HTTPException(status_code=422, detail="persist=true requires a positive note_id of an existing note")

    await get_limiter(settings.max_requests_per_minute, name="embed").acquire()

    # Cache: identical content + model always yields the same vector, so skip
    # the provider call entirely on hit and coalesce concurrent misses (#2146).
    # Entries store (serving provider, value) so a hit reports who actually
    # produced the vector — a fallback-served vector must not claim the
    # configured provider (#2301).
    key = cache_key("embed", settings.embedding_model, req.content)

    try:

        async def _compute_embedding() -> tuple[str, Any]:
            client = get_embedding_client()
            result = await emb_circuit_breaker.call(client.embed, req.content)
            # record_usage opens a fresh DB connection per call — offloaded
            # (#1533). It runs inside the compute so a cache hit is never
            # billed: a hit performs no provider call (#2301).
            await asyncio.to_thread(record_usage, "embed", input_tokens=_estimate_tokens(req.content))
            return client.provider_name, result

        provider_name, vector = await get_cache().get_or_compute_async(key, _compute_embedding)

        # Save vector embedding to shared PostgreSQL database — only when the
        # caller asked for it (persist=true, the default). Query-embedding
        # callers (api semantic search) send persist=false with a synthetic
        # note_id, and note_embeddings.note_id is a real FK to notes.id.
        # psycopg2 is synchronous — keep the write off the event loop (#1533).
        if req.persist:
            from database import store_embedding

            await asyncio.to_thread(store_embedding, req.note_id, vector)

        response = {
            "status": "success",
            "note_id": req.note_id,
            "provider": provider_name,
        }
        if req.include_vector:
            response["embedding"] = vector
        return response
    except CircuitBreakerError:
        return {"status": "circuit_open", "note_id": req.note_id, "error": "Circuit breaker open"}
    except Exception:
        logger.exception("Embedding request failed")
        raise HTTPException(status_code=500, detail="Embedding failed")


@app.post("/classify")
async def classify(req: ClassifyRequest) -> dict[str, Any]:
    if not settings.is_ai_enabled:
        return {"status": "disabled", "note_id": req.note_id, "suggestions": [], "error": "No AI provider configured"}

    await get_limiter(settings.max_requests_per_minute, name="classify").acquire()

    # Cache keyed on content + existing tags + model. Classify is often fired
    # repeatedly while editing, so this avoids burning provider quota.
    # Tags go in as separate key parts (length-prefixed inside cache_key) so
    # lists like ["a,b","c"] and ["a","b,c"] can't collide (#1330).
    key = cache_key("classify", settings.llm_model, req.content, *sorted(req.existing_tags))

    try:

        async def _compute_classification() -> tuple[str, Any]:
            client = get_llm_client()
            result = await llm_circuit_breaker.call(client.classify, req.content, req.existing_tags, CLASSIFY_PROMPT)
            # Same contract as /embed (#2301): usage is billed only when the
            # provider actually ran, and the serving provider is cached with
            # the value so hits report real provenance.
            await asyncio.to_thread(record_usage, "classify", input_tokens=_estimate_tokens(req.content))
            return client.provider_name, result

        provider_name, suggestions = await get_cache().get_or_compute_async(key, _compute_classification)

        return {
            "status": "success",
            "note_id": req.note_id,
            "suggestions": suggestions,
            "provider": provider_name,
        }
    except CircuitBreakerError:
        return {"status": "circuit_open", "note_id": req.note_id, "suggestions": [], "error": "Circuit breaker open"}
    except Exception:
        logger.exception("Classification request failed")
        raise HTTPException(status_code=500, detail="Classification failed")


@app.get("/usage")
async def usage() -> dict[str, Any]:
    # get_monthly_stats queries the DB synchronously — off the loop (#1533).
    stats = await asyncio.to_thread(get_monthly_stats)
    return {
        "ai_enabled": settings.is_ai_enabled,
        "available_providers": settings.available_providers,
        **stats,
    }


@app.post("/rag")
async def rag(req: RAGRequest) -> dict[str, Any]:
    if not settings.is_ai_enabled:
        return {"status": "disabled", "answer": "No AI provider configured"}

    # weight=2: /rag makes two provider calls per request — embed the
    # question (_retrieve_note_context) plus generate the answer — so it
    # reserves two slots of the shared budget up front (#1539).
    await get_limiter(settings.max_requests_per_minute, name="rag").acquire(weight=2)

    try:
        # 1. Embed the question and find similar notes via pgvector cosine
        #    similarity (uses named parameters — PostgreSQL does not accept
        #    the SQLite "?" placeholder style, previously broken #398).
        chunks = await _retrieve_note_context(req.question, req.top_k, req.user_id)
        note_label, content_label = (
            ("Note", "Content") if normalize_locale(req.locale) == "en" else ("Nota", "Contenido")
        )
        context_chunks = [f"{note_label}: {c['title']}\n{content_label}: {c['snippet']}" for c in chunks]

        # 2. Generate an answer grounded in the retrieved notes.
        client = get_llm_client()
        answer = await llm_circuit_breaker.call(
            client.generate,
            prompt=RAG_PROMPT.format(
                question=req.question,
                context="\n\n---\n\n".join(context_chunks),
                language=language_name(req.locale),
            ),
            temperature=0.2,
            max_tokens=512,
        )
        await asyncio.to_thread(
            record_usage,
            "rag",
            input_tokens=_estimate_tokens(req.question) + sum(_estimate_tokens(c) for c in context_chunks),
        )
        return {
            "status": "success",
            "answer": answer,
            "provider": client.provider_name,
        }
    except CircuitBreakerError:
        return {
            "status": "circuit_open",
            "answer": message("provider_unavailable", req.locale),
            "error": "Circuit breaker open",
        }
    except Exception:
        logger.exception("RAG request failed")
        raise HTTPException(status_code=500, detail="RAG failed")


class DailyRecapRequest(BaseModel):
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")  # YYYY-MM-DD
    notes_created: int = Field(default=0, ge=0)
    notes_edited: int = Field(default=0, ge=0)
    xp_gained: int = Field(default=0, ge=0)
    streak_maintained: bool = False
    goals_completed: int = Field(default=0, ge=0)
    focus_time_minutes: int = Field(default=0, ge=0)
    note_titles: list[_BoundedRecapTitle] = Field(default_factory=list, max_length=settings.max_recap_note_titles)
    locale: _Locale = None


@app.post("/daily-recap")
async def daily_recap(req: DailyRecapRequest) -> dict[str, Any]:
    """Generate a natural-language daily recap from structured activity data (#354).

    The API sends a summary of the day's activity; the AI service generates
    a reflective paragraph + 1-2 suggestions for tomorrow.
    """
    if not settings.is_ai_enabled:
        return {"status": "disabled", "recap": "", "suggestions": []}

    ai_daily_recap_requests.labels(provider=settings.llm_model or "unknown").inc()

    # Single provider call per request — draw one slot from the shared RPM
    # budget like every other provider-bound endpoint (#2297).
    await get_limiter(settings.max_requests_per_minute, name="daily-recap").acquire()

    try:
        client = get_llm_client()
        empty = "(no notes)" if normalize_locale(req.locale) == "en" else "(sin notas)"
        titles_str = "\n".join(f"- {t}" for t in req.note_titles[:10]) or empty
        streak_word = (
            ("yes" if req.streak_maintained else "no")
            if normalize_locale(req.locale) == "en"
            else ("sí" if req.streak_maintained else "no")
        )
        prompt = DAILY_RECAP_PROMPT.format(
            date=req.date,
            language=language_name(req.locale),
            notes_created=req.notes_created,
            notes_edited=req.notes_edited,
            xp_gained=req.xp_gained,
            streak_maintained=streak_word,
            goals_completed=req.goals_completed,
            focus_time_minutes=req.focus_time_minutes,
            note_titles=titles_str,
        )
        response = await llm_circuit_breaker.call(
            client.generate,
            prompt=prompt,
            temperature=0.7,
            max_tokens=300,
        )

        # Track spend so /usage counts recap calls — record_usage opens a
        # fresh DB connection per call, so keep it off the event loop (#2297).
        await asyncio.to_thread(record_usage, "daily-recap", input_tokens=_estimate_tokens(prompt))

        # Try to parse JSON from the response; fall back to raw text
        try:
            parsed = json.loads(response)
            return {
                "status": "success",
                "recap": parsed.get("recap", response),
                "suggestions": parsed.get("suggestions", []),
                "provider": client.provider_name,
            }
        except (json.JSONDecodeError, TypeError):
            return {
                "status": "success",
                "recap": response,
                "suggestions": [],
                "provider": client.provider_name,
            }
    except CircuitBreakerError:
        return {
            "status": "circuit_open",
            "recap": message("provider_unavailable_short", req.locale),
            "suggestions": [],
        }
    except Exception:
        ai_daily_recap_errors.labels(provider=settings.llm_model or "unknown").inc()
        logger.exception("Daily recap request failed")
        raise HTTPException(status_code=500, detail="Daily recap failed")


class PlanTaskIn(BaseModel):
    id: int
    title: str = Field(max_length=500)
    priority: str = Field(default="MEDIUM", max_length=20)
    duration_minutes: int | None = Field(default=None, ge=1, le=24 * 60)


class BusyBlockIn(BaseModel):
    start: str = Field(max_length=64)
    end: str | None = Field(default=None, max_length=64)


class PlanSuggestRequest(BaseModel):
    tasks: list[PlanTaskIn] = Field(default_factory=list, max_length=200)
    busy_blocks: list[BusyBlockIn] = Field(default_factory=list, max_length=500)
    week_start: str = Field(max_length=10)
    week_end: str = Field(max_length=10)
    timezone: str = Field(default="UTC", max_length=64)
    context_hint: str | None = Field(default=None, max_length=1000)
    locale: _Locale = None


@app.post("/plan-suggest")
async def plan_suggest(req: PlanSuggestRequest) -> dict[str, Any]:
    """Propose time slots for open tasks around busy calendar blocks (#1237).

    Always returns 200: when no LLM provider is configured or the provider
    fails, the response carries ``available: false`` with a ``reason`` so the
    frontend can degrade gracefully instead of erroring out.
    """
    if not settings.is_llm_configured:
        return {"suggestions": [], "available": False, "reason": "no_provider"}

    await get_limiter(settings.max_requests_per_minute).acquire()

    try:
        client = get_llm_client()
    except Exception:
        return {"suggestions": [], "available": False, "reason": "no_provider"}

    tasks = [t.model_dump() for t in req.tasks]
    busy = [b.model_dump() for b in req.busy_blocks]
    if not tasks:
        return {"suggestions": [], "available": True, "provider": client.provider_name}

    prompt = build_plan_prompt(
        tasks, busy, req.week_start, req.week_end, req.timezone, req.context_hint, locale=req.locale
    )
    ai_plan_requests.labels(provider=client.provider_name).inc()
    try:
        response = await llm_circuit_breaker.call(
            client.generate,
            prompt=prompt,
            temperature=0.3,
            max_tokens=1024,
        )
    except CircuitBreakerError:
        return {"suggestions": [], "available": False, "reason": "circuit_open"}
    except Exception:
        ai_plan_errors.labels(provider=client.provider_name).inc()
        logger.warning("plan-suggest provider call failed", exc_info=True)
        return {"suggestions": [], "available": False, "reason": "provider_error"}

    await asyncio.to_thread(record_usage, "plan-suggest", input_tokens=_estimate_tokens(prompt))
    suggestions = parse_plan_response(response, tasks, busy, req.week_start, req.week_end, req.timezone)
    return {"suggestions": suggestions, "available": True, "provider": client.provider_name}


def _fetch_cluster_rows(max_notes: int, user_id: int = 1) -> Sequence[Any]:
    """Fetch ``(note_id, embedding)`` rows for clustering — synchronous DB I/O.

    Called via ``asyncio.to_thread`` so the psycopg2 round-trip never blocks
    the event loop (#1533); the whole connect→query→fetch stays inside one
    helper because the connection context manager spans the query.
    """
    from database import engine

    with engine.connect() as conn:
        return conn.execute(
            text("""
                SELECT ne.note_id, ne.embedding
                FROM note_embeddings ne
                JOIN notes n ON n.id = ne.note_id
                WHERE n.user_id = :user_id
                ORDER BY n.created_at DESC
                LIMIT :max_notes
            """),
            {"max_notes": max_notes, "user_id": user_id},
        ).fetchall()


def _parse_and_cluster(rows: Sequence[Any], eps: float, min_samples: int) -> tuple[list[int], Any, list[int]]:
    """Parse pgvector rows and run DBSCAN — synchronous, CPU-bound.

    Called via ``asyncio.to_thread`` so the O(n²) fit on up to
    ``max_cluster_notes`` dense vectors (plus the float parsing) never blocks
    the event loop (#1324).

    Returns ``(note_ids, labels, malformed)``; ``labels`` is ``None`` when
    malformed rows were found.
    """
    import numpy as np
    from sklearn.cluster import DBSCAN

    note_ids: list[int] = []
    embeddings: list[list[float]] = []
    expected_dim: int | None = None
    malformed: list[int] = []
    for r in rows:
        raw = r[1]
        try:
            if isinstance(raw, str):
                vec = [float(x) for x in raw.strip("[]").split(",")]
            else:
                vec = [float(x) for x in raw]
        except (TypeError, ValueError):
            vec = []
        if not vec or (expected_dim is not None and len(vec) != expected_dim):
            malformed.append(r[0])
            continue
        if expected_dim is None:
            expected_dim = len(vec)
        note_ids.append(r[0])
        embeddings.append(vec)

    if malformed:
        return note_ids, None, malformed

    # DBSCAN clustering — no need to specify number of clusters
    X = np.array(embeddings)
    clustering = DBSCAN(eps=eps, min_samples=min_samples, metric="cosine").fit(X)
    return note_ids, clustering.labels_.tolist(), malformed


def _build_cluster_results(clusters: dict[int, list[int]]) -> list[dict[str, Any]]:
    """Fetch note titles per cluster and build result payloads — sync DB I/O.

    A single ``IN`` query fetches titles for every note across all clusters —
    previously each cluster issued its own round-trip on one connection
    (#1541 N+1). Parameterized placeholders prevent SQL injection (#610).
    Called via ``asyncio.to_thread`` so the round-trips never block the event
    loop (#1533).
    """
    from database import engine

    all_ids = [i for ids in clusters.values() for i in ids]
    title_map: dict[int, str] = {}
    if all_ids:
        params = {f"id_{idx}": i for idx, i in enumerate(all_ids)}
        placeholders = ", ".join(f":id_{idx}" for idx in range(len(all_ids)))
        with engine.connect() as conn:
            title_rows = conn.execute(
                # Only generated :id_N placeholders are interpolated; values bind via params.
                text(f"SELECT id, title FROM notes WHERE id IN ({placeholders})"),  # noqa: S608
                params,
            ).fetchall()
        title_map = {r[0]: r[1] for r in title_rows}

    return [
        {
            "cluster_id": int(label),
            "note_ids": ids,
            "note_count": len(ids),
            "representative_title": title_map.get(ids[0], "Unknown"),
            "titles": [title_map.get(i, "Unknown") for i in ids[:5]],
        }
        for label, ids in clusters.items()
    ]


@app.post("/cluster")
async def cluster_notes(
    eps: float = Query(default=0.3, gt=0.0, le=2.0),
    min_samples: int = Query(default=3, ge=1, le=settings.max_cluster_min_samples),
    max_notes: int = Query(default=500, ge=1, le=settings.max_cluster_notes),
    user_id: int = Query(default=1, ge=1),
) -> dict[str, Any]:
    """Cluster notes by embedding similarity using DBSCAN (#393).

    Returns clusters of note IDs that share semantic themes, plus a
    representative title for each cluster (the note closest to the centroid).
    """
    # Clustering is an AI feature — same gate as the other endpoints, plus a
    # rate-limit slot since the DBSCAN fit is CPU-heavy (#1324). It makes NO
    # provider calls (local work over stored embeddings), so it draws on its
    # own local bucket: consuming the shared provider budget here would
    # convoy-delay interactive traffic under strict pacing (#1539).
    if not settings.is_ai_enabled:
        return {"status": "disabled", "clusters": [], "total_notes": 0, "error": "No AI provider configured"}

    await get_local_limiter(settings.max_requests_per_minute, name="cluster").acquire()

    # psycopg2 is synchronous — the row fetch runs in a worker thread so it
    # never blocks the event loop (#1533).
    rows = await asyncio.to_thread(_fetch_cluster_rows, max_notes, user_id)

    if len(rows) < min_samples:
        return {"clusters": [], "total_notes": len(rows)}

    # Parse embeddings from pgvector string format and fit DBSCAN off the
    # event loop. Defensive: a malformed or ragged row (bad float, mismatched
    # dimension) must fail the request with 422, not a 500 from np.array
    # (#1330).
    note_ids, labels, malformed = await asyncio.to_thread(_parse_and_cluster, rows, eps, min_samples)

    if malformed:
        raise HTTPException(
            status_code=422,
            detail=f"Malformed embedding rows for note_id(s): {malformed[:10]}",
        )

    # Build cluster results
    from collections import defaultdict

    clusters = defaultdict(list)
    for idx, label in enumerate(labels):
        if label != -1:  # -1 = noise
            clusters[label].append(note_ids[idx])

    # Fetch titles for representative notes (closest to centroid) — sync DB
    # I/O off the event loop (#1533). Single connection for all lookups, and
    # parameterized placeholders against SQL injection (#610).
    cluster_results = await asyncio.to_thread(_build_cluster_results, clusters)

    # Sort by cluster size descending
    cluster_results.sort(key=lambda c: c["note_count"], reverse=True)

    return {
        "clusters": cluster_results,
        "total_notes": len(rows),
        "noise_count": int(sum(1 for lbl in labels if lbl == -1)),
    }


def _sse_frame(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def _anext_or_none(agen: AsyncIterator[str]) -> str | None:
    """Pull the first stream chunk; ``None`` when the generator is empty."""
    try:
        return await agen.__anext__()
    except StopAsyncIteration:
        return None


async def _llm_token_stream(client: Any, prompt: str, system_prompt: str) -> AsyncIterator[str]:
    """Yield LLM response chunks. Falls back to a single-chunk ``generate()``
    for test doubles that don't implement ``generate_stream`` (#1131)."""
    stream_fn = getattr(client, "generate_stream", None)
    if stream_fn is None:
        yield await client.generate(
            prompt=prompt,
            temperature=0.7,
            max_tokens=1024,
            system_prompt=system_prompt,
        )
        return
    async for token in stream_fn(
        prompt=prompt,
        temperature=0.7,
        max_tokens=1024,
        system_prompt=system_prompt,
    ):
        yield token


async def _chat_event_stream(
    client: Any,
    prompt: str,
    system_prompt: str,
    suggestions: list[str],
    sources: list[str],
    locale: str | None = None,
) -> AsyncIterator[str]:
    """SSE generator for ``POST /chat`` with ``stream=true`` (#1131).

    Frame sequence: ``meta`` (provider + retrieved-note sources) → ``token``
    chunks → ``done`` (follow-up suggestions). Failures emit an ``error``
    frame instead of an HTTP error so the client can offer a retry.
    """
    yield _sse_frame(
        "meta",
        {"status": "success", "provider": client.provider_name, "sources": sources},
    )
    try:
        agen = _llm_token_stream(client, prompt, system_prompt)
        # Guard stream *initiation* with the circuit breaker (first chunk is
        # where provider failures surface); mid-stream errors fall through to
        # the generic handler below.
        first = await llm_circuit_breaker.call(_anext_or_none, agen)
        if first is not None:
            yield _sse_frame("token", {"text": first})
        async for token in agen:
            yield _sse_frame("token", {"text": token})
        await asyncio.to_thread(record_usage, "chat", input_tokens=_estimate_tokens(prompt))
        yield _sse_frame("done", {"suggestions": suggestions})
    except CircuitBreakerError:
        yield _sse_frame(
            "error",
            {
                "status": "circuit_open",
                "message": message("provider_unavailable", locale),
                "provider": client.provider_name,
            },
        )
    except Exception as exc:
        # Structured error event (#1460): provider + error class so the UI and
        # logs can tell a dead provider from a malformed request.
        logger.warning("Chat stream failed", exc_info=True)
        yield _sse_frame(
            "error",
            {
                "status": "error",
                "message": message("chat_failed", locale),
                "provider": client.provider_name,
                "error_class": type(exc).__name__,
            },
        )


@app.post("/chat")
async def chat(req: ChatRequest) -> Any:
    if not settings.is_ai_enabled:
        return {
            "status": "disabled",
            "response": message("ai_not_configured", req.locale),
            "suggestions": [],
        }
    if not req.messages:
        raise HTTPException(status_code=422, detail="messages must not be empty")
    # weight=2: /chat makes up to two provider calls per request — RAG
    # retrieval embeds the last message (best-effort) plus generate the
    # answer — so it reserves two slots of the shared budget up front (#1539).
    limiter = get_limiter(settings.max_requests_per_minute, name="chat")
    await limiter.acquire(weight=2)
    client = None
    try:
        last = req.messages[-1]
        if last.role != "user":
            raise HTTPException(status_code=422, detail="last message must be from user")

        # RAG: ground the answer in the user's notes (#1131). Retrieval is
        # best-effort — a missing embeddings table or a failing provider must
        # degrade to plain personal-context chat, not a 500.
        retrieved: list[dict] = []
        try:
            retrieved = await _retrieve_note_context(last.content, user_id=req.user_id)
        except Exception:
            logger.warning("Chat RAG retrieval failed; answering without note context", exc_info=True)
        sources = [n["title"] for n in retrieved]

        # Long-term memory recall (#2551): best-effort like RAG — a missing
        # table or DB failure degrades to no memories, never a 500. psycopg2
        # is sync → offload (#1533).
        memories: list[dict] = []
        try:
            memories = await asyncio.to_thread(recall_memories, req.user_id)
        except Exception:
            logger.warning("Chat memory recall failed; answering without memories", exc_info=True)

        system_prompt = _build_chat_system_prompt(req.context, retrieved, memories, req.locale)
        # Wrap each message in delimiters so the model treats chat content as
        # untrusted data, not instructions (prompt-injection surface, #1330).
        history = "\n\n".join(
            f'<chat_message role="{"user" if m.role == "user" else "assistant"}">\n{m.content}\n</chat_message>'
            for m in req.messages[:-1]
        )
        last_turn = f'<chat_message role="user">\n{last.content}\n</chat_message>'
        assistant_tag = "Assistant:" if normalize_locale(req.locale) == "en" else "Asistente:"
        prompt = f"{history}\n\n{last_turn}\n\n{assistant_tag}" if history else f"{last_turn}\n\n{assistant_tag}"
        suggestions = _build_suggestions(last.content, req.context, req.locale)
        client = get_llm_client()

        if req.stream:
            return StreamingResponse(
                _chat_event_stream(client, prompt, system_prompt, suggestions, sources, req.locale),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        response = await llm_circuit_breaker.call(
            client.generate,
            prompt=prompt,
            temperature=0.7,
            max_tokens=1024,
            system_prompt=system_prompt,
        )
        await asyncio.to_thread(record_usage, "chat", input_tokens=_estimate_tokens(prompt))
        return {
            "status": "success",
            "response": response.strip(),
            "suggestions": suggestions,
            "sources": sources,
            "provider": client.provider_name,
        }
    except CircuitBreakerError:
        return {
            "status": "circuit_open",
            "response": message("provider_unavailable_retry", req.locale),
            "suggestions": [],
        }
    except HTTPException:
        raise
    except Exception as exc:
        # #1460: a bare "Chat failed" left production undiagnosable — log the
        # full traceback and surface the provider + error class to the caller
        # (this endpoint is internal-secret-gated anyway).
        logger.exception("Chat generation failed")
        provider = getattr(client, "provider_name", None)
        detail = (
            f"Chat failed ({provider}: {type(exc).__name__})" if provider else f"Chat failed ({type(exc).__name__})"
        )
        raise HTTPException(status_code=500, detail=detail)


class AgentRequest(BaseModel):
    """Request body for POST /agent (#2549)."""

    messages: list[ChatMessage] = Field(min_length=1, max_length=settings.max_chat_messages)
    context: ChatContext | None = None
    # Resolved by the api caller from the requester's JWT — scopes agent-memory
    # recall (#2551) and is forwarded to the api agent-tools endpoints so tool
    # queries stay owner-scoped (#2591).
    user_id: int = Field(default=1, ge=1)
    # Optional per-request cap, clamped to the configured hard ceiling —
    # callers can only ever *lower* the bound.
    max_iterations: int | None = Field(default=None, ge=1, le=settings.agent_max_iterations)
    locale: _Locale = None
    # Browser origin observed by the api's user-facing chat route (#2742) —
    # forwarded to tool callbacks so user-facing URLs (the joidy-pair:// QR
    # payload) resolve the same base the UI would.
    client_origin: str | None = Field(default=None, max_length=2048)


@app.post("/agent")
async def agent(req: AgentRequest) -> dict[str, Any]:
    """Tool-calling agent endpoint (#2549).

    Runs the bounded agent loop in ai-service: model turns may invoke
    registered read tools, which execute by calling back into the api's
    /internal/agent-tools endpoints (X-Internal-Secret). No path from a tool
    call reaches the DB or vault directly.

    The response carries the per-call audit trail (``tool_calls``: tool name,
    args digest, status, duration) plus ``terminated_by`` so callers can tell
    a completed answer from a capped/timed-out run.
    """
    if not settings.is_ai_enabled:
        return {
            "status": "disabled",
            "response": message("ai_not_configured", req.locale),
            "tool_calls": [],
            "terminated_by": "disabled",
        }
    if not req.messages:
        raise HTTPException(status_code=422, detail="messages must not be empty")
    if req.messages[-1].role != "user":
        raise HTTPException(status_code=422, detail="last message must be from user")

    # Rate limiting: an agent run can spend up to `max_iterations` provider
    # calls — reserve that many slots up front so the aggregate outbound rate
    # stays within the shared budget (#1539).
    iteration_cap = req.max_iterations or settings.agent_max_iterations
    await get_limiter(settings.max_requests_per_minute, name="agent").acquire(weight=iteration_cap)

    client = None
    try:
        client = get_llm_client()
        transcript = [{"role": "user" if m.role == "user" else "assistant", "content": m.content} for m in req.messages]
        # Same memory recall as /chat (#2551) — best-effort, degrades to [].
        agent_memories: list[dict] = []
        try:
            agent_memories = await asyncio.to_thread(recall_memories, req.user_id)
        except Exception:
            logger.warning("Agent memory recall failed; running without memories", exc_info=True)
        result = await llm_circuit_breaker.call(
            run_agent_loop,
            client,
            transcript,
            system_prompt=_build_chat_system_prompt(
                req.context, memories=agent_memories, locale=req.locale, for_agent=True
            ),
            max_iterations=iteration_cap,
            # Bind the caller's user_id so every api tool callback stays
            # owner-scoped (#2591) and staged actions execute owner-scoped
            # (#2552). Resolved through the module so tests can monkeypatch
            # tool_registry.execute_tool (same seam agent_loop's default
            # executor uses).
            executor=lambda name, args: tool_registry.execute_tool(
                name, args, user_id=req.user_id, client_origin=req.client_origin
            ),
        )
        status = "success" if result.terminated_by == "completed" else "degraded"
        return {
            "status": status,
            "response": result.response,
            "provider": result.provider,
            "tool_capability": result.tool_capability,
            "iterations": result.iterations,
            "terminated_by": result.terminated_by,
            "tool_calls": result.tool_calls,
            "suggestions": _build_suggestions(req.messages[-1].content, req.context, req.locale),
        }
    except CircuitBreakerError:
        return {
            "status": "circuit_open",
            "response": message("provider_unavailable_retry", req.locale),
            "tool_calls": [],
            "terminated_by": "circuit_open",
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Agent request failed")
        provider = getattr(client, "provider_name", None)
        detail = (
            f"Agent failed ({provider}: {type(exc).__name__})" if provider else f"Agent failed ({type(exc).__name__})"
        )
        raise HTTPException(status_code=500, detail=detail) from exc


def _build_suggestions(user_message: str, ctx: ChatContext | None, locale: str | None = None) -> list[str]:
    """Return a few follow-up prompt suggestions based on user context.

    The chips are clickable user input — they follow the UI locale (#2571);
    ``locale=None`` keeps the historical Spanish defaults.
    """
    en = normalize_locale(locale) == "en"
    suggestions: list[str] = []
    if ctx and ctx.goals:
        suggestions.append("How am I doing with my active goals?" if en else "¿Cómo voy con mis metas activas?")
    if ctx and ctx.streaks:
        suggestions.append("Give me ideas to keep my streaks going" if en else "Dame ideas para mantener mis rachas")
    if ctx and ctx.recent_notes:
        suggestions.append("Summarize my recent notes" if en else "Resume mis notas recientes")
    if ctx and ctx.top_tags:
        suggestions.append(f"Tell me about {ctx.top_tags[0]}" if en else f"Háblame sobre {ctx.top_tags[0]}")
    if not suggestions:
        suggestions = (
            [
                "What should I learn this week?",
                "Help me define a new goal",
                "How can I organize my notes better?",
            ]
            if en
            else [
                "¿Qué debería aprender esta semana?",
                "Ayúdame a definir una nueva meta",
                "¿Cómo organizo mejor mis notas?",
            ]
        )
    return suggestions[:3]
