import { browser } from '$app/env';
import { derived, writable } from 'svelte/store';
import { api, type Goal, type PersonalStreak } from '$lib/api';
import { getToken, SESSION_RESET_EVENT } from './session';
import { ritualSession } from './ritual';
import { localDayKey } from '$lib/utils/date';
import {
  deriveTodayProgress,
  todayRitualState,
  type TodayProgress,
} from '$lib/utils/today';
import { logger } from '$lib/utils/logger';

/**
 * Day-state machine store (#2519) — the single source of truth for "what's
 * left today". `todayProgress` derives the shared contract:
 *
 *   { ritual: 'pending'|'skipped'|'completed'|'closed',
 *     streaksDone, streaksTotal, goalsDone, goalsTotal,
 *     captureVisible, dayResolved }
 *
 * consumed by the /today page AND by the nav-visibility sibling (#2520), which
 * hides the "Hoy" tab iff `dayResolved === true`. Fail-open is the epic's rule:
 * missing data (`todayData === null`) or an absent ritual backend always
 * resolve to `dayResolved: false` so the entry point never hides on gaps.
 *
 * The store OWNS the fetch (`refreshTodayData`) so consumers can refresh the
 * derivation without mounting /today; the page only pushes optimistic slice
 * updates (`applyStreakUpdate`, `applyGoalUpdate`, `markGoalChecked`) after its
 * own mutations. `joidy:streaks-updated` listeners elsewhere already trigger
 * `refreshTodayData` via the page's handler.
 */

export interface TodayData {
  streaks: PersonalStreak[];
  goals: Goal[];
  /** Goal ids assigned to today via the planning board. */
  assignmentIds: number[];
  /** Goal ids with a day-check row for today (#2518). */
  checkedGoalIds: number[];
  /**
   * Whether `GET/POST /goals/{id}/checkin` answered (PR #2543 / #2518). Gates
   * the per-row check-off button — until that API ships the goals panel keeps
   * display-only behavior and `checkedGoalIds` stays empty.
   */
  dayChecksSupported: boolean;
}

export const todayData = writable<TodayData | null>(null);

/** The contract #2520 consumes. Never resolves on missing data. */
export const todayProgress = derived(
  [ritualSession, todayData],
  ([$ritual, $data]): TodayProgress => {
    const ritual = todayRitualState($ritual?.session ?? null);
    if (!$data) {
      return {
        ritual,
        streaksDone: 0,
        streaksTotal: 0,
        goalsDone: 0,
        goalsTotal: 0,
        captureVisible: ritual !== 'closed',
        dayResolved: false,
      };
    }
    return deriveTodayProgress({
      session: $ritual?.session ?? null,
      streaks: $data.streaks,
      goals: $data.goals,
      assignmentIds: $data.assignmentIds,
      checkedGoalIds: $data.checkedGoalIds,
    });
  }
);

let refreshInflight: Promise<void> | null = null;

/**
 * Fetch every slice the derivation needs. Deduplicated and silent — failures
 * keep the last-known snapshot (fail-open), matching the ritual store. The
 * day-checks probe doubles as feature detection: a 404 (or any failure) marks
 * `dayChecksSupported: false` until the next refresh.
 */
export function refreshTodayData(force = false): Promise<void> {
  if (!browser || !getToken()) return Promise.resolve();
  if (refreshInflight) {
    if (!force) return refreshInflight;
    return refreshInflight.then(() => refreshTodayData(true));
  }
  refreshInflight = (async () => {
    const day = localDayKey(new Date());
    try {
      const assignmentsPromise = api.planning
        .getAssignments(day)
        .then((res) => res.goal_ids)
        .catch((e) => {
          logger.warn('[today] planning assignments unavailable:', e);
          return [] as number[];
        });
      const dayChecksPromise = api.goals
        .dayChecks(day, { silent: true })
        .then((res) => ({ supported: true, ids: res.goal_ids }))
        .catch((e) => {
          // Expected while the #2518 backend is not deployed (404); also
          // covers offline — either way the goals panel stays display-only.
          logger.warn('[today] goal day-checks unavailable:', e);
          return { supported: false, ids: [] as number[] };
        });
      const [streaks, goals, assignmentIds, dayChecks] = await Promise.all([
        api.personalStreaks.list(),
        api.goals.list(0, 200),
        assignmentsPromise,
        dayChecksPromise,
      ]);
      todayData.set({
        streaks,
        goals,
        assignmentIds,
        checkedGoalIds: dayChecks.ids,
        dayChecksSupported: dayChecks.supported,
      });
    } catch (e) {
      // Streaks/goals list failed: keep last-known data (fail-open).
      logger.warn('[today] data refresh failed:', e);
    }
  })().finally(() => {
    refreshInflight = null;
  });
  return refreshInflight;
}

