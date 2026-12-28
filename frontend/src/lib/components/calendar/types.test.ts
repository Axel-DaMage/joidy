import { describe, expect, it } from 'vitest';
import { itemDuration, itemTimeRange, type DayItem } from './types';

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
