import os
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # JOIDY_ENV_FILE mirrors services.env_file.get_env_file() (#991): the test
    # suite points it at an isolated empty file so a developer's populated .env
    # cannot leak into Settings at import time.
    model_config = SettingsConfigDict(env_file=os.getenv("JOIDY_ENV_FILE") or ".env", extra="ignore")

    database_url: str = "postgresql+psycopg2://joidy:joidy@postgres:5432/joidy"
    ai_service_url: str = "http://ai-service:8002"
    ai_service_enabled: bool = True  # Set to false in production to skip AI calls
    worker_url: str = "http://worker:8001"
    yjs_url: str = "http://yjs:8003"
    secret_key: str = ""
    internal_secret: str = ""  # Shared secret for API → ai-service auth
    internal_api_token: str = ""  # Dedicated service token for worker → API auth (#1275)
    # Constrained on purpose (#2270): every dev-only security posture is gated
    # on `== "production"`, so an unconstrained value (APP_ENV=prod, a typo)
    # would silently enable wildcard CORS, /docs+/openapi.json, /debug and the
    # loopback auth bypass. Unknown values must fail settings validation at
    # startup instead. "desktop" (#2315) is the bundled Tauri runtime env:
    # production-hardened fallbacks (no wildcard CORS, no /docs, no /debug,
    # fail-closed internal auth) but the loopback user-auth bypass stays —
    # the single-user bundle runs without AUTH_PASSWORD by design.
    app_env: Literal["development", "production", "test", "desktop"] = "development"
    cors_allowed_origins: str = (
        ""  # Comma-separated origins for production (e.g. "https://joidy.app,https://www.joidy.app")
    )
    # Comma-separated IPs/CIDRs of trusted reverse proxies. X-Forwarded-For is
    # only honored (for rate-limit bucketing) when the direct peer matches one
    # of these (#1276). Empty = always use the direct peer IP.
    trusted_proxies: str = ""
    # Power management (Settings → Servicios) — opt-in (#1278). When false the
    # /system/power mutation routes are not registered at all and
    # /system/power/status reports docker_available=false. The engine socket
    # is only mounted via the docker-compose.power.yml overlay, never by the
    # base docker-compose.yml.
    power_management_enabled: bool = False

    # GitHub Integration (OAuth - Web Flow + Device Flow)
    github_client_id: str = ""
    github_client_secret: str = ""
    github_oauth_web_url: str = ""  # Redirect URL for Web Flow callback
    github_token: str = ""
    github_username: str = ""
    github_webhook_url: str = ""
    # Shared secret GitHub signs webhook deliveries with (X-Hub-Signature-256).
    # Per-repo secrets generated during webhook setup take precedence; when
    # neither is configured the webhook endpoint fails closed (#1318).
    github_webhook_secret: str = ""

    # Vault Git Sync (#768): comma-separated allowlist of git remote hosts; a
    # bare entry also matches its subdomains. Enforced at link time here and
    # again by the worker before every remote op — the worker hands
    # GITHUB_TOKEN to the remote, so the host must be pinned (PAT leak).
    git_sync_allowed_hosts: str = "github.com"

    # AI & Embeddings
    embedding_retry_max_attempts: int = 8
    embedding_retry_base_seconds: int = 60
    xp_table_json: str = ""

    # File uploads
    upload_dir: str = "data/uploads"
    upload_max_image_bytes: int = 10 * 1024 * 1024  # 10 MB
    upload_max_file_bytes: int = 50 * 1024 * 1024  # 50 MB

    # Request bodies (#2273): global cap enforced by BodySizeLimitMiddleware
    # ahead of routing/JSON parsing. /upload is exempt — it applies the
    # per-type caps above via a streamed read.
    request_max_body_bytes: int = 10 * 1024 * 1024  # 10 MB

    # Logging
    log_dir: str = "data/logs"
    # Backend log verbosity (Settings → Developer, #2553). Applied to the
    # root logger at startup by logging_config.setup_logging and mutable at
    # runtime via POST /diagnostics/log-level; unknown values fall back to
    # INFO rather than failing boot.
    log_level: str = "INFO"

    # Web Push (VAPID) for real push notifications
    vapid_private_key: str = ""
    vapid_public_key: str = ""
    vapid_claim_email: str = "contacto@joidy.dev"

    # Authentication
    auth_password: str = ""  # Password for single-user auth (optional)
    # JWT lifecycle (#1285): short-lived access tokens are renewed silently
    # via POST /auth/refresh with a longer-lived rotating refresh token.
    access_token_expire_minutes: int = 720  # 12h — within the 12–24h audit bound
    refresh_token_expire_days: int = 7
    # bcrypt cost factor for password hashing. None = library default (12).
    # Tests set BCRYPT_ROUNDS=4 via conftest — hash strength is irrelevant
    # there and bcrypt was the slowest single test in the suite (#996).
    bcrypt_rounds: int | None = None

    # Vault
    # Canonical env var: VAULT_WEBHOOK_SECRET. OBSIDIAN_WEBHOOK_SECRET remains
    # a deprecated read-fallback for one release (#2492).
    vault_webhook_secret: str | None = Field(
        default=None,
        validation_alias=AliasChoices("VAULT_WEBHOOK_SECRET", "OBSIDIAN_WEBHOOK_SECRET"),
    )  # Optional secret for /webhook/vault
    # Canonical env var: JOIDY_VAULT_PATH. OBSIDIAN_VAULT_PATH remains a
    # deprecated read-fallback for one release (#2492). Inside the containers
    # compose pins this to the /vault mount point.
    vault_path: str = Field(
        default="/vault",
        validation_alias=AliasChoices("JOIDY_VAULT_PATH", "OBSIDIAN_VAULT_PATH"),
    )  # Container-internal mount path of the vault
    daily_notes_folder: str = "Diario"  # Vault-relative folder for generated daily notes
    # Daily-note filename/H1 date format preset (#2482). One of
    # YYYY-MM-DD, DD-MM-YYYY, MM-DD-YYYY, DD/MM/YYYY, YYYYMMDD — never raw
    # strftime input (services.joidy_vault_writer.DAILY_NOTE_DATE_FORMATS).
    daily_notes_date_format: str = "YYYY-MM-DD"
    vault_objectives_folder: str = "Objetivos"  # Vault-relative folder for managed goal files
    vault_skills_folder: str = "Habilidades"  # Vault-relative folder for the generated skills overview
    # Vault-native note attachments (#2495): uploaded images/files land in this
    # vault-relative folder so they travel with vault git sync (#768) and stay
    # portable plain-markdown references (![](attachments/x.png), ![[x.png]]).
    vault_attachments_folder: str = "attachments"

    # Google OAuth (Calendar, Tasks, Gmail, Contacts)
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = ""
    # Gmail push notifications (#42): Pub/Sub topic users.watch publishes to
    # (projects/<project>/topics/<topic>). Empty = POST /integrations/gmail/watch
    # reports 503; polling via GET /messages?since= and GET /history still works.
    google_gmail_pubsub_topic: str = ""

    # Strava OAuth (Activities, Athlete data)
    strava_client_id: str = ""
    strava_client_secret: str = ""
    strava_redirect_uri: str = ""
    # Shared secret for the Strava webhook (#44): must be a random string.
    # It verifies the GET subscription handshake AND rides as ?token=<value>
    # in the registered callback URL so POST events can be authenticated
    # (#2143). Empty = /integrations/strava/webhook disabled (404).
    strava_webhook_verify_token: str = ""

    # Spotify OAuth (Playback, Playlists, Top tracks)
    spotify_client_id: str = ""
    spotify_client_secret: str = ""
    spotify_redirect_uri: str = ""

    # Telegram Bot (quick capture via /telegram/webhook)
    telegram_bot_token: str = ""
    telegram_allowed_user_id: str = ""  # When set, only this Telegram user ID can use the bot
    telegram_webhook_secret: str = ""  # Optional secret_token verified on incoming webhooks

    # User timezone for day-boundary calculations (streaks, gamification, mood).
    # IANA zone name (e.g. "America/Santiago", "Europe/Madrid"). Defaults to UTC
    # so behaviour is unchanged when not configured. See issue #650.
    user_timezone: str = "UTC"

    # Local hour (0-23) at which the daily-ritual day rolls over (#1808).
    # Sits next to user_timezone: both are inputs to
    # services.timezone_utils.get_ritual_day(). The default 04:00 keeps work
    # past midnight inside the same ritual day; env var RITUAL_DAY_CUTOFF_HOUR.
    ritual_day_cutoff_hour: int = 4


settings = Settings()