/**
 * Wire the background refresh that keeps `dayResolved` fresh when the user
 * never mounts /today (#2520 — the nav rail consumes the flag from every
 * route). Mirrors `initRitualPolling`: window focus / tab-visible re-reads
 * the snapshot so changes made on other devices propagate, and
 * `joidy:streaks-updated` re-syncs after check-ins from other surfaces
 * (streaks page, widgets). The boot-time read is the layout's auth-gated
 * effect. Returns the cleanup for the layout's onMount teardown.
 */
export function initTodayDataPolling(): () => void {
  if (!browser) return () => {};

  // Bursts (focus + visibilitychange landing together) already share the
  // inflight read inside refreshTodayData; the 30s floor stops rapid
  // alt-tabbing from re-fetching — same cadence footerStats uses (#2532).
  const POLL_INTERVAL_MS = 30_000;
  let lastPollAt = Date.now();
  const poll = () => {
    if (document.visibilityState !== 'visible') return;
    const now = Date.now();
    if (now - lastPollAt < POLL_INTERVAL_MS) return;
    lastPollAt = now;
    void refreshTodayData();
  };
  // User-paced event (a check-in on another surface): refresh immediately —
  // unthrottled, still deduplicated by refreshTodayData's inflight guard.
  const onStreaksUpdated = () => void refreshTodayData();

  window.addEventListener('focus', poll);
  document.addEventListener('visibilitychange', poll);
  window.addEventListener('joidy:streaks-updated', onStreaksUpdated);

  return () => {
    window.removeEventListener('focus', poll);
    document.removeEventListener('visibilitychange', poll);
    window.removeEventListener('joidy:streaks-updated', onStreaksUpdated);
  };
}

/** Merge a streak mutation response (check-in/uncheck) into the snapshot. */
export function applyStreakUpdate(updated: PersonalStreak): void {
  todayData.update((d) =>
    d ? { ...d, streaks: d.streaks.map((s) => (s.id === updated.id ? updated : s)) } : d
  );
}

/** Merge a goal mutation response into the snapshot. */
export function applyGoalUpdate(updated: Goal): void {
  todayData.update((d) =>
    d ? { ...d, goals: d.goals.map((g) => (g.id === updated.id ? updated : g)) } : d
  );
}

/** Optimistic day-check bookkeeping after `POST /goals/{id}/checkin`. */
export function markGoalChecked(id: number): void {
  todayData.update((d) =>
    d && !d.checkedGoalIds.includes(id)
      ? { ...d, checkedGoalIds: [...d.checkedGoalIds, id] }
      : d
  );
}

/** Optimistic un-check after `DELETE /goals/{id}/checkin` (mis-tap path). */
export function markGoalUnchecked(id: number): void {
  todayData.update((d) =>
    d ? { ...d, checkedGoalIds: d.checkedGoalIds.filter((g) => g !== id) } : d
  );
}

/** A 404 on a check-in mutation means the #2518 backend is not deployed —
 * fall back to display-only until the next refresh re-probes. */
export function markDayChecksUnsupported(): void {
  todayData.update((d) => (d ? { ...d, dayChecksSupported: false } : d));
}

/** Full reset on logout / session expiry. */
export function resetTodayData(): void {
  todayData.set(null);
}

if (browser) {
  window.addEventListener(SESSION_RESET_EVENT, resetTodayData);
}
