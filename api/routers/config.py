import ipaddress
import logging
import os
import secrets
from typing import Any

from config import settings
from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Request
from models.user import User, UserRole
from pydantic import BaseModel
from services import collab_service, inbox_service, learn_vault_service, template_service
from services.auth_service import get_current_user, hash_password
from services.env_file import (  # noqa: F401  (ENV_FILE re-exported)
    ENV_FILE,
    is_placeholder_env_value,
    read_env,
    validate_env_value,
    write_env,
)
from services.inbox_service import InboxConflictError, InboxValidationError
from services.joidy_vault_writer import (
    DAILY_NOTE_DATE_FORMATS,
    get_daily_dir,
    get_objectives_dir,
    get_skills_dir,
    validate_managed_folder,
)
from services.template_service import TemplatesValidationError
from services.vault_paths import user_vault_subdir
from services.vault_provision import provision_vault
from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/config", tags=["config"])

CONFIG_KEYS = {
    "gemini_api_key": "GEMINI_API_KEY",
    "vault_path": "JOIDY_VAULT_PATH",
    "daily_notes_folder": "DAILY_NOTES_FOLDER",
    "daily_notes_date_format": "DAILY_NOTES_DATE_FORMAT",
    "vault_objectives_folder": "VAULT_OBJECTIVES_FOLDER",
    "vault_skills_folder": "VAULT_SKILLS_FOLDER",
    "vault_attachments_folder": "VAULT_ATTACHMENTS_FOLDER",
    "github_token": "GITHUB_TOKEN",
    "github_username": "GITHUB_USERNAME",
    "github_client_id": "GITHUB_CLIENT_ID",
    "github_client_secret": "GITHUB_CLIENT_SECRET",
    "github_webhook_secret": "GITHUB_WEBHOOK_SECRET",
    "google_client_id": "GOOGLE_CLIENT_ID",
    "google_client_secret": "GOOGLE_CLIENT_SECRET",
    "google_redirect_uri": "GOOGLE_REDIRECT_URI",
    "google_gmail_pubsub_topic": "GOOGLE_GMAIL_PUBSUB_TOPIC",
    "openai_api_key": "OPENAI_API_KEY",
    "openai_base_url": "OPENAI_BASE_URL",
    "llm_model": "LLM_MODEL",
    "embedding_model": "EMBEDDING_MODEL",
    "telegram_bot_token": "TELEGRAM_BOT_TOKEN",
    "telegram_allowed_user_id": "TELEGRAM_ALLOWED_USER_ID",
    "telegram_webhook_secret": "TELEGRAM_WEBHOOK_SECRET",
    "secret_key": "SECRET_KEY",
    "app_env": "APP_ENV",
    "ai_service_enabled": "AI_SERVICE_ENABLED",
    "ritual_day_cutoff_hour": "RITUAL_DAY_CUTOFF_HOUR",
    "git_sync_enabled": "GIT_SYNC_ENABLED",
    "git_sync_commit_interval": "GIT_SYNC_COMMIT_INTERVAL",
    "git_sync_push_interval": "GIT_SYNC_PUSH_INTERVAL",
    "git_sync_merge_strategy": "GIT_SYNC_MERGE_STRATEGY",
}

# Deprecated config keys kept working during the transition (#2492): GET
# mirrors the canonical value onto them, POST accepts them and writes the
# canonical env var. The canonical key wins when both are sent.
DEPRECATED_CONFIG_KEY_ALIASES = {
    "obsidian_vault_path": "vault_path",
}

# Deprecated env vars still honored as read fallbacks when the canonical
# key is absent from .env (existing installs, #2492).
DEPRECATED_ENV_FALLBACKS = {
    "JOIDY_VAULT_PATH": "OBSIDIAN_VAULT_PATH",
}

# Keys where an empty string is a deliberate "clear" request (e.g. the GitHub
# disconnect flow sends ``github_token: ""`` to wipe the stored token). For
# every other key an empty value means "not provided": writing it into .env
# would silently clobber a working config with "" (#1304). Secret fields are
# never returned by GET /config, so clients can't distinguish "clear" from
# "field left blank" for them — they must stay non-clearable.
# ``vault_inbox_folder`` is not an .env key — it lives in ``system_config``
# (#1811); "" resets it to the default managed inbox folder.
# ``public_url`` is also DB-backed (``system_config``, #771); "" un-configures
# the public base URL used for share links and guest collab WebSockets.
# ``vault_templates_folder`` is DB-backed too (#2530); "" resets it to the
# default templates folder.
# ``vault_learn_folder`` is DB-backed as well (#2717); "" resets it to
# ``Aprendizaje``.
CLEARABLE_KEYS = {
    "github_token",
    "github_username",
    "daily_notes_folder",
    "vault_inbox_folder",
    "vault_templates_folder",
    "vault_learn_folder",
    "public_url",
    # Public (non-secret) value, so "" is an unambiguous "clear the topic"
    # request — the Gmail push-watch settings row uses it to un-configure
    # Pub/Sub without editing .env (#1897).
    "google_gmail_pubsub_topic",
}

