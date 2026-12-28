import { describe, it, expect } from 'vitest';
import {
  clampSpinValue,
  hmsToMs,
  RING_CIRCUMFERENCE,
  RING_RADIUS,
  ringDashOffset,
  stepSpinValue,
} from './primitives';

describe('ringDashOffset', () => {
  it('returns the full circumference at progress 0 (empty ring)', () => {
    expect(ringDashOffset(0)).toBeCloseTo(RING_CIRCUMFERENCE);
  });

  it('returns 0 at progress 1 (complete ring)', () => {
    expect(ringDashOffset(1)).toBe(0);
  });

  it('returns half the circumference at progress 0.5', () => {
    expect(ringDashOffset(0.5)).toBeCloseTo(RING_CIRCUMFERENCE / 2);
  });

  it('clamps out-of-range progress', () => {
    expect(ringDashOffset(-0.5)).toBeCloseTo(RING_CIRCUMFERENCE);
    expect(ringDashOffset(2)).toBe(0);
  });

  it('honors a custom radius', () => {
    expect(ringDashOffset(1, 10)).toBe(0);
    expect(ringDashOffset(0, 10)).toBeCloseTo(2 * Math.PI * 10);
  });

  it('uses the shared default radius', () => {
    expect(RING_CIRCUMFERENCE).toBeCloseTo(2 * Math.PI * RING_RADIUS);
  });
});

describe('clampSpinValue', () => {
  it('keeps values inside [min, max]', () => {
    expect(clampSpinValue(5, 0, 59)).toBe(5);
  });

  it('clamps above max and below min', () => {
    expect(clampSpinValue(99, 0, 59)).toBe(59);
    expect(clampSpinValue(-3, 0, 59)).toBe(0);
  });

  it('rounds fractional input like the native spinner', () => {
    expect(clampSpinValue(4.6, 0, 59)).toBe(5);
  });

  it('falls back on non-finite input', () => {
    expect(clampSpinValue(NaN, 1, 12)).toBe(1);
    expect(clampSpinValue(NaN, 0, 23, 7)).toBe(7);
  });
});

describe('stepSpinValue', () => {
  it('adds delta within range', () => {
    expect(stepSpinValue(10, 1, 0, 59)).toBe(11);
    expect(stepSpinValue(10, -1, 0, 59)).toBe(9);
  });

  it('clamps at the bounds (no wrap-around, matching the old spinners)', () => {
    expect(stepSpinValue(59, 1, 0, 59)).toBe(59);
    expect(stepSpinValue(0, -1, 0, 59)).toBe(0);
    expect(stepSpinValue(12, 1, 1, 12)).toBe(12);
  });

  it('treats empty/NaN current value as 0', () => {
    expect(stepSpinValue(NaN, 1, 0, 59)).toBe(1);
  });
});

describe('hmsToMs', () => {
  it('converts h:m:s to milliseconds', () => {
    expect(hmsToMs(1, 2, 3)).toBe(3_723_000);
    expect(hmsToMs(0, 5, 0)).toBe(300_000);
  });

  it('treats missing and non-finite fields as 0', () => {
    expect(hmsToMs()).toBe(0);
    expect(hmsToMs(NaN, NaN, NaN)).toBe(0);
  });
});
