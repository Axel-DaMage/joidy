import type { Component } from 'svelte';

/**
 * Pure logic behind the timers shared primitives (ProgressRing, TimeSpinBox)
 * — kept component-free so it stays unit-testable (#2092).
 */

/** One ghost preset chip for PresetChips. Callers may carry extra payload
 *  fields (minutes, awardXp, day lists) — `T` is handed back via onSelect. */
export interface PresetChipOption {
  id: string;
  label: string;
  icon?: Component | undefined;
}

/** Ring geometry shared by every ProgressRing consumer: an 80×80 viewBox with
 *  r=34 and a 5px stroke. Consumers scale via CSS size, not geometry. */
export const RING_RADIUS = 34;
export const RING_CIRCUMFERENCE = 2 * Math.PI * RING_RADIUS;

/** `stroke-dashoffset` for a progress ring: progress 0 → full offset (empty),
 *  1 → 0 (complete). Progress is clamped to [0, 1]. */
export function ringDashOffset(
  progress: number,
  radius: number = RING_RADIUS,
): number {
  const p = Math.max(0, Math.min(1, progress));
  return 2 * Math.PI * radius * (1 - p);
}

/** Clamp a spin-box value into [min, max]; non-finite input falls back to
 *  `fallback` (defaults to `min`). */
export function clampSpinValue(
  value: number,
  min: number,
  max: number,
  fallback: number = min,
): number {
  const v = Number.isFinite(value) ? value : fallback;
  return Math.max(min, Math.min(max, Math.round(v)));
}

/** One chevron step on a spin-box: adds `delta` to the current value (treating
 *  empty/NaN as 0) and clamps into [min, max] — matches the old native number
 *  spinner semantics. */
export function stepSpinValue(
  value: number,
  delta: number,
  min: number,
  max: number,
): number {
  return clampSpinValue((value || 0) + delta, min, max);
}

/** Hours/minutes/seconds → milliseconds. Non-finite fields count as 0. */
export function hmsToMs(h: number = 0, m: number = 0, s: number = 0): number {
  const n = (v: number) => (Number.isFinite(v) ? v : 0);
  return (n(h) * 3600 + n(m) * 60 + n(s)) * 1000;
}

/** Free-form duration text → milliseconds, or null when the input is not a
 *  plain duration. Accepted shapes: "25" (minutes), "1:30" (minutes:seconds)
 *  and "1:30:00" (hours:minutes:seconds). Fields are digit-only; overflow like
 *  "0:90" is allowed and treated exactly like hmsToMs would. The caller owns
 *  the ≥1s floor and the empty-input state. */
export function parseDuration(text: string): number | null {
  const parts = text.trim().split(':');
  if (parts.length === 0 || parts.length > 3) return null;
  if (parts.some((p) => !/^\d+$/.test(p))) return null;
  const [a = 0, b = 0, c = 0] = parts.map(Number);
  if (parts.length === 1) return a * 60_000;
  if (parts.length === 2) return hmsToMs(0, a, b);
  return hmsToMs(a, b, c);
}
