<script lang="ts">
  /**
   * Step 2 — Empty (#1809 + #1811): brain dump at the top (each line becomes
   * an inbox capture for a later triage round), then the unified triage list.
   * Untouched items stay for tomorrow — the step never hard-blocks.
   *
   * #2086 redesign: flat on the takeover stage (round 2 owner review dropped
   * the inner .card box); the dump input is a small composer surface
   * (textarea + action row, like the notes editor chrome) and each inbox
   * item is a clean row whose four triage actions are compact icon+label
   * buttons.
   */
  import { t } from 'svelte-i18n';
  import type { RitualInboxItem } from '$lib/api';
  import { rise, staggerDelay } from '$lib/utils/motion';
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

<div class="step-card">
  <header class="step-card-head">
    <span class="label">{$t('ritual.steps.empty.label')}</span>
  </header>
  <h2 class="step-title">{$t('ritual.steps.empty.title')}</h2>
  <p class="step-hint">{$t('ritual.steps.empty.hint')}</p>

  <form
    class="dump-box"
    onsubmit={(e) => {
      e.preventDefault();
      void submitDump();
    }}
  >
    <label class="label dump-label" for="ritual-dump-input">
      {$t('ritual.empty.dumpLabel')}
    </label>
    <div class="dump-editor">
      <textarea
        id="ritual-dump-input"
        class="input dump-input"
        bind:value={dumpText}
        placeholder={$t('ritual.empty.dumpPlaceholder')}
        rows="3"
        disabled={dumping}
        onkeydown={(e) => {
          if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
            e.preventDefault();
            void submitDump();
          }
        }}
      ></textarea>
      <div class="dump-foot">
        <button
          type="submit"
          class="btn dump-btn"
          disabled={dumping || !dumpText.trim()}
        >
          {$t('ritual.empty.dumpBtn')}
        </button>
      </div>
    </div>
  </form>

  <div class="triage-list" role="list" aria-label={$t('ritual.steps.empty.title')}>
    {#each items as item, i (`${item.kind}:${item.id}`)}
      <div class="triage-item" role="listitem" in:rise={{ duration: 240, delay: staggerDelay(i) }}>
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
            <span class="triage-btn-label" aria-hidden="true">{$t('ritual.empty.toToday')}</span>
          </button>
          <button
            type="button"
            class="btn btn-ghost triage-btn"
            title={$t('ritual.empty.toGoal')}
            aria-label={$t('ritual.empty.toGoal')}
            onclick={() => onTriage(item, 'goal')}
          >
            <Target size={13} />
            <span class="triage-btn-label" aria-hidden="true">{$t('ritual.empty.toGoal')}</span>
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
              <span class="triage-btn-label" aria-hidden="true">{$t('ritual.empty.keepNote')}</span>
            </button>
            <button
              type="button"
              class="btn btn-ghost triage-btn danger"
              title={$t('ritual.empty.delete')}
              aria-label={$t('ritual.empty.delete')}
              onclick={() => onTriage(item, 'delete')}
            >
              <Trash2 size={13} />
              <span class="triage-btn-label" aria-hidden="true">{$t('ritual.empty.delete')}</span>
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
              <span class="triage-btn-label" aria-hidden="true">{$t('ritual.empty.delete')}</span>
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
  /* Flat on the takeover stage — no inner boxed surface (#2086 round 2). */
  .step-card {
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    width: min(680px, 100%);
    padding: var(--s2) 0;
    text-align: center;
    max-height: 100%;
  }

  .step-card-head {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: var(--s2);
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
    line-height: 1.55;
    align-self: center;
  }

  /* Brain-dump composer — one bordered surface like the notes editor chrome:
     the textarea merges into a footer action row instead of floating next
     to a detached button. */
  .dump-box {
    display: flex;
    flex-direction: column;
    gap: var(--s1_5);
    width: 100%;
    text-align: left;
  }

  .dump-label {
    display: block;
  }

  .dump-editor {
    display: flex;
    flex-direction: column;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    overflow: hidden;
    transition: border-color var(--t-normal);
  }

  .dump-editor:focus-within {
    border-color: var(--xp-2);
  }

  .dump-input {
    border: none;
    border-radius: 0;
    background: transparent;
    min-height: 72px;
    padding: var(--s3);
  }

  .dump-input:focus {
    box-shadow: none;
  }

  .dump-foot {
    display: flex;
    justify-content: flex-end;
    padding: var(--s1_5) var(--s2);
    border-top: 1px solid var(--border-light);
  }

  .dump-btn {
    min-height: 40px;
    font-size: 12px;
  }

  /* Triage rows — clean boxed rows; the four actions are compact
     icon+label buttons at a ≥40px touch target (#2055). */
  .triage-list {
    display: flex;
    flex-direction: column;
    gap: var(--s1_5);
    overflow-y: auto;
    width: 100%;
    text-align: left;
    min-height: 0;
  }

  .triage-item {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--s2);
    padding: var(--s2) var(--s3);
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    transition: border-color var(--t-fast);
  }

  .triage-item:hover {
    border-color: var(--accent-border);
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
    flex-wrap: wrap;
    gap: var(--s0_5);
    flex-shrink: 0;
  }

  .triage-btn {
    min-height: 40px;
    padding: var(--s1) var(--s2);
    gap: var(--s1);
    font-size: 11px;
  }

  .triage-btn.danger:hover {
    color: var(--error);
    border-color: color-mix(in srgb, var(--error) 45%, var(--border));
  }

  .triage-empty {
    margin: 0;
    font-style: italic;
    text-align: center;
    padding: var(--s4);
  }

  /* Narrow rows: the label text collapses to icon-only so the four actions
     stay on one line — the titles remain in aria via the button content. */
  @media (max-width: 720px) {
    .triage-btn-label {
      display: none;
    }
    .triage-btn {
      min-width: 40px;
      justify-content: center;
    }
  }
</style>
