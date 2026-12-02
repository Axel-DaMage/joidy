import { localDayKey } from '$lib/utils/date';

/**
 * Shared mood scale (1–5) used by the dashboard widget, the analytics
 * empty-state picker and the Spotify now-playing card. Single source of truth
 * so every entry point shows the same faces in the same order (#1510).
 */
export interface MoodOption {
  score: number;
  emoji: string;
}

export const MOOD_SCALE: readonly MoodOption[] = [
  { score: 1, emoji: '😞' },
  { score: 2, emoji: '😟' },
  { score: 3, emoji: '😐' },
  { score: 4, emoji: '🙂' },
  { score: 5, emoji: '😄' },
];

/** Emoji for a stored score, or the fallback glyph for days without entry. */
export function moodEmoji(score: number | null | undefined, fallback = '·'): string {
  return MOOD_SCALE.find((m) => m.score === score)?.emoji ?? fallback;
}

export interface MoodSlot {
  /** Local `YYYY-MM-DD` day key. */
  date: string;
  /** Score logged that day, or null when the day has no entry. */
  score: number | null;
}

/**
 * Fixed-size window of the last `days` calendar days (oldest → today), mapping
 * each day to its logged mood score. `entries` may be sparse; days without an
 * entry come back as `score: null` so the UI can render an empty dot.
 *
 * `today` is injectable for tests — it anchors the window at local noon via
 * `localDayKey`, matching how the backend buckets `entry_date`.
 */
export function moodSlots(
  entries: { entry_date: string; score: number }[],
  days = 7,
  today: Date = new Date(),
): MoodSlot[] {
  const byDay = new Map<string, number>();
  for (const e of entries) {
    byDay.set(e.entry_date.slice(0, 10), e.score);
  }
  const slots: MoodSlot[] = [];
  for (let i = days - 1; i >= 0; i--) {
    const d = new Date(today);
    d.setDate(d.getDate() - i);
    const key = localDayKey(d);
    slots.push({ date: key, score: byDay.get(key) ?? null });
  }
  return slots;
}
