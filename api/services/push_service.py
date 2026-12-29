import json
import logging
from urllib.parse import urlparse

from config import settings
from models.push_subscription import PushSubscription
from pywebpush import webpush
from services.url_security import URLValidationError, validate_public_https_url
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def _endpoint_host(endpoint: str) -> str:
    """Redacted push endpoint for logs.

    The full endpoint URL is bearer-capable — combined with the stored
    ``p256dh``/``auth`` keys it is a usable credential — so only the host
    (enough to tell FCM/Mozilla/etc. apart) ever reaches the logs (#2277).
    """
    return urlparse(endpoint).netloc or "<malformed>"


def send_push_to_user(db: Session, user_id: int, title: str, body: str) -> None:
    """Send a Web Push notification to all subscriptions of a user."""

    if not settings.vapid_private_key:
        logger.warning("VAPID private key not configured; skipping push")
        return

    subs = db.query(PushSubscription).filter(PushSubscription.user_id == user_id).all()

    for sub in subs:
        # Re-resolve at send time (#1316): DNS answers can change between
        # subscribe and send (rebinding), so a stored endpoint is never
        # trusted blindly.
        try:
            validate_public_https_url(sub.endpoint)
        except URLValidationError as exc:
            logger.warning("Skipping push to %s: %s", _endpoint_host(sub.endpoint), exc)
            continue
        try:
            webpush(
                subscription_info={
                    "endpoint": sub.endpoint,
                    "keys": {
                        "p256dh": sub.p256dh,
                        "auth": sub.auth,
                    },
                },
                data=json.dumps({"title": title, "body": body}),
                vapid_private_key=settings.vapid_private_key,
                vapid_claims={"sub": f"mailto:{settings.vapid_claim_email}"},
            )
        # ``webpush`` POSTs via requests and encrypts/signs via cryptography/
        # http_ece/py_vapid, so transport errors (ConnectionError, Timeout,
        # SSLError) and crypto failures on malformed stored keys escape
        # WebPushException's net — one bad subscription must not abort the
        # remaining sends (#2352).
        except Exception:
            logger.exception("Failed to send push to %s", _endpoint_host(sub.endpoint))
