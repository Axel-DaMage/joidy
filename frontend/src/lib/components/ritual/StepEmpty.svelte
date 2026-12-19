<script lang="ts">
  /**
   * Step 2 — Empty (#1809 + #1811): brain dump at the top (each line becomes
   * an inbox capture for a later triage round), then the unified triage list.
   * Untouched items stay for tomorrow — the step never hard-blocks.
   */
  import { t } from 'svelte-i18n';
  import type { RitualInboxItem } from '$lib/api';
  import { popIn, staggerDelay } from '$lib/utils/motion';
  import { Inbox, CalendarClock, Target, NotebookPen, Trash2, FileText, Goal } from '$lib/icons';

  const {
    items,
    onTriage,
    onDump,
  }: {
    items: RitualInboxItem[];
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onTriage: (item: RitualInboxItem, action: 'today' | 'goal' | 'keep' | 'delete') => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onDump: (lines: string) => void;
  } = $props();

  let dumpText = $state('');
  let dumping = $state(false);

  async function submitDump(): Promise<void> {
    if (dumping || !dumpText.trim()) return;
    dumping = true;
    try {
      await onDump(dumpText);
      dumpText = '';
    } finally {
      dumping = false;
    }
  }

  function originLabel(item: RitualInboxItem): string {
    return $t(`ritual.empty.origin.${item.kind}`);
  }
</script>

<div class="step-empty">
  <h2 class="step-title">{$t('ritual.steps.empty.title')}</h2>
  <p class="step-hint">{$t('ritual.steps.empty.hint')}</p>

  <form
    class="dump-box"
    onsubmit={(e) => {
      e.preventDefault();
      void submitDump();
    }}
  >
    <textarea
      class="input dump-input"
      bind:value={dumpText}
      placeholder={$t('ritual.empty.dumpPlaceholder')}
      aria-label={$t('ritual.empty.dumpPlaceholder')}
      rows="3"
      disabled={dumping}
      onkeydown={(e) => {
        if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
          e.preventDefault();
          void submitDump();
        }
      }}
    ></textarea>
    <button
      type="submit"
      class="btn btn-ghost dump-btn"
      disabled={dumping || !dumpText.trim()}
    >
      {$t('ritual.empty.dumpBtn')}
    </button>
  </form>

  <div class="triage-list" role="list" aria-label={$t('ritual.steps.empty.title')}>
    {#each items as item, i (`${item.kind}:${item.id}`)}
      <div class="triage-item" role="listitem" in:popIn={{ delay: staggerDelay(i) }}>
        <span class="triage-icon">
          {#if item.kind === 'goal'}
            <Goal size={14} />
          {:else if item.kind === 'vault_note'}
            <FileText size={14} />
          {:else}
            <Inbox size={14} />
          {/if}
        </span>
        <span class="triage-main">
          <span class="triage-title">{item.title}</span>
          <span class="triage-meta caption">
            {originLabel(item)}{item.preview ? ` — ${item.preview}` : ''}
          </span>
        </span>
        <span class="triage-actions">
          <button
            type="button"
            class="btn btn-ghost triage-btn"
            title={$t('ritual.empty.toToday')}
            aria-label={$t('ritual.empty.toToday')}
            onclick={() => onTriage(item, 'today')}
          >
            <CalendarClock size={13} />
          </button>
          <button
            type="button"
            class="btn btn-ghost triage-btn"
            title={$t('ritual.empty.toGoal')}
            aria-label={$t('ritual.empty.toGoal')}
            onclick={() => onTriage(item, 'goal')}
          >
            <Target size={13} />
          </button>
          {#if item.kind === 'note'}
            <button
              type="button"
              class="btn btn-ghost triage-btn"
              title={$t('ritual.empty.keepNote')}
              aria-label={$t('ritual.empty.keepNote')}
              onclick={() => onTriage(item, 'keep')}
            >
              <NotebookPen size={13} />
            </button>
            <button
              type="button"
              class="btn btn-ghost triage-btn danger"
              title={$t('ritual.empty.delete')}
              aria-label={$t('ritual.empty.delete')}
              onclick={() => onTriage(item, 'delete')}
            >
              <Trash2 size={13} />
            </button>
          {:else if item.kind === 'goal'}
            <button
              type="button"
              class="btn btn-ghost triage-btn danger"
              title={$t('ritual.empty.delete')}
              aria-label={$t('ritual.empty.delete')}
              onclick={() => onTriage(item, 'delete')}
            >
              <Trash2 size={13} />
            </button>
          {/if}
        </span>
      </div>
    {:else}
      <p class="triage-empty caption">{$t('ritual.empty.allTriaged')}</p>
    {/each}
  </div>
</div>

<style>
  .step-empty {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s3);
    min-height: 0;
    text-align: center;
    width: 100%;
  }

  .step-title {
    margin: 0;
    font-size: 22px;
    font-weight: 700;
  }

  .step-hint {
    margin: 0;
    font-size: 13px;
    color: var(--text-secondary);
    max-width: 60ch;
  }

  .dump-box {
    display: flex;
    gap: var(--s2);
    align-items: flex-end;
    width: min(640px, 100%);
  }

  .dump-input {
    flex: 1;
    resize: vertical;
    min-height: 60px;
    font-size: 13px;
  }

  .dump-btn {
    flex-shrink: 0;
    font-size: 12px;
  }

  .triage-list {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    overflow-y: auto;
    width: 100%;
    text-align: left;
  }

  .triage-item {
    display: flex;
    align-items: center;
    gap: var(--s2);
    padding: var(--s2) var(--s3);
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
  }

  .triage-icon {
    display: inline-flex;
    color: var(--text-muted);
    flex-shrink: 0;
  }

  .triage-main {
    display: flex;
    flex-direction: column;
    gap: 1px;
    min-width: 0;
    flex: 1;
  }

  .triage-title {
    font-size: 13px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .triage-meta {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .triage-actions {
    display: flex;
    gap: 2px;
    flex-shrink: 0;
  }

  .triage-btn {
    padding: 5px;
  }

  .triage-btn.danger:hover {
    color: var(--error);
  }

  .triage-empty {
    margin: 0;
    font-style: italic;
  }
</style>
