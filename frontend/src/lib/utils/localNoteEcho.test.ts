import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { markNoteLocallySaved, isLocalNoteEcho } from './localNoteEcho';

describe('localNoteEcho', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-01-01T00:00:00Z'));
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('treats unknown, nullish and non-finite ids as non-echoes', () => {
    expect(isLocalNoteEcho(12345)).toBe(false);
    expect(isLocalNoteEcho(null)).toBe(false);
    expect(isLocalNoteEcho(undefined)).toBe(false);
    expect(isLocalNoteEcho(Number.NaN)).toBe(false);
  });

  it('suppresses echoes of notes saved in this page within the window', () => {
    markNoteLocallySaved(1001);
    expect(isLocalNoteEcho(1001)).toBe(true);
    vi.advanceTimersByTime(9_000);
    expect(isLocalNoteEcho(1001)).toBe(true);
  });

  it('lets echoes through again once the window expires', () => {
    markNoteLocallySaved(1002);
    vi.advanceTimersByTime(10_001);
    expect(isLocalNoteEcho(1002)).toBe(false);
  });

  it('ignores non-finite marks and keeps the registry bounded', () => {
    markNoteLocallySaved(Number.NaN);
    expect(isLocalNoteEcho(Number.NaN)).toBe(false);
    for (let id = 2000; id < 2250; id++) markNoteLocallySaved(id);
    expect(isLocalNoteEcho(2249)).toBe(true);
    expect(isLocalNoteEcho(2000)).toBe(false);
  });
});