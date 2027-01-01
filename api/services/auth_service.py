"""
JWT Authentication Service.
"""

import ipaddress
import logging
import secrets
from collections.abc import Generator, Iterator, MutableMapping
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
import jwt
from config import settings
from database import get_db
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from models.user import User, UserRole
from services.env_file import get_effective_secret, get_persisted
from services.exceptions import AuthenticationError, ForbiddenError
from sqlalchemy import select
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

ALGORITHM = "HS256"
ISSUER = "joidy-api"
AUDIENCE = "joidy-app"
TOKEN_TYPE_ACCESS = "access"  # noqa: S105 — JWT typ claim label, not a password
TOKEN_TYPE_REFRESH = "refresh"  # noqa: S105 — JWT typ claim label, not a password

security = HTTPBearer(auto_error=False)
# bcrypt cost factor (default 12; tests lower it via BCRYPT_ROUNDS, #996).
# Uses bcrypt directly rather than passlib (#1290).
_BCRYPT_ROUNDS: int = settings.bcrypt_rounds or 12


def _effective_auth_password() -> str:
    """Return the current AUTH_PASSWORD, reading from disk on every call.

    Uvicorn runs with ``--workers 2``: ``settings.auth_password`` is loaded
    once at startup and ``POST /config/setup`` only updates the worker that
    served the request. Reading the persisted value here ensures every
    worker sees the same password immediately after setup, with no restart
    needed.
    """
    return get_persisted("AUTH_PASSWORD") or settings.auth_password or ""


def _effective_secret_key() -> str:
    """Return the current SECRET_KEY, reading from disk on every call.

    Same cross-worker rationale as ``_effective_auth_password``: tokens
    signed by the worker that ran setup must verify on its siblings.

    Placeholder values shipped in .env.example (and common weak stand-ins)
    are treated as unset (#1393): a signing key published in the repository
    would let anyone forge JWTs, so token creation must fail closed.
    """
    return get_effective_secret("SECRET_KEY", settings.secret_key)


def signing_secret() -> str:
    """Current JWT signing secret.

    Public accessor so the rate-limit middleware can validate Bearer tokens
    (``jwt.decode`` directly, without the per-request warning logs of
    ``verify_token``) while still picking up secret rotation across workers.
    """
    return _effective_secret_key()


def _effective_internal_api_token() -> str:
    """Return the current INTERNAL_API_TOKEN, reading from disk on every call.

    Same cross-worker rationale as ``_effective_auth_password``. Placeholder
    values are rejected the same way as SECRET_KEY (#1393): an internal token
    set to a publicly known value would let anyone impersonate a service.
    """
    return get_effective_secret("INTERNAL_API_TOKEN", settings.internal_api_token)


def verify_internal_token(token: str) -> bool:
    """Return True when ``token`` matches the configured INTERNAL_API_TOKEN."""
    expected = _effective_internal_api_token()
    return bool(expected) and secrets.compare_digest(token, expected)


def _normalize_stored_password(stored: str) -> str:
    """Unescape a docker-compose ``$$``-escaped bcrypt hash (#1456).

    ``.env`` doubles as compose's interpolation source, so users (and older
    installers) sometimes write ``AUTH_PASSWORD=$$2b$$12$$…`` — the ``$$``
    escape compose needs inside ``environment:``. AUTH_PASSWORD is consumed
    from the file raw, never through ``environment:``, so the escaped form
    used to fall into the plaintext-compare path: the literal ``$$2b$$…``
    string became the working password while the real one locked out.
    ``get_persisted`` already unescapes on read; this guards the same value
    arriving via ``settings`` (pydantic's own raw read of the file) or any
    direct caller.

    Only the ``$$2b$$`` prefix is rewritten — an odd number of ``$`` or a
    non-bcrypt value is left alone so plaintext compare semantics for
    hand-edited entries stay byte-exact.
    """
    if stored.startswith("$$2b$$"):
        return stored.replace("$$", "$")
    return stored


def _stored_password_is_bcrypt(stored: str) -> bool:
    """True when ``stored`` is a ``$2b$`` bcrypt hash (after ``$$`` unescape)."""
    return _normalize_stored_password(stored).startswith("$2b$")


