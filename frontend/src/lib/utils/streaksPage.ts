import type { PersonalStreak } from '$lib/api';
import { localDayKey, parseLocalDate } from '$lib/utils/date';

// Pure helpers shared by the /streaks route and its extracted components
// (#1271). No $t() here — locale-dependent labels stay in the .svelte files.

export function streakLabel(n: number): string {
  if (n === 0) return '0';
  return String(n);
}

// Completion detection — `target_date` is a date-only `YYYY-MM-DD` string;
// comparing local day keys avoids the UTC-midnight parse that shifted the
// target one day early in UTC−N zones (#1306).
export function isStreakCompleted(s: PersonalStreak): boolean {
  if (!s.target_date) return false;
  return localDayKey(new Date()) >= s.target_date.slice(0, 10);
}

export function getDaysForCompletion(s: PersonalStreak): string {
  if (!s.target_date || !s.start_date) return '';
  const start = parseLocalDate(s.start_date);
  const target = parseLocalDate(s.target_date);
  const diffTime = Math.abs(target.getTime() - start.getTime());
  const totalDays = Math.floor(diffTime / (1000 * 60 * 60 * 24)) + 1;
  return `${s.current_streak}/${totalDays}`;
}

// Streak milestones that are shareable.
export const STREAK_MILESTONES = [7, 30, 100, 365];

export function isStreakMilestone(s: PersonalStreak): boolean {
  return STREAK_MILESTONES.includes(s.current_streak);
}
