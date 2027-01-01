/**
 * Integration connection-health watch (#2515).
 *
 * The backend sweeps configured integrations every few minutes and
 * persists per-provider states in `system_config` — `connected`,
 * `needs_reauth`, `error`, `not_configured`. It broadcasts a
 * `integration_health` WebSocket event on transitions; this store holds the
 * last-known map, polls `GET /integrations/health` as a fallback (app
 * closed at detection time, missed broadcast), and toasts once per
 * degradation episode.
 *
 * Dedup is per-episode: the backend only broadcasts `degraded` once per
 * episode (`notified` latch), and a localStorage seen-map keyed by
 * `name:state:since` makes the poll path toast exactly once too — a dead
 * grant discovered while the app was closed still surfaces on next open
 * ("or on next app focus" in the issue). `not_configured` never toasts:
 * an intentional disconnect looks identical to never-set-up (#2237).
 */
import { derived, get, writable } from 'svelte/store';
import { browser } from '$app/env';
import { t } from 'svelte-i18n';
import { resolve } from '$app/paths';
import {
  api,
  type IntegrationHealthEntry,
  type IntegrationHealthState,
} from '$lib/api';
import { SESSION_RESET_EVENT, isAuthenticated } from './session';
import { queueNotificationIfActive } from './focusMode';
import { recordNotification } from './notifications';
import { logger } from '$lib/utils/logger';

export const integrationHealth = writable<Record<string, IntegrationHealthEntry>>({});
export const lastHealthCheckAt = writable<string | null>(null);

/** Names of integrations currently in a degraded state — drives the
 * persistent (non-toast) indicators in the status bar and Settings rail. */
export const degradedIntegrations = derived(integrationHealth, (map) =>
  Object.entries(map)
    .filter(([, e]) => e.state === 'needs_reauth' || e.state === 'error')
    .map(([name]) => name)
);

// 5-minute cadence — matches googleSession's poll and the backend sweep
// interval; the WS push covers the gap.
const POLL_MS = 5 * 60 * 1000;

// Episode dedup: `name → "state|since"` of the episode already toasted on
// this client. Persisted so an episode detected while the app was closed
// toasts once on the next open — and never again.
const SEEN_KEY = 'joidy-integration-health-seen';

let timer: ReturnType<typeof setInterval> | null = null;
let onVisible: (() => void) | null = null;
let unsubscribeAuth: (() => void) | null = null;

function loadSeen(): Record<string, string> {
  if (!browser) return {};
  try {
    const raw = localStorage.getItem(SEEN_KEY);
    if (!raw) return {};
    const parsed: unknown = JSON.parse(raw);
    return typeof parsed === 'object' && parsed !== null ? (parsed as Record<string, string>) : {};
  } catch {
    return {};
  }
}

function markSeen(name: string, entry: { state: string; since: string | null }): void {
  const seen = loadSeen();
  seen[name] = `${entry.state}|${entry.since ?? ''}`;
  try {
    localStorage.setItem(SEEN_KEY, JSON.stringify(seen));
  } catch {
    /* best-effort persistence — in-memory dedup still applies this session */
  }
}

function episodeSeen(name: string, entry: { state: string; since: string | null }): boolean {
  return loadSeen()[name] === `${entry.state}|${entry.since ?? ''}`;
}

function isDegraded(state: IntegrationHealthState): boolean {
  return state === 'needs_reauth' || state === 'error';
}

/** Display name for a provider key (github → GitHub) via i18n, raw key as
 * fallback so unknown/future providers still render sanely. */
function providerLabel(name: string): string {
  const key = `integrations.health.names.${name}`;
  const label = get(t)(key);
  return label === key ? name : label;
}

function toastDegraded(name: string, entry: { state: string; since: string | null }): void {
  if (episodeSeen(name, entry)) return;
  markSeen(name, entry);
  const label = providerLabel(name);
  queueNotificationIfActive(
    get(t)(
      entry.state === 'needs_reauth'
        ? 'integrations.health.reauth'
        : 'integrations.health.disconnected',
      { values: { name: label } }
    ),
    'error',
    `${resolve('/settings')}#integrations`
  );
}

