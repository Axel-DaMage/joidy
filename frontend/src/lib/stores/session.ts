import { writable, get } from 'svelte/store';
import { browser } from '$app/env';
import { clearUserData } from '$lib/utils/indexedDB';

export type UserRole = 'admin' | 'editor' | 'commenter' | 'viewer';

export interface UserSession {
  id: string;
  username: string;
  displayName?: string;
  email?: string;
  avatar?: string;
  /** Workspace role from the JWT `role` claim / GET /users/me (#2554, #2589). */
  role?: UserRole | string;
  /** Admin-created accounts must choose a password on first entry (#2587). */
  mustSetPassword?: boolean;
  token?: string;
  refreshToken?: string;
  preferences: {
    theme: 'dark' | 'light';
    timezone: string;
    language: string;
  };
  createdAt: string;
}

// Residual risk (#1285): the JWT pair lives in localStorage, readable by any
// script that ever executes in this origin (XSS, a compromised dependency).
// Accepted mitigations: access tokens expire after ~12h and renew through a
// rotating refresh token, so a stolen access token has a short abuse window;
// tokens travel via the Authorization header and Sec-WebSocket-Protocol —
// never in URLs, where they would leak into logs/history. If a single-origin
// deployment (frontend == API) ever ships, prefer an
// `HttpOnly; SameSite=Strict` cookie so credentials are not script-readable.
const SESSION_KEY = 'joidy_session';

function readStoredSession(): UserSession | null {
  try {
    const raw = localStorage.getItem(SESSION_KEY);
    return raw ? (JSON.parse(raw) as UserSession) : null;
  } catch {
    return null;
  }
}

function loadSession(): UserSession | null {
  if (!browser) return null;
  return readStoredSession();
}

function saveSession(session: UserSession | null) {
  if (!browser) return;
  if (session) {
    localStorage.setItem(SESSION_KEY, JSON.stringify(session));
  } else {
    localStorage.removeItem(SESSION_KEY);
  }
}

function createSessionStore() {
  const { subscribe, set, update } = writable<UserSession | null>(loadSession());

  return {
    subscribe,
    login(session: UserSession) {
      saveSession(session);
      set(session);
    },
    logout() {
      saveSession(null);
      set(null);
      resetSession();
      clearServiceWorkerCaches();
    },
    setToken(token: string) {
      update((s) => {
        if (!s) return null;
        const updated = { ...s, token };
        saveSession(updated);
        return updated;
      });
    },
    setTokens(token: string, refreshToken?: string) {
      update((s) => {
        if (!s) return null;
        const updated = refreshToken !== undefined ? { ...s, token, refreshToken } : { ...s, token };
        saveSession(updated);
        return updated;
      });
    },
    updatePreferences(prefs: Partial<UserSession['preferences']>) {
      update((s) => {
        if (!s) return null;
        const updated = { ...s, preferences: { ...s.preferences, ...prefs } };
        saveSession(updated);
        return updated;
      });
    },
    updateProfile(
      data: Partial<
        Pick<
          UserSession,
          'username' | 'displayName' | 'email' | 'avatar' | 'role' | 'mustSetPassword'
        >
      >
    ) {
      update((s) => {
        if (!s) return null;
        const updated = { ...s, ...data };
        saveSession(updated);
        return updated;
      });
    },
  };
}

export const session = createSessionStore();

/**
 * Wipes every `joidy-*` CacheStorage cache on logout/session reset so
 * runtime-cached responses can never leak to the next user of the same
 * browser profile (#1310). Precached build assets simply re-fetch on demand
 * via the service worker's cacheFirst handler.
 */
function clearServiceWorkerCaches(): void {
  if (!browser || !('caches' in window)) return;
  caches
    .keys()
    .then((keys) =>
      Promise.all(keys.filter((key) => key.startsWith('joidy-')).map((key) => caches.delete(key)))
    )
    .catch(() => {
      /* best-effort cleanup */
    });
}

export const isAuthenticated = {
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  subscribe: (run: (value: boolean) => void) => {
    return session.subscribe((s) => run(!!s));
  },
};

/** Admin gate (#2589): admin-only UI (e.g. Settings → Users) keys off the
 *  session role. The API still enforces `require_admin` server-side — this
 *  flag only decides what the user gets *shown*. */
export const isAdmin = {
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  subscribe: (run: (value: boolean) => void) => {
    return session.subscribe((s) => run(s?.role === 'admin'));
  },
};

/**
 * Decode a JWT payload without verification — used to bind the session to
 * the *verified* identity (sub/username/role claims) after login (#2589).
 * Returns null for malformed tokens. Mirrors the private helper in
 * `lib/utils/collab.ts`; kept session-scoped so auth code does not import
 * collab internals.
 */
export function decodeJwtClaims(token: string | null): Record<string, unknown> | null {
  if (!token) return null;
  const parts = token.split('.');
  if (parts.length < 2) return null;
  try {
    const b64 = parts[1].replace(/-/g, '+').replace(/_/g, '/');
    return JSON.parse(atob(b64)) as Record<string, unknown>;
  } catch {
    return null;
  }
}

