import { describe, it, expect, beforeEach, vi } from 'vitest';
import { get } from 'svelte/store';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';

// Mock $app/env so `browser` is true (jsdom provides storage).
vi.mock('$app/env', () => ({ browser: true, dev: false }));

// IndexedDB is not available in jsdom — spy on the wrapper instead.
const { clearUserDataMock } = vi.hoisted(() => ({
  clearUserDataMock: vi.fn(),
}));
vi.mock('$lib/utils/indexedDB', () => ({
  clearUserData: clearUserDataMock,
}));

import {
  session,
  isAdmin,
  decodeJwtClaims,
  getToken,
  getRefreshToken,
  SESSION_RESET_EVENT,
} from './session';

const USER_SESSION = {
  id: 'u1',
  username: 'alice',
  token: 'jwt-abc',
  preferences: { theme: 'dark' as const, timezone: 'UTC', language: 'en' },
  createdAt: '2025-01-01T00:00:00Z',
};

// Keys that MUST be wiped by logout (#1325, extended by #2284).
const PURGED_KEYS = [
  'joidy_session',
  'joidy-draft-42',
  'joidy-draft-new',
  'joidy-goal-draft-7',
  'joidy_route_cache',
  'joidy_github_cache_v2',
  'joidy-user-settings-v1',
  'joidy-palette-snapshot',
  'joidy-achievements',
  'joidy-last-ping',
  'joidy-weather-location',
  'joidy-weather-cache',
  'joidy-graph-color-groups',
  'joidy-folder-meta',
  'joidy-notification-history',
  'joidy-google-was-connected',
  'joidy-google-reconnect-dismissed',
  'joidy-alarms-cache-v1',
  'joidy-focus-session-v2',
  'joidy-focus-mode-config',
  'joidy_gmail_list_cache_v1',
  'joidy_gmail_status_cache_v1',
  'joidy_calendar_cache_v1',
  'joidy_spotify_token',
  'joidy-gh-activity-since',
  'joidy-gh-digest',
  'joidy-github-reauth-dismissed',
  'joidy-daily-recap-dismissed',
] as const;

// Device-level prefs that must survive logout.
const SURVIVING_KEYS = [
  'joidy-theme-mode',
  'joidy-dev-mode',
  'joidy-icon-pack',
  'joidy:locale',
  'joidy-timezone',
  'joidy-onboarding-complete',
  // View preferences under the `joidy.<view>.<prop>` namespace (#1673).
  'joidy.goals.tab',
  'joidy.goals.planningDate',
  'joidy.goals.planningView',
  'joidy.goals.planningCursor',
  'joidy.goals.historyDate',
  'joidy.goals.historyView',
  'joidy.goals.poolFilter',
  'joidy.goals.poolOpen',
  'joidy.goals.mirrorToCalendar',
  'joidy.goals.editorFilter',
  'joidy.goals.editorContextFilter',
  'joidy.goals.editorGoalId',
  'joidy.notes.panelWidth',
  'joidy.notes.sortMode',
  'joidy.notes.allCollapsed',
  'joidy.calendar.view',
  'joidy.calendar.cursor',
  'joidy.calendar.selectedDay',
  'joidy.calendar.trayCollapsed',
  'joidy.emails.accountFilter',
  'joidy.emails.onlyUnread',
  'joidy.emails.onlyImportant',
] as const;

describe('session.logout() — user data purge (#1325)', () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    clearUserDataMock.mockReset().mockResolvedValue(undefined);
  });

  it('removes every user-scoped localStorage key, keeps device prefs', () => {
    session.login(USER_SESSION);
    for (const key of PURGED_KEYS) {
      if (key !== 'joidy_session') localStorage.setItem(key, 'payload');
    }
    for (const key of SURVIVING_KEYS) localStorage.setItem(key, 'pref');
    sessionStorage.setItem('joidy_chat_messages', '[]');
    sessionStorage.setItem('joidy_page_snapshots', '{}');

    let resetFired = false;
    window.addEventListener(SESSION_RESET_EVENT, () => (resetFired = true), { once: true });

    session.logout();

    for (const key of PURGED_KEYS) {
      expect(localStorage.getItem(key), `${key} should be purged`).toBeNull();
    }
    for (const key of SURVIVING_KEYS) {
      expect(localStorage.getItem(key), `${key} should survive`).toBe('pref');
    }
    expect(sessionStorage.length).toBe(0);
    expect(get(session)).toBeNull();
    expect(resetFired).toBe(true);
    expect(clearUserDataMock).toHaveBeenCalledTimes(1);
  });

  it('does not remove device prefs when nothing was stored', () => {
    localStorage.setItem('joidy-theme-mode', 'light');
    session.logout();
    expect(localStorage.getItem('joidy-theme-mode')).toBe('light');
    expect(get(session)).toBeNull();
  });
});

