<script lang="ts">
  import { onMount } from 'svelte';
  import { api } from '$lib/api';
  import { Sparkles } from '$lib/icons';
  import AiDisclosure from './AiDisclosure.svelte';
  import { ritualClosedToday } from '$lib/stores/ritual';
  import { t } from 'svelte-i18n';

  let recap = $state<{
    status: string;
    recap: string;
    suggestions: string[];
  } | null>(null);
  let loading = $state(true);
  let dismissed = $state(false);

  // #1813 — the manual Close day flow is the end-of-day trigger. The recap no
  // longer appears just because a fixed clock time (previously 20:00) passed.
  const STORAGE_KEY = 'joidy-daily-recap-dismissed';
  const today = new Date().toISOString().slice(0, 10);
  let recapRequested = false;

  onMount(() => {
    const dismissedDate = localStorage.getItem(STORAGE_KEY);
    if (dismissedDate === today) {
      dismissed = true;
      loading = false;
      return;
    }

    return ritualClosedToday.subscribe((closed) => {
      if (!closed) {
        loading = false;
        return;
      }
      if (!recapRequested) {
        recapRequested = true;
        void loadRecap();
      }
    });
  });

  async function loadRecap() {
    try {
      recap = await api.ai.dailyRecap(today);
    } catch {
      recap = null;
    } finally {
      loading = false;
    }
  }

  function dismiss() {
    localStorage.setItem(STORAGE_KEY, today);
    dismissed = true;
  }
</script>

{#if !dismissed && !loading && recap && recap.status === 'success' && recap.recap}
  <div class="daily-recap-card">
    <div class="recap-header">
      <Sparkles size={16} />
      <span class="recap-title">{$t('widgets.dailyRecap')}</span>
      <button
        class="recap-dismiss"
        onclick={dismiss}
        title={$t('widgets.close')}
        aria-label={$t('widgets.closeSummary')}>✕</button
      >
    </div>
    <p class="recap-text">{recap.recap}</p>
    {#if recap.suggestions.length > 0}
      <div class="recap-suggestions">
        {#each recap.suggestions as suggestion (suggestion)}
          <div class="suggestion-item">
            <span class="suggestion-bullet">→</span>
            <span>{suggestion}</span>
          </div>
        {/each}
      </div>
    {/if}
    <div class="recap-disclosure">
      <AiDisclosure compact />
    </div>
  </div>
{/if}

<style>
  .daily-recap-card {
    background: var(--elevated);
    border: 1px solid var(--xp);
    border-radius: var(--r);
    padding: 16px;
    margin-bottom: 16px;
  }

  .recap-header {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 8px;
  }

  .recap-title {
    font-size: 13px;
    font-weight: 600;
    color: var(--xp);
    flex: 1;
  }

  .recap-dismiss {
    background: transparent;
    border: none;
    color: var(--text-muted);
    cursor: pointer;
    font-size: 14px;
    padding: 2px 6px;
  }

  .recap-dismiss:hover {
    color: var(--text-primary);
  }

  .recap-text {
    font-size: 13px;
    line-height: 1.5;
    color: var(--text-secondary);
    margin: 0 0 12px 0;
  }

  .recap-suggestions {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .suggestion-item {
    display: flex;
    gap: 8px;
    font-size: 12px;
    color: var(--text-muted);
  }

  .suggestion-bullet {
    color: var(--xp);
    flex-shrink: 0;
  }

  .recap-disclosure {
    margin-top: 10px;
  }
</style>
