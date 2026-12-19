<script lang="ts">
  import { totalXP, currentStreak, nextStageXP } from '$lib/stores/gamification';
  import { notes } from '$lib/stores/notes';
  import { t } from 'svelte-i18n';
</script>

<div class="widget-centered">
  <div class="stats-row">
    <div class="stat">
      <span class="stat-value mono">{$currentStreak}</span>
      <span class="stat-label label">{$t('home.days')}</span>
    </div>
    <div class="stat-divider"></div>
    <div class="stat">
      {#if $nextStageXP}
        <span class="stat-value mono">{$totalXP.toLocaleString()}</span>
        <span class="stat-label label">{$t('home.xp')}</span>
      {:else}
        <span class="stat-value mono" style="color: var(--text-primary);">MAX</span>
        <span class="stat-label label">{$t('home.xp')}</span>
      {/if}
    </div>
    <div class="stat-divider"></div>
    <div class="stat">
      <span class="stat-value mono">{$notes.length}</span>
      <span class="stat-label label">{$t('home.notes')}</span>
    </div>
  </div>
</div>

<style>
  .widget-centered {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 8px;
    width: 100%;
    padding: 10px 0;
  }

  .stats-row {
    display: flex;
    align-items: center;
    gap: var(--s4);
    width: 100%;
    max-width: 240px;
  }

  .stat {
    display: flex;
    flex-direction: column;
    align-items: center;
    flex: 1;
    gap: 2px;
  }
  .stat-value {
    font-size: 20px;
    font-weight: 300;
    color: var(--text-primary);
    line-height: 1;
  }
  .stat-divider {
    width: 1px;
    height: 32px;
    background: var(--border);
  }

  /* ── Responsive ── */
  @media (max-width: 768px) {
    .stats-row {
      gap: var(--s2);
      max-width: 100%;
    }

    .stat-value {
      font-size: 16px;
    }

    .stat-divider {
      height: 24px;
    }
  }

  @media (max-width: 480px) {
    .stats-row {
      gap: var(--s1);
    }

    .stat-value {
      font-size: 14px;
    }
  }
</style>