PUBLIC_KEYS = {
    "gemini_api_key": False,
    "vault_path": True,
    "daily_notes_folder": True,
    "daily_notes_date_format": True,
    "vault_objectives_folder": True,
    "vault_skills_folder": True,
    "vault_attachments_folder": True,
    "github_token": False,
    "github_username": True,
    "github_client_id": False,
    "github_client_secret": False,
    "github_webhook_secret": False,
    "google_client_id": False,
    "google_client_secret": False,
    "google_redirect_uri": True,
    # A Pub/Sub resource name (projects/<p>/topics/<t>) is not a credential —
    # returning it lets the settings panel prefill the topic input.
    "google_gmail_pubsub_topic": True,
    "openai_api_key": False,
    "openai_base_url": True,
    "llm_model": True,
    "embedding_model": True,
    "telegram_bot_token": False,
    "telegram_allowed_user_id": False,
    "telegram_webhook_secret": False,
    "secret_key": False,
    "app_env": True,
    "ai_service_enabled": True,
    "ritual_day_cutoff_hour": True,
    "git_sync_enabled": True,
    "git_sync_commit_interval": True,
    "git_sync_push_interval": True,
    "git_sync_merge_strategy": True,
}


# DB-backed keys any authenticated user may write (#2595): they scope to the
# caller's own tenancy root via ``scoped_config_key``. Everything else —
# ``.env`` keys (vault path, managed folder names, git sync, secrets) and the
# deployment-wide ``public_url`` — is global and admin-only for non-bootstrap
# users.
_PER_USER_CONFIG_KEYS = {"vault_inbox_folder", "vault_templates_folder", "vault_learn_folder"}


def _require_global_config_rights(db: Session, user_id: int | None, keys: list[str]) -> None:
    """Fail a global config write for a non-admin non-bootstrap user (#2595).

    Per-user vault preferences are always allowed; env-backed and
    deployment-wide keys need an ``admin`` role. The bootstrap owner
    (``user_id == 1``) is the deployment owner — never gated.
    """
    if not user_id or int(user_id) <= 1:
        return
    if set(keys) <= _PER_USER_CONFIG_KEYS:
        return
    user = db.get(User, user_id)
    if user is None or user.role != UserRole.ADMIN:
        raise HTTPException(status_code=403, detail="Requires an admin account")


def _configured(value: str | None) -> bool:
    """True when a value is present and not a shipped placeholder.

    Placeholder values count as "not configured" — otherwise a manual
    ``cp .env.example .env`` would trip the setup-completed guard forever.
    The shared denylist lives in ``services.env_file`` (#1393) and is the same
    one the auth layer enforces at use time.
    """
    return not is_placeholder_env_value(value)


class ConfigResponse(BaseModel):
    gemini_api_key: str | None = None
    vault_path: str | None = None
    # Deprecated mirror of vault_path — returned during the transition (#2492).
    obsidian_vault_path: str | None = None
    daily_notes_folder: str | None = None
    daily_notes_date_format: str | None = None
    vault_objectives_folder: str | None = None
    vault_skills_folder: str | None = None
    vault_attachments_folder: str | None = None
    github_username: str | None = None
    github_token: str | None = None
    github_client_id: str | None = None
    github_client_secret: str | None = None
    google_client_id: str | None = None
    google_client_secret: str | None = None
    google_redirect_uri: str | None = None
    google_gmail_pubsub_topic: str | None = None
    openai_base_url: str | None = None
    llm_model: str | None = None
    embedding_model: str | None = None
    app_env: str | None = None
    ritual_day_cutoff_hour: str | None = None
    vault_inbox_folder: str | None = None
    vault_templates_folder: str | None = None
    vault_learn_folder: str | None = None
    public_url: str | None = None
    git_sync_enabled: str | None = None
    git_sync_commit_interval: str | None = None
    git_sync_push_interval: str | None = None
    git_sync_merge_strategy: str | None = None
    configured_keys: list[str]


class ConfigUpdate(BaseModel):
    gemini_api_key: str | None = None
    vault_path: str | None = None
    # Deprecated alias accepted during the transition — writes go to
    # vault_path / JOIDY_VAULT_PATH (#2492).
    obsidian_vault_path: str | None = None
    daily_notes_folder: str | None = None
    daily_notes_date_format: str | None = None
    vault_objectives_folder: str | None = None
    vault_skills_folder: str | None = None
    vault_attachments_folder: str | None = None
    vault_inbox_folder: str | None = None
    vault_templates_folder: str | None = None
    vault_learn_folder: str | None = None
    public_url: str | None = None
    github_token: str | None = None
    github_username: str | None = None
    github_client_id: str | None = None
    github_client_secret: str | None = None
    github_webhook_secret: str | None = None
    google_client_id: str | None = None
    google_client_secret: str | None = None
    google_redirect_uri: str | None = None
    google_gmail_pubsub_topic: str | None = None
    openai_api_key: str | None = None
    openai_base_url: str | None = None
    llm_model: str | None = None
    embedding_model: str | None = None
    telegram_bot_token: str | None = None
    telegram_allowed_user_id: str | None = None
    telegram_webhook_secret: str | None = None
    secret_key: str | None = None
    ritual_day_cutoff_hour: str | None = None
    git_sync_enabled: str | None = None
    git_sync_commit_interval: str | None = None
    git_sync_push_interval: str | None = None
    git_sync_merge_strategy: str | None = None


