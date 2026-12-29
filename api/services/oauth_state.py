"""HMAC-signed OAuth ``state`` parameters (CSRF protection, #1280).

Stateless alternative to persisting a nonce per flow: the state embeds the
provider name, a random nonce and the issue timestamp, all covered by an
HMAC-SHA256 signature keyed with SECRET_KEY. Callbacks verify the signature
and TTL before any token exchange, so a forged, cross-provider or stale state
is rejected without a DB round-trip — and without a migration.

Format: ``<provider>.<nonce>.<issued_at>[.<extra>].<signature>``. Every segment
is URL-safe (``token_urlsafe``/digits/hex), so the token passes as a single
query-string value. ``extra`` is an optional single dot-free segment (e.g. an
encrypted flow-params blob for the Google PKCE flow, #2235) covered by the
same signature.

Reusable by Strava/Spotify when their flows land: ``generate_state("strava")``
in the auth-url endpoint, ``verify_state(state, "strava")`` in the callback.
"""

import hashlib
import hmac
import secrets
import time

from config import settings
from services.env_file import get_effective_secret

# OAuth consent flows complete in minutes; reject stale states so a leaked
# authorize URL cannot be replayed later.
STATE_TTL_SECONDS = 600


def _signing_key() -> str:
    """Current SECRET_KEY — same cross-worker lookup as ``auth_service``.

    ``settings.secret_key`` is loaded once at startup; ``get_effective_secret``
    re-reads the deployment .env so a key written by one uvicorn worker is
    visible to its siblings. Shipped placeholders are rejected (#1393): an
    HMAC keyed with a publicly known value is as forgeable as a JWT.
    """
    return get_effective_secret("SECRET_KEY", settings.secret_key)


def _signature(key: str, payload: str) -> str:
    return hmac.new(key.encode(), payload.encode(), hashlib.sha256).hexdigest()


def generate_state(provider: str, extra: str = "") -> str:
    """Create a signed OAuth state token for ``provider``.

    ``extra`` is an optional dot-free payload segment (e.g. an encrypted
    ``encrypt_token`` blob) round-tripped through the provider and returned
    by ``get_state_extra``. Raises ``RuntimeError`` when SECRET_KEY is not
    configured: an unsigned state would offer no CSRF protection, so failing
    the auth-url request is the safe outcome.
    """
    key = _signing_key()
    if not key:
        raise RuntimeError("SECRET_KEY not configured")
    nonce = secrets.token_urlsafe(16)
    issued_at = str(int(time.time()))
    payload = f"{provider}.{nonce}.{issued_at}"
    if extra:
        payload = f"{payload}.{extra}"
    return f"{payload}.{_signature(key, payload)}"


def _check_state(state: str, provider: str, max_age: int) -> str | None:
    """Verify ``state`` and return its extra segment.

    ``None`` means the state is invalid (missing key, wrong field count,
    foreign provider, malformed/future/expired timestamp or signature
    mismatch). A valid state minted without extras returns ``""``.
    """
    key = _signing_key()
    if not key or not state:
        return None
    parts = state.split(".")
    if len(parts) not in (4, 5):
        return None
    *payload_parts, signature = parts
    state_provider, _nonce, issued_at = payload_parts[0], payload_parts[1], payload_parts[2]
    extra = payload_parts[3] if len(payload_parts) == 4 else ""
    if state_provider != provider:
        return None
    try:
        age = int(time.time()) - int(issued_at)
    except ValueError:
        return None
    if not 0 <= age <= max_age:
        return None
    payload = ".".join(payload_parts)
    if not hmac.compare_digest(_signature(key, payload), signature):
        return None
    return extra


def verify_state(state: str, provider: str, max_age: int = STATE_TTL_SECONDS) -> bool:
    """Return ``True`` only if ``state`` was signed for ``provider`` and fresh.

    Any deviation — missing key, wrong field count, foreign provider,
    malformed/future/expired timestamp or signature mismatch — is a plain
    ``False``; callers must deny the callback without leaking which check
    failed.
    """
    return _check_state(state, provider, max_age) is not None


def get_state_extra(state: str, provider: str, max_age: int = STATE_TTL_SECONDS) -> str | None:
    """Return the verified ``extra`` segment of ``state``.

    ``None`` when the state is invalid — same denial semantics as
    ``verify_state``; ``""`` for a valid state minted without extras;
    otherwise the extra payload the auth-url endpoint embedded (callers
    must still authenticate/decrypt it themselves).
    """
    return _check_state(state, provider, max_age)


def seal_value(purpose: str, value: str) -> str:
    """Embed ``value`` in a signed token: ``<issued_at>.<value>.<signature>``.

    Used to hand a client an opaque handle for a server-side secret — e.g. the
    GitHub OAuth ``device_code`` (#1318) — so the raw secret never reaches the
    browser, a query string or the access logs, and the redemption endpoint
    can prove the handle was minted by this instance for ``purpose``.

    Raises ``RuntimeError`` when SECRET_KEY is not configured, mirroring
    ``generate_state``.
    """
    key = _signing_key()
    if not key:
        raise RuntimeError("SECRET_KEY not configured")
    issued_at = str(int(time.time()))
    signature = _signature(key, f"{purpose}.{issued_at}.{value}")
    return f"{issued_at}.{value}.{signature}"


def unseal_value(purpose: str, token: str, max_age: int = STATE_TTL_SECONDS) -> str | None:
    """Return the value embedded by ``seal_value``, or ``None`` if invalid.

    Any deviation — missing key, malformed token, foreign purpose,
    malformed/future/expired timestamp or signature mismatch — yields
    ``None``; callers must deny without leaking which check failed.
    """
    key = _signing_key()
    if not key or not token:
        return None
    issued_at, sep, rest = token.partition(".")
    if not sep:
        return None
    value, sep, signature = rest.rpartition(".")
    if not sep or not value or not signature:
        return None
    try:
        age = int(time.time()) - int(issued_at)
    except ValueError:
        return None
    if not 0 <= age <= max_age:
        return None
    expected = _signature(key, f"{purpose}.{issued_at}.{value}")
    if not hmac.compare_digest(expected, signature):
        return None
    return value
