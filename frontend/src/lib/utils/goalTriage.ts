import type { Goal, GoalContext } from '$lib/api';

/**
 * Inbox triage helpers (#1200).
 *
 * Inbox goals (state='INBOX') are low-friction captures waiting to be
 * classified. Triage picks an energy context and a coarse priority level
 * which maps onto the fine-grained `priority` numeric field (#1097,
 * higher wins, 0-99) so triaged items land in sensible queue positions.
 */

export type GoalPriorityLabel = 'P0' | 'P1' | 'P2' | 'P3';
export type GoalPrioritySelection = 'NONE' | GoalPriorityLabel;
export type InboxPriority = GoalPriorityLabel;

/** Coarse priority levels → numeric `priority` (higher = more urgent). */
export const GOAL_PRIORITY_VALUES: Record<GoalPriorityLabel, number> = {
  P0: 90,
  P1: 50,
  P2: 10,
  P3: 1,
};

export const INBOX_PRIORITY_VALUES = GOAL_PRIORITY_VALUES;

export const GOAL_PRIORITY_OPTIONS: GoalPrioritySelection[] = ['NONE', 'P0', 'P1', 'P2', 'P3'];

export const GOAL_CONTEXTS: GoalContext[] = ['ANY', 'MORNING', 'NIGHT'];
export const INBOX_PRIORITIES: InboxPriority[] = ['P0', 'P1', 'P2', 'P3'];

export function inboxGoals(goals: Goal[]): Goal[] {
  return goals.filter((g) => g.state === 'INBOX');
}

export function inboxCount(goals: Goal[]): number {
  return inboxGoals(goals).length;
}

/**
 * Auto-hide rule (#2089): the Inbox tab is only useful while there are
 * captures waiting to be triaged. An empty inbox gets no header tab, and a
 * `?tab=inbox` deep link falls back to the editor instead of stranding the
 * user on a dead view.
 */
export function inboxTabVisible(goals: Goal[]): boolean {
  return inboxCount(goals) > 0;
}

/**
 * Coarse priority label for a numeric score. Thresholds are the midpoints
 * between canonical triage scores, so custom values land in the nearest bucket.
 */
export function goalPriorityLabel(priority: number | null | undefined): GoalPriorityLabel {
  const p = priority ?? 0;
  if (p >= 70) return 'P0';
  if (p >= 30) return 'P1';
  if (p >= 6) return 'P2';
  return 'P3';
}

export function goalPrioritySelection(priority: number | null | undefined): GoalPrioritySelection {
  return (priority ?? 0) > 0 ? goalPriorityLabel(priority) : 'NONE';
}

export function goalPriorityScore(priority: GoalPrioritySelection): number {
  return priority === 'NONE' ? 0 : GOAL_PRIORITY_VALUES[priority];
}

/** Suggested triage priority for an inbox goal, reflecting its stored value. */
export function suggestedInboxPriority(priority: number | null | undefined): InboxPriority {
  return goalPriorityLabel(priority);
}

/** Payload sent when moving an inbox goal into the active execution queue. */
export function triagePayload(context: GoalContext, priority: InboxPriority) {
  return {
    state: 'ACTIVE' as const,
    context,
    priority: INBOX_PRIORITY_VALUES[priority],
  };
}