def verify_password(plain: str, stored: str) -> bool:
    """Verify a password against a stored bcrypt hash.

    Only ``$2b$`` bcrypt hashes authenticate — the deprecated plaintext
    fallback was removed (#2246, originally deprecated in #1265), so a
    hand-edited plaintext ``AUTH_PASSWORD`` simply stops working.
    """
    stored = _normalize_stored_password(stored)
    if not stored.startswith("$2b$"):
        return False
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), stored.encode("utf-8"))
    except ValueError:
        # Malformed stored hash: report a non-match instead of a 500,
        # matching the behaviour passlib's CryptContext.verify provided.
        return False


def warn_if_unusable_auth_password() -> None:
    """Log a loud warning when AUTH_PASSWORD is set but not a bcrypt hash.

    Such a value cannot authenticate anyone — ``verify_password`` accepts
    bcrypt only (#2246). The setup flow always writes a bcrypt hash, so a
    non-bcrypt value means a hand-edited .env predating hashing; this
    warning is the migration nudge.
    """
    stored = _effective_auth_password()
    if stored and not _stored_password_is_bcrypt(stored):
        logger.warning(
            "AUTH_PASSWORD is not a bcrypt hash — password login will fail for "
            "everyone. Remove AUTH_PASSWORD from .env and complete the setup "
            "wizard again (POST /config/setup) to store a bcrypt hash instead."
        )


def hash_password(plain: str) -> str:
    """Hash a password using bcrypt."""
    return bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt(rounds=_BCRYPT_ROUNDS)).decode("utf-8")


def _create_token(
    user_id: int,
    username: str,
    token_type: str,
    lifetime: timedelta,
    jti: str | None = None,
    family_id: str | None = None,
    role: str = "admin",
) -> str:
    """Sign a JWT with the registered claims enforced at verify time (#1285).

    ``iat``/``iss``/``aud`` make every token attributable to this deployment
    (an ``iss``/``aud`` mismatch is rejected on decode); ``typ`` keeps refresh
    tokens from being replayed as access tokens; ``jti`` uniquely identifies
    each refresh token so rotated credentials are never identical. For
    refresh tokens ``jti``/``family_id`` may be supplied by
    ``refresh_token_service`` so the same identifiers are persisted in the
    ``refresh_tokens`` table for rotation tracking (#1457). ``role`` carries
    the account's users-table role (#2586); it defaults to ``admin`` — the
    effective role of the legacy single-user credential — and is enforced at
    the route layer by ``get_current_user_obj``-based checks (#2587), not at
    verify time.
    """
    secret = _effective_secret_key()
    if not secret:
        raise ValueError("SECRET_KEY not configured")

    now = datetime.now(UTC)
    claims: dict = {
        "sub": str(user_id),
        "exp": now + lifetime,
        "iat": now,
        "iss": ISSUER,
        "aud": AUDIENCE,
        "typ": token_type,
        "role": role,
    }
    if username:
        claims["username"] = username
    if token_type == TOKEN_TYPE_REFRESH:
        claims["jti"] = jti or secrets.token_urlsafe(16)
    if family_id:
        # ``fam`` on refresh tokens traces the rotation chain; on access
        # tokens it lets GET /auth/sessions flag the caller's own family
        # (#2588).
        claims["fam"] = family_id
    return jwt.encode(claims, secret, algorithm=ALGORITHM)


def create_access_token(
    user_id: int,
    username: str = "user",
    role: str = "admin",
    family_id: str | None = None,
) -> str:
    """Create a short-lived JWT access token (#1285).

    ``family_id`` carries the session's refresh-token family into the ``fam``
    claim so the sessions API can mark which listed family the calling
    credential belongs to (#2588); tokens minted outside a session flow leave
    it unset.
    """
    return _create_token(
        user_id,
        username,
        TOKEN_TYPE_ACCESS,
        timedelta(minutes=settings.access_token_expire_minutes),
        family_id=family_id,
        role=role,
    )


def create_refresh_token(
    user_id: int,
    username: str = "user",
    jti: str | None = None,
    family_id: str | None = None,
    role: str = "admin",
) -> str:
    """Create a long-lived JWT refresh token for ``POST /auth/refresh`` (#1285).

    The token is only accepted by the refresh endpoint (``typ=refresh``);
    each call returns a new ``jti`` so refreshes rotate the credential.
    ``jti``/``family_id`` are normally supplied by
    ``services.refresh_token_service.issue_refresh_token``, which registers
    them in the ``refresh_tokens`` table — tokens minted without a row are
    rejected at rotation time (#1457).
    """
    return _create_token(
        user_id,
        username,
        TOKEN_TYPE_REFRESH,
        timedelta(days=settings.refresh_token_expire_days),
        jti=jti,
        family_id=family_id,
        role=role,
    )


