# Privacy Policy

**Last updated:** 2026-11-20

Joidy is a self-hosted, local-first personal knowledge management application.
This policy describes what data the software accesses, where it is stored, how
it is used, and when (if ever) it leaves your machine.

## Summary

- **Local-first.** All application data is stored on infrastructure you control:
  a PostgreSQL database inside your own Docker deployment and your Obsidian
  vault on your own filesystem.
- **Zero telemetry.** Joidy collects no analytics, no crash reports, and no
  usage statistics. Nothing is sent to the project maintainer, and no
  Joidy-operated server processes your application data.
- **Shared Google sign-in (optional).** Unless you configure your own Google
  OAuth client, Joidy uses a public OAuth client registered by the project
  maintainer so connecting Google takes one click. The maintainer operates
  only the client registration — authorization happens directly between Google
  and your instance, and no Joidy server ever sees your tokens or data.
- **No sale, no ads.** Your data is never sold, rented, or used for
  advertising.
- **Third parties only on your request.** External services (Google, Gemini,
  GitHub, Telegram, Spotify, Strava, AI providers) are contacted **only** when
  you explicitly configure the corresponding credentials. With no credentials
  configured, Joidy makes no third-party API calls at all.
- **You are the data controller.** Because you host the software, you decide
  where data lives, who can access it, and when it is deleted.

## 1. Data the application stores

Joidy stores the following user data, all of it inside your own deployment:

| Data | Where it is stored |
|------|--------------------|
| Notes, tags, links, embeddings | `notes`, `tags`, `note_tags`, `note_links`, `note_embeddings`, `tag_cooccurrences`, `embedding_failures` tables in the `postgres` container (Docker volume `postgres_data`); note content is also mirrored as `.md` files in your Obsidian vault (`OBSIDIAN_VAULT_PATH`) |
| Goals, streaks, mood, gamification state | `goals`, `personal_streaks`, `streak_checkins`, `mood_entries`, `xp_events`, `streak_records`, `user_stats`, `achievements` tables |
| Google OAuth tokens | `google_tokens` table — the refresh token is encrypted at rest with Fernet, keyed by your `SECRET_KEY` |
| Google Calendar data (cached copy) | `google_calendar_events`, `google_calendar_sync_state`, `calendar_tasks` tables |
| Gmail messages | read live via the Gmail API (`integrations/gmail`) — not stored locally; the legacy `email_messages` table (subject, sender, snippet, body text, labels) is dormant since #1508 and no longer written |
| GitHub synced items | `github_repos`, `github_items`, `github_events` tables |
| Telegram bot activity | `telegram_events` table (command, sender, status, response) |
| AI chat history | `chat_sessions` table |
| App settings, API keys, OAuth client secrets | the `.env` file on your host filesystem (git clone: `./.env`; system install: `~/.config/joidy/.env`) and the `system_config` table |
| Session token, UI preferences | your browser's `localStorage` |
| Database backups | `pg_dump` files under `JOIDY_DATA_DIR/backups` (`./data/backups` or `~/.local/share/joidy/data/backups`) |

## 2. Third-party services and OAuth scopes

Each integration is **disabled until you configure it**. When enabled, Joidy
requests only the scopes listed below.

### Google (Calendar, Tasks, Contacts; Gmail with your own client)

Joidy supports two ways to connect Google:

- **Shared client (default, zero-config):** unless you set
  `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`, Joidy uses a public OAuth
  client ("Desktop app" type, PKCE) registered by the project maintainer under
  the app name "Joidy". The consent screen is operated by the maintainer, but
  the OAuth flow runs entirely between Google and your instance — tokens are
  delivered directly to your API and stored Fernet-encrypted in your own
  database. The maintainer never receives, stores, or can access your tokens
  or Google data. The shared client requests only the non-restricted scopes
  below (Calendar, Tasks, Contacts); **Gmail is not available on the shared
  client**.
- **Your own client (BYO):** create an OAuth client in your own Google Cloud
  project and set `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` in `.env`. This
  unlocks the full scope set including Gmail, under your own consent screen,
  quotas and verification status.

Scopes requested:

| Scope | Shared client | Your own client | Purpose |
|-------|---------------|-----------------|---------|
| `https://www.googleapis.com/auth/calendar.events` | yes | yes | Create, update and delete events on your calendars (write-back from Joidy tasks) |
| `https://www.googleapis.com/auth/calendar.readonly` | yes | yes | Read your calendar list and events |
| `https://www.googleapis.com/auth/tasks.readonly` | yes | yes | Read your Google Tasks lists |
| `https://www.googleapis.com/auth/contacts` | yes | yes | Read and manage your Google Contacts |
| `https://www.googleapis.com/auth/gmail.readonly` | no | yes | Read your Gmail message metadata and content |
| `https://www.googleapis.com/auth/gmail.send` | no | yes | Send Gmail messages from Joidy |
| `https://www.googleapis.com/auth/gmail.modify` | no | yes | Archive, trash and mark messages (label changes) |

