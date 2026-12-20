<script lang="ts">
  import {
    totalXP,
    currentStreak,
    streakFreezes,
    freezeBusy,
    freezeStreak,
  } from '$lib/stores/gamification';
  import { notes } from '$lib/stores/notes';
  import XPBar from '$lib/components/XPBar.svelte';
  import { Snowflake } from '$lib/icons';
  import { t } from 'svelte-i18n';
</script>

<div class="widget-centered">
  <div class="stats-row">
    <div class="stat">
      <span class="stat-value mono">{$currentStreak}</span>
      <span class="stat-label label">{$t('home.days')}</span>
      <!-- Global activity-streak freeze (#1828): consumes one stocked freeze.
           Hidden entirely would be a dead end — always rendered, clearly
           disabled when no freezes are stocked or a request is in flight. -->
      <button
        class="freeze-btn"
        onclick={() => void freezeStreak()}
        disabled={$streakFreezes <= 0 || $freezeBusy}
        title={$streakFreezes > 0
          ? $t('gamification.freezeTitle')
          : $t('gamification.freezeEmpty')}
        aria-label={$t('gamification.freezeAction')}
      >
        <Snowflake size={10} />
        <span class="mono">{$streakFreezes}</span>
      </button>
    </div>
    <div class="stat-divider"></div>
    <div class="stat">
      <span class="stat-value mono">{$totalXP.toLocaleString()}</span>
      <span class="stat-label label">{$t('home.xp')}</span>
    </div>
    <div class="stat-divider"></div>
    <div class="stat">
      <span class="stat-value mono">{$notes.length}</span>
      <span class="stat-label label">{$t('home.notes')}</span>
    </div>
  </div>
  <XPBar />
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

  /* Streak-freeze control (#1828) — subtle pill under the streak counter. */
  .freeze-btn {
    display: flex;
    align-items: center;
    gap: 3px;
    margin-top: 2px;
    padding: 1px 6px;
    background: transparent;
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-muted);
    font-size: 9px;
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .freeze-btn:hover:not(:disabled) {
    border-color: var(--xp);
    color: var(--xp);
  }
  .freeze-btn:disabled {
    opacity: 0.45;
    cursor: not-allowed;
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
