<script lang="ts">
  // /goals/review — weekly goal review (#1817).
  //
  // Thin host page for the embeddable GoalReviewFlow component: the daily
  // startup ritual (#1807) will mount the same component inside its locked
  // UI later — this page only adds navigation, the schedule settings strip
  // and the back link.
  import { goto } from '$app/navigation';
  import { resolve } from '$app/paths';
  import { t } from 'svelte-i18n';
  import { ArrowLeft, Settings as SettingsIcon } from '$lib/icons';
    import { api, type GoalReviewStatus } from '$lib/api';
  import { logger } from '$lib/utils/logger';
  import GoalReviewFlow from '$lib/components/GoalReviewFlow.svelte';

  // Status is owned by the flow (bind:) — it fetches on mount and writes back
  // every refresh, so this strip always edits the freshest values.
  let status = $state<GoalReviewStatus | null>(null);
  let settingsOpen = $state(false);
  let savingSettings = $state(false);
  let weekday = $state(0);
  let cap = $state(7);

  const WEEKDAY_KEYS = [
    'weekdayMon',
    'weekdayTue',
    'weekdayWed',
    'weekdayThu',
    'weekdayFri',
    'weekdaySat',
    'weekdaySun',
  ] as const;

  // Sync inputs from the first status load only — re-syncing on every
  // flow-driven refresh would clobber an in-progress edit.
  let inputsSynced = false;
  $effect(() => {
    if (status && !inputsSynced) {
      inputsSynced = true;
      weekday = status.review_weekday;
      cap = status.ritual_active_goal_cap;
    }
  });

  async function saveSettings() {
    if (savingSettings) return;
    savingSettings = true;
    try {
      status = await api.goals.updateReviewSettings({
        review_weekday: weekday,
        ritual_active_goal_cap: cap,
      });
    } catch (e) {
      logger.error('[goal-review] settings save failed:', e);
    } finally {
      savingSettings = false;
    }
  }

  function backToGoals() {
    void goto(resolve('/goals'));
  }
</script>

<svelte:head>
  <title>{$t('goalReview.pageTitle')}</title>
</svelte:head>

<div class="review-page">
  <header class="review-header">
    <a class="btn btn-ghost review-back" href={resolve('/goals')}>
      <ArrowLeft size={14} />
      {$t('goalReview.backToGoals')}
    </a>
    <button
      class="btn btn-ghost btn-icon"
      onclick={() => (settingsOpen = !settingsOpen)}
      title={$t('goalReview.settingsTitle')}
      aria-label={$t('goalReview.settingsTitle')}
      aria-expanded={settingsOpen}
    >
      <SettingsIcon size={15} />
    </button>
  </header>

  {#if settingsOpen && status}
    <div class="review-settings">
      <div class="form-field">
        <label class="label" for="review-weekday">{$t('goalReview.weekdayLabel')}</label>
        <select id="review-weekday" class="input" bind:value={weekday} onchange={saveSettings}>
          {#each WEEKDAY_KEYS as key, i (key)}
            <option value={i}>{$t(`goalReview.${key}`)}</option>
          {/each}
        </select>
      </div>
      <div class="form-field">
        <label class="label" for="review-cap">{$t('goalReview.capSettingLabel')}</label>
        <input
          id="review-cap"
          class="input review-cap-input"
          type="number"
          min="1"
          max="99"
          bind:value={cap}
          onchange={saveSettings}
        />
      </div>
      <span class="review-settings-hint">{$t('goalReview.capHint')}</span>
    </div>
  {/if}

  <div class="review-body">
    <GoalReviewFlow bind:status onFinished={backToGoals} onSkipped={backToGoals} />
  </div>
</div>

<style>
  .review-page {
    height: 100%;
    overflow-y: auto;
    padding: var(--s4) var(--s5);
    display: flex;
    flex-direction: column;
    gap: var(--s4);
  }

  .review-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--s2);
    width: 100%;
    max-width: 880px;
    margin: 0 auto;
  }

  .review-back {
    display: inline-flex;
    align-items: center;
    gap: var(--s2);
    text-decoration: none;
  }

  .review-settings {
    display: flex;
    align-items: flex-end;
    gap: var(--s3);
    flex-wrap: wrap;
    /* Aligned with the GoalReviewFlow column (max-width 880) so the strip
       reads as part of the same centered content axis (#1898). */
    width: 100%;
    max-width: 880px;
    margin: 0 auto;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: var(--s3);
  }

  .review-settings .form-field {
    display: flex;
    flex-direction: column;
    gap: var(--s1);
    min-width: 140px;
  }

  .review-cap-input {
    width: 90px;
  }

  .review-settings-hint {
    font-size: 11px;
    color: var(--text-muted);
    flex: 1 1 200px;
  }

  .review-body {
    flex: 1;
    display: flex;
    flex-direction: column;
  }

  @media (max-width: 640px) {
    .review-page {
      padding: var(--s3);
    }
  }
</style>
