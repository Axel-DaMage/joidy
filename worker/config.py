from typing import ClassVar

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    api_url: str = "http://api:8000"
    vault_path: str = "/vault"
    app_env: str = "development"
    log_dir: str = "/data/logs"
    # Dedicated service token for worker → API auth. Never AUTH_PASSWORD (#1275).
    internal_api_token: str | None = None
    # Local SQLite log of pending vault events, so events survive a worker
    # crash (kill -9 / OOM) and are replayed on next startup (#371).
    event_log_path: str = "/data/db/vault_events.db"
    # Maximum vault-file size (bytes) the watcher will read into memory
    # (#1298). Default 5 MiB: safely above the API's 500 KB content-truncation
    # cap (api/services/sanitizer.py MAX_CONTENT_LENGTH), so normal notes sync
    # unchanged, while multi-hundred-MB files — which would OOM the
    # 512M-limited worker — are skipped with a warning instead of read.
    max_note_file_size: int = 5 * 1024 * 1024
    # Interval (seconds) between Google Calendar sync triggers (#1134).
    calendar_sync_interval: int = 900
    # Floor for calendar_sync_interval — a misconfigured 0 or a few seconds
    # would hot-loop POSTs against the API (#2307). Clamped (not rejected)
    # so a bad env still boots the worker.
    CALENDAR_SYNC_INTERVAL_MIN: ClassVar[int] = 60
    # Bind address for the /metrics + /health HTTP server (#1277). Loopback
    # by default; docker-compose.yml sets WORKER_BIND_ADDR=0.0.0.0 because
    # the port is not published to the host but must stay reachable on the
    # internal compose network (Prometheus scrape, container healthchecks).
    worker_bind_addr: str = "127.0.0.1"
    worker_port: int = 8001
    # User-local ritual day inputs for the fallback daily writer (#1814).
    user_timezone: str = "UTC"
    ritual_day_cutoff_hour: int = 4
    # Shared secret the API presents on API → worker calls (X-Internal-Secret).
    # Same credential ai-service uses; when empty the internal-only compose
    # network is the trust boundary and the check is skipped (#1277, #768).
    internal_secret: str = ""
    # Vault Git Sync (#768). Disabled by default: when false the git sync
    # task exits cleanly and the worker performs zero git operations
    # (backward compatible). When a `.obsidian/plugins/obsidian-git/data.json`
    # exists its values override these env defaults (never the DB link).
    git_sync_enabled: bool = False
    git_sync_auto_push: bool = False
    git_sync_pull_on_startup: bool = True
    # Minimum seconds between auto-commits / between pushes (#772 defaults: 15m / 60m).
    git_sync_commit_interval: int = 900
    git_sync_push_interval: int = 3600
    # Periodic pull interval; 0 disables periodic pulls (pull still runs on
    # startup and on manual triggers). obsidian-git's autoPullInterval can
    # override this.
    git_sync_pull_interval: int = 0
    # When true, ignore .obsidian/plugins/obsidian-git/data.json overrides (#772).
    ignore_obsidian_git_config: bool = False
    # Branch to sync; empty = linked repo's default branch.
    git_sync_branch: str = ""
    # Pull strategy: merge | rebase.
    git_sync_merge_strategy: str = "merge"
    # How often to re-check the API for a vault git link while unlinked.
    git_sync_link_poll_interval: int = 60
    # Comma-separated allowlist of remote hosts git sync may contact; a bare
    # entry also matches its subdomains. Pinned to github.com by default so a
    # repo_url can never steer GITHUB_TOKEN (or vault contents on push) to an
    # attacker host — enforced before every clone/pull/push (#768).
    git_sync_allowed_hosts: str = "github.com"
    # Deterministic identity stamped on sync commits, merge pulls and rebases
    # so they never depend on a host/container gitconfig existing (#768).
    git_sync_author_name: str = "joidy-bot"
    git_sync_author_email: str = "bot@joidy.local"

    @field_validator("calendar_sync_interval")
    @classmethod
    def _clamp_calendar_sync_interval(cls, value: int) -> int:
        """Clamp the sync interval to the 60s floor (#2307)."""
        return max(int(value), cls.CALENDAR_SYNC_INTERVAL_MIN)


settings = Settings()
