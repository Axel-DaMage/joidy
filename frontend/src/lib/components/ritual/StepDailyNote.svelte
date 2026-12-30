<script lang="ts">
  /**
   * `daily_note` step (#2513) — the light/decide_later closer and an
   * orientation stop on the admin route. Shows whether today's daily note
   * already exists as a note row, offers a read-only first-lines preview,
   * and deep-links into the note editor.
   *
   * Orientation only — the pipeline's `canContinue` is always true, so the
   * wizard's Continue button always advances. The in-step "open" action is
   * the escape valve: the takeover is a hard lock (#1809), so leaving for
   * the editor finishes the route first (the `open`/`auto` plan modes of
   * the routes that host this step) and then navigates (#2511).
   */
  import { onMount } from 'svelte';
  import { t } from 'svelte-i18n';
  import { api, type Note } from '$lib/api';
  import { logger } from '$lib/utils/logger';
  import { NotebookPen, FileText, ExternalLink } from '$lib/icons';

  const {
    note,
    configured,
    onOpen,
  }: {
    /** Today's daily note row, when one already exists in the notes store. */
    note: Note | null;
    /** Daily notes configured (vault path + folder set) — mirrors the notes
     * page's `dailyNotesConfigured` check. */
    configured: boolean;
    /** "Abrir nota diaria" — finishes the route, then lands on the note
     * editor (existing note, or the prefilled daily-note composer). */
    onOpen: () => void;
  } = $props();

  let previewLines = $state<string[]>([]);
  let opening = $state(false);

  /** First readable body lines: frontmatter, headings and section markers
   * stripped — the preview is a glance, not an editor. */
  function firstLines(markdown: string, max = 3): string[] {
    let body = markdown;
    if (body.startsWith('---')) {
      const end = body.indexOf('\n---', 3);
      if (end >= 0) body = body.slice(end + 4);
    }
    const lines: string[] = [];
    for (const raw of body.split('\n')) {
      const line = raw.trim();
      if (!line || line.startsWith('#') || line.startsWith('<!--')) continue;
      lines.push(line);
      if (lines.length >= max) break;
    }
    return lines;
  }

  onMount(() => {
    if (!note) return;
    // The notes list defers content — fetch the full row only when the
    // summary came back empty. Silent-fail: no preview, step still works.
    if (note.content) {
      previewLines = firstLines(note.content);
      return;
    }
    api.notes
      .get(note.id)
      .then((full) => {
        previewLines = firstLines(full.content || '');
      })
      .catch((e) => logger.warn('[ritual] daily note preview fetch failed:', e));
  });

  async function open(): Promise<void> {
    if (opening) return;
    opening = true;
    try {
      await onOpen();
    } finally {
      opening = false;
    }
  }
</script>

<div class="step-card">
  <header class="step-card-head">
    <span class="label">{$t('ritual.steps.daily_note.label')}</span>
  </header>
  <h2 class="step-title">{$t('ritual.steps.daily_note.title')}</h2>
  <p class="step-hint">{$t('ritual.steps.daily_note.hint')}</p>

  <div class="daily-status" role="status">
    {#if note}
      <FileText size={14} color="var(--xp)" />
      <span class="daily-status-text">
        {$t('ritual.steps.daily_note.exists', { values: { title: note.title } })}
      </span>
    {:else if configured}
      <NotebookPen size={14} color="var(--text-muted)" />
      <span class="daily-status-text">{$t('ritual.steps.daily_note.pending')}</span>
    {:else}
      <NotebookPen size={14} color="var(--text-muted)" />
      <span class="daily-status-text">{$t('ritual.steps.daily_note.notConfigured')}</span>
    {/if}
  </div>

  {#if previewLines.length > 0}
    <div class="daily-preview" aria-label={$t('ritual.steps.daily_note.previewLabel')}>
      {#each previewLines as line, i (i)}
        <p class="daily-preview-line">{line}</p>
      {/each}
    </div>
  {/if}

  <button
    type="button"
    class="btn daily-open-btn"
    disabled={opening}
    onclick={() => void open()}
  >
    <ExternalLink size={14} />
    {$t('ritual.steps.daily_note.open')}
  </button>
</div>

<style>
  /* Flat on the takeover stage — no inner boxed surface (#2086 round 2). */
  .step-card {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s3);
    width: min(560px, 100%);
    padding: var(--s2) 0;
    text-align: center;
  }

  .step-card-head {
    display: flex;
    align-items: center;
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
  }

  .daily-status {
    display: flex;
    align-items: center;
    gap: var(--s1_5);
    font-size: 13px;
    color: var(--text-secondary);
  }

  .daily-status-text {
    min-width: 0;
  }

  /* Read-only preview — one bordered panel surface (panel border
     standard). */
  .daily-preview {
    width: 100%;
    display: flex;
    flex-direction: column;
    gap: var(--s1);
    padding: var(--s2) var(--s3);
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    text-align: left;
  }

  .daily-preview-line {
    margin: 0;
    font-size: 12px;
    color: var(--text-secondary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .daily-open-btn {
    display: inline-flex;
    align-items: center;
    gap: var(--s1);
    min-height: 40px;
  }
</style>
