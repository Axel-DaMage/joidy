// Status-bar stats polling (#1271 — extracted from +layout.svelte).
// Owns the goals/streaks refresh loop that feeds the footer pills: a 60s
// interval, a forced refresh on window focus / tab-visible /
// `joidy:streaks-updated`, plus the boot-time pingActivity/loadStats probes.
// initFooterStats() returns a cleanup the layout calls on destroy.
import { derived, get, writable } from 'svelte/store';
import { t } from 'svelte-i18n';
import { resolve } from '$app/paths';
import { api, type Goal, type PersonalStreak } from '$lib/api';
import {
  currentStreak,
  loadStats,
  pingActivity,
  showNotification,
} from '$lib/stores/gamification';
import { getCachedData, setCachedData } from '$lib/utils/userSettings';
import {
  pickTopStreak,
  streakTierFor,
  streakTierIcon,
} from '$lib/utils/streakTier';
import { logger } from '$lib/utils/logger';

export const pendingTasks = writable(0);
export const pendingStreaks = writable(0);

// #1662 — the status-bar streak pill is persistent (not only when a
// check-in is pending) and evolves through milestone tiers. It binds to
// whichever streak is ahead: the daily-activity streak from gamification
// or the longest-running active personal streak.
export const topStreak = writable<PersonalStreak | null>(null);

// #1662 — the status-bar streak pill binds to whichever streak is ahead:
// the daily-activity streak from gamification or the longest-running active
// personal streak. The icon itself evolves with the tier: spark → kindling
// → flame → blaze → trophy (#257: dynamic name → DynamicIcon).
export const displayStreak = derived(
  [currentStreak, topStreak],
  ([$currentStreak, $topStreak]) =>
    Math.max($currentStreak, $topStreak?.current_streak ?? 0)
);
export const streakTier = derived(displayStreak, ($displayStreak) =>
  streakTierFor($displayStreak)
);
export const streakPillIcon = derived(streakTier, ($streakTier) =>
  streakTierIcon($streakTier)
);

export function initFooterStats(): () => void {
  // Pending-streak reminder cadence (#1900): while check-ins stay pending the
  // reminder re-fires at most once per interval instead of once per session;
  // the timestamp re-arms as soon as nothing is pending.
  const STREAK_REMINDER_INTERVAL_MS = 30 * 60 * 1000;
  let lastStreakReminderAt = 0;
  let lastFooterStatsFetch = 0;
  let lastStatsLoad = 0;

  // #1545 — the goals/streaks fetches are independent, so they run in
  // parallel, and concurrent triggers (focus + visibilitychange + the 60s
  // interval + joidy:streaks-updated can fire together) share one
  // in-flight run instead of stacking duplicate requests. Silent: this is
  // a background poll — failures are logged, not toasted.
  let footerStatsInflight: Promise<void> | null = null;

  const loadFooterStats = (force = false): Promise<void> => {
    if (document.visibilityState !== 'visible') return Promise.resolve();

    const now = Date.now();
    if (!force && now - lastFooterStatsFetch < 30000) return Promise.resolve();
    lastFooterStatsFetch = now;
    if (footerStatsInflight) return footerStatsInflight;

    const cachedGoals = getCachedData<Goal[]>('goals');
    const cachedStreaks = getCachedData<PersonalStreak[]>('streaks');
    if (cachedGoals) {
      // Untriaged inbox captures don't count as pending tasks (#1200)
      pendingTasks.set(
        cachedGoals.filter((goal: Goal) => !goal.is_completed && goal.state !== 'INBOX')
          .length
      );
    }
    if (cachedStreaks) {
      pendingStreaks.set(
        cachedStreaks.filter(
          (streak: PersonalStreak) => !streak.today_checked && !streak.is_archived
        ).length
      );
      topStreak.set(pickTopStreak(cachedStreaks));
    }

    footerStatsInflight = Promise.all([
      api.goals
        .list(undefined, undefined, undefined, { silent: true })
        .then((goals) => {
          pendingTasks.set(
            goals.filter((goal) => !goal.is_completed && goal.state !== 'INBOX').length
          );
          setCachedData('goals', goals);
        })
        .catch((e) => logger.error('[layout] goals list failed:', e)),
      api.personalStreaks
        .list({ include_archived: false }, { silent: true })
        .then((streaks) => {
          const newPendingStreaks = streaks.filter(
            (streak) => !streak.today_checked && !streak.is_archived
          ).length;
          pendingStreaks.set(newPendingStreaks);
          topStreak.set(pickTopStreak(streaks));
          setCachedData('streaks', streaks);

          // Periodic reminder (#1900): re-notify every
          // STREAK_REMINDER_INTERVAL_MS while streaks remain pending
          // instead of once per session; re-arms when none are pending.
          if (newPendingStreaks === 0) {
            lastStreakReminderAt = 0;
          } else if (Date.now() - lastStreakReminderAt >= STREAK_REMINDER_INTERVAL_MS) {
            lastStreakReminderAt = Date.now();
            showNotification(
              get(t)('layout.pendingStreaksToday', { values: { count: newPendingStreaks } }),
              'info',
              resolve('/streaks')
            );
          }
        })
        .catch((e) => logger.error('[layout] personal streaks list failed:', e)),
    ])
      .then(() => {})
      .finally(() => {
        footerStatsInflight = null;
      });
    return footerStatsInflight;
  };

  const throttledPing = async () => {
    const lastPing = localStorage.getItem('joidy-last-ping');
    if (lastPing) {
      const elapsed = Date.now() - parseInt(lastPing, 10);
      if (elapsed < 6 * 60 * 60 * 1000) return;
    }
    try {
      await pingActivity();
      localStorage.setItem('joidy-last-ping', Date.now().toString());
    } catch (e) {
      logger.error('[layout] pingActivity failed:', e);
    }
  };

  const throttledLoadStats = async () => {
    const now = Date.now();
    if (now - lastStatsLoad < 5 * 60 * 1000) return;
    lastStatsLoad = now;
    try {
      await loadStats();
    } catch (e) {
      logger.error('[layout] loadStats failed:', e);
    }
  };

  const init = async () => {
    loadFooterStats().catch(() => {});
    throttledLoadStats();
    throttledPing();
  };
  requestAnimationFrame(() => init());

  const handleStreaksUpdated = () => {
    loadFooterStats().catch((e) => logger.error('[layout] footer stats refresh failed:', e));
  };

  const handleWindowFocus = () => {
    if (document.visibilityState === 'visible') {
      loadFooterStats(true).catch((e) =>
        logger.error('[layout] footer stats refresh failed:', e)
      );
    }
  };

  const handleVisibilityChange = () => {
    if (document.visibilityState === 'visible') {
      if (Date.now() - lastFooterStatsFetch > 60000) {
        loadFooterStats(true).catch((e) =>
          logger.error('[layout] footer stats refresh failed:', e)
        );
      }
    }
  };

  window.addEventListener('joidy:streaks-updated', handleStreaksUpdated);
  window.addEventListener('focus', handleWindowFocus);
  document.addEventListener('visibilitychange', handleVisibilityChange);

  const statsInterval = setInterval(() => {
    loadFooterStats().catch((e) => logger.error('[layout] footer stats refresh failed:', e));
  }, 60000);

  return () => {
    clearInterval(statsInterval);
    window.removeEventListener('joidy:streaks-updated', handleStreaksUpdated);
    window.removeEventListener('focus', handleWindowFocus);
    document.removeEventListener('visibilitychange', handleVisibilityChange);
  };
}
