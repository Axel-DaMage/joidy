import { describe, expect, it } from 'vitest';
import type { CalendarEvent } from '$lib/api';
import {
  buildItemsByDay,
  DAY_MINUTES,
  dropTimeAt,
  itemDuration,
  itemTimeRange,
  layoutTimedItems,
  type DayItem,
} from './types';

const item = (over: Partial<DayItem>): DayItem =>
  ({ kind: 'google', allDay: false, time: '06:30 p.m.', startMin: 1110, endMin: 1200, ...over }) as DayItem;

describe('itemTimeRange', () => {
  it('formats both ends in 24h regardless of the locale label', () => {
    expect(itemTimeRange(item({}))).toBe('18:30–20:00');
  });

  it('shows only the start without a real end', () => {
    expect(itemTimeRange(item({ endMin: null }))).toBe('18:30');
    expect(itemTimeRange(item({ endMin: 1110 }))).toBe('18:30');
  });

  it('is null for all-day items', () => {
    expect(itemTimeRange(item({ allDay: true, time: null }))).toBeNull();
  });
});

describe('itemDuration', () => {
  it('formats hours and minutes', () => {
    expect(itemDuration(item({}))).toBe('1h30m');
    expect(itemDuration(item({ endMin: 1155 }))).toBe('45m');
    expect(itemDuration(item({ endMin: 1230 }))).toBe('2h');
    expect(itemDuration(item({ endMin: null }))).toBeNull();
  });
});

describe('dropTimeAt', () => {
  const task = { start_time: '17:00:00', end_time: '18:30:00' };

  it('snaps to the nearest quarter hour', () => {
    expect(dropTimeAt(14 * 60 + 34, null)).toEqual({ start: '14:30', end: null });
  });

  it('keeps the duration', () => {
    expect(dropTimeAt(14 * 60, task)).toEqual({ start: '14:00', end: '15:30' });
  });

  it('keeps the whole block inside the day', () => {
    expect(dropTimeAt(-40, task)).toEqual({ start: '00:00', end: '01:30' });
    expect(dropTimeAt(23 * 60 + 50, task)).toEqual({ start: '22:30', end: '23:59' });
    expect(dropTimeAt(2000, null)).toEqual({ start: '23:45', end: null });
  });
});

describe('layoutTimedItems', () => {
  it('places identical overlapping events in separate lanes', () => {
    const laidOut = layoutTimedItems([
      item({ id: 'a', startMin: 0, endMin: DAY_MINUTES }),
      item({ id: 'b', startMin: 0, endMin: DAY_MINUTES }),
    ]);
    expect(laidOut.map((x) => x.lane)).toEqual([0, 1]);
    expect(laidOut.every((x) => x.lanes === 2)).toBe(true);
  });

  it('keeps non-overlapping events in one lane', () => {
    const laidOut = layoutTimedItems([
      item({ id: 'a', startMin: 60, endMin: 120 }),
      item({ id: 'b', startMin: 120, endMin: 180 }),
    ]);
    expect(laidOut.every((x) => x.lane === 0 && x.lanes === 1)).toBe(true);
  });
});

describe('buildItemsByDay multi-day Google events', () => {
  const event = (over: Partial<CalendarEvent>): CalendarEvent => ({
    google_id: 'g1',
    calendar_id: 'primary',
    summary: 'Retreat',
    description: null,
    location: null,
    status: 'confirmed',
    all_day: true,
    start_at: '2026-03-10T00:00:00Z',
    end_at: '2026-03-13T00:00:00Z',
    html_link: null,
    color: null,
    ...over,
  });

  const build = (events: CalendarEvent[]) =>
    buildItemsByDay(events, [], {
      dtFormatter: new Intl.DateTimeFormat('en-US', { hour: '2-digit', minute: '2-digit' }),
    });

  it('expands an all-day event through its exclusive end date', () => {
    const byDay = build([event({})]);
    expect([...byDay.keys()].sort()).toEqual(['2026-03-10', '2026-03-11', '2026-03-12']);
    expect(byDay.get('2026-03-11')?.[0].label).toBe('Retreat');
  });

  it('keeps a one-day all-day event on only its start day', () => {
    const byDay = build([event({ end_at: '2026-03-11T00:00:00Z' })]);
    expect([...byDay.keys()]).toEqual(['2026-03-10']);
  });

  it('clips a timed continuation ending inside the first minute to one minute', () => {
    const byDay = build([
      event({
        all_day: false,
        start_at: '2026-03-10T12:00:00',
        end_at: '2026-03-12T00:00:30',
      }),
    ]);
    expect(byDay.get('2026-03-12')?.[0].endMin).toBe(1);
  });

  it('treats an exact-midnight end as the end of the previous day', () => {
    const byDay = build([
      event({
        all_day: false,
        start_at: '2026-03-10T12:00:00',
        end_at: '2026-03-12T00:00:00',
      }),
    ]);
    expect(byDay.has('2026-03-12')).toBe(false);
    expect(byDay.get('2026-03-11')?.[0].endMin).toBe(DAY_MINUTES);
  });
});
