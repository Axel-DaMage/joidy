<script lang="ts">
  /**
   * Manual Close day flow (#1813). The button lives in the global app header;
   * the command palette opens the same flow through CLOSE_DAY_REQUEST_EVENT.
   * Closing is deliberately non-blocking: once the session is closed this
   * entry disappears for the ritual day, while every other app surface keeps
   * working exactly as before.
   */
  import { onMount } from 'svelte';
  import { t } from 'svelte-i18n';
  import Sunset from 'lucide-svelte/icons/sunset';
  import CircleCheck from 'lucide-svelte/icons/circle-check';
  import ListTodo from 'lucide-svelte/icons/list-todo';
  import Sparkles from 'lucide-svelte/icons/sparkles';
  import History from 'lucide-svelte/icons/history';
  import { api, type Goal, type RitualPlan } from '$lib/api';
  import ModalDialog from '$lib/components/ModalDialog.svelte';
  import { logger } from '$lib/utils/logger';
  import { showNotification } from '$lib/stores/notifications';
  import {
    applyRitualSession,
    refreshRitual,
    ritualCloseAvailable,
  } from '$lib/stores/ritual';
  import {
    buildCloseDaySummary,
    CLOSE_DAY_REQUEST_EVENT,
    plannedGoalIds,
    type CloseDaySummary,
  } from './closeDay';

  let confirmOpen = $state(false);
  let summaryOpen = $state(false);
  let busy = $state(false);
  let retroLine = $state('');
  let summary = $state<CloseDaySummary | null>(null);

  function openConfirm(): void {
    if (!$ritualCloseAvailable || busy) return;
    confirmOpen = true;
  }

  function closeConfirm(): void {
    if (busy) return;
    confirmOpen = false;
  }

  function closeSummary(): void {
    summaryOpen = false;
  }

  function countLabel(value: number | null): string {
    return value === null ? '—' : String(value);
  }

  async function loadGoalsForSummary(
    plan: RitualPlan | null | undefined,
  ): Promise<Goal[] | null> {
    if (plannedGoalIds(plan).length === 0) return [];
    try {
      // The default page size is 100; use the API maximum so a large goal
      // library cannot push a planned goal out of the recap calculation.
      return await api.goals.list(0, 1000, undefined, { silent: true });
    } catch (e) {
      // The close itself already succeeded — the recap degrades to the
      // backend-provided fields (or dashes) instead of failing the flow.
      logger.warn('[ritual] close summary goal fetch failed:', e);
      return null;
    }
  }

  async function loadCloseXp(closedAt: string | null): Promise<number | null> {
    try {
      // Compatibility path for backends that award ritual XP without embedding
      // it in the close response: the gamification feed is invalidated by the
      // award itself, so the newest ritual_day_closed event reflects this close.
      const events = await api.gamification.events(10, { silent: true });
      const closeTime = closedAt
        ? Date.parse(closedAt)
        : Number.NEGATIVE_INFINITY;
      const event = events.find(
        (item) =>
          item.type === 'ritual_day_closed' &&
          (Number.isNaN(closeTime) || Date.parse(item.at) >= closeTime - 1000),
      );
      return event?.xp ?? null;
    } catch (e) {
      logger.warn('[ritual] close summary XP fetch failed:', e);
      return null;
    }
  }

  async function confirmClose(): Promise<void> {
    if (busy || !$ritualCloseAvailable) return;
    busy = true;
    try {
      const retro = retroLine.trim();
      // No `day` is sent: the backend resolves the current ritual day and
      // records close_mode=manual. Past-day closes belong to Startup step 0.
      const response = await api.ritual.close(
        retro ? { retro_line: retro } : {},
        // The flow owns its localized error toast; suppress the API client's
        // generic one to avoid double notification noise.
        { silent: true },
      );
      applyRitualSession(response);
      const [goals, xpFallback] = await Promise.all([
        loadGoalsForSummary(response.plan),
        loadCloseXp(response.closed_at),
      ]);
      summary = buildCloseDaySummary(response, response.plan, goals);
      if (summary.xpAwarded === null && xpFallback !== null) {
        summary = { ...summary, xpAwarded: xpFallback };
      }
      retroLine = '';
      confirmOpen = false;
      summaryOpen = true;
      void refreshRitual();
    } catch (e) {
      logger.error('[ritual] close day failed:', e);
      showNotification($t('ritual.close.error'), 'error');
    } finally {
      busy = false;
    }
  }

  onMount(() => {
    const onRequest = () => openConfirm();
    window.addEventListener(CLOSE_DAY_REQUEST_EVENT, onRequest);
    return () => window.removeEventListener(CLOSE_DAY_REQUEST_EVENT, onRequest);
  });
</script>

