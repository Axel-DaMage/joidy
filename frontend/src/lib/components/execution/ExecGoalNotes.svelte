<script lang="ts">
  import { goto } from '$app/navigation';
  import { resolve } from '$app/paths';
  import { StickyNote, CalendarClock, ChevronDown, Plus, ExternalLink } from '$lib/icons';
          import { api, type Goal, type Note } from '$lib/api';
  import { logger } from '$lib/utils/logger';
  import { showNotification } from '$lib/stores/notifications';
  import { createNote } from '$lib/stores/notes';
  import { renderMarkdown } from '$lib/utils/markdown';
  import { loadUserSettings, patchUserSettings } from '$lib/utils/userSettings';
  import type { ExecutionItem } from '$lib/utils/executionQueue';
  import { t } from 'svelte-i18n';

  /**
   * Execution-mode detail card for the hero item:
   *  - goal  → its linked follow-up note (`Goal.note_id`), read-only preview —
   *            editing happens in the full /notes view (open button).
   *    Creating the note also links it back to the goal; when the goal has a
   *    synced tag the note carries it so COUNT goals auto-track progress.
   *  - task  → compact read-only details (schedule, priority, recurrence).
   */

  const { item }: { item: ExecutionItem | null } = $props();

  const goal = $derived(item?.kind === 'goal' ? item.goal : null);
  const task = $derived(item?.kind === 'task' ? item.task : null);

  // ── Linked note state ──────────────────────────────────────────────────
  let note = $state<Note | null>(null);
  let noteLoading = $state(false);
  let creating = $state(false);
  let noteError = $state('');
  let tagsPromise: Promise<import('$lib/api').Tag[]> | null = null;

  // Editor body collapse — persisted like SacredCalendar's calendarId.
  let editorOpen = $state(loadUserSettings().executionUi?.notesExpanded !== false);
  function toggleEditor() {
    editorOpen = !editorOpen;
    patchUserSettings({ executionUi: { notesExpanded: editorOpen } });
  }

  function loadTags(): Promise<import('$lib/api').Tag[]> {
    tagsPromise ??= api.tags.list().catch((e) => {
      tagsPromise = null;
      throw e;
    });
    return tagsPromise;
  }

  // Resolve the goal's synced tag name (Goal.tag_id → Tag.name). Notes tagged
  // with that name count toward COUNT-goal progress (goal_service).
  async function goalTagNames(g: Goal): Promise<string[]> {
    if (g.tag_id == null) return [];
    try {
      const tags = await loadTags();
      const tag = tags.find((tg) => tg.id === g.tag_id);
      return tag ? [tag.name] : [];
    } catch (e) {
      logger.warn('[execution] tag lookup failed:', e);
      return [];
    }
  }

  $effect(() => {
    const g = goal;
    const key = item?.key;
    void key;
    if (!g) {
      note = null;
      noteLoading = false;
      noteError = '';
      return;
    }
    if (g.note_id == null) {
      note = null;
      noteLoading = false;
      noteError = '';
      return;
    }
    const noteId = g.note_id;
    noteLoading = true;
    noteError = '';
    api.notes
      .get(noteId)
      .then((n) => {
        // Stale-response guard: the hero may have changed while fetching.
        if (goal?.note_id === noteId) note = n;
      })
      .catch((e) => {
        logger.error('[execution] linked note fetch failed:', e);
        note = null;
        noteError = $t('executionPage.notesLoadError');
      })
      .finally(() => {
        noteLoading = false;
      });
  });

  async function createLinkedNote() {
    const g = goal;
    if (!g || creating) return;
    creating = true;
    noteError = '';
    try {
      const tags = await goalTagNames(g);
      const content = `# ${g.title}\n`;
      const created = await createNote(g.title, content, tags);
      if (!created) throw new Error('createNote returned null');
      await api.goals.update(g.id, { note_id: created.id });
      note = { ...created, content };
      showNotification($t('executionPage.noteCreated'), 'success');
    } catch (e) {
      logger.error('[execution] create linked note failed:', e);
      showNotification($t('executionPage.noteCreateError'), 'error');
    } finally {
      creating = false;
    }
  }

  function openInNotes() {
    if (note) void goto(resolve(`/notes?id=${note.id}`));
  }

</script>

