import { browser } from '$app/env';
import { derived, writable } from 'svelte/store';
import { api, type RitualSession, type RitualToday } from '$lib/api';
import { SESSION_RESET_EVENT } from './session';
import { logger } from '$lib/utils/logger';

/**
 * Ritual lock (#1809): while today's daily session reports
 * `startup_status: 'pending' | 'in_progress'`, the root layout renders only
 * the Startup takeover — sidebar, header tabs, status-bar actions and the
 * command palette never mount, so no route is reachable by mouse, keyboard
 * shortcut, palette or direct URL.
 *
 * The store is fed by `GET /ritual/today` (lazy session creation, #1808):
 * - on app init (reactive `$isAuthenticated` statement in +layout),
 * - when the window regains focus / the tab becomes visible,
 * - after every takeover mutation (step advance, skip, complete).
 *
 * While the ritual backend is not deployed every call 404s: the store marks
 * itself unavailable and the app simply never locks. All reads are silent —
 * no error toasts from the background poll.
 */

export type RitualLoadState = 'idle' | 'loading' | 'ready' | 'unavailable';

/** Today's daily session, null when unknown or when the backend is absent. */
export const ritualSession = writable<RitualToday | null>(null);
export const ritualLoadState = writable<RitualLoadState>('idle');

/** "Do Startup" re-entry: after skipping, the user can re-open the takeover
 * for the rest of the ritual day; completion or another skip closes it. */
export const takeoverRequested = writable(false);

/** Hard lock — the takeover MUST render (pending/in_progress). */
export const ritualLocked = derived(ritualSession, ($s) => {
  const status = $s?.session.startup_status;
  return status === 'pending' || status === 'in_progress';
});

/** Today was skipped — keeps the persistent "Do Startup" header entry up
 * until the session completes or the day rolls over. */
export const ritualSkippedToday = derived(
  ritualSession,
  ($s) => $s?.session.startup_status === 'skipped'
);

/** Today already has a close recorded — the Close day entry disappears for
 * the rest of the ritual day, but the app itself remains fully usable. */
export const ritualClosedToday = derived(ritualSession, ($s) =>
  Boolean($s?.session.closed_at)
);

/** Manual close is offered only after the Startup was completed or skipped —
 * never while the locked takeover still owns the first-run flow (#1813). */
export const ritualCloseAvailable = derived(ritualSession, ($s) => {
  const status = $s?.session.startup_status;
  return Boolean(
    $s &&
      (status === 'completed' || status === 'skipped') &&
      !$s.session.closed_at
  );
});

/** Whether the takeover overlay is on screen (lock OR manual re-entry). */
export const ritualTakeoverOpen = derived(
  [ritualLocked, takeoverRequested, ritualSession],
  ([$locked, $requested, $today]) => {
    if ($locked) return true;
    // Manual re-entry only makes sense while the day is still actionable —
    // a completed session can never reopen the wizard.
    return $requested && $today !== null && $today.session.startup_status !== 'completed';
  }
);

let refreshInflight: Promise<void> | null = null;

/** Fetch/refresh today's session. Deduplicated + silent. */
export function refreshRitual(): Promise<void> {
  if (refreshInflight) return refreshInflight;
  refreshInflight = (async () => {
    try {
      const session = await api.ritual.today();
      ritualSession.set(session);
      ritualLoadState.set('ready');
    } catch (e) {
      // Backend absent (#1808 not deployed) or network down: never lock,
      // never toast — log only. The poll retries on the next focus event.
      ritualSession.set(null);
      ritualLoadState.set('unavailable');
      logger.warn('[ritual] /ritual/today unavailable:', e);
    }
  })().finally(() => {
    refreshInflight = null;
  });
  return refreshInflight;
}

/** Merge a mutation response into the stored wrapper without a re-fetch —
 * every `POST /ritual/*` returns the bare serialized session, while the lock
 * state lives on the `GET /ritual/today` envelope. */
export function applyRitualSession(session: RitualSession): void {
  ritualSession.update((today) => (today ? { ...today, session } : today));
}

/** Header "Do Startup" entry → re-open the takeover where the session left off. */
export function requestStartup(): void {
  takeoverRequested.set(true);
}

/** Release a manually-opened takeover (after skip — the lock path ignores
 * this: a pending/in_progress session re-locks on its own). */
export function dismissTakeover(): void {
  takeoverRequested.set(false);
}

/** Full reset on logout / session expiry. */
export function resetRitual(): void {
  ritualSession.set(null);
  ritualLoadState.set('idle');
  takeoverRequested.set(false);
}

/**
 * Wire the focus/visibility polling that keeps the lock in sync across
 * devices: switching back to the tab re-reads `/ritual/today`, so a ritual
 * completed elsewhere unlocks this window (and a fresh day re-locks it).
 * Returns the cleanup for the layout's onMount teardown.
 */
export function initRitualPolling(): () => void {
  if (!browser) return () => {};

  const onFocus = () => {
    if (document.visibilityState === 'visible') void refreshRitual();
  };
  const onVisible = () => {
    if (document.visibilityState === 'visible') void refreshRitual();
  };
  const onReset = () => resetRitual();

  window.addEventListener('focus', onFocus);
  document.addEventListener('visibilitychange', onVisible);
  window.addEventListener(SESSION_RESET_EVENT, onReset);

  return () => {
    window.removeEventListener('focus', onFocus);
    document.removeEventListener('visibilitychange', onVisible);
    window.removeEventListener(SESSION_RESET_EVENT, onReset);
  };
}
