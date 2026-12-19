import { writable } from 'svelte/store';
import type { Goal } from '$lib/api';

/**
 * Locked scheduling mode contract for the Startup takeover (#1812).
 *
 * `/calendar` is a SvelteKit route component — it cannot declare props, so
 * the takeover communicates the lock through this store instead: the
 * Schedule step sets it right before embedding the calendar view and clears
 * it on teardown. While set, the calendar pins itself to today's day column,
 * hides all navigation chrome, and offers only the chosen goals for
 * placement. Blocks created in this mode are normal `calendar_tasks`, so
 * Google write-back still works when connected.
 */
export interface RitualCalendarLock {
  /** Goals the ritual offers for placement (primary + secondaries). */
  goals: Goal[];
  /** Primary goal id — starred in the locked rail. */
  primaryId: number | null;
  /** Optional per-block routine templates (configurable folder notes,
   * read-only reference). */
  templates: { id: number; title: string }[];
  /** goal_id → template note_id picks. */
  templateNoteIds: Record<number, number>;
  /** Emits the chosen-goal ids that have a block today (timed or all-day
   * "no fixed time") — the takeover's Continue condition. */
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  onScheduledChange?: (scheduledGoalIds: number[]) => void;
}

/** `null` = normal calendar mode. */
export const ritualCalendarLock = writable<RitualCalendarLock | null>(null);
