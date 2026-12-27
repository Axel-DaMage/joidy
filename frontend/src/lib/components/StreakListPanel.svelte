<script lang="ts">
  import { Plus, Archive, Search, Flame } from '$lib/icons';
        import StreakListItem from './StreakListItem.svelte';
  import EmptyState from './EmptyState.svelte';
  import { rise, staggerDelay } from '$lib/utils/motion';
  import type { PersonalStreak } from '$lib/api';
  import { t } from 'svelte-i18n';

  interface Props {
    streaks: PersonalStreak[];
    filteredStreaks: PersonalStreak[];
    loading: boolean;
    error: string;
    selectedId: number | null;
    searchQuery: string;
    showArchived: boolean;
    doneCount: number;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    streakLabel: (n: number) => string;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    freqLabel: (s: PersonalStreak) => string;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    isStreakCompleted: (s: PersonalStreak) => boolean;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    getDaysForCompletion: (s: PersonalStreak) => string;
    onToggleArchive: () => void;
    onCreate: () => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onSelect: (id: number) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onEdit: (streak: PersonalStreak) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onDelete: (id: number) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onFail?: (id: number) => void;
  }

  /* eslint-disable prefer-const -- destructure includes $bindable props rebound inside this component; must stay let */
  let {
    filteredStreaks,
    loading,
    error,
    selectedId,
    searchQuery = $bindable(''),
    showArchived = $bindable(false),
    doneCount,
    streakLabel,
    freqLabel,
    isStreakCompleted,
    getDaysForCompletion,
    onToggleArchive,
    onCreate,
    onSelect,
    onEdit,
    onDelete,
    onFail = undefined,
  }: Props = $props();
  /* eslint-enable prefer-const */
</script>

<div class="list-panel">
  <div class="list-header">
    <div class="list-header-top">
      <div>
        <h1 class="list-title">{$t('streakList.title')}</h1>
        <span class="list-sub mono">
          {#if loading}{$t('streakList.loading')}
          {:else if showArchived}{$t('streakList.archivedCount', {
            values: { count: filteredStreaks.length },
          })}
          {:else}{$t('streakList.todayProgress', {
            values: { done: doneCount, total: filteredStreaks.length },
          })}
          {/if}
        </span>
      </div>
      <div class="header-actions">
        <button
          class="header-action-btn"
          class:active={showArchived}
          onclick={onToggleArchive}
          title={showArchived ? $t('streakList.showActive') : $t('streakList.showArchived')}
          aria-label={showArchived
            ? $t('streakList.showActiveLabel')
            : $t('streakList.showArchivedLabel')}
        >
          <Archive size={13} />
        </button>
        <button class="new-btn" onclick={onCreate} aria-label={$t('streakList.createNew')}>
          <Plus size={13} />
        </button>
      </div>
    </div>

    <div class="search-row">
      <Search size={12} />
      <input
        class="search-input"
        bind:value={searchQuery}
        placeholder={$t('streakList.searchPlaceholder')}
        aria-label={$t('streakList.searchPlaceholder')}
      />
    </div>
  </div>

  <div class="list-body">
    {#if error}
      <div class="error-msg">{error}</div>
    {:else if loading}
      <div
        class="list-skeleton"
        role="status"
        aria-busy="true"
        aria-label={$t('streakList.loading')}
      >
        <span class="visually-hidden">{$t('streakList.loading')}</span>
        {#each [0, 1, 2, 3, 4] as i (i)}
          <!-- Shared `m-skeleton` shimmer (motion system, #1657). -->
          <div class="streak-skeleton-row m-skeleton" aria-hidden="true"></div>
        {/each}
      </div>
    {:else if filteredStreaks.length === 0}
      <EmptyState
        message={$t('streakList.emptyMessage')}
        actionLabel={$t('streakList.emptyAction')}
        onAction={onCreate}
      >
        {#snippet icon()}<Flame size={24} />{/snippet}
      </EmptyState>
    {:else}
      {#each filteredStreaks as streak, i (streak.id)}
        <!-- Staggered rise entrance (shared motion system, #1657). -->
        <div
          class="streak-slot"
          in:rise={{ delay: staggerDelay(i, { step: 25 }), duration: 260 }}
        >
          <StreakListItem
            {streak}
            selected={selectedId === streak.id}
            {streakLabel}
            {freqLabel}
            {isStreakCompleted}
            {getDaysForCompletion}
            onSelect={onSelect}
            onEdit={onEdit}
            onDelete={onDelete}
            onFail={onFail}
          />
        </div>
      {/each}
    {/if}
  </div>
</div>

<style>
  .list-panel {
    display: flex; flex-direction: column;
    height: 100%;
  }

  .list-header {
    padding: 20px 16px 12px;
    display: flex; flex-direction: column; gap: 10px;
    border-bottom: 1px solid var(--border-light);
    flex-shrink: 0;
  }

  .list-header-top {
    display: flex; align-items: flex-start; justify-content: space-between;
  }

  .header-actions {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .list-title {
    font-size: 20px; font-weight: 700; color: var(--text-primary);
    letter-spacing: -0.02em;
  }
  .list-sub { font-size: 11px; color: var(--text-muted); }

  .new-btn {
    width: 32px; height: 32px;
    display: flex; align-items: center; justify-content: center;
    background: var(--xp); color: var(--xp-contrast-text, var(--bg));
    border: 1px solid var(--xp); border-radius: var(--r);
    cursor: pointer;
  }
  .new-btn:hover { opacity: 0.85; transform: scale(1.05); }

  .header-action-btn {
    width: 32px; height: 32px;
    display: flex; align-items: center; justify-content: center;
    background: var(--surface); color: var(--text-primary);
    border: 1px solid var(--border); border-radius: var(--r);
    cursor: pointer; transition: all 0.15s;
  }
  .header-action-btn:hover { background: var(--elevated); border-color: var(--text-muted); transform: scale(1.05); }
  .header-action-btn.active { background: var(--elevated); border-color: var(--text-muted); }

  .search-row {
    display: flex; align-items: center; gap: 8px;
    padding: 6px 10px;
    background: var(--surface); border: 1px solid var(--border);
    border-radius: var(--r); color: var(--text-muted);
    transition: border-color 0.15s;
  }
  .search-row:focus-within { border-color: var(--text-muted); }

  .search-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }
  .search-input {
    flex: 1; background: none; border: none; outline: none;
    color: var(--text-primary); font-size: 12px;
  }

  .list-body {
    flex: 1; overflow: hidden; padding: 8px;
    display: flex; flex-direction: column; gap: 4px;
  }
  /* Entrance wrapper — keeps rows full-size inside the flex column. */
  .streak-slot {
    flex-shrink: 0;
    min-width: 0;
  }
  .list-skeleton {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  /* Gradient sweep + border-radius come from the shared `m-skeleton`
     utility (app.css); this class only keeps the geometry. */
  .streak-skeleton-row {
    height: 54px;
    flex-shrink: 0;
  }
</style>