def verify_token(token: str, expected_type: str = TOKEN_TYPE_ACCESS) -> dict | None:
    """Verify and decode a JWT token.

    Enforces the registered claims: signature, ``exp``, ``iss``, ``aud``,
    numeric ``iat``, plus the ``typ`` discriminant — a refresh token is
    rejected wherever an access token is expected and vice versa (#1285).
    """
    secret = _effective_secret_key()
    if not secret:
        logger.warning("SECRET_KEY not configured, token verification skipped")
        return None

    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],
            issuer=ISSUER,
            audience=AUDIENCE,
        )
    except jwt.ExpiredSignatureError:
        logger.warning("Token expired")
        return None
    except jwt.InvalidTokenError as e:
        logger.warning(f"Invalid token: {e}")
        return None

    token_type = payload.get("typ")
    if token_type != expected_type:
        logger.warning(f"Unexpected token type {token_type!r} (expected {expected_type!r})")
        return None
    return payload


def get_current_user_id(token: str) -> int | None:
    """Extract user ID from token."""
    payload = verify_token(token)
    if payload:
        return int(payload.get("sub", 0))
    return None


def _is_loopback(host: str | None) -> bool:
    """Return True only when ``host`` is a literal loopback IP (127.0.0.0/8, ::1).

    Anything that is not a loopback IP — public/private addresses, empty
    strings, hostnames, malformed values — fails closed (#1282). IPv4-mapped
    IPv6 addresses (``::ffff:127.0.0.1``) are unwrapped before the check so
    dual-stack dev setups still count as loopback.
    """
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def _connection_host(conn: Any) -> str | None:
    """Extract the peer host from a Request or WebSocket (None when absent)."""
    client = getattr(conn, "client", None)
    return client.host if client else None