describe('updateProfile + role gating (#2589)', () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    session.logout();
    clearUserDataMock.mockClear();
  });

  it('persists role, mustSetPassword and username into the stored blob', () => {
    session.login(USER_SESSION);
    session.updateProfile({ role: 'admin', mustSetPassword: true, username: 'alice.a' });

    const s = get(session);
    expect(s?.role).toBe('admin');
    expect(s?.mustSetPassword).toBe(true);
    expect(s?.username).toBe('alice.a');

    const stored = JSON.parse(localStorage.getItem('joidy_session') ?? '{}');
    expect(stored.role).toBe('admin');
    expect(stored.mustSetPassword).toBe(true);
    expect(stored.username).toBe('alice.a');
  });

  it('isAdmin reflects the session role', () => {
    session.login({ ...USER_SESSION, role: 'viewer' });
    expect(get(isAdmin)).toBe(false);
    session.updateProfile({ role: 'admin' });
    expect(get(isAdmin)).toBe(true);
    session.logout();
    expect(get(isAdmin)).toBe(false);
  });
});

describe('decodeJwtClaims (#2589)', () => {
  function fakeJwt(payload: Record<string, unknown>): string {
    return `eyJhbGciOiJIUzI1NiJ9.${btoa(JSON.stringify(payload))}.sig`;
  }

  it('extracts sub/username/role from a JWT payload', () => {
    const claims = decodeJwtClaims(
      fakeJwt({ sub: '42', username: 'axel', role: 'editor' })
    );
    expect(claims?.sub).toBe('42');
    expect(claims?.username).toBe('axel');
    expect(claims?.role).toBe('editor');
  });

  it('handles base64url payloads and returns null for malformed tokens', () => {
    const payload = btoa(JSON.stringify({ sub: '7', role: 'admin' }))
      .replace(/\+/g, '-')
      .replace(/\//g, '_')
      .replace(/=+$/, '');
    expect(decodeJwtClaims(`head.${payload}.sig`)?.role).toBe('admin');
    expect(decodeJwtClaims('not-a-jwt')).toBeNull();
    expect(decodeJwtClaims(null)).toBeNull();
    expect(decodeJwtClaims(`head.${btoa('{bad json')}.sig`)).toBeNull();
  });
});

describe('getToken/getRefreshToken — in-memory read (#2151)', () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    session.logout();
    clearUserDataMock.mockClear();
  });

  it('reads tokens from the session store without touching localStorage', () => {
    session.login({ ...USER_SESSION, refreshToken: 'rt-1' });
    const spy = vi.spyOn(localStorage, 'getItem');
    try {
      expect(getToken()).toBe('jwt-abc');
      expect(getRefreshToken()).toBe('rt-1');
      expect(spy).not.toHaveBeenCalled();
    } finally {
      spy.mockRestore();
    }
  });

  it('prefers the in-memory session over a stale localStorage blob', () => {
    session.login({ ...USER_SESSION, token: 'mem-tok', refreshToken: 'mem-rt' });
    // A stale direct write must not shadow the live session.
    localStorage.setItem(
      'joidy_session',
      JSON.stringify({ token: 'stale', refreshToken: 'stale-rt' })
    );
    expect(getToken()).toBe('mem-tok');
    expect(getRefreshToken()).toBe('mem-rt');
  });

  it('falls back to localStorage when the store holds no session (cold start)', () => {
    localStorage.setItem(
      'joidy_session',
      JSON.stringify({ token: 'ls-tok', refreshToken: 'ls-rt' })
    );
    expect(getToken()).toBe('ls-tok');
    expect(getRefreshToken()).toBe('ls-rt');
  });

  it('returns null when neither store nor storage hold a session', () => {
    expect(getToken()).toBeNull();
    expect(getRefreshToken()).toBeNull();
  });
});

