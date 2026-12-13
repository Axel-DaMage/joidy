import { getContext, setContext } from 'svelte';
import type { Goal, Note, Tag } from '$lib/api';

/**
 * Shared context for goal-related components, eliminating prop drilling
 * through GoalList → GoalRow (#351). The parent page sets this once and
 * GoalRow reads whatever it needs via getContext.
 */
export interface GoalContextValue {
  tags: Tag[];
  notes: Note[];
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  getGoalColor: (goal: Goal) => string;
  TEMPORALITY_LABELS: Record<string, string>;
  STATE_LABELS: Record<string, string>;
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  formatFailConfig: (config: string) => string;
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  onTogglePin: (id: number) => void;
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  onClick: (goal: Goal) => void;
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  onComplete?: (id: number) => void;
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  onFail?: (id: number) => void;
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  onDelete?: (goal: Goal) => void;
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  onArchive?: (id: number) => void;
}

const KEY = Symbol('goal-context');

export function setGoalContext(ctx: GoalContextValue): void {
  setContext(KEY, ctx);
}

export function getGoalContext(): GoalContextValue | undefined {
  return getContext<GoalContextValue>(KEY);
}
