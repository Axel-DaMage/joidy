<script lang="ts">
  import { untrack } from 'svelte';
  import GoalRow from './GoalRow.svelte';
  import EmptyState from './EmptyState.svelte';
  import VirtualList from './VirtualList.svelte';
  import { Target } from '$lib/icons';
  import type { Goal, GoalContext, Note } from '$lib/api';
  import type { Tag as TagType } from '$lib/api';
  import { setGoalContext } from '$lib/stores/goalContext';
  import { rise, staggerDelay } from '$lib/utils/motion';
  import { t } from 'svelte-i18n';

  interface Props {
    goals: Goal[];
    /** True while the initial cold-load goals fetch is in flight (#2054). */
    loading?: boolean;
    query: string;
    filter: string | null;
    contextFilter?: GoalContext | null;
    pinned: Set<number>;
    /** Last-opened goal — highlighted so the editor selection survives a
     *  reload (#1673). */
    selectedId?: number | null;
    tags: TagType[];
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
    /** Opens the create-goal form — used by the empty state CTA. */
    onNew?: () => void;
  }

  const {
    goals,
    loading = false,
    query,
    filter,
    contextFilter = null,
    pinned,
    selectedId = null,
    tags,
    notes,
    getGoalColor,
    TEMPORALITY_LABELS,
    STATE_LABELS,
    formatFailConfig,
    onTogglePin,
    onClick,
    onComplete,
    onFail,
    onDelete,
    onArchive,
    onNew,
  }: Props = $props();

  // Set the shared context once so GoalRow can consume tags, notes, callbacks,
  // and label maps without each intermediate level re-forwarding them as props (#351).
  setGoalContext({
    get tags() { return tags; },
    get notes() { return notes; },
    get getGoalColor() { return getGoalColor; },
    get TEMPORALITY_LABELS() { return TEMPORALITY_LABELS; },
    get STATE_LABELS() { return STATE_LABELS; },
    get formatFailConfig() { return formatFailConfig; },
    get onTogglePin() { return onTogglePin; },
    get onClick() { return onClick; },
    get onComplete() { return onComplete; },
    get onFail() { return onFail; },
    get onDelete() { return onDelete; },
    get onArchive() { return onArchive; },
  });

  function filteredGoals(
    goals: Goal[],
    query: string,
    filter: string | null,
    contextFilter: GoalContext | null,
    pinned: Set<number>
  ) {
    let result = goals;
    if (query) {
      const q = query.toLowerCase();
      result = result.filter(g =>
        g.title.toLowerCase().includes(q) ||
        (g.description && g.description.toLowerCase().includes(q))
      );
    }
    if (filter) {
      if (filter === 'COMPLETED') {
        result = result.filter(g => g.state === 'COMPLETED' || g.is_completed);
      } else if (filter === 'PINNED') {
        // Pinned view keeps its semantics but still hides raw inbox captures
        result = result.filter(g => pinned.has(g.id) && g.state !== 'INBOX');
      } else {
        result = result.filter(g => g.state === filter);
      }
    } else {
      // "Todos" filter (filter === null) excludes archived/cancelled goals and
      // untriaged inbox captures (#1200 — inbox lives in its own section)
      result = result.filter(g => g.state !== 'CANCELLED' && g.state !== 'INBOX');
    }
    if (contextFilter) {
      result = result.filter(g => (g.context ?? 'ANY') === contextFilter);
    }
    return [...result].sort((a, b) => {
      const aPinned = pinned.has(a.id) ? 0 : 1;
      const bPinned = pinned.has(b.id) ? 0 : 1;
      if (aPinned !== bPinned) return aPinned - bPinned;
      const prio = (b.priority ?? 0) - (a.priority ?? 0);
      if (prio !== 0) return prio;
      return (b.created_at ?? '').localeCompare(a.created_at ?? '');
    });
  }

  const SEARCH_DEBOUNCE_MS = 300;
  const VIRTUALIZE_THRESHOLD = 50;

  // Debounce free-text query so rapid keystrokes don't re-filter & re-sort
  // the full goal list on every character (#2022).
  let debouncedQuery = $state(untrack(() => query));

  $effect(() => {
    const next = query;
    if (next === untrack(() => debouncedQuery)) return;
    const timer = setTimeout(() => {
      debouncedQuery = next;
    }, SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  });

  const visibleGoals = $derived(
    filteredGoals(goals, debouncedQuery, filter, contextFilter, pinned)
  );
  const useVirtual = $derived(visibleGoals.length > VIRTUALIZE_THRESHOLD);
  // "No goals at all" gets the create CTA; "filters match nothing" gets a
  // plain message (the toolbar owns clearing them).
  const hasAnyGoal = $derived(goals.length > 0);

  let virtualScrollTop = $state(0);

  // Only animate the initial paint of a short list. Once the first non-empty
  // list has painted or any filter input changes, suppress row entrances so
  // filtering never replays staggered transitions (#2022).
  let hasPaintedOnce = false;
  let animateEntrance = $state(true);

  $effect(() => {
    void debouncedQuery;
    void filter;
    void contextFilter;
    virtualScrollTop = 0;
    if (hasPaintedOnce) {
      animateEntrance = false;
    }
  });

  $effect(() => {
    if (visibleGoals.length > 0 && !hasPaintedOnce) {
      hasPaintedOnce = true;
      queueMicrotask(() => {
        animateEntrance = false;
      });
    }
  });
</script>

<div class={['goal-list', { virtual: useVirtual }]} aria-busy={loading && visibleGoals.length === 0}>
  {#if loading && visibleGoals.length === 0}
    <div class="goal-list-skeleton" role="status">
      <span class="visually-hidden">{$t('goalsPage.loading')}</span>
      {#each [0, 1, 2, 3, 4] as i (i)}
        <!-- Shared `m-skeleton` shimmer (motion system, #1657). -->
        <div class="goal-skeleton-row m-skeleton" aria-hidden="true"></div>
      {/each}
    </div>
  {:else if visibleGoals.length === 0}
    {#if !hasAnyGoal && onNew}
      <EmptyState
        title={$t('goalsPage.editorEmptyTitle')}
        message={$t('goalsPage.editorEmptyHint')}
        actionLabel={$t('goalsPage.newGoal')}
        onAction={onNew}
      >
        {#snippet icon()}<Target size={36} />{/snippet}
      </EmptyState>
    {:else}
      <EmptyState message={$t('goalsPage.editorNoMatches')} />
    {/if}
  {:else if useVirtual}
    <VirtualList
      items={visibleGoals}
      itemHeight={64}
      getKey={(goal) => goal.id}
      bind:scrollTop={virtualScrollTop}
    >
      {#snippet children(item)}
        <div class="goal-item goal-item--virtual">
          <GoalRow goal={item} pinned={pinned.has(item.id)} selected={item.id === selectedId} />
        </div>
      {/snippet}
    </VirtualList>
  {:else}
    {#each visibleGoals as goal, i (goal.id)}
      <!-- Staggered rise entrance (shared motion system, #1657). Only runs on
           the initial paint — filtering suppresses replay (#2022). -->
      <div
        class="goal-item"
        in:rise={{
          delay: animateEntrance ? staggerDelay(i, { step: 30 }) : 0,
          duration: animateEntrance ? 300 : 0,
        }}
      >
        <GoalRow {goal} pinned={pinned.has(goal.id)} selected={goal.id === selectedId} />
      </div>
    {/each}
  {/if}
</div>

<style>
  .goal-list {
    min-height: 0;
    min-width: 0;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    padding: var(--s1);
  }
  .goal-list.virtual {
    overflow: hidden;
    gap: 0;
  }
  /* Rows are direct flex children of .goal-list — without flex-shrink:0 they
     would squash instead of overflowing into scroll (mirrors .grow in
     GoalRow). */
  .goal-item {
    flex-shrink: 0;
    min-width: 0;
  }
  .goal-item--virtual {
    padding-bottom: var(--s2);
  }
  .goal-list > :global(.empty-state) {
    margin: auto;
  }
  .goal-list-skeleton {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
  }
  /* Gradient sweep + border-radius come from the shared `m-skeleton`
     utility (app.css); this class only keeps the geometry. */
  .goal-skeleton-row {
    height: 56px;
    flex-shrink: 0;
  }
  @media (max-width: 900px) {
    .goal-list.virtual {
      height: 65vh;
    }
  }
</style>