**Google API Services User Data Policy — Limited Use disclosure:** data
obtained through Google APIs is used exclusively to provide the user-facing
features you invoked (viewing calendars/tasks/emails/contacts inside Joidy and
writing back calendar events you create). It is **not** used to develop,
improve, or train generalized AI/ML models; **not** transferred to third
parties except as required to provide the feature; **not** used for
advertising; and **not** read by humans. All Google-derived data stays in your
own database or vault.

### GitHub

Configured via `GITHUB_CLIENT_ID` / `GITHUB_CLIENT_SECRET` (OAuth) or
`GITHUB_TOKEN` (personal access token). OAuth scopes requested: `repo`,
`read:user`, `user:email`, `workflow`. Used to read your repositories, issues
and pull requests and to receive repository webhooks you configure.

### AI providers

Configured via `GEMINI_API_KEY` or one of the optional providers (`OPENAI`,
`ANTHROPIC`, `COHERE`, `OLLAMA`, `OPENROUTER`). When you use embeddings,
classification, semantic search or chat, the relevant note content is sent to
the provider you configured. With Ollama, processing stays on your own host.
With no AI key configured, this data never leaves your deployment.

### Telegram

Configured via `TELEGRAM_BOT_TOKEN`. When enabled, the bot registers an
authenticated webhook (`POST /telegram/webhook`, verified with
`TELEGRAM_WEBHOOK_SECRET`) and replies only to your
`TELEGRAM_ALLOWED_USER_ID`. Message content sent to your bot is processed by
Telegram under Telegram's own privacy policy.

### Spotify and Strava (scaffolded integrations)

Configured via `SPOTIFY_CLIENT_ID/SECRET` and `STRAVA_CLIENT_ID/SECRET`.
Scopes: Spotify `user-read-recently-played`, `user-read-playback-state`,
`user-top-read`, `playlist-read-private`; Strava `read`, `activity:read`.
Read-only access to your listening/activity data when you connect them.

## 3. Data sharing

Joidy itself does not transmit your data to anyone. The only outbound flows
are the third-party API calls listed above, each of which:

- is initiated only after you configure credentials, and
- sends only the data required for the feature you invoked.

Each third-party processor handles that data under its own privacy policy
(Google, GitHub, Telegram, Spotify, Strava, your chosen AI provider).

- **Google consent screen:** when using the shared client, Google's
  authorization page shows "Joidy", an OAuth client operated by the project
  maintainer. The maintainer operates only the client registration in Google
  Cloud — your tokens and Google data never transit any Joidy-operated
  infrastructure.

### Hosted website

The public project site (<https://joidy-web.vercel.app>) is a static landing
page hosted on Vercel. It may collect privacy-preserving, cookieless analytics
(Vercel Analytics / Speed Insights — page views and performance metrics only).
It has no access to your self-hosted instance or its data.

## 4. Retention and deletion

- **Retention:** data is kept until you delete it. Local backups follow the
  configured retention (`BACKUP_RETENTION_DAYS`, default 14 days, plus
  `BACKUP_RETENTION_WEEKS`, default 4 weekly snapshots).
- **Disconnect an integration:** `POST /integrations/google/disconnect`
  deletes the stored Google OAuth tokens. Revoking access in your Google,
  GitHub, Spotify or Strava account stops all further access.
- **Delete content:** notes, goals, streaks and emails can be deleted from
  the UI or by deleting the corresponding `.md` file in your vault.
- **Delete everything:** stopping the stack and removing the `postgres_data`
  volume, the `data/` directory and your `.env` file removes all
  application-stored data (`docker compose down -v` / `make dev-reset` in
  development). Vault files remain regular files you can delete normally.
- **Export:** `GET /export/notes/markdown` and `GET /export/notes/html`
  provide your notes for portability before deletion.

## 5. Your responsibilities as a self-hoster

Because you operate the service, **you are the data controller** for any
personal data it processes — including data belonging to other people that
appears in your synced Gmail, Contacts or Calendar. Depending on your
jurisdiction (e.g. GDPR), you may have obligations regarding that data. The
Joidy project, as an open-source software provider, does not access, collect
or process your data.

Keep your `SECRET_KEY`, `.env` and host filesystem private: they protect your
encrypted OAuth tokens and API credentials.

## 6. Security

- OAuth refresh tokens are stored Fernet-encrypted (`SECRET_KEY`-derived key).
- API endpoints require JWT authentication except auth/config/webhook routes.
- Published ports bind to `127.0.0.1` by default; exposing Joidy to a LAN or
  the internet is your choice and responsibility.
- Report vulnerabilities privately per [SECURITY.md](SECURITY.md).

## 7. Changes to this policy

Changes are tracked in git history. Material changes are announced in
release notes.

## 8. Contact

- General questions: open a discussion or issue at
  <https://github.com/Axel-DaMage/joidy/issues>
- Privacy/security reports: **<d4mag3@duck.com>**