{#if $ritualCloseAvailable}
  <button
    type="button"
    class="btn btn-ghost close-day-button"
    title={$t('ritual.close.buttonTitle')}
    aria-label={$t('ritual.close.buttonTitle')}
    onclick={openConfirm}
  >
    <Sunset size={13} />
    <span class="close-day-label">{$t('ritual.close.button')}</span>
  </button>
{/if}

<ModalDialog
  open={confirmOpen}
  title={$t('ritual.close.confirmTitle')}
  size="sm"
  onClose={closeConfirm}
>
  <div class="close-confirm">
    <p class="close-copy">{$t('ritual.close.confirmMessage')}</p>
    <label class="retro-field">
      <span>{$t('ritual.close.retroLabel')}</span>
      <input
        class="input"
        type="text"
        bind:value={retroLine}
        maxlength="500"
        placeholder={$t('ritual.close.retroPlaceholder')}
        disabled={busy}
        onkeydown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            void confirmClose();
          }
        }}
      />
    </label>
  </div>
  {#snippet footer()}
    <button
      class="btn btn-ghost"
      type="button"
      disabled={busy}
      onclick={closeConfirm}
    >
      {$t('common.cancel')}
    </button>
    <button
      class="btn btn-primary"
      type="button"
      disabled={busy}
      onclick={() => void confirmClose()}
    >
      {busy ? $t('ritual.close.closing') : $t('ritual.close.confirm')}
    </button>
  {/snippet}
</ModalDialog>

<ModalDialog
  open={summaryOpen}
  title={$t('ritual.close.summaryTitle')}
  size="sm"
  onClose={closeSummary}
>
  {#if summary}
    <div class="close-summary">
      <p class="close-copy">{$t('ritual.close.summaryIntro')}</p>
      <div class="summary-rows">
        <div class="summary-row">
          <span class="summary-label">
            <CircleCheck size={14} />
            {$t('ritual.close.completedGoals')}
          </span>
          <strong class="mono">{countLabel(summary.completedGoals)}</strong>
        </div>
        <div class="summary-row">
          <span class="summary-label">
            <ListTodo size={14} />
            {$t('ritual.close.pendingGoals')}
          </span>
          <strong class="mono">{countLabel(summary.pendingGoals)}</strong>
        </div>
        <div class="summary-row">
          <span class="summary-label">
            <Sparkles size={14} />
            {$t('ritual.close.xp')}
          </span>
          <strong class="mono xp-value">
            {summary.xpAwarded === null
              ? $t('ritual.close.xpUnknown')
              : `+${summary.xpAwarded} XP`}
          </strong>
        </div>
        {#if summary.autoClosedSessions !== null && summary.autoClosedSessions > 0}
          <div class="summary-row">
            <span class="summary-label">
              <History size={14} />
              {$t('ritual.close.autoClosed')}
            </span>
            <strong class="mono">{summary.autoClosedSessions}</strong>
          </div>
        {/if}
      </div>
      <p class="nonblocking-note">{$t('ritual.close.nonBlocking')}</p>
    </div>
  {/if}
  {#snippet footer()}
    <button class="btn btn-primary" type="button" onclick={closeSummary}>
      {$t('ritual.close.done')}
    </button>
  {/snippet}
</ModalDialog>

<style>
  .close-day-button {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    margin-left: 10px;
    padding: 4px 12px;
    font-size: 12px;
    color: var(--xp);
  }

  .close-day-button:hover {
    color: var(--xp-2, var(--xp));
  }

  .close-confirm,
  .close-summary {
    display: flex;
    flex-direction: column;
    gap: var(--s3);
  }

  .close-copy {
    margin: 0;
    color: var(--text-secondary);
    font-size: 13px;
    line-height: 1.5;
  }

  .retro-field {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    color: var(--text-secondary);
    font-size: 12px;
  }

  .summary-rows {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    padding: var(--s3);
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
  }

  .summary-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--s3);
    min-height: 24px;
  }

  .summary-label {
    display: inline-flex;
    align-items: center;
    gap: var(--s2);
    color: var(--text-secondary);
    font-size: 12px;
  }

  .summary-label :global(svg) {
    color: var(--xp);
    flex-shrink: 0;
  }

  .summary-row strong {
    color: var(--text-primary);
    font-size: 12px;
    text-align: right;
  }

  .xp-value {
    max-width: 18ch;
  }

  .nonblocking-note {
    margin: 0;
    color: var(--text-muted);
    font-size: 12px;
    line-height: 1.45;
  }

  @media (max-width: 900px) {
    .close-day-label {
      display: none;
    }

    .close-day-button {
      width: 28px;
      height: 28px;
      padding: 0;
      justify-content: center;
    }
  }
</style>
