import { beforeEach, describe, expect, it } from 'vitest';
import { get } from 'svelte/store';
import type { RitualSession, RitualToday } from '$lib/api';
import { resetRitual, ritualCloseAvailable, ritualSession } from './ritual';

function makeSession(overrides: Partial<RitualSession> = {}): RitualSession {
  return {
    id: 1,
    user_id: 1,
    day: '2026-12-08',
    startup_status: 'completed',
    startup_step: 'launch',
    startup_started_at: null,
    startup_completed_at: '2026-12-08T08:00:00Z',
    skipped_at: null,
    closed_at: null,
    close_mode: null,
    plan: null,
    retro_line: null,
    created_at: null,
    updated_at: null,
    ...overrides,
  };
}

function makeToday(overrides: Partial<RitualToday> = {}): RitualToday {
  return {
    session: makeSession(),
    ritual_day: '2026-12-08',
    cutoff_hour: 4,
    steps: ['checkin', 'choose', 'schedule', 'launch'],
    yesterday_open: false,
    previous_session: null,
    ...overrides,
  };
}

describe('ritualCloseAvailable', () => {
  beforeEach(() => resetRitual());

  it('is hidden while the session is unknown or the backend is unavailable', () => {
    expect(get(ritualCloseAvailable)).toBe(false);
  });

  it.each(['pending', 'in_progress'] as const)(
    'is never available while startup_status is %s',
    (startup_status) => {
      ritualSession.set(
        makeToday({ session: makeSession({ startup_status }) }),
      );
      expect(get(ritualCloseAvailable)).toBe(false);
    },
  );

  it.each(['completed', 'skipped'] as const)(
    'is available after startup_status is %s and the day is open',
    (startup_status) => {
      ritualSession.set(
        makeToday({ session: makeSession({ startup_status }) }),
      );
      expect(get(ritualCloseAvailable)).toBe(true);
    },
  );

  it('disappears for the rest of the ritual day once closed', () => {
    ritualSession.set(
      makeToday({
        session: makeSession({
          closed_at: '2026-12-08T20:00:00Z',
          close_mode: 'manual',
        }),
      }),
    );
    expect(get(ritualCloseAvailable)).toBe(false);
  });
});