// ── USER_DATA_KEYS audit (#2284) ─────────────────────────────────────────────
// Scans every non-test source file for `joidy*` string literals and requires
// each one to be classified below, so a new per-user localStorage key can
// never silently escape the logout purge again. Classification:
//   - PURGED:            localStorage user data — must be in USER_DATA_KEYS,
//                        USER_DATA_PREFIXES, or the session blob itself.
//   - DEVICE:            localStorage device prefs that intentionally survive
//                        logout (theme, icon pack, view prefs…).
//   - SESSION_STORAGE:   sessionStorage keys — wiped wholesale by
//                        sessionStorage.clear().
//   - NON_STORAGE:       literals that are not storage keys (event/postMessage
//                        names, DOM/CSS ids, SW cache names, filenames…).
// If this test fails on a literal you added, decide which bucket it belongs
// to — or, if it holds user data, add it to USER_DATA_KEYS in session.ts.

const SRC_DIR = resolve(import.meta.dirname, '..', '..');

const PURGED_LITERALS = new Set(['joidy_session']);
const PURGED_PREFIXES = ['joidy-draft-', 'joidy-goal-draft-'] as const;

const DEVICE_LITERALS = new Set([
  'joidy-theme-mode',
  'joidy-dark-mode',
  'joidy-accent-colors',
  'joidy-icon-pack',
  'joidy-dev-mode',
  'joidy:locale',
  'joidy-timezone',
  'joidy-log-level',
  'joidy-pwa-dismissed',
  'joidy-onboarding-complete',
  'joidy:chunk-reload-at',
  'joidy-visits',
  'joidy_dashboard_tti_ms',
  'joidy-show-frontmatter',
  'joidy-show-trash',
  'joidy-show-hidden',
  'joidy-use-24h-clock',
  'joidy-hide-tags-line',
  'joidy-calendar-prefs',
]);
// persistedState view-prefs namespace — `joidy.<view>.<prop>` survives by
// design (see the comment block above resetSession()).
const DEVICE_PREFIXES = ['joidy.'] as const;

const SESSION_STORAGE_LITERALS = new Set([
  'joidy_chat_messages',
  'joidy_chat_agent_mode',
  'joidy_page_snapshots',
  'joidy_notes_cache',
  'joidy-timers-v1',
  'joidy-stopwatch-v1',
  'joidy_data_notes',
  'joidy_data_streaks',
  'joidy_data_goals',
  'joidy_data_stats',
  'joidy_data_tags',
]);
// Per-share-link collaborator identity keys (#2575) — sessionStorage, scoped
// per token, wiped wholesale by sessionStorage.clear().
const SESSION_STORAGE_PREFIXES = ['joidy-share-name:', 'joidy-share-id:'] as const;

const NON_STORAGE_LITERALS = new Set([
  'joidy-', // CacheStorage prefix filter in clearServiceWorkerCaches()
  'joidy.<view>.<prop>', // doc literal inside a session.ts comment
  'joidy:session-reset',
  'joidy:user-settings-applied', // window event — remote blob applied (#2568)
  'joidy:sync',
  'joidy:register-sync',
  'joidy:skip-waiting',
  'joidy:escape',
  'joidy:editor-upload', // window event — editor command → note-page upload (#2558)
  'joidy:export-notes',
  'joidy:insert-template',
  'joidy:new-goal',
  'joidy:new-streak',
  'joidy:open-settings',
  'joidy:settings-closed',
  'joidy:start-pomodoro',
  'joidy:streaks-updated',
  'joidy:clear-caches',
  'joidy:close-day',
  'joidy:github-connected',
  'joidy:github-disconnected',
  'joidy:spotify-connected',
  'joidy:spotify-disconnected',
  'joidy-oauth', // OAuth popup postMessage type
  'joidy-outbox-sync', // service-worker background-sync tag
  'joidy-focus-rules.json', // download filename
  'joidy-spotlight-overlay', // DOM id
  'joidy-spotlight-dim', // CSS classes / innerHTML fragments
  'joidy-spotlight-full',
  'joidy-spotlight-ring',
  'joidy-*', // doc literal for the CacheStorage wipe in clearServiceWorkerCaches()
  'joidy-cache-*', // doc literal naming legacy SW cache entries
  'joidy_', // YAML frontmatter key prefix (lib/utils/frontmatter.ts, #2529)
  'joidy_*', // doc literal for the frontmatter managed-key prefix
  'joidy_managed', // YAML frontmatter managed flag
  'joidy_generated', // YAML frontmatter generated flag
  'joidy-pair', // device-pairing URI scheme constant (lib/utils/pairing.ts, #2741)
  'joidy-pair://', // pairing deep-link doc literal (#2742)
]);
// Template-literal prefixes that are not storage keys: notification tags,
// service-worker cache names, export filenames, download names.
const NON_STORAGE_PREFIXES = [
  'joidy-alarm-',
  'joidy-timer-',
  'joidy-precache-',
  'joidy-runtime-',
  'joidy-notes-',
  'joidy-diagnostics-', // diagnostics bundle download filename (#2553)
] as const;

