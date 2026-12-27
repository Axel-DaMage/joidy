<script lang="ts">
  /**
   * Full event editor modal (#1658): Google-parity fields — title,
   * description, location, attendees, color — plus Joidy-native goal
   * linking, recurrence, reminders and vault-note quick-capture.
   *
   * Modes:
   *  - 'create' / 'edit-task'  → joidy task (optionally mirrored to Google)
   *  - 'edit-google'           → cached Google event patched via write-back
   */
  import type { CalendarEvent, CalendarTask, Goal } from '$lib/api';
  import type {
    CalendarTaskPriority,
    CalendarTaskRecurrence,
  } from '$lib/api';
  import ModalDialog from '$lib/components/ModalDialog.svelte';
  import { Trash2, Copy, NotebookPen, ExternalLink, Pencil, Eye } from '$lib/icons';
        import { t } from 'svelte-i18n';
  import { safeExternalUrl } from '$lib/utils/markdownFormat';
  import { sanitizeEventHtml, looksLikeHtml } from '$lib/utils/sanitize';

  export interface EventEditorSave {
    title: string;
    date: string | null;
    start_time: string | null;
    end_time: string | null;
    priority: CalendarTaskPriority;
    recurrence: CalendarTaskRecurrence;
    reminder_minutes: number | null;
    color: string | null;
    description: string | null;
    location: string | null;
    attendees: string | null;
    goal_id: number | null;
    publishToGoogle: boolean;
  }

  export interface GoogleEventSave {
    summary: string;
    description: string | null;
    location: string | null;
  }

  const {
    open,
    mode,
    task = null,
    googleEvent = null,
    initialDate = null,
    initialTime = null,
    initialGoalId = null,
    initialTitle = null,
    goals = [],
    connected = false,
    googleDisconnected = false,
    defaultPublish = false,
    saving = false,
    onClose,
    onSaveTask,
    onSaveGoogle,
    onDelete,
    onDuplicate,
    onCreateNote,
  }: {
    open: boolean;
    mode: 'create' | 'edit-task' | 'edit-google';
    task?: CalendarTask | null;
    googleEvent?: CalendarEvent | null;
    initialDate?: string | null;
    initialTime?: string | null;
    /** Create-mode seed: prefill the goal link (locked ritual placement, #1812). */
    initialGoalId?: number | null;
    /** Create-mode seed: prefill the title. */
    initialTitle?: string | null;
    goals?: Goal[];
    connected?: boolean;
    /** A Google account is on record but its grant no longer works. */
    googleDisconnected?: boolean;
    /** Create-mode seed for "publish to Google" (ritual blocks default on). */
    defaultPublish?: boolean;
    saving?: boolean;
    onClose: () => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onSaveTask: (payload: EventEditorSave) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onSaveGoogle: (event: CalendarEvent, patch: GoogleEventSave) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onDelete?: (task: CalendarTask) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onDuplicate?: (task: CalendarTask) => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onCreateNote?: (task: CalendarTask) => void;
  } = $props();

  const PRIORITIES: CalendarTaskPriority[] = ['LOW', 'MEDIUM', 'HIGH', 'URGENT'];
  const RECURRENCE_OPTIONS: { value: CalendarTaskRecurrence; labelKey: string }[] = [
    { value: 'NONE', labelKey: 'recurrenceNone' },
    { value: 'DAILY', labelKey: 'recurrenceDaily' },
    { value: 'WEEKLY', labelKey: 'recurrenceWeekly' },
    { value: 'MONTHLY', labelKey: 'recurrenceMonthly' },
  ];
  const REMINDER_OPTIONS: { minutes: number | null; labelKey: string }[] = [
    { minutes: null, labelKey: 'reminderNone' },
    { minutes: 5, labelKey: 'reminderMin5' },
    { minutes: 15, labelKey: 'reminderMin15' },
    { minutes: 30, labelKey: 'reminderMin30' },
    { minutes: 60, labelKey: 'reminderMin60' },
  ];
  // Muted palette aligned with the app's tone (#1658).
  const COLOR_SWATCHES = [
    { value: null as string | null, label: 'default' },
    { value: '#c8a96e', label: 'gold' },
    { value: '#7ba3d4', label: 'blue' },
    { value: '#6fbf8f', label: 'green' },
    { value: '#d9534f', label: 'red' },
    { value: '#a97fd4', label: 'purple' },
    { value: '#e08c3a', label: 'orange' },
  ];

  let title = $state('');
  let date = $state<string>('');
  let startTime = $state('');
  let endTime = $state('');
  let priority = $state<CalendarTaskPriority>('MEDIUM');
  let recurrence = $state<CalendarTaskRecurrence>('NONE');
  let reminder = $state<number | null>(null);
  let color = $state<string | null>(null);
  let description = $state('');
  let location = $state('');
  let attendees = $state('');
  let goalId = $state<number | null>(null);
  let publishToGoogle = $state(false);
  let error = $state<string | null>(null);
  // HTML descriptions (Google events) open in the formatted view; this flips
  // to the raw textarea when the user opts into editing the source (#1950).
  let descEditing = $state(false);
  let descIsHtml = $state(false);

  // Re-seed the form whenever the editor opens or the target changes.
  $effect(() => {
    if (!open) return;
    error = null;
    descEditing = false;
    descIsHtml = false;
    if (mode === 'edit-task' && task) {
      title = task.title;
      date = task.date ?? '';
      startTime = task.start_time?.slice(0, 5) ?? '';
      endTime = task.end_time?.slice(0, 5) ?? '';
      priority = task.priority;
      recurrence = task.recurrence;
      reminder = task.reminder_minutes;
      color = task.color;
      description = task.description ?? '';
      descIsHtml = looksLikeHtml(task.description);
      location = task.location ?? '';
      attendees = task.attendees ?? '';
      goalId = task.goal_id;
      publishToGoogle = false;
    } else if (mode === 'edit-google' && googleEvent) {
      title = googleEvent.summary ?? '';
      date = googleEvent.start_at.slice(0, 10);
      startTime = googleEvent.all_day ? '' : startTime;
      endTime = '';
      description = googleEvent.description ?? '';
      descIsHtml = looksLikeHtml(googleEvent.description);
      location = googleEvent.location ?? '';
      priority = 'MEDIUM';
      recurrence = 'NONE';
      reminder = null;
      color = null;
      attendees = '';
      goalId = null;
      publishToGoogle = false;
    } else {
      title = initialTitle ?? '';
      date = initialDate ?? '';
      startTime = initialTime?.slice(0, 5) ?? '';
      endTime = '';
      priority = 'MEDIUM';
      recurrence = 'NONE';
      reminder = null;
      color = null;
      description = '';
      location = '';
      attendees = '';
      goalId = initialGoalId;
      publishToGoogle = defaultPublish;
    }
  });

  function save(): void {
    const trimmed = title.trim();
    if (!trimmed) return;
    if (startTime && endTime && endTime <= startTime) {
      error = $t('calendar.endBeforeStart');
      return;
    }
    error = null;
    if (mode === 'edit-google' && googleEvent) {
      onSaveGoogle(googleEvent, {
        summary: trimmed,
        description: description.trim() || null,
        location: location.trim() || null,
      });
      return;
    }
    onSaveTask({
      title: trimmed,
      date: date || null,
      start_time: startTime ? `${startTime}:00` : null,
      end_time: endTime ? `${endTime}:00` : null,
      priority,
      recurrence,
      reminder_minutes: reminder,
      color,
      description: description.trim() || null,
      location: location.trim() || null,
      attendees: attendees.trim() || null,
      goal_id: goalId,
      publishToGoogle,
    });
  }

  const modalTitle = $derived(
    mode === 'create'
      ? $t('calendar.editor.newEvent')
      : mode === 'edit-google'
        ? $t('calendar.editor.editGoogle')
        : $t('calendar.editor.editEvent')
  );

  // Remote HTML — sanitized once per change, only read by the formatted view.
  const sanitizedDesc = $derived(descIsHtml ? sanitizeEventHtml(description) : '');