def _enforce_active_user(db: Session, user_id: int) -> int:
    """Reject a resolved ``user_id`` whose account was deactivated or deleted (#2587).

    Access tokens are valid for hours and JWT verification alone knows nothing
    about admin actions, so every ``get_current_user`` resolution re-checks the
    users row: an inactive row → 403 (same ``Account disabled`` as
    :func:`require_user`); a missing row means the account was deleted → 401 —
    unless the users table is entirely empty, the legacy single-user mode where
    ``user_id=1`` tokens and the loopback dev bypass have no row to check and
    must keep working.
    """
    user = db.get(User, user_id)
    if user is not None:
        if not user.is_active:
            raise ForbiddenError(detail="Account disabled")
        return user_id
    if db.scalar(select(User.id).limit(1)) is not None:
        raise AuthenticationError(
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user_id


@contextmanager
def db_session_from_scope(scope: MutableMapping[str, Any]) -> Iterator[Session]:
    """Yield a short-lived DB session for auth checks outside FastAPI routes.

    Auth surfaces that run below FastAPI's dependency layer — the ``/uploads``
    ``SafeStaticFiles`` mount — cannot receive a session through
    ``Depends(get_db)``, so ``_enforce_active_user`` needs another way in.
    Resolving ``get_db`` through the ASGI app's ``dependency_overrides`` keeps
    test (and embedder) overrides honored exactly like a routed endpoint;
    unmodified, ``get_db`` itself yields a pooled ``SessionLocal`` that is
    closed when this context exits (#2674).
    """
    app = scope.get("app")
    get_db_fn = app.dependency_overrides.get(get_db, get_db) if app is not None else get_db
    resolved = get_db_fn()
    if isinstance(resolved, Session):
        # Callable override returning a bare session — the caller owns it.
        yield resolved
        return
    try:
        db: Session = next(resolved)
        yield db
    finally:
        # ``get_db`` and generator-style overrides must be resumed past their
        # ``yield`` so their ``finally`` blocks run — the default ``get_db``
        # closes its ``SessionLocal`` there.
        if isinstance(resolved, Generator):
            resolved.close()


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
    db: Session = Depends(get_db),
) -> int | None:
    """Dependency to get current user from Bearer token.

    In development without AUTH_PASSWORD, auth is bypassed for loopback
    clients only (#1282): a request arriving via a non-loopback interface
    means the dev server is exposed to the LAN and must present a valid
    token like any authenticated deployment.
    In production, auth is always required — missing AUTH_PASSWORD means
    no valid token can be issued, so all requests are rejected.

    Once the users table is seeded it is authoritative (#2587): tokens whose
    account was deactivated or deleted are rejected here, not just on
    ``require_user``-gated routes.
    """
    auth_password = _effective_auth_password()
    if not auth_password:
        if settings.app_env == "production":
            raise AuthenticationError(
                detail="Authentication not configured. Set AUTH_PASSWORD in .env.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        client_host = _connection_host(request)
        if _is_loopback(client_host):
            return _enforce_active_user(db, 1)
        # Non-loopback dev client: fall through to token validation.
        if not credentials:
            logger.warning(
                "Rejected unauthenticated request from non-loopback client %s (dev auth bypass is loopback-only)",
                client_host,
            )

    if not credentials:
        raise AuthenticationError(
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user_id = get_current_user_id(credentials.credentials)
    if not user_id:
        raise AuthenticationError(
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return _enforce_active_user(db, user_id)


# Header an INTERNAL_API_TOKEN caller may send to act on behalf of a
# specific user (#2595). Per-user vault roots mean the vault watcher must
# attribute file events to the owning user; the header is honoured *only*
# alongside the service credential — a user JWT's own ``sub`` claim always
# wins, so the header can never be used for privilege escalation.
INTERNAL_USER_ID_HEADER = "X-User-Id"  # noqa: S105 — header name, not a password


def get_current_user_or_internal(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db),
) -> int | None:
    """Dedicated dependency for routes also reachable by internal services.

    Accepts ``Authorization: Bearer <INTERNAL_API_TOKEN>`` (worker) in
    addition to a user JWT. The service token is validated here and never
    goes through ``/auth/login`` or ``verify_password`` — it is unrelated to
    ``AUTH_PASSWORD`` (#1275).

    With the service token, an optional ``X-User-Id: <id>`` header selects
    the tenancy context (per-user vault roots, #2595): the vault watcher
    derives it from the ``.users/{id}`` path segment. A malformed or
    non-positive value fails closed with 401 — a worker bug must not
    silently collapse onto the bootstrap user and leak sibling data.
    """
    if credentials and verify_internal_token(credentials.credentials):
        requested = request.headers.get(INTERNAL_USER_ID_HEADER)
        if requested is None:
            return 1
        try:
            user_id = int(requested.strip())
        except (TypeError, ValueError):
            raise AuthenticationError(detail="Invalid X-User-Id header") from None
        if user_id < 1:
            raise AuthenticationError(detail="Invalid X-User-Id header")
        return user_id
    return get_current_user(request, credentials, db)


def get_current_user_obj(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
    db: Session = Depends(get_db),
) -> User | None:
    """Dependency returning the ORM ``User`` row for the authenticated request.

    Same authentication semantics as :func:`get_current_user` — Bearer JWT or
    the dev loopback bypass (#1282) — but additionally loads the ``users``
    row so routes can do role/permission checks; it is the building block for
    the ``require_admin`` dependency (#2587).

    Returns ``None`` when the resolved ``user_id`` has no ``users`` row — e.g.
    the dev bypass on a database whose users-table seed never ran, or a token
    for a since-deleted account. Callers decide how to treat a missing row;
    role checks must fail closed.
    """
    user_id = get_current_user(request, credentials, db)
    if user_id is None:
        return None
    return db.get(User, user_id)


def require_user(user: User | None = Depends(get_current_user_obj)) -> User:
    """Dependency resolving the authenticated request to an active ``User`` row.

    Fails closed on every gap: no token / dev-bypass with no seeded row → 401
    (``AuthenticationError``, ``WWW-Authenticate: Bearer``); a row the admin
    deactivated → 403 — the account exists but may no longer act (#2587).
    Role-gated routes layer :func:`require_admin` on top of this.
    """
    if user is None:
        raise AuthenticationError(
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise ForbiddenError(detail="Account disabled")
    return user


def require_admin(user: User = Depends(require_user)) -> User:
    """Dependency gating a route to admin accounts (#2587).

    The check runs against the database row — not the JWT ``role`` claim —
    so a demotion takes effect immediately instead of lingering until the
    access token expires. Non-admin authenticated callers get a uniform 403.
    """
    if user.role != UserRole.ADMIN:
        raise ForbiddenError(detail="Admin role required")
    return user
