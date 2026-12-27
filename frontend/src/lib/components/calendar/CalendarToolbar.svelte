<script lang="ts">
  /**
   * Calendar card toolbar (#1271): range navigation, search, layer toggles,
   * AI plan trigger and quick actions. Locked ritual mode (#1812) keeps only
   * day navigation — the view itself stays pinned to one column.
   */
  import {
    ChevronLeft,
    ChevronRight,
    Search,
    Flame,
    EyeOff,
    Sparkles,
    Target,
    Plus,
  } from '$lib/icons';
  import { t } from 'svelte-i18n';

  /* eslint-disable prefer-const -- destructure includes $bindable props rebound inside this component; must stay let */
  let {
    locked,
    rangeLabel,
    heatmap,
    showMetrics,
    planLoading,
    searchQuery = $bindable(''),
    onPrev,
    onNext,
    onToday,
    onToggleHeatmap,
    onToggleMetrics,
    onSuggestPlan,
    onOpenInPlanning,
    onNewEvent,
  }: {
    locked: boolean;
    rangeLabel: string;
    heatmap: boolean;
    showMetrics: boolean;
    planLoading: boolean;
    searchQuery?: string;
    onPrev: () => void;
    onNext: () => void;
    onToday: () => void;
    onToggleHeatmap: () => void;
    onToggleMetrics: () => void;
    onSuggestPlan: () => void;
    onOpenInPlanning: () => void;
    onNewEvent: () => void;
  } = $props();
</script>

<div class="calendar-toolbar">
  {#if locked}
    <!-- Locked mode (#1812): day navigation is allowed so blocks can
         land on any day — the view itself stays pinned to one column. -->
    <button
      class="btn btn-ghost nav-btn nav-btn-icon"
      onclick={onPrev}
      aria-label={$t('calendar.prevRange')}
    >
      <ChevronLeft size={16} />
    </button>
    <span class="month-label">{rangeLabel}</span>
    <button
      class="btn btn-ghost nav-btn nav-btn-icon"
      onclick={onNext}
      aria-label={$t('calendar.nextRange')}
    >
      <ChevronRight size={16} />
    </button>
    <button class="btn btn-ghost nav-btn" onclick={onToday}>{$t('calendar.today')}</button>
    <span class="caption locked-toolbar-note">{$t('ritual.schedule.lockedNote')}</span>
  {:else}
    <button
      class="btn btn-ghost nav-btn nav-btn-icon"
      onclick={onPrev}
      aria-label={$t('calendar.prevRange')}
    >
      <ChevronLeft size={16} />
    </button>
    <span class="month-label">{rangeLabel}</span>
    <button
      class="btn btn-ghost nav-btn nav-btn-icon"
      onclick={onNext}
      aria-label={$t('calendar.nextRange')}
    >
      <ChevronRight size={16} />
    </button>
    <button class="btn btn-ghost nav-btn" onclick={onToday}>{$t('calendar.today')}</button>

    <div class="search-box">
      <Search size={12} class="search-icon" />
      <input
        class="input search-input"
        type="search"
        bind:value={searchQuery}
        placeholder={$t('calendar.searchPlaceholder')}
        aria-label={$t('calendar.searchPlaceholder')}
      />
    </div>

    <button
      class="btn btn-ghost nav-btn nav-btn-icon"
      class:toggled={heatmap}
      onclick={onToggleHeatmap}
      title={$t('calendar.heatmapHint')}
      aria-pressed={heatmap}
      aria-label={$t('calendar.heatmap')}
    >
      <Flame size={14} />
    </button>
    <button
      class="btn btn-ghost nav-btn nav-btn-icon"
      class:toggled={!showMetrics}
      onclick={onToggleMetrics}
      title={$t('calendar.metricsToggleHint')}
      aria-pressed={showMetrics}
      aria-label={$t('calendar.metricsToggle')}
    >
      <EyeOff size={14} />
    </button>
    <button
      class="btn btn-ghost nav-btn nav-btn-icon plan-btn"
      onclick={onSuggestPlan}
      disabled={planLoading}
      title={$t('calendar.planSuggestHint')}
      aria-label={$t('calendar.planSuggest')}
    >
      <span class={planLoading ? 'spin' : ''}><Sparkles size={14} /></span>
    </button>

    <button
      class="btn btn-ghost nav-btn nav-btn-icon"
      onclick={onOpenInPlanning}
      title={$t('calendar.openInPlanning')}
      aria-label={$t('calendar.openInPlanning')}
    >
      <Target size={14} />
    </button>
    <button
      class="btn btn-ghost nav-btn nav-btn-icon"
      onclick={onNewEvent}
      title={$t('calendar.editor.newEvent')}
      aria-label={$t('calendar.editor.newEvent')}
    >
      <Plus size={14} />
    </button>
  {/if}
</div>

<style>
  .calendar-toolbar {
    display: flex;
    align-items: center;
    gap: 6px;
    margin-bottom: var(--s2);
    flex-shrink: 0;
    flex-wrap: wrap;
  }

  .month-label {
    flex: 0 1 auto;
    min-width: 120px;
    text-align: center;
    font-weight: 600;
    font-size: 13px;
    text-transform: capitalize;
  }

  .nav-btn {
    padding: 4px 8px;
  }

  /* Icon-only ghost buttons share the standard icon-button metrics (#2091):
     ~28px box, icon 14–16px — above the 24px a11y floor and consistent with
     the icon buttons used across the app. */
  .nav-btn-icon {
    width: 28px;
    height: 28px;
    padding: 0;
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }

  .nav-btn.toggled {
    color: var(--xp);
    background: color-mix(in srgb, var(--xp) 14%, transparent);
  }

  .search-box {
    position: relative;
    display: flex;
    align-items: center;
    margin-left: auto;
  }

  .search-box :global(.search-icon) {
    position: absolute;
    left: 7px;
    color: var(--text-muted);
    pointer-events: none;
  }

  .search-input {
    font-size: 11px;
    padding: var(--s1) var(--s2) var(--s1) 22px;
    width: 170px;
  }

  .plan-btn {
    display: flex;
    align-items: center;
    gap: 4px;
  }

  .spin {
    animation: spin 1s linear infinite;
    display: inline-flex;
  }

  @keyframes spin {
    from {
      transform: rotate(0deg);
    }
    to {
      transform: rotate(360deg);
    }
  }

  /* ── Locked ritual mode (#1812) ───────────────────────────────────────── */
  .locked-toolbar-note {
    margin-left: auto;
    font-style: italic;
  }

  @media (prefers-reduced-motion: reduce) {
    .spin {
      animation: none;
    }
  }
</style>
