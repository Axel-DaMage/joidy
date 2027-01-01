"""Real vault folder rename with managed-folder config sync.

``POST /folders/rename`` moves a folder on disk and keeps every configured
managed folder pointing at it: when the renamed path is (or contains) a
managed folder — daily notes, objectives, skills, attachments, inbox or
templates — the corresponding setting is rewritten to the new location so
Settings → Vault pickers, generated writes and triage keep working without a
manual reconfiguration.

Filesystem/DB ordering mirrors ``inbox_service.set_inbox_folder`` (see its
module docstring): stored ``source_path`` values and config updates are
committed BEFORE the on-disk rename, so the vault watcher's delete+add pair
resolves harmlessly; if ``os.rename`` fails the rewrite is reverted.
"""

import logging
import os

from config import settings
from repositories import ConfigRepository
from services import inbox_service, template_service
from services.env_file import write_env

# Cross-module reuse of inbox_service's private path helpers — lifted here
# instead of duplicated so the rename keeps the exact same source_path
# canonicalization and watcher-ordering contract (#1811).
from services.inbox_service import _rewrite_stored_paths
from services.joidy_vault_writer import validate_managed_folder
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


class FolderRenameConflictError(Exception):
    """The on-disk rename failed after the DB rewrite → 409."""


# Env-backed managed folders (POST /config CONFIG_KEYS + defaults):
# short settings key → (env var, default folder name).
_ENV_MANAGED_FOLDERS: dict[str, tuple[str, str]] = {
    "daily_notes_folder": ("DAILY_NOTES_FOLDER", "Diario"),
    "vault_objectives_folder": ("VAULT_OBJECTIVES_FOLDER", "Objetivos"),
    "vault_skills_folder": ("VAULT_SKILLS_FOLDER", "Habilidades"),
    "vault_attachments_folder": ("VAULT_ATTACHMENTS_FOLDER", "attachments"),
}


def _retarget(value: str, old_rel: str, new_rel: str) -> str | None:
    """Rewrite ``value`` onto ``new_rel`` when it points at the renamed folder.

    Matches the folder itself or a descendant at a segment boundary — the
    suffix is preserved (``Objetivos/Sub`` under ``Objetivos`` →
    ``Metas/Sub``). Returns ``None`` when the value is unrelated.
    """
    if value == old_rel:
        return new_rel
    if value.startswith(old_rel + "/"):
        return new_rel + value[len(old_rel) :]
    return None


def sync_managed_folder_configs(
    db: Session,
    old_rel: str,
    new_rel: str,
    user_id: int | None = 1,
) -> tuple[list[str], dict[str, str], dict[str, str]]:
    """Repoint managed-folder settings that reference the renamed folder.

    Compares each managed key's *effective* value (persisted or default)
    against ``old_rel``; matching values are rewritten preserving any
    descendant suffix. Env-backed keys persist through ``write_env`` and
    update ``settings`` in place — the same write path POST /config uses.

    Returns ``(updated_keys, env_reverts, db_reverts)``: the revert maps hold
    each changed key's previous effective value so a failed ``os.rename`` can
    restore the exact prior behavior.
    """
    updated: list[str] = []

    # Env-backed keys are deployment-global (POST /config gates them behind
    # admin for non-bootstrap users, #2595) — only the bootstrap owner's
    # rename may retarget them; another user's tenancy-root rename must not
    # reroute managed folders for everyone.
    env_reverts: dict[str, str] = {}
    if not user_id or int(user_id) <= 1:
        env_updates: dict[str, str] = {}
        short_keys_by_env: dict[str, str] = {}
        for short_key, (env_key, default) in _ENV_MANAGED_FOLDERS.items():
            effective = validate_managed_folder(getattr(settings, short_key, None), default)
            new_value = _retarget(effective, old_rel, new_rel)
            if new_value is None:
                continue
            env_updates[env_key] = new_value
            env_reverts[env_key] = effective
            short_keys_by_env[env_key] = short_key
            updated.append(short_key)
        if env_updates:
            write_env(env_updates)
            for env_key, value in env_updates.items():
                setattr(settings, short_keys_by_env[env_key], value)

    # DB-backed per-user keys (system_config) — scoped per tenancy root via
    # each service's config-key helper (#2595).
    db_reverts: dict[str, str] = {}
    repo = ConfigRepository(db)
    db_managed = (
        (inbox_service._inbox_config_key, inbox_service.get_inbox_folder),
        (template_service._templates_config_key, template_service.get_templates_folder),
    )
    for key_fn, get_effective in db_managed:
        effective = get_effective(db, user_id)
        new_value = _retarget(effective, old_rel, new_rel)
        if new_value is None:
            continue
        config_key = key_fn(user_id)
        db_reverts[config_key] = effective
        repo.set(config_key, new_value)
        updated.append(config_key)
    return updated, env_reverts, db_reverts


def _revert_managed_folder_configs(
    db: Session,
    env_reverts: dict[str, str],
    db_reverts: dict[str, str],
) -> None:
    """Restore managed-folder settings rewritten by ``sync_managed_folder_configs``."""
    if env_reverts:
        write_env(env_reverts)
        for short_key, (env_key, _default) in _ENV_MANAGED_FOLDERS.items():
            if env_key in env_reverts:
                setattr(settings, short_key, env_reverts[env_key])
    if db_reverts:
        repo = ConfigRepository(db)
        for config_key, previous in db_reverts.items():
            repo.set(config_key, previous)


def rename_vault_folder(
    db: Session,
    *,
    vault: str,
    old_dir: str,
    new_dir: str,
    old_rel: str,
    new_rel: str,
    user_id: int | None = 1,
) -> dict:
    """Move ``old_dir`` to ``new_dir``; rewrite stored paths + managed config.

    ``vault``/``old_dir``/``new_dir`` are realpaths resolved by the caller;
    ``old_rel``/``new_rel`` their vault-relative posix forms. Both the
    ``source_path`` rewrite and the managed-folder config sync commit BEFORE
    the ``os.rename`` (watcher ordering — see module docstring); an
    ``OSError`` reverts both and raises ``FolderRenameConflictError``.
    """
    rewritten = _rewrite_stored_paths(db, vault, old_dir, old_rel, new_rel, user_id)
    env_reverts: dict[str, str] = {}
    db_reverts: dict[str, str] = {}
    try:
        config_keys, env_reverts, db_reverts = sync_managed_folder_configs(db, old_rel, new_rel, user_id)
        db.commit()
    except Exception:
        # The source_path rewrite rolls back with the session; .env updates
        # already persisted need an explicit restore so settings don't point
        # at a folder the rename never created.
        db.rollback()
        try:
            _revert_managed_folder_configs(db, env_reverts, db_reverts)
            db.commit()
        except Exception:
            logger.exception("Failed to revert managed-folder config after aborted rename")
        raise
    try:
        parent = os.path.dirname(new_dir)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        os.rename(old_dir, new_dir)
    except OSError as exc:
        logger.exception("Failed to rename vault folder %s → %s", old_dir, new_dir)
        # Compensate: point the stored paths and managed settings back.
        try:
            _rewrite_stored_paths(db, vault, new_dir, new_rel, old_rel, user_id)
            _revert_managed_folder_configs(db, env_reverts, db_reverts)
            db.commit()
        except Exception:
            logger.exception("Failed to revert folder rename side-effects after rename failure")
        raise FolderRenameConflictError("Could not rename the folder on disk") from exc
    return {"paths_rewritten": rewritten, "config_keys_updated": config_keys}