</script>

<ModalDialog {open} title={modalTitle} size="lg" onClose={onClose}>
  <form
    class="editor-form"
    onsubmit={(e) => {
      e.preventDefault();
      save();
    }}
  >
    <input
      class="input editor-title"
      type="text"
      bind:value={title}
      placeholder={$t('calendar.editor.titlePlaceholder')}
      aria-label={$t('calendar.editTitle')}
      maxlength="500"
      required
    />

    {#if mode !== 'edit-google'}
      <div class="editor-row">
        <label class="editor-field">
          <span class="caption">{$t('calendar.editor.date')}</span>
          <input class="input" type="date" bind:value={date} aria-label={$t('calendar.editor.date')} />
        </label>
        <label class="editor-field">
          <span class="caption">{$t('calendar.startTime')}</span>
          <input class="input" type="time" bind:value={startTime} aria-label={$t('calendar.startTime')} />
        </label>
        <label class="editor-field">
          <span class="caption">{$t('calendar.endTime')}</span>
          <input class="input" type="time" bind:value={endTime} aria-label={$t('calendar.endTime')} />
        </label>
      </div>
    {/if}

    <div class="editor-row">
      <label class="editor-field">
        <span class="caption">{$t('calendar.editor.location')}</span>
        <input
          class="input"
          type="text"
          bind:value={location}
          maxlength="500"
          placeholder={$t('calendar.editor.locationPlaceholder')}
        />
      </label>
    </div>

    <div class="editor-field">
      <div class="desc-head">
        <span class="caption">{$t('calendar.editor.description')}</span>
        {#if descIsHtml}
          <button
            type="button"
            class="btn btn-ghost desc-toggle"
            onclick={() => (descEditing = !descEditing)}
            title={descEditing
              ? $t('calendar.editor.viewFormatted')
              : $t('calendar.editor.editSource')}
          >
            {#if descEditing}
              <Eye size={12} />
              {$t('calendar.editor.viewFormatted')}
            {:else}
              <Pencil size={12} />
              {$t('calendar.editor.editSource')}
            {/if}
          </button>
        {/if}
      </div>
      {#if descIsHtml && !descEditing}
        <!-- Description is remote HTML — rendered only after DOMPurify
             sanitization in sanitizeEventHtml; never render it raw. -->
        <!-- eslint-disable-next-line svelte/no-at-html-tags -- sanitized upstream (DOMPurify) -->
        <div class="input editor-desc-view">{@html sanitizedDesc}</div>
      {:else}
        <textarea
          class="input editor-desc"
          bind:value={description}
          rows="5"
          maxlength="5000"
          aria-label={$t('calendar.editor.description')}
          placeholder={$t('calendar.editor.descriptionPlaceholder')}
        ></textarea>
      {/if}
    </div>

    {#if mode !== 'edit-google'}
      <div class="editor-row">
        <label class="editor-field">
          <span class="caption">{$t('calendar.priority')}</span>
          <select class="input" bind:value={priority}>
            {#each PRIORITIES as p (p)}
              <option value={p}>{$t(`calendar.priorities.${p}`)}</option>
            {/each}
          </select>
        </label>
        <label class="editor-field">
          <span class="caption">{$t('calendar.recurrence')}</span>
          <select class="input" bind:value={recurrence}>
            {#each RECURRENCE_OPTIONS as opt (opt.labelKey)}
              <option value={opt.value}>{$t(`calendar.${opt.labelKey}`)}</option>
            {/each}
          </select>
        </label>
        <label class="editor-field">
          <span class="caption">{$t('calendar.reminder')}</span>
          <select class="input" bind:value={reminder}>
            {#each REMINDER_OPTIONS as opt (opt.labelKey)}
              <option value={opt.minutes}>{$t(`calendar.${opt.labelKey}`)}</option>
            {/each}
          </select>
        </label>
      </div>

      <div class="editor-row">
        <label class="editor-field grow">
          <span class="caption">{$t('calendar.editor.attendees')}</span>
          <input
            class="input"
            type="text"
            bind:value={attendees}
            maxlength="2000"
            placeholder={$t('calendar.editor.attendeesPlaceholder')}
          />
        </label>
        <label class="editor-field">
          <span class="caption">{$t('calendar.editor.goal')}</span>
          <select class="input" bind:value={goalId}>
            <option value={null}>{$t('calendar.editor.noGoal')}</option>
            {#each goals as goal (goal.id)}
              <option value={goal.id}>{goal.title}</option>
            {/each}
          </select>
        </label>
      </div>

      <div class="editor-row color-row">
        <span class="caption">{$t('calendar.editor.color')}</span>
        <div class="swatches" role="radiogroup" aria-label={$t('calendar.editor.color')}>
          {#each COLOR_SWATCHES as swatch (swatch.label)}
            <button
              type="button"
              class="swatch"
              class:selected={color === swatch.value}
              style={swatch.value ? `background: ${swatch.value};` : ''}
              title={swatch.label}
              aria-label={swatch.label}
              aria-checked={color === swatch.value}
              role="radio"
              onclick={() => (color = swatch.value)}
            ></button>
          {/each}
        </div>
      </div>
    {/if}

    {#if error}<span class="editor-error caption">{error}</span>{/if}
    {#if mode === 'create' && googleDisconnected}
      <span class="editor-error caption" role="status">{$t('calendar.editor.googleDisconnected')}</span>
    {/if}

    <div class="editor-footer">
      {#if mode === 'edit-task' && task}
        <div class="editor-secondary">
          {#if onCreateNote}
            <button
              type="button"
              class="btn btn-ghost editor-btn"
              onclick={() => onCreateNote(task)}
              title={$t('calendar.editor.createNoteHint')}
            >
              <NotebookPen size={12} />
              {task.note_id ? $t('calendar.editor.openNote') : $t('calendar.editor.createNote')}
            </button>
          {/if}
          {#if onDuplicate}
            <button
              type="button"
              class="btn btn-ghost editor-btn"
              onclick={() => onDuplicate(task)}
            >
              <Copy size={12} />
              {$t('calendar.editor.duplicate')}
            </button>
          {/if}
          {#if onDelete}
            <button
              type="button"
              class="btn btn-ghost editor-btn danger"
              onclick={() => onDelete(task)}
            >
              <Trash2 size={12} />
              {$t('calendar.delete')}
            </button>
          {/if}
        </div>
      {:else if mode === 'edit-google' && safeExternalUrl(googleEvent?.html_link)}
        <div class="editor-secondary">
          <a
            class="btn btn-ghost editor-btn"
            href={safeExternalUrl(googleEvent?.html_link)}
            target="_blank"
            rel="noopener noreferrer external"
          >
            <ExternalLink size={12} />
            {$t('calendar.editor.openInGoogle')}
          </a>
        </div>
      {/if}
      {#if mode === 'create' && connected}
        <label class="publish-check" title={$t('calendar.publishToGoogleHint')}>
          <input type="checkbox" bind:checked={publishToGoogle} />
          <span>{$t('calendar.publishToGoogle')}</span>
        </label>
      {/if}
      <button type="submit" class="btn editor-save" disabled={saving || !title.trim()}>
        {saving ? $t('calendar.editor.saving') : $t('calendar.save')}
      </button>
    </div>
  </form>
</ModalDialog>

<style>
  .editor-form {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .editor-title {
    font-size: 15px;
    font-weight: 600;
  }

  .editor-row {
    display: flex;
    gap: 8px;
    align-items: flex-end;
    flex-wrap: wrap;
  }

  .editor-field {
    display: flex;
    flex-direction: column;
    gap: 3px;
    min-width: 0;
  }

  .editor-field.grow {
    flex: 1;
  }

  .editor-field .input {
    font-size: 12px;
    padding: var(--s2) var(--s2);
  }

  .desc-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }

  .desc-toggle {
    font-size: 11px;
    padding: 2px 6px;
    display: inline-flex;
    align-items: center;
    gap: 4px;
  }

  .editor-desc {
    resize: vertical;
    min-height: 120px;
    max-height: 280px;
    font-size: 12px;
  }

  .editor-desc-view {
    min-height: 120px;
    max-height: 280px;
    overflow-y: auto;
    line-height: 1.6;
    word-break: break-word;
  }

  /* {@html} content is NOT scoped by Svelte — style it via :global. */
  .editor-desc-view :global(p) {
    margin: 0 0 0.6em;
  }

  .editor-desc-view :global(p:last-child) {
    margin-bottom: 0;
  }

  .editor-desc-view :global(a) {
    color: var(--accent);
  }

  .editor-desc-view :global(ul),
  .editor-desc-view :global(ol) {
    margin: 0 0 0.6em;
    padding-left: 1.4em;
  }

  .editor-desc-view :global(blockquote) {
    margin: 0.5em 0;
    padding-left: 12px;
    border-left: 3px solid var(--border);
    color: var(--text-secondary);
  }

  .color-row {
    align-items: center;
    gap: 10px;
  }

  .swatches {
    display: flex;
    gap: 6px;
  }

  .swatch {
    width: 18px;
    height: 18px;
    border-radius: 50%;
    border: 2px solid transparent;
    background: var(--elevated, rgba(255, 255, 255, 0.08));
    cursor: pointer;
    padding: 0;
  }

  .swatch.selected {
    border-color: var(--xp);
    box-shadow: 0 0 0 2px color-mix(in srgb, var(--xp) 35%, transparent);
  }

  .editor-error {
    color: var(--error, #ef4444);
  }

  .editor-footer {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-top: 4px;
    flex-wrap: wrap;
  }

  .editor-secondary {
    display: flex;
    gap: 4px;
    flex: 1;
    flex-wrap: wrap;
  }

  .editor-btn {
    font-size: 11px;
    padding: 4px 8px;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    text-decoration: none;
    color: inherit;
  }

  .editor-btn.danger:hover {
    color: var(--error, #ef4444);
  }

  .publish-check {
    display: flex;
    align-items: center;
    gap: 5px;
    font-size: 11px;
    color: var(--text-muted);
    cursor: pointer;
    margin-left: auto;
  }

  .editor-save {
    margin-left: auto;
  }

  .publish-check + .editor-save {
    margin-left: 0;
  }
</style>