@router.get("", response_model=ConfigResponse, dependencies=[Depends(get_current_user)])
def get_config(db: Session = Depends(get_db), user_id: int = Depends(get_current_user)) -> Any:
    env_vars = read_env()
    configured = []
    response_data = {}

    for short_key, env_key in CONFIG_KEYS.items():
        value = env_vars.get(env_key, "")
        if not value:
            # Deprecated env var fallback: an existing .env that only carries
            # the old name still reports its value under the canonical key.
            legacy_env = DEPRECATED_ENV_FALLBACKS.get(env_key)
            if legacy_env:
                value = env_vars.get(legacy_env, "")
        is_public = PUBLIC_KEYS.get(short_key, False)

        if _configured(value):
            configured.append(short_key)

        if is_public:
            response_data[short_key] = value if value else None
        else:
            response_data[short_key] = None

    # Per-user vault root (#2595): non-bootstrap users see their own tenancy
    # root — ``{host_vault}/.users/{id}`` — so client-side source_path
    # construction lands inside their subtree and ``normalize_source_path``
    # maps it back under the right confinement boundary.
    subdir = user_vault_subdir(user_id)
    if subdir and response_data.get("vault_path"):
        response_data["vault_path"] = f"{str(response_data['vault_path']).rstrip('/')}/{subdir}"

    # Managed vault inbox folder (#1811): DB-backed setting — the effective
    # value is always present (default "0 - Inbox"); it only counts as
    # "configured" when the user stored a custom name.
    from repositories import ConfigRepository

    stored_inbox = ConfigRepository(db).get(inbox_service._inbox_config_key(user_id))
    response_data["vault_inbox_folder"] = inbox_service.get_inbox_folder(db, user_id)
    if stored_inbox is not None and stored_inbox.strip():
        configured.append("vault_inbox_folder")

    # Templates folder (#2530): DB-backed like the inbox folder — effective
    # value always present (default "Templates"); "configured" only when the
    # user stored a custom name.
    stored_templates = ConfigRepository(db).get(template_service._templates_config_key(user_id))
    response_data["vault_templates_folder"] = template_service.get_templates_folder(db, user_id)
    if stored_templates is not None and stored_templates.strip():
        configured.append("vault_templates_folder")

    # Learning-notes folder (#2717): DB-backed like the templates folder —
    # effective value always present (default "Aprendizaje"); "configured"
    # only when the user stored a custom name.
    stored_learn = ConfigRepository(db).get(learn_vault_service._learn_config_key(user_id))
    response_data["vault_learn_folder"] = learn_vault_service.get_learn_folder(db, user_id)
    if stored_learn is not None and stored_learn.strip():
        configured.append("vault_learn_folder")

    # Public base URL (#771): DB-backed setting used to build absolute share
    # links and the guest collab WebSocket URL. Absent by default — share
    # links then fall back to the browser's own origin.
    response_data["public_url"] = collab_service.get_public_url(db)
    if response_data["public_url"]:
        configured.append("public_url")

    # Deprecated aliases mirror their canonical key during the transition
    # (#2492): old clients keep reading the value they look for.
    for alias, canonical in DEPRECATED_CONFIG_KEY_ALIASES.items():
        response_data[alias] = response_data.get(canonical)
        if canonical in configured:
            configured.append(alias)

    return ConfigResponse(**response_data, configured_keys=configured)