{#if goal}
  <section class="card exec-notes-card" aria-label={$t('executionPage.notesTitle')}>
    <header class="card-head">
      <StickyNote size={13} />
      <span class="card-title">{$t('executionPage.notesTitle')}</span>
      <button
        class="btn btn-ghost btn-icon collapse-btn"
        onclick={toggleEditor}
        title={editorOpen ? $t('executionPage.notesCollapse') : $t('executionPage.notesExpand')}
        aria-label={editorOpen ? $t('executionPage.notesCollapse') : $t('executionPage.notesExpand')}
        aria-expanded={editorOpen}
      >
        <ChevronDown size={13} class={editorOpen ? '' : 'rotated'} />
      </button>
      {#if note}
        <button
          class="btn btn-ghost btn-icon open-note"
          title={$t('executionPage.openInNotes')}
          aria-label={$t('executionPage.openInNotes')}
          onclick={openInNotes}
        >
          <ExternalLink size={12} />
        </button>
      {/if}
    </header>

    {#if goal.description}
      <p class="goal-desc">{goal.description}</p>
    {/if}

    <div class="goal-meta">
      <span class="meta-chip">{$t(`analyticsPage.goals.temporalities.${goal.temporality}`)}</span>
      <span class="meta-chip">
        {$t(`executionPage.measurement.${goal.measurement_type}`)}
      </span>
      {#if goal.state !== 'ACTIVE'}
        <span class="meta-chip muted-chip">{goal.state}</span>
      {/if}
    </div>

    {#if editorOpen}
      {#if noteError}
        <div class="error-banner">{noteError}</div>
      {/if}

      {#if noteLoading}
        <div class="notes-status caption">{$t('executionPage.notesLoading')}</div>
      {:else if note}
        <button
          class="note-preview"
          title={$t('executionPage.openInNotes')}
          onclick={openInNotes}
        >
          <span class="note-preview-title">{note.title}</span>
          <span class="note-preview-body">
            <!-- eslint-disable-next-line svelte/no-at-html-tags -- sanitized upstream (DOMPurify/escapeHtml) -->
            {@html renderMarkdown(note.content || '')}
          </span>
        </button>
      {:else}
        <div class="notes-empty">
          <p class="notes-empty-hint">{$t('executionPage.notesEmptyHint')}</p>
          <button class="btn" onclick={createLinkedNote} disabled={creating}>
            <Plus size={13} />
            {creating ? $t('executionPage.noteCreating') : $t('executionPage.noteCreate')}
          </button>
        </div>
      {/if}
    {/if}
  </section>
{:else if task}
  <section class="card exec-task-card" aria-label={$t('executionPage.taskDetails')}>
    <header class="card-head">
      <CalendarClock size={13} />
      <span class="card-title">{$t('executionPage.taskDetails')}</span>
    </header>

    <dl class="task-details">
      {#if task.date}
        <div class="td-row">
          <dt>{$t('executionPage.taskDate')}</dt>
          <dd class="mono">{task.date}</dd>
        </div>
      {/if}
      {#if task.start_time || task.end_time}
        <div class="td-row">
          <dt>{$t('executionPage.taskTime')}</dt>
          <dd class="mono">
            {task.start_time?.slice(0, 5) ?? '—'}{task.end_time ? ` → ${task.end_time.slice(0, 5)}` : ''}
          </dd>
        </div>
      {/if}
      <div class="td-row">
        <dt>{$t('executionPage.taskPriority')}</dt>
        <dd>{$t(`executionPage.prio.${task.priority.toLowerCase()}`)}</dd>
      </div>
      {#if task.recurrence && task.recurrence !== 'NONE'}
        <div class="td-row">
          <dt>{$t('calendar.recurrence')}</dt>
          <dd>{$t(`calendar.recurrence${task.recurrence === 'DAILY' ? 'Daily' : task.recurrence === 'WEEKLY' ? 'Weekly' : 'Monthly'}`)}</dd>
        </div>
      {/if}
      {#if task.reminder_minutes != null}
        <div class="td-row">
          <dt>{$t('executionPage.taskReminder')}</dt>
          <dd>{$t('executionPage.taskReminderMin', { values: { minutes: task.reminder_minutes } })}</dd>
        </div>
      {/if}
      <div class="td-row">
        <dt>{$t('executionPage.taskSource')}</dt>
        <dd>{task.source === 'GOOGLE' ? 'Google Calendar' : 'Joidy'}</dd>
      </div>
    </dl>
  </section>
{/if}

<style>
  .exec-notes-card,
  .exec-task-card {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    padding: var(--s3) var(--s4) var(--s4);
  }

  .card-head {
    display: flex;
    align-items: center;
    gap: var(--s2);
    color: var(--text-muted);
  }

  .card-title {
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--text-secondary);
  }

  .open-note,
  .collapse-btn {
    margin-left: auto;
    width: 32px;
    height: 32px;
    color: var(--text-muted);
  }
  @media (pointer: coarse) {
    .open-note,
    .collapse-btn {
      width: 44px;
      height: 44px;
      min-width: 44px;
      min-height: 44px;
    }
  }
  .collapse-btn + .open-note {
    margin-left: 0;
  }
  .open-note:hover,
  .collapse-btn:hover {
    color: var(--text-primary);
  }

  .collapse-btn :global(svg),
  .collapse-btn :global(.rotated) {
    transition: transform var(--t-fast);
  }
  .collapse-btn :global(.rotated) {
    transform: rotate(-90deg);
  }

  .goal-desc {
    margin: 0;
    font-size: 12px;
    color: var(--text-secondary);
    line-height: 1.5;
    display: -webkit-box;
    line-clamp: 3;
    -webkit-line-clamp: 3;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }

  .goal-meta {
    display: flex;
    flex-wrap: wrap;
    gap: var(--s1);
  }

  .meta-chip {
    font-size: 10px;
    font-weight: 600;
    padding: 2px 8px;
    border-radius: 999px;
    border: 1px solid var(--border);
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.05em;
  }
  .muted-chip {
    opacity: 0.7;
  }

  .error-banner {
    padding: var(--s2) var(--s3);
    border: 1px solid color-mix(in srgb, var(--error) 50%, var(--border));
    background: color-mix(in srgb, var(--error) 12%, transparent);
    color: color-mix(in srgb, var(--error) 60%, var(--text-primary));
    border-radius: var(--r);
    font-size: 12px;
  }

  .notes-status {
    display: flex;
    align-items: center;
    gap: var(--s2);
    color: var(--text-muted);
    padding: var(--s2) 0;
  }


  .notes-empty {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: var(--s2);
    padding: var(--s2) 0;
  }

  .notes-empty-hint {
    margin: 0;
    font-size: 12px;
    color: var(--text-muted);
    line-height: 1.5;
  }

  .notes-empty .btn {
    display: inline-flex;
    align-items: center;
    gap: var(--s1_5);
    font-size: 12px;
  }

  /* ── Task details ────────────────────────────────────────────────────── */
  .task-details {
    margin: 0;
    display: flex;
    flex-direction: column;
    gap: var(--s1_5);
  }

  .td-row {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: var(--s3);
    font-size: 12px;
  }

  .td-row dt {
    color: var(--text-muted);
    font-size: 11px;
  }

  .td-row dd {
    margin: 0;
    color: var(--text-primary);
    text-align: right;
  }
  .note-preview {
    display: flex;
    flex-direction: column;
    gap: var(--s1);
    width: 100%;
    max-height: 220px;
    overflow-y: auto;
    padding: var(--s2) var(--s3);
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: var(--r);
    text-align: left;
    cursor: pointer;
    transition: border-color var(--t-fast);
  }
  .note-preview:hover {
    border-color: color-mix(in srgb, var(--xp) 35%, var(--border));
  }
  .note-preview-title {
    font-size: 12px;
    font-weight: 600;
    color: var(--text-primary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .note-preview-body {
    font-size: 12px;
    color: var(--text-secondary);
    line-height: 1.55;
    pointer-events: none;
  }
  .note-preview-body :global(h1),
  .note-preview-body :global(h2),
  .note-preview-body :global(h3) {
    font-size: 13px;
    margin: var(--s1) 0 2px;
    color: var(--text-primary);
  }
  .note-preview-body :global(p) {
    margin: 0 0 var(--s1);
  }
  .note-preview-body :global(ul),
  .note-preview-body :global(ol) {
    margin: 0 0 var(--s1);
    padding-left: var(--s4);
  }

</style>
