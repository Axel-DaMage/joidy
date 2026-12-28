import { describe, expect, it } from 'vitest';
import { dropTimeAt, itemDuration, itemTimeRange, type DayItem } from './types';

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