function collectSourceFiles(dir: string): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) {
      out.push(...collectSourceFiles(full));
    } else if (/\.(ts|svelte)$/.test(entry) && !/\.test\.(ts|js)$/.test(entry)) {
      out.push(full);
    }
  }
  return out;
}

/** Parses the literal entries of USER_DATA_KEYS out of session.ts itself —
 *  the audit checks behavior AND the actual list, not a hand-copied one. */
function readUserDataKeys(): string[] {
  const src = readFileSync(resolve(import.meta.dirname, 'session.ts'), 'utf8');
  const block = src.match(/const USER_DATA_KEYS = \[([\s\S]*?)\] as const/);
  if (!block) throw new Error('USER_DATA_KEYS block not found in session.ts');
  return [...block[1].matchAll(/'([^']+)'/g)].map((m) => m[1]);
}

function classify(literal: string): string | null {
  if (PURGED_LITERALS.has(literal) || readUserDataKeys().includes(literal)) return 'purged';
  if (PURGED_PREFIXES.some((p) => literal.startsWith(p))) return 'purged';
  if (DEVICE_LITERALS.has(literal)) return 'device';
  if (DEVICE_PREFIXES.some((p) => literal.startsWith(p))) return 'device';
  if (SESSION_STORAGE_LITERALS.has(literal)) return 'session';
  if (SESSION_STORAGE_PREFIXES.some((p) => literal.startsWith(p))) return 'session';
  if (NON_STORAGE_LITERALS.has(literal)) return 'non-storage';
  if (NON_STORAGE_PREFIXES.some((p) => literal.startsWith(p))) return 'non-storage';
  return null;
}

describe('USER_DATA_KEYS audit — no per-user localStorage key escapes the purge (#2284)', () => {
  it('classifies every joidy* literal in non-test source', () => {
    const LITERAL_RE = /['"`](joidy[-_.:][^'"`]*?)['"`]/g;
    const unclassified: string[] = [];
    for (const file of collectSourceFiles(SRC_DIR)) {
      const text = readFileSync(file, 'utf8');
      for (const m of text.matchAll(LITERAL_RE)) {
        // Template literals collapse to their static prefix (`${expr}` cut).
        const literal = m[1].split('${')[0];
        if (!literal) continue;
        if (classify(literal) === null) {
          unclassified.push(`${literal}  (${file.replace(SRC_DIR, 'src')})`);
        }
      }
    }
    expect(
      unclassified,
      'unclassified joidy* literals — add them to the audit lists or to USER_DATA_KEYS'
    ).toEqual([]);
  });

  it('USER_DATA_KEYS actually purges every audited user-data key on logout', () => {
    const userDataKeys = readUserDataKeys();
    expect(userDataKeys).toContain('joidy-alarms-cache-v1');
    expect(userDataKeys).toContain('joidy-focus-session-v2');
    for (const key of userDataKeys) localStorage.setItem(key, 'payload');
    sessionStorage.setItem('joidy_chat_messages', '[]');
    session.logout();
    for (const key of userDataKeys) {
      expect(localStorage.getItem(key), `${key} should be purged`).toBeNull();
    }
    expect(sessionStorage.length).toBe(0);
  });
});
