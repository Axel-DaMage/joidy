import { describe, it, expect } from 'vitest';
import { MOOD_SCALE, moodEmoji, moodSlots } from './mood';
import { localDayKey } from './date';

describe('MOOD_SCALE', () => {
  it('covers scores 1–5 in ascending order', () => {
    expect(MOOD_SCALE.map((m) => m.score)).toEqual([1, 2, 3, 4, 5]);
    for (const m of MOOD_SCALE) expect(m.emoji.length).toBeGreaterThan(0);
  });
});

describe('moodEmoji', () => {
  it('returns the emoji for a valid score', () => {
    expect(moodEmoji(1)).toBe(MOOD_SCALE[0].emoji);
    expect(moodEmoji(5)).toBe(MOOD_SCALE[4].emoji);
  });

  it('returns the fallback for missing or out-of-range scores', () => {
    expect(moodEmoji(null)).toBe('·');
    expect(moodEmoji(undefined)).toBe('·');
    expect(moodEmoji(0)).toBe('·');
    expect(moodEmoji(6)).toBe('·');
    expect(moodEmoji(null, '')).toBe('');
  });
});

describe('moodSlots', () => {
  const today = new Date(2026, 4, 15, 12, 0, 0); // May 15 2026, local noon
  const key = (offset: number) => {
    const d = new Date(today);
    d.setDate(d.getDate() - offset);
    return localDayKey(d);
  };

  it('returns one slot per day ending today, oldest first', () => {
    const slots = moodSlots([], 7, today);
    expect(slots).toHaveLength(7);
    expect(slots[6].date).toBe(key(0));
    expect(slots[0].date).toBe(key(6));
    expect(slots.every((s) => s.score === null)).toBe(true);
  });

  it('maps entries to their day and leaves gaps as null', () => {
    const entries = [
      { entry_date: key(0), score: 4 },
      { entry_date: key(3), score: 2 },
      { entry_date: key(6), score: 5 },
    ];
    const slots = moodSlots(entries, 7, today);
    expect(slots.map((s) => s.score)).toEqual([5, null, null, 2, null, null, 4]);
  });

  it('ignores entries outside the window and parses date-only prefixes', () => {
    const entries = [
      { entry_date: key(10), score: 1 }, // outside the 7-day window
      { entry_date: `${key(1)}T23:59:00`, score: 3 }, // datetime form still maps
    ];
    const slots = moodSlots(entries, 7, today);
    expect(slots.map((s) => s.score)).toEqual([null, null, null, null, null, 3, null]);
  });

  it('handles duplicate day entries by keeping the last score', () => {
    const entries = [
      { entry_date: key(0), score: 2 },
      { entry_date: key(0), score: 5 },
    ];
    const slots = moodSlots(entries, 7, today);
    expect(slots[6].score).toBe(5);
  });
});
