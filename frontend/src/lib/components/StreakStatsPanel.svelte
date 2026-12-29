<script lang="ts">
  import type { StreakStats } from '$lib/api';
  import { ChartNoAxesColumn, Calendar } from '$lib/icons';
    import { t } from 'svelte-i18n';

  const { stats = null }: { stats?: StreakStats | null } = $props();
</script>

{#if stats}
  <div class="stats-panel">
    <div class="stats-header">
      <ChartNoAxesColumn size={12} />
      <span>{$t('streakStats.summary')}</span>
    </div>

    <div class="stats-grid">
      <div class="stat-block">
        <span class="stat-val mono">{stats.total_active}</span>
        <span class="stat-lbl">{$t('streakStats.active')}</span>
      </div>
      <div class="stat-block">
        <span class="stat-val mono">{stats.total_archived}</span>
        <span class="stat-lbl">{$t('streakStats.archived')}</span>
      </div>
      <div class="stat-block">
        <span class="stat-val mono">{stats.longest_ever}</span>
        <span class="stat-lbl">{$t('streakStats.record')}</span>
      </div>
    </div>

    {#if stats.longest_name}
      <div class="longest-info">
        <span class="longest-label">{$t('streakStats.longestStreak')}</span>
        <span class="longest-name mono">{stats.longest_name}</span>
        <span class="longest-days">{$t('streakStats.days', { values: { count: stats.longest_ever } })}</span>
      </div>
    {/if}

    <div class="tracker-row">
      <Calendar size={11} />
      <span>{$t('streakStats.daysTracked', { values: { count: stats.days_tracked } })}</span>
      <span class="sep">·</span>
      <span>{$t('streakStats.totalCheckins', { values: { count: stats.total_checkins } })}</span>
    </div>
  </div>
{/if}

<style>
  .stats-panel {
    display: flex;
    flex-direction: column;
    gap: var(--s3_5);
    padding: var(--s4);
    width: 100%;
    box-sizing: border-box;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
  }

  .stats-header {
    display: flex;
    align-items: center;
    gap: var(--s1_5);
    font-size: 10px;
    font-family: var(--font-mono);
    color: var(--text-muted);
    letter-spacing: 0.1em;
    text-transform: uppercase;
  }

  .stats-grid {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: var(--s2);
  }

  @media (max-width: 480px) {
    .stats-grid {
      grid-template-columns: repeat(3, 1fr);
      gap: var(--s1);
    }
    .stat-block {
      padding: var(--s1_5) var(--s0_5);
    }
    .stat-val {
      font-size: 15px;
    }
  }

  @media (max-width: 360px) {
    .stats-grid {
      grid-template-columns: 1fr;
      gap: var(--s1_5);
    }
  }

  .stat-block {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s0_5);
    padding: var(--s2) var(--s1);
    background: var(--elevated);
    border-radius: var(--r);
    border: 1px solid var(--border-light);
  }

  .stat-val {
    font-size: 18px;
    font-weight: 600;
    color: var(--text-primary);
    line-height: 1;
  }

  .stat-lbl {
    font-size: 9px;
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.05em;
  }

  .longest-info {
    display: flex;
    align-items: center;
    gap: var(--s1_5);
    font-size: 11px;
    padding: var(--s2) var(--s2_5);
    background: var(--elevated);
    border-radius: var(--r);
    border: 1px solid var(--border-light);
  }

  .longest-label {
    color: var(--text-muted);
  }
  .longest-name {
    color: var(--text-primary);
    font-size: 12px;
  }
  .longest-days {
    color: var(--xp);
    margin-left: auto;
    font-size: 11px;
    font-weight: 600;
  }

  .tracker-row {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: var(--s1_5);
    font-size: 10px;
    color: var(--text-muted);
  }

  .sep {
    opacity: 0.3;
  }
</style>
