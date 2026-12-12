import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup, fireEvent, waitFor } from '@testing-library/svelte';

vi.mock('$app/env', () => ({ browser: true, dev: false }));

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    mood: {
      today: vi.fn(),
      history: vi.fn(),
      stats: vi.fn(),
      create: vi.fn(),
    },
  },
}));

vi.mock('$lib/api', () => ({ api: apiMock }));

vi.mock('$lib/utils/logger', () => ({
  logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() },
}));

import MoodPicker from './MoodPicker.svelte';
import { todayMood, moodHistory, moodStats } from '$lib/stores/mood';
import type { MoodEntry } from '$lib/api';

function makeEntry(overrides: Partial<MoodEntry> = {}): MoodEntry {
  return {
    id: 1,
    user_id: 1,
    score: 4,
    note: null,
    entry_date: '2026-05-15',
    created_at: '2026-05-15T10:00:00',
    updated_at: '2026-05-15T10:00:00',
    ...overrides,
  };
}

describe('MoodPicker (#1510)', () => {
  beforeEach(() => {
    cleanup();
    vi.clearAllMocks();
    todayMood.set(null);
    moodHistory.set([]);
    moodStats.set({ average: 0, streak: 0, total_entries: 0, notes_correlation: 0 });
    apiMock.mood.history.mockResolvedValue([]);
    apiMock.mood.stats.mockResolvedValue({
      average: 0,
      streak: 0,
      total_entries: 0,
      notes_correlation: 0,
    });
    apiMock.mood.create.mockImplementation(async ({ score, note }) =>
      makeEntry({ score, note })
    );
  });

  it('renders one button per mood score', () => {
    const { container } = render(MoodPicker, {});
    expect(container.querySelectorAll('.mood-btn')).toHaveLength(5);
  });

  it('logs the tapped score through the mood API', async () => {
    const { container } = render(MoodPicker, {});
    const buttons = container.querySelectorAll<HTMLButtonElement>('.mood-btn');
    await fireEvent.click(buttons[3]);
    await waitFor(() => {
      expect(apiMock.mood.create).toHaveBeenCalledWith({ score: 4, note: null });
    });
  });

  it('marks the already-logged score as selected', () => {
    todayMood.set(makeEntry({ score: 2 }));
    const { container } = render(MoodPicker, {});
    const buttons = container.querySelectorAll<HTMLButtonElement>('.mood-btn');
    expect(buttons[1].classList.contains('selected')).toBe(true);
    expect(buttons[1].getAttribute('aria-pressed')).toBe('true');
    expect(buttons[0].classList.contains('selected')).toBe(false);
  });

  it('preserves the existing note when changing the score', async () => {
    todayMood.set(makeEntry({ score: 3, note: '♪ Artist — Track' }));
    const { container } = render(MoodPicker, {});
    const buttons = container.querySelectorAll<HTMLButtonElement>('.mood-btn');
    await fireEvent.click(buttons[4]);
    await waitFor(() => {
      expect(apiMock.mood.create).toHaveBeenCalledWith({
        score: 5,
        note: '♪ Artist — Track',
      });
    });
  });

  it('does not re-post when the already-logged score is tapped again', async () => {
    todayMood.set(makeEntry({ score: 3 }));
    const { container } = render(MoodPicker, {});
    const buttons = container.querySelectorAll<HTMLButtonElement>('.mood-btn');
    await fireEvent.click(buttons[2]);
    // Give any async path a tick to run.
    await new Promise((r) => setTimeout(r, 0));
    expect(apiMock.mood.create).not.toHaveBeenCalled();
  });

  it('calls onlogged after a successful save', async () => {
    const onlogged = vi.fn();
    const { container } = render(MoodPicker, { onlogged });
    const buttons = container.querySelectorAll<HTMLButtonElement>('.mood-btn');
    await fireEvent.click(buttons[4]);
    await waitFor(() => expect(onlogged).toHaveBeenCalledWith(5));
  });
});
