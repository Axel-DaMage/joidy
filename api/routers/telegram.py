"""Telegram bot webhook router (#1132).

Receives Telegram Bot API updates on ``POST /telegram/webhook`` and hands
them to ``services.telegram_service`` for command → CRUD translation.
The webhook is intentionally unauthenticated (Telegram servers call it);
access is controlled by two guards, at least one of which MUST be
configured (#2143 — with neither, deliveries are refused with 503 instead
of failing open):

- ``TELEGRAM_WEBHOOK_SECRET`` — verified against the
  ``X-Telegram-Bot-Api-Secret-Token`` header Telegram sends when the
  webhook is registered with a ``secret_token``.
- ``TELEGRAM_ALLOWED_USER_ID`` — sender allow-list enforced in the service.

The management endpoints (``/telegram/status``, ``/telegram/webhook``
PUT/DELETE for registering the URL with Telegram) do require the app JWT.
"""

from typing import Any

import httpx
from config import settings
from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, field_validator
from services import telegram_service
from services.auth_service import get_current_user
from sqlalchemy.orm import Session

router = APIRouter(prefix="/telegram", tags=["telegram"])

SECRET_HEADER = "x-telegram-bot-api-secret-token"  # noqa: S105 — HTTP header name, not a secret value


class WebhookUrl(BaseModel):
    url: str

    @field_validator("url")
    @classmethod
    def https_only(cls, v: str) -> str:
        v = v.strip()
        # Telegram only delivers webhooks over HTTPS on ports 443/80/88/8443.
        if not v.startswith("https://"):
            raise ValueError("webhook url must be https://")
        if len(v) > 2048:
            raise ValueError("webhook url is too long")
        return v


@router.post("/webhook")
async def telegram_webhook(request: Request, db: Session = Depends(get_db)) -> Any:
    """Receive a Telegram update. Always answers 200 once authenticated by
    secret so Telegram does not retry deliveries we already processed."""
    if not telegram_service.is_configured():
        raise HTTPException(status_code=503, detail="Telegram bot is not configured")
    # Fail closed (#2143): with neither guard configured this endpoint is an
    # unauthenticated write path into notes/goals/moods plus the billable
    # /ask LLM call — refuse rather than serve anyone who can reach the URL.
    if not telegram_service.webhook_guards_configured():
        raise HTTPException(
            status_code=503,
            detail=(
                "Telegram webhook is not secured — set TELEGRAM_WEBHOOK_SECRET or TELEGRAM_ALLOWED_USER_ID in .env"
            ),
        )
    if not telegram_service.verify_webhook_secret(request.headers.get(SECRET_HEADER)):
        raise HTTPException(status_code=401, detail="Invalid webhook secret")

    try:
        update = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")
    if not isinstance(update, dict):
        raise HTTPException(status_code=400, detail="Invalid update payload")

    result = await telegram_service.handle_update(db, update)
    return {"ok": True, **result}


@router.get("/status")
def telegram_status(user: dict = Depends(get_current_user)) -> Any:
    """Report whether the bot is configured (no secrets disclosed)."""
    return {
        "configured": telegram_service.is_configured(),
        "allowed_user_restricted": telegram_service.is_user_restricted(),
        "webhook_secret_set": bool(settings.telegram_webhook_secret),
    }


@router.put("/webhook")
async def register_webhook(
    data: WebhookUrl,
    user: dict = Depends(get_current_user),
) -> Any:
    """Register ``url`` as the Telegram webhook via ``setWebhook``.

    Sends ``TELEGRAM_WEBHOOK_SECRET`` as ``secret_token`` when configured so
    incoming updates carry it in the secret header.
    """
    try:
        return await telegram_service.set_webhook(data.url)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except httpx.HTTPStatusError as exc:
        raise HTTPException(status_code=exc.response.status_code, detail="Telegram setWebhook failed")
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Telegram API unreachable")


@router.delete("/webhook")
async def unregister_webhook(user: dict = Depends(get_current_user)) -> Any:
    """Remove the registered Telegram webhook."""
    try:
        return await telegram_service.delete_webhook()
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Telegram API unreachable")


# ── Telegram ↔ joidy user linking (#2594) ─────────────────────────────
#
# One bot serves every account: these endpoints manage the caller's link.
# The flow is two-sided — the user mints a short-lived code here, then
# claims it inside Telegram with ``/link <code>``; ``handle_update`` routes
# commands to the linked joidy user from then on.


@router.get("/link")
def get_link_status(db: Session = Depends(get_db), user_id: int = Depends(get_current_user)) -> Any:
    """Whether the caller has a Telegram account linked."""
    link = telegram_service.get_link(db, user_id)
    return {
        "linked": link is not None,
        "telegram_user_id": link.telegram_user_id if link else None,
    }


@router.post("/link")
def create_link_code(db: Session = Depends(get_db), user_id: int = Depends(get_current_user)) -> Any:
    """Mint a ``/link`` code for the caller.

    One pending code per user; minting replaces the previous unclaimed one.
    Refuses while a link is already claimed — DELETE first to re-link.
    """
    if telegram_service.get_link(db, user_id) is not None:
        raise HTTPException(status_code=409, detail="Telegram account already linked — unlink first")
    link = telegram_service.create_link_code(db, user_id)
    return {
        "code": link.link_code,
        "expires_in_seconds": telegram_service.LINK_CODE_TTL_MINUTES * 60,
    }


@router.delete("/link")
def unlink_telegram(db: Session = Depends(get_db), user_id: int = Depends(get_current_user)) -> Any:
    """Remove the caller's Telegram link."""
    if not telegram_service.delete_link(db, user_id):
        raise HTTPException(status_code=404, detail="No Telegram account linked")
    return {"linked": False}