// The in-memory session store already holds the parsed blob — read from it
// instead of re-parsing localStorage on every call (the "localStorage
// JSON.parse per access" antipattern ran once per req(), per WS connect, per
// pomodoro write, #2151). The localStorage read survives only as a cold-start
// fallback for a blob stored before this module evaluated (or written
// directly without going through session.login).
export function getToken(): string | null {
  if (!browser) return null;
  const s = get(session);
  if (s) return s.token ?? null;
  return readStoredSession()?.token ?? null;
}

export function getRefreshToken(): string | null {
  if (!browser) return null;
  const s = get(session);
  if (s) return s.refreshToken ?? null;
  return readStoredSession()?.refreshToken ?? null;
}

/**
 * Custom event fired on logout/session reset so user-scoped stores can drop
 * their in-memory state without importing each other (avoids import cycles:
 * session ← api ← feature stores). Subscribe in browser contexts only (#1305).
 */
export const SESSION_RESET_EVENT = 'joidy:session-reset';

/** localStorage keys that hold user data rather than device-level prefs
 *  (theme, icon pack, dev mode etc. intentionally survive logout). */
const USER_DATA_KEYS = [
  'joidy-achievements',
  'joidy_route_cache',
  'joidy_github_cache_v2',
  'joidy-user-settings-v1',
  // Resolved palette render cache (#1820) — account preference, not device state.
  'joidy-palette-snapshot',
  'joidy-last-ping',
  // Geolocation coords + cached weather payload (#1325).
  'joidy-weather-location',
  'joidy-weather-cache',
  // User-entered tag queries used to color graph groups (#1325).
  'joidy-graph-color-groups',
  // Vault folder paths → icon/color metadata (#1325).
  'joidy-folder-meta',
  // Notification-center history (#1900) — messages embed note titles and
  // other user content; also cleared via SESSION_RESET_EVENT in
  // notifications.ts.
  'joidy-notification-history',
  // Google grant watch flags (#2237) — per-account connection state.
  'joidy-google-was-connected',
  'joidy-google-reconnect-dismissed',
  // Integration health episode dedup (#2515) — per-account toast state.
  'joidy-integration-health-seen',
  // Alarms render cache (#2284) — per-user remote state mirrored to
  // /user-settings/alarms; the in-memory store is reset on
  // SESSION_RESET_EVENT in timers.ts.
  'joidy-alarms-cache-v1',
  // Focus-mode live-session record (#2284) — holds the client_session_id
  // idempotency key; must never carry over to the next account.
  'joidy-focus-session-v2',
  // Focus-mode prefs (#2284 audit) — allowedNotifications is user-typed
  // content (notification substrings), so the blob is per-user.
  'joidy-focus-mode-config',
  // Integration caches found by the #2284 audit — per-account payloads:
  // Gmail message/status caches, the calendar events cache, the stored
  // Spotify token, and the GitHub digest watermark + toast state.
  'joidy_gmail_list_cache_v1',
  'joidy_gmail_status_cache_v1',
  'joidy_calendar_cache_v1',
  'joidy_spotify_token',
  'joidy-gh-activity-since',
  'joidy-gh-digest',
  // GitHub reauth-dismissed flag (#2489) — per-account connection state.
  'joidy-github-reauth-dismissed',
  // Daily-recap dismissal is per-user (#2284 audit).
  'joidy-daily-recap-dismissed',
] as const;

const USER_DATA_PREFIXES = [
  // Note/goal editor draft payloads — full note text (#1325).
  'joidy-draft-',
  'joidy-goal-draft-',
] as const;

// Keys under the `joidy.<view>.<prop>` namespace (persistedState.ts, #1673)
// hold device-level view preferences — active tab, filters, sort, collapsed
// panels — and intentionally SURVIVE logout: they are not listed in
// USER_DATA_KEYS/USER_DATA_PREFIXES above. Keep user-typed content (search
// text, note content, vault paths) out of that namespace — it belongs in
// `joidy-user-settings-v1`, which this purge covers. A bare entity id used
// only as selection state (e.g. `joidy.goals.editorGoalId`) is OK.

/**
 * Wipes user-scoped persisted state on logout so the next session on the
 * same browser profile cannot observe the previous user's data (#1305).
 * SessionStorage is cleared wholesale — every key written there is
 * user-scoped (chat messages, notes/data caches). The IndexedDB `joidy`
 * database (notes cache + offline outbox) is dropped via clearUserData()
 * (#1325).
 */
function resetSession(): void {
  if (!browser) return;
  try {
    for (const key of USER_DATA_KEYS) localStorage.removeItem(key);
    const prefixed: string[] = [];
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (key && USER_DATA_PREFIXES.some((p) => key.startsWith(p))) prefixed.push(key);
    }
    for (const key of prefixed) localStorage.removeItem(key);
  } catch {
    /* best-effort cleanup */
  }
  try {
    sessionStorage.clear();
  } catch {
    /* best-effort cleanup */
  }
  // Fire-and-forget — logout must not block on cache cleanup.
  void clearUserData();
  window.dispatchEvent(new Event(SESSION_RESET_EVENT));
}