@router.post("", dependencies=[Depends(get_current_user)])
def update_config(update: ConfigUpdate, db: Session = Depends(get_db), user_id: int = Depends(get_current_user)) -> Any:
    env_vars = read_env()

    update_data = update.model_dump(exclude_none=True)

    # Empty values mean "not provided" for non-clearable keys — strip them so
    # an empty string can never clobber a working .env entry or an in-memory
    # setting (pydantic reads "" as set). Only CLEARABLE_KEYS accept "" as a
    # deliberate clear (#1304).
    update_data = {k: v for k, v in update_data.items() if k in CLEARABLE_KEYS or (v or "").strip()}

    # Tenancy boundary (#2595): non-admin users may only write the per-user
    # system_config keys — the .env vault path / managed folder names / git
    # sync / secrets and ``public_url`` are deployment-global.
    _require_global_config_rights(db, user_id, list(update_data.keys()))

    # Deprecated config keys fold onto their canonical key (#2492): the
    # canonical key wins when both are provided; the write below persists
    # the canonical env var either way.
    for alias, canonical in DEPRECATED_CONFIG_KEY_ALIASES.items():
        if alias in update_data:
            alias_value = update_data.pop(alias)
            update_data.setdefault(canonical, alias_value)

    # Validate git_sync_* settings before any side-effecting updates (such as
    # vault_inbox_folder rename) so invalid values fail the whole request cleanly.
    truthy_bools = {"1", "true", "yes", "on", "t", "y"}
    falsy_bools = {"0", "false", "no", "off", "f", "n"}
    for interval_key in ("git_sync_commit_interval", "git_sync_push_interval"):
        if interval_key in update_data:
            stripped = update_data[interval_key].strip()
            if not (stripped.isascii() and stripped.isdigit()) or int(stripped) < 1:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid value for '{interval_key}': must be a positive integer",
                )
            update_data[interval_key] = str(int(stripped))
    if "git_sync_enabled" in update_data:
        normalized = update_data["git_sync_enabled"].strip().strip("'\"").lower()
        if normalized in truthy_bools:
            update_data["git_sync_enabled"] = "true"
        elif normalized in falsy_bools:
            update_data["git_sync_enabled"] = "false"
        else:
            raise HTTPException(
                status_code=400,
                detail="Invalid value for 'git_sync_enabled': must be a boolean ('true' or 'false')",
            )
    # Daily-note date format (#2482): preset enum only — raw strftime input
    # is never honored (joidy_vault_writer maps the preset to fixed patterns).
    if "daily_notes_date_format" in update_data:
        fmt = update_data["daily_notes_date_format"].strip()
        if fmt not in DAILY_NOTE_DATE_FORMATS:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Invalid value for 'daily_notes_date_format': must be one of {', '.join(DAILY_NOTE_DATE_FORMATS)}"
                ),
            )
        update_data["daily_notes_date_format"] = fmt

    if "git_sync_merge_strategy" in update_data:
        normalized = update_data["git_sync_merge_strategy"].strip().strip("'\"").lower()
        if normalized not in ("merge", "rebase"):
            raise HTTPException(
                status_code=400,
                detail="Invalid value for 'git_sync_merge_strategy': must be 'merge' or 'rebase'",
            )
        update_data["git_sync_merge_strategy"] = normalized

    # Managed vault inbox folder (#1811): DB-backed (system_config), not .env.
    # Apply — incl. the disk rename/adopt/create matrix — BEFORE touching
    # .env so a rejected name fails the whole request cleanly.
    inbox_folder_result: dict | None = None
    if "vault_inbox_folder" in update_data:
        raw_inbox = update_data.pop("vault_inbox_folder")
        try:
            inbox_folder_result = inbox_service.set_inbox_folder(db, raw_inbox, user_id)
        except InboxValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except InboxConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    # Vault templates folder (#2530): DB-backed like vault_inbox_folder, but
    # read-only — setting it never creates/renames vault folders.
    templates_folder_result: dict | None = None
    if "vault_templates_folder" in update_data:
        raw_templates = update_data.pop("vault_templates_folder")
        try:
            templates_folder_result = template_service.set_templates_folder(db, raw_templates, user_id)
        except TemplatesValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Learning-notes folder (#2717): DB-backed like vault_templates_folder.
    # Notes re-derive (and physically move to) their location on the next
    # sync, so a rename never requires the user to move files by hand.
    learn_folder_result: dict | None = None
    if "vault_learn_folder" in update_data:
        raw_learn = update_data.pop("vault_learn_folder")
        try:
            learn_folder_result = learn_vault_service.set_learn_folder(db, raw_learn, user_id)
        except learn_vault_service.LearnFolderValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Public base URL for share links / guest collab (#771): DB-backed like
    # vault_inbox_folder — changing it must not require a container restart.
    if "public_url" in update_data:
        raw_public_url = update_data.pop("public_url")
        try:
            collab_service.set_public_url(db, raw_public_url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Detect vault path change — Docker bind mounts are immutable, so changing
    # JOIDY_VAULT_PATH requires recreating the worker/api containers for the
    # new path to take effect (#784). The deprecated OBSIDIAN_VAULT_PATH
    # counts as the current value on installs that never migrated (#2492).
    old_vault = env_vars.get("JOIDY_VAULT_PATH") or env_vars.get("OBSIDIAN_VAULT_PATH", "")
    new_vault = update_data.get("vault_path", "")
    vault_changed = bool(new_vault) and new_vault != old_vault

    # Restart-notice baselines: the AI and vault-git-sync settings are
    # consumed by the ai-service / worker processes (not the API), so a
    # change flags requires_restart for the panel (#42 pattern). Snapshot the
    # pre-save .env values BEFORE the persistence loop mutates env_vars —
    # the settings panel posts its whole config object on every save, so
    # key presence alone used to flag a restart on every save (false
    # positive); only an actual value change may trigger the notice.
    ai_keys = {"openai_api_key", "openai_base_url", "llm_model", "embedding_model", "gemini_api_key"}
    git_sync_keys = {
        "git_sync_enabled",
        "git_sync_commit_interval",
        "git_sync_push_interval",
        "git_sync_merge_strategy",
    }
    old_restart_values = {
        short_key: env_vars.get(env_key, "")
        for short_key, env_key in CONFIG_KEYS.items()
        if short_key in ai_keys | git_sync_keys
    }

    managed_folder_defaults = {
        "daily_notes_folder": "Diario",
        "vault_objectives_folder": "Objetivos",
        "vault_skills_folder": "Habilidades",
        "vault_attachments_folder": "attachments",
    }
    # Only the keys actually being changed go to write_env (#2142): it
    # re-reads the file under an exclusive lock and preserves every line it
    # was not asked to touch, so two concurrent writers updating disjoint
    # keys both land — passing the whole read_env() snapshot would rewrite
    # sibling updates with stale values.
    persisted_updates: dict[str, str] = {}
    for short_key, env_key in CONFIG_KEYS.items():
        if short_key in update_data:
            value = update_data[short_key]
            if value is not None:
                if short_key in managed_folder_defaults and value.strip():
                    default = managed_folder_defaults[short_key]
                    if validate_managed_folder(value, default) != value.strip():
                        raise HTTPException(
                            status_code=400,
                            detail=f"Invalid value for '{short_key}': folder must be a safe vault-relative path",
                        )
                try:
                    env_vars[env_key] = validate_env_value(env_key, value)
                except ValueError as exc:
                    logger.warning("Invalid config value rejected for '%s'", short_key)
                    raise HTTPException(status_code=400, detail=f"Invalid value for '{short_key}'") from exc
                # Keep the in-memory update below in sync with the persisted
                # (possibly normalized) value.
                update_data[short_key] = env_vars[env_key]
                persisted_updates[env_key] = env_vars[env_key]

    try:
        if persisted_updates:
            write_env(persisted_updates)
    except ValueError as exc:
        # A key already on disk can fail the universal safety check (#1312) —
        # fail closed rather than round-trip a poisoned value.
        logger.exception("Refusing to persist .env due to invalid value")
        raise HTTPException(status_code=400, detail="Refusing to persist configuration: invalid value") from exc

    # Update in-memory settings so services see the new values immediately
    for short_key, value in update_data.items():
        if value is not None and hasattr(settings, short_key):
            setattr(settings, short_key, value)

    # Vault path changed → make sure the managed inbox folder exists in the
    # new vault too (best-effort — a not-yet-mounted path simply no-ops; the
    # startup pass retries once the stack is recreated, #784).
    if vault_changed:
        inbox_service.ensure_inbox_folder(db, user_id)

    # Eagerly materialize the configured managed folders (#1819): before this
    # they appeared only on first lazy write, so a folder renamed via
    # Settings/onboarding was invisible in the vault until a goal/daily file
    # was generated. The getters are idempotent (mkdir exist_ok), confined to
    # the vault, validate the stored name, and no-op when no vault is
    # reachable. On-disk rename/adopt of a previous folder is deliberately
    # out of scope — only the inbox owns that matrix (#1811).
    if vault_changed or (managed_folder_defaults.keys() & update_data.keys()):
        get_daily_dir(user_id)
        get_objectives_dir(user_id)
        get_skills_dir(user_id)

    result: dict = {"status": "ok", "message": "Configuration updated."}
    if inbox_folder_result is not None:
        result["vault_inbox_folder"] = inbox_folder_result
    if templates_folder_result is not None:
        result["vault_templates_folder"] = templates_folder_result
    if learn_folder_result is not None:
        result["vault_learn_folder"] = learn_folder_result
    if vault_changed:
        result["requires_restart"] = True
        result["restart_reason"] = (
            "Vault path changed. Docker bind mounts are immutable — "
            "recreate the stack for the new path to take effect: "
            "docker compose up -d --force-recreate worker api"
        )

    # AI provider / git-sync settings are consumed by the ai-service and
    # worker processes (not the API): flag a restart so the panel can prompt
    # the user (#42 pattern) — but only when a submitted value actually
    # differs from the pre-save .env value captured above.
    def _restart_value_changed(keys: set[str]) -> bool:
        return any(
            key in update_data and str(update_data[key]).strip() != str(old_restart_values.get(key, "")).strip()
            for key in keys
        )

    if _restart_value_changed(ai_keys):
        result["requires_restart"] = True
        result["restart_reason"] = (
            "Cambios en la IA: reinicia el servicio de IA para aplicarlos "
            "(docker compose restart ai-service o el botón de Servicios)."
        )
    if _restart_value_changed(git_sync_keys):
        result["requires_restart"] = True
        git_sync_notice = (
            "Vault Git Sync settings updated: restart the worker service to apply them (docker compose restart worker)."
        )
        existing_reason = result.get("restart_reason")
        result["restart_reason"] = f"{existing_reason} {git_sync_notice}" if existing_reason else git_sync_notice
    return result


# DB-backed keys (``system_config``, not .env) accepted by POST /config.
# Listed by GET /config/keys so `joidy config set` accepts them (#1825).
SYSTEM_CONFIG_KEYS = (
    "vault_inbox_folder",
    "vault_templates_folder",
    "vault_learn_folder",
    "public_url",
)


@router.get("/keys", dependencies=[Depends(get_current_user)])
def get_available_keys() -> Any:
    keys = [
        {
            "key": short_key,
            "env_key": env_key,
            "public": PUBLIC_KEYS.get(short_key, False),
            "description": get_key_description(short_key),
        }
        for short_key, env_key in CONFIG_KEYS.items()
    ]
    keys.extend(
        {
            "key": key,
            "env_key": None,
            "public": True,
            "description": get_key_description(key),
        }
        for key in SYSTEM_CONFIG_KEYS
    )
    keys.extend(
        {
            "key": alias,
            "env_key": None,
            "public": PUBLIC_KEYS.get(canonical, False),
            "description": get_key_description(alias),
            "deprecated": True,
            "alias_of": canonical,
        }
        for alias, canonical in DEPRECATED_CONFIG_KEY_ALIASES.items()
    )
    return {"keys": keys}


def get_key_description(key: str) -> str:
    descriptions = {
        "gemini_api_key": "API key for Google Gemini AI",
        "vault_path": "Path to your vault (supports ~ for home-relative, expanded by `joidy up`)",
        "obsidian_vault_path": "Deprecated alias for vault_path — writes go to JOIDY_VAULT_PATH",
        "daily_notes_folder": "Relative folder inside your vault for daily notes",
        "daily_notes_date_format": "Date format preset for daily-note filenames and titles",
        "vault_objectives_folder": "Relative folder inside your vault for managed goal files",
        "vault_skills_folder": "Relative folder inside your vault for the generated skills overview",
        "vault_attachments_folder": "Relative folder inside your vault for note attachments (images/files, #2495)",
        "vault_inbox_folder": "Relative folder inside your vault for unified inbox captures",
        "vault_templates_folder": "Relative folder inside your vault for note templates",
        "vault_learn_folder": "Relative folder inside your vault for managed learning-path notes",
        "public_url": "Public base URL for share links and guest collaboration",
        "github_token": "GitHub Personal Access Token",
        "github_username": "GitHub username",
        "github_client_id": "GitHub OAuth App client ID",
        "github_client_secret": "GitHub OAuth App client secret",
        "github_webhook_secret": "Shared secret GitHub signs webhook deliveries with (X-Hub-Signature-256)",
        "google_gmail_pubsub_topic": "Pub/Sub topic for Gmail push notifications (projects/<project>/topics/<topic>)",
        "telegram_bot_token": "Telegram Bot API token",
        "telegram_allowed_user_id": "Your Telegram user ID",
        "telegram_webhook_secret": "Secret token Telegram sends on each webhook call",
        "secret_key": "Session signing secret key",
        "app_env": "Application environment (development/production/test/desktop)",
        "ritual_day_cutoff_hour": "Local hour (0-23) at which the ritual day rolls over (default 4)",
        "git_sync_enabled": "Enable automated vault git sync in the worker (true/false)",
        "git_sync_commit_interval": "Seconds between automatic vault git commits (default 30)",
        "git_sync_push_interval": "Seconds between automatic vault git pushes (default 300)",
        "git_sync_merge_strategy": "Git pull strategy for vault sync (merge or rebase)",
    }
    return descriptions.get(key, "")


class GamificationConfig(BaseModel):
    xp_table: dict
    plant_stages: list[dict]
    streak_milestones: list[int]


@router.get("/gamification", response_model=GamificationConfig, dependencies=[Depends(get_current_user)])
def get_gamification_config() -> Any:
    from services.gamification_engine import (
        PLANT_STAGES,
        STREAK_MILESTONES,
        get_xp_table,
    )

    xp_table = get_xp_table()
    return GamificationConfig(
        xp_table=xp_table,
        plant_stages=[{"stage": i, "name": name, "xp_required": xp} for i, (xp, name) in enumerate(PLANT_STAGES)],
        streak_milestones=sorted(STREAK_MILESTONES),
    )


class SetupRequest(BaseModel):
    auth_password: str
    vault_path: str | None = None
    # Deprecated alias for vault_path — still accepted (#2492).
    obsidian_vault_path: str | None = None


# Password policy for first-boot setup. The #1284 hardening (12-char minimum +
# common-password denylist + single-char-repeat rejection) was deliberately
# relaxed by product decision: Joidy is a local-first, single-user app and the
# owner explicitly wants simple passwords ("root" and friends) to be a valid
# choice. The setup wizard's strength meter stays as guidance; the only hard
# rule left is the minimum length, which just guards against empty or
# accidental submissions.
_SETUP_MIN_PASSWORD_LENGTH = 4

# Headers that make the reported client address untrusted for the setup
# lockdown (#1292). Uvicorn runs with ``--proxy-headers
# --forwarded-allow-ips='*'``, so ``request.client`` reflects
# ``X-Forwarded-For`` whenever the header is present — and any remote caller
# can set it to ``127.0.0.1``. Nothing in the default deployment proxies this
# endpoint, so a forwarding header here is either a spoof attempt or an
# unsupported proxy path; both are refused.
_UNTRUSTED_FORWARD_HEADERS = ("x-forwarded-for", "x-real-ip", "forwarded")


def _default_gateway_ips() -> set[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Default gateway IPs of this process's network namespace.

    Inside a container, traffic entering through a published port from the
    Docker/Podman *host* arrives with the bridge (or slirp/pasta) gateway as
    the source address — the gateway IS the host, so it counts as a local
    client. Remote clients keep their own source IP and fail the check.
    """
    gateways: set[ipaddress.IPv4Address | ipaddress.IPv6Address] = set()
    try:
        with open("/proc/net/route") as f:
            for line in f.read().splitlines()[1:]:
                fields = line.split()
                # Iface Destination Gateway Flags ... — destination 0.0.0.0 is
                # the default route; gateway is little-endian hex IPv4.
                if len(fields) >= 3 and fields[1] == "00000000":
                    try:
                        gateways.add(ipaddress.IPv4Address(bytes.fromhex(fields[2])[::-1]))
                    except ValueError:
                        continue
    except OSError:
        pass
    try:
        with open("/proc/net/ipv6_route") as f:
            for line in f.read().splitlines():
                fields = line.split()
                # dest(32hex) prefixlen src(32hex) srclen nexthop(32hex) ...
                if len(fields) >= 5 and fields[1] == "00" and int(fields[0], 16) == 0:
                    try:
                        nexthop = int(fields[4], 16)
                    except ValueError:
                        continue
                    if nexthop:
                        gateways.add(ipaddress.IPv6Address(nexthop))
    except OSError:
        pass
    return gateways


def _is_local_setup_client(request: Request) -> bool:
    """True only when the request peer is the machine hosting Joidy.

    Accepts loopback (bare-metal installs, ``docker exec``, SSH tunnels) and
    the container's default gateway (host-originated traffic through published
    ports). Everything else — remote LAN/WAN clients, forged or proxied
    requests — is refused to close the first-boot race (#1292).
    """
    if any(header in request.headers for header in _UNTRUSTED_FORWARD_HEADERS):
        return False
    if request.client is None:
        return False
    try:
        ip = ipaddress.ip_address(request.client.host)
    except ValueError:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)  # ::ffff:127.0.0.1 → 127.0.0.1
    if mapped is not None:
        ip = mapped
    if ip.is_loopback:
        return True
    return ip in _default_gateway_ips()


def _validate_setup_password(password: str) -> None:
    """Enforce the first-boot password policy (minimum length only).

    Simple/common passwords are accepted by product decision — see the
    ``_SETUP_MIN_PASSWORD_LENGTH`` comment for the rationale.
    """
    if not password or len(password) < _SETUP_MIN_PASSWORD_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Password must be at least {_SETUP_MIN_PASSWORD_LENGTH} characters long",
        )


def _password_configured(env_vars: dict) -> bool:
    """True when a real master password already exists (#1292, reworked).

    Only ``AUTH_PASSWORD`` (persisted file or process env) marks setup as
    done. ``SECRET_KEY`` alone must NOT block first-boot setup: install.sh,
    ``joidy up`` and the desktop runtime all pre-write a real SECRET_KEY
    before the wizard ever runs, so the old "any key present" guard 403'd
    every first attempt and its error told non-technical users to edit or
    delete ``.env`` — a dead end they could not escape (the user stayed
    stuck with no way in and no way out).

    The password-takeover protection of #1292 is preserved: once a real
    ``AUTH_PASSWORD`` exists, re-setup is still refused regardless of
    anything else. A lone SECRET_KEY guards no password — with no
    ``AUTH_PASSWORD`` the auth layer is disabled and no tokens can have been
    signed under that key, so rotating it during setup is safe.
    """
    return any(
        _configured(value)
        for value in (
            env_vars.get("AUTH_PASSWORD"),
            settings.auth_password,
        )
    )


@router.get("/setup-status")
def setup_status() -> Any:
    env_vars = read_env()
    # needs_setup stays False only once BOTH keys are genuinely configured;
    # placeholder values from .env.example don't count as configured.
    needs_setup = not (_configured(env_vars.get("AUTH_PASSWORD")) and _configured(env_vars.get("SECRET_KEY")))
    # Only reveal whether setup is needed — no sensitive information
    return {"needs_setup": needs_setup}


@router.post("/setup")
def perform_setup(request: Request, req: SetupRequest, db: Session = Depends(get_db)) -> Any:
    # First-boot endpoint — restricted to the machine hosting the service
    # (#1292). Remote clients racing a fresh deployment to claim the instance
    # get a 403, as do requests carrying forwarding headers (the reported
    # client would be spoofable).
    if not _is_local_setup_client(request):
        raise HTTPException(
            status_code=403,
            detail="Setup can only be performed from the machine hosting Joidy.",
        )

    env_vars = read_env()

    # Reject when a master password already exists — prevents re-setup and
    # password-takeover attacks (#1292). The message leads with the login
    # screen: the old ".env surgery" wording stranded non-technical users.
    if _password_configured(env_vars):
        raise HTTPException(
            status_code=403,
            detail=(
                "Setup already completed. Log in with the password you chose "
                "during setup. (Advanced: re-running setup requires manually "
                "removing AUTH_PASSWORD from .env.)"
            ),
        )

    _validate_setup_password(req.auth_password)

    # Validate free-text input before it touches .env (#1312): a crafted vault
    # path used to persist verbatim — newlines forged extra KEY= lines and
    # $(...) executed on the next `make` invocation that sourced the file.
    vault_path: str | None = None
    raw_vault_path = req.vault_path or req.obsidian_vault_path
    if raw_vault_path:
        try:
            vault_path = validate_env_value("JOIDY_VAULT_PATH", raw_vault_path)
        except ValueError as exc:
            logger.warning("Invalid vault_path rejected during setup")
            raise HTTPException(status_code=400, detail="Invalid vault_path") from exc

    env_vars["AUTH_PASSWORD"] = hash_password(req.auth_password)
    if vault_path:
        env_vars["JOIDY_VAULT_PATH"] = vault_path

    # Always mint a fresh SECRET_KEY on successful setup (#1292): rotating it
    # invalidates any tokens signed before setup completed (e.g. under a
    # placeholder secret), and a fresh key lands in the file even when .env
    # already carried a placeholder entry.
    env_vars["SECRET_KEY"] = secrets.token_urlsafe(32)

    if not env_vars.get("INTERNAL_API_TOKEN"):
        env_vars["INTERNAL_API_TOKEN"] = secrets.token_urlsafe(32)

    # Persist only the keys setup owns (#2142): write_env preserves every
    # other line under the write lock, so a concurrent POST /config no
    # longer gets clobbered by this snapshot.
    persisted = {
        key: env_vars[key]
        for key in ("AUTH_PASSWORD", "JOIDY_VAULT_PATH", "SECRET_KEY", "INTERNAL_API_TOKEN")
        if key in env_vars
    }

    try:
        write_env(persisted)
    except ValueError as exc:
        logger.exception("Refusing to persist .env during setup due to invalid value")
        raise HTTPException(status_code=400, detail="Refusing to persist configuration: invalid value") from exc

    # Reload settings in memory (best-effort — the authoritative source is
    # now the .env file, which every worker reads via get_persisted()).
    settings.auth_password = env_vars["AUTH_PASSWORD"]
    settings.secret_key = env_vars["SECRET_KEY"]
    settings.internal_api_token = env_vars["INTERNAL_API_TOKEN"]
    if vault_path:
        os.environ["JOIDY_VAULT_PATH"] = vault_path
        settings.vault_path = vault_path

    # First-boot admin identity (#2586): bind the users row to the credential
    # just persisted. The users-table migration seeds id=1 at API boot —
    # possibly with an empty password_hash when AUTH_PASSWORD was unset — so
    # update an existing row rather than blindly inserting; insert when the
    # table is empty (e.g. a database provisioned before the migration ran).
    # ``username="user"`` matches the default the login form and CLI already
    # send. Best-effort like provision_vault: AUTH_PASSWORD remains the
    # fallback credential, so a missing/failed row must not fail setup.
    try:
        user = db.get(User, 1)
        if user is None:
            db.add(
                User(
                    id=1,
                    username="user",
                    password_hash=env_vars["AUTH_PASSWORD"],
                    role=UserRole.ADMIN,
                )
            )
        else:
            user.password_hash = env_vars["AUTH_PASSWORD"]
            user.role = UserRole.ADMIN
            user.must_set_password = False
        db.commit()
        # An explicit ``id=1`` insert leaves the ``users.id`` serial sequence at
        # its start on PostgreSQL — the next auto-assigned id would collide with
        # the seeded admin. Advance it past the live MAX(id), mirroring the
        # migration's ``_sync_serial_sequence`` (PG-only; SQLite autoincrements
        # from MAX(rowid) on its own).
        if db.get_bind().dialect.name == "postgresql":
            db.execute(
                text(
                    "SELECT setval(pg_get_serial_sequence('users', 'id'), "
                    "COALESCE((SELECT MAX(id) FROM users), 0) + 1, false)"
                )
            )
            db.commit()
    except Exception:
        logger.exception("Failed to seed the admin user row during setup")

    # Zero-config vault (#2491): materialize + seed the vault when it is
    # missing or empty — covers both the built-in internal vault (no
    # JOIDY_VAULT_PATH configured) and a fresh user-provided path. A
    # non-empty vault is an existing user vault and is never touched.
    # Best-effort: an unwritable path no-ops.
    try:
        provision_vault(db)
    except Exception:
        logger.exception("Vault provisioning failed during setup")

    if vault_path:
        # Fresh vault → the managed inbox folder exists after setup without
        # any manual action (#1811). Best-effort: an unwritable path no-ops.
        inbox_service.ensure_inbox_folder(db)

    return {
        "status": "ok",
        "message": "Setup completed",
        "requires_restart": False,
    }