function applyEntries(entries: Record<string, IntegrationHealthEntry>): void {
  integrationHealth.set(entries);
  for (const [name, entry] of Object.entries(entries)) {
    if (isDegraded(entry.state)) toastDegraded(name, entry);
  }
}

/** Pull the persisted health snapshot. Silent — a background poll must not
 * re-toast apiErrors.network on every tick (#2285, same as googleSession). */
export async function refreshIntegrationHealth(): Promise<void> {
  if (!browser) return;
  try {
    const res = await api.integrations.health({ silent: true });
    lastHealthCheckAt.set(res.checked_at);
    applyEntries(res.integrations ?? {});
  } catch (e) {
    // API unreachable — keep last known state; the next tick retries.
    logger.warn('[integrationHealth] health fetch failed:', e);
  }
}

/** WebSocket `integration_health` message — update the affected entry.
 * `degraded` toasts once per episode; `recovered` clears the indicator and
 * records the recovery in the notification-center history (no toast). */
export function applyIntegrationHealthEvent(msg: {
  type?: string;
  event?: string;
  integration?: string;
  state?: IntegrationHealthState;
  since?: string | null;
}): void {
  if (!msg.integration || !msg.state) return;
  const name = msg.integration;
  const entry: IntegrationHealthEntry = {
    state: msg.state,
    since: msg.since ?? null,
    notified: msg.event === 'degraded',
  };
  integrationHealth.update((map) => ({ ...map, [name]: entry }));
  if (msg.event === 'degraded') {
    toastDegraded(name, entry);
  } else if (msg.event === 'recovered') {
    recordNotification(
      get(t)('integrations.health.recovered', { values: { name: providerLabel(name) } }),
      'info',
      `${resolve('/settings')}#integrations`
    );
  }
}

function startWatch(): void {
  if (timer) return;
  onVisible = () => {
    if (document.visibilityState === 'visible') void refreshIntegrationHealth();
  };
  void refreshIntegrationHealth();
  timer = setInterval(() => void refreshIntegrationHealth(), POLL_MS);
  document.addEventListener('visibilitychange', onVisible);
}

function stopWatch(): void {
  if (onVisible) {
    document.removeEventListener('visibilitychange', onVisible);
    onVisible = null;
  }
  if (timer) {
    clearInterval(timer);
    timer = null;
  }
}

/** Mount-time watch: subscribes to the session and only polls while
 * authenticated — every tick on the login screen or a public /shared/*
 * page is a guaranteed 401 (#2686). Login starts the immediate fetch +
 * interval + tab-focus re-check; logout tears them down (the session is
 * set to null before SESSION_RESET_EVENT fires). A re-init replaces the
 * previous subscription instead of leaking it (#2296). Returns the
 * cleanup. */
export function initIntegrationHealthWatch(): () => void {
  if (!browser) return () => {};
  unsubscribeAuth?.();
  stopWatch();
  const sub = isAuthenticated.subscribe((authed) => {
    if (authed) startWatch();
    else stopWatch();
  });
  unsubscribeAuth = sub;
  return () => {
    sub();
    if (unsubscribeAuth === sub) unsubscribeAuth = null;
    stopWatch();
  };
}

// The health map is account-scoped — drop it on session reset like every
// other user-data cache so a re-login can't inherit another user's state.
// The seen-map key is registered in USER_DATA_KEYS (session.ts) and wiped
// by the same reset path.
if (browser) {
  window.addEventListener(SESSION_RESET_EVENT, () => {
    integrationHealth.set({});
    lastHealthCheckAt.set(null);
    try {
      localStorage.removeItem(SEEN_KEY);
    } catch {
      /* storage unavailable */
    }
  });
}
