"""User-locale resolution for backend-generated text (#2571).

The frontend stores the UI locale in the synced user-settings blob —
``PUT /user-settings/ui-preferences`` persists ``appearance.locale`` as a
full BCP-47 tag (e.g. ``es-CL``) via ``ConfigRepository`` (#2568). Backend
surfaces that emit user-facing text — AI prompts, Telegram replies,
generated vault files — resolve that same pref here instead of staying
hardcoded. A single-user deployment has one settings blob, so the lookup
is deliberately not user-scoped.
"""

import json
import logging
from typing import Any

from repositories import ConfigRepository
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# Mirrors the ``code`` values in ``frontend/src/locales/registry.ts``
# (LOCALE_REGISTRY) — keep in sync when a new catalog lands there.
SUPPORTED_LOCALES: tuple[str, ...] = ("es", "en")
DEFAULT_LOCALE = "es"

# Storage key the frontend ``REMOTE_SETTINGS_KEY`` writes through
# ``PUT /user-settings/{key}`` (prefixed at rest by ``user_settings:``).
_UI_PREFERENCES_STORAGE_KEY = "user_settings:ui-preferences"


def normalize_locale(tag: str | None) -> str:
    """Map a BCP-47 tag to a supported base subtag.

    Right-to-left subtag truncation — the same rule ``resolveLocale()``
    applies on the frontend: ``es-CL`` → ``es``, ``en-US`` → ``en``, and an
    unsupported or empty tag falls back to ``DEFAULT_LOCALE``.
    """
    candidate = (tag or "").strip().lower()
    while candidate:
        if candidate in SUPPORTED_LOCALES:
            return candidate
        candidate, _, _ = candidate.rpartition("-")
    return DEFAULT_LOCALE


def get_user_locale(db: Session) -> str:
    """Resolve the user's UI locale from the synced settings blob.

    Reads ``user_settings:ui-preferences`` → ``appearance.locale`` and
    normalizes it; any missing or malformed value falls back to
    ``DEFAULT_LOCALE`` so callers never branch on ``None``.
    """
    raw = ConfigRepository(db).get(_UI_PREFERENCES_STORAGE_KEY)
    if raw:
        try:
            value: Any = json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("Corrupt %s blob — falling back to %r", _UI_PREFERENCES_STORAGE_KEY, DEFAULT_LOCALE)
            value = None
        if isinstance(value, dict):
            appearance = value.get("appearance")
            if isinstance(appearance, dict):
                locale = appearance.get("locale")
                if isinstance(locale, str) and locale:
                    return normalize_locale(locale)
    return DEFAULT_LOCALE


def tr(locale: str | None, messages: dict[str, str]) -> str:
    """Pick ``messages[locale]`` with default-locale fallback.

    Small lookup helper for per-surface string catalogs (Telegram replies,
    generated vault text, AI fallback messages): ``{"es": ..., "en": ...}``
    keyed by the same base subtags as ``SUPPORTED_LOCALES``.
    """
    return messages.get(normalize_locale(locale)) or messages[DEFAULT_LOCALE]
