# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Per-user key/value namespacing inside ``system_config`` (#2594).

Client-facing ``/user-settings/{key}`` payloads — and the internal
``user_settings:*`` writers (goal review state, ritual startup lock,
shortlist manual limit, pomodoro prefs) — persist JSON blobs in the shared
``system_config`` table. Multi-user installs namespace them as
``user_settings:{user_id}:{key}`` so one account's settings never collide
with, or leak into, another's.

Deployment-global values intentionally stay outside this namespace —
``vault_inbox_folder``, ``vault_templates_folder``, ``public_url``,
``integration_health``, ``event_retention:*``, ``daily_ritual`` and the
gamification ``xp_*``/``plant_stage_*`` config keys are single-instance
settings, not per-user data (vault layout belongs to #2595, streak/gamification
tenancy to #2593).
"""

from repositories import ConfigRepository
from sqlalchemy.orm import Session

USER_SETTINGS_PREFIX = "user_settings:"


def storage_key(user_id: int, key: str) -> str:
    """The ``system_config`` row name for ``key`` belonging to ``user_id``."""
    return f"{USER_SETTINGS_PREFIX}{user_id}:{key}"


def get(db: Session, user_id: int, key: str) -> str | None:
    """Read a per-user blob.

    Looks up the namespaced key first; for the bootstrap user it falls back
    to the legacy single-tenant ``user_settings:{key}`` row so blobs written
    before #2594 (or by not-yet-migrated writers) still resolve. Other users
    never read the legacy row — it belongs to user 1.
    """
    repo = ConfigRepository(db)
    raw = repo.get(storage_key(user_id, key))
    if raw is None and user_id == 1:
        raw = repo.get(f"{USER_SETTINGS_PREFIX}{key}")
    return raw


def set(db: Session, user_id: int, key: str, value: str) -> None:
    """Persist a per-user blob under the namespaced key."""
    ConfigRepository(db).set(storage_key(user_id, key), value)


def legacy_key(storage_key_value: str) -> str:
    """Strip the ``user_settings:`` prefix off a legacy full storage key.

    Internal constants like ``STARTUP_LOCK_STORAGE_KEY`` keep the historical
    ``user_settings:<name>`` shape; readers pass ``legacy_key(...)`` so the
    same constant serves both namespaces.
    """
    if storage_key_value.startswith(USER_SETTINGS_PREFIX):
        return storage_key_value[len(USER_SETTINGS_PREFIX) :]
    return storage_key_value
