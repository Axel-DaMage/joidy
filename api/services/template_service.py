"""Note templates: configurable vault folder + confined listing (#2530).

The templates folder is configured through the ``vault_templates_folder``
``system_config`` key (via ``ConfigRepository`` — the same DB-backed store the
managed inbox folder uses, #1811), editable from Settings → Vault through
``POST /config`` and applying immediately without a container restart.

Unlike the managed inbox, the templates folder is a *read-only* surface:
Joidy never creates, renames, or deletes template files — users manage them in
their editor of choice. Changing the setting therefore only re-points the listing; no
rename/adopt matrix applies.

Every filesystem access goes through the same confinement boundary the
folders router and inbox service use (``resolve_confined_source_path`` +
``open_confined_vault_file``): no traversal, no hidden/internal segments, no
symlink escapes, markdown only.
"""

import logging
import os
from typing import Any

from repositories import ConfigRepository, scoped_config_key
from services.joidy_vault_writer import validate_managed_folder
from services.vault_paths import (
    get_effective_vault_path,
    open_confined_vault_file,
    resolve_confined_source_path,
)
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# ``system_config`` key for the templates folder (#2530). Lives in the DB
# (not .env) so it applies immediately without container recreation.
TEMPLATES_FOLDER_CONFIG_KEY = "vault_templates_folder"
DEFAULT_TEMPLATES_FOLDER = "Templates"

# Listing caps: templates are small text files — bounding the count and the
# per-file read keeps a pathological vault (or a planted huge file) from
# turning GET /vault/templates into an unbounded response.
MAX_TEMPLATES = 200
MAX_TEMPLATE_CHARS = 64 * 1024


class TemplatesValidationError(ValueError):
    """Bad client input for the templates folder setting → 400."""


def _templates_config_key(user_id: int | None) -> str:
    """Per-user ``system_config`` key for the templates folder (#2595)."""
    return scoped_config_key(TEMPLATES_FOLDER_CONFIG_KEY, user_id)


def _vault_root(user_id: int | None = 1) -> str | None:
    """Real vault root for ``user_id`` when configured AND exists on disk."""
    vault = get_effective_vault_path(user_id)
    if not vault:
        return None
    real = os.path.realpath(vault)
    return real if os.path.isdir(real) else None


def get_templates_folder(db: Session, user_id: int | None = 1) -> str:
    """Configured templates folder (vault-relative), defaulting to ``Templates``.

    A corrupted stored value can never reach the filesystem: it is
    re-validated on read and falls back to the default — loudly, via
    ``validate_managed_folder``'s warning log (#2481). Per-user key (#2595).
    """
    raw = ConfigRepository(db).get(_templates_config_key(user_id))
    return validate_managed_folder(raw, DEFAULT_TEMPLATES_FOLDER)


def set_templates_folder(db: Session, raw_name: str, user_id: int | None = 1) -> dict[str, Any]:
    """Apply a new ``vault_templates_folder`` value (read-only folder).

    Empty resets to the default; an invalid name is rejected with
    ``TemplatesValidationError`` — the same strict check POST /config applies
    to the env-backed managed folders. The folder is never created or moved:
    the listing simply reads whatever exists at the configured path.
    """
    clean = (raw_name or "").strip() or DEFAULT_TEMPLATES_FOLDER
    if validate_managed_folder(clean, DEFAULT_TEMPLATES_FOLDER) != clean:
        raise TemplatesValidationError(
            "Invalid value for 'vault_templates_folder': folder must be a safe vault-relative path"
        )

    repo = ConfigRepository(db)
    old_rel = get_templates_folder(db, user_id)
    if clean == old_rel:
        return {"action": "unchanged", "folder": clean}

    repo.set(_templates_config_key(user_id), clean)
    db.commit()
    return {"action": "saved", "folder": clean, "previous": old_rel}


def _read_template(resolved: str, user_id: int | None = 1) -> str | None:
    """Confined read of one template file, capped at MAX_TEMPLATE_CHARS."""
    try:
        with open_confined_vault_file(resolved, "r", user_id=user_id) as f:
            return f.read(MAX_TEMPLATE_CHARS + 1)[:MAX_TEMPLATE_CHARS]
    except OSError:
        logger.warning("Skipping unreadable template file: %s", resolved)
        return None


def list_templates(db: Session, user_id: int | None = 1) -> dict[str, Any]:
    """List ``.md`` templates inside the configured folder.

    Returns ``{"folder": <effective folder>, "templates": [{name, content}]}``
    — an empty list (never an error) when no vault is configured, the folder
    fails confinement, or it does not exist. Direct children only; hidden
    files and entries whose realpath escapes the folder (planted symlinks)
    are skipped exactly like the inbox listing's source 3.
    """
    folder = get_templates_folder(db, user_id)
    templates: list[dict[str, str]] = []

    vault = _vault_root(user_id)
    folder_dir = (
        resolve_confined_source_path(os.path.join(vault, folder), require_markdown=False, user_id=user_id)
        if vault is not None
        else None
    )
    if folder_dir is None or not os.path.isdir(folder_dir):
        return {"folder": folder, "templates": templates}

    try:
        entries = sorted(os.listdir(folder_dir))
    except OSError:
        logger.warning("Could not list templates folder: %s", folder_dir)
        return {"folder": folder, "templates": templates}

    for filename in entries:
        if len(templates) >= MAX_TEMPLATES:
            break
        if filename.startswith(".") or not filename.lower().endswith(".md"):
            continue
        resolved = os.path.realpath(os.path.join(folder_dir, filename))
        try:
            if os.path.commonpath((folder_dir, resolved)) != folder_dir:
                continue
        except (OSError, ValueError):
            continue
        if not os.path.isfile(resolved):
            continue
        content = _read_template(resolved, user_id)
        if content is None:
            continue
        templates.append({"name": os.path.splitext(filename)[0], "content": content})

    return {"folder": folder, "templates": templates}
