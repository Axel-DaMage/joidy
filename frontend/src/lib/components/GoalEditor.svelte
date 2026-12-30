<script lang="ts">
  // Goal Editor — container component (#935). Owns the shared `goalEditor`
  // store and renders a single-column editing surface at every breakpoint:
  // the responsive properties pane was removed in #2522 — every field it
  // edited lives in the Settings modal now, and focus sessions launch from
  // the pomodoro toolbar action.
  // GoalEditorContent reads and writes the store directly — no prop drilling
  // past one level.
  import { onDestroy } from 'svelte';
  import { get } from 'svelte/store';
  import { Trash2, X, Maximize, Settings, CheckCircle2, Sun, Moon, Zap, Timer, Play, NotebookPen } from '$lib/icons';
                          import 'highlight.js/styles/github-dark.css';
  import { api, type Goal, type GoalContext, type Note } from '$lib/api';
  import { t } from 'svelte-i18n';
  import { logger } from '$lib/utils/logger';
  import { createTimerRegistry } from '$lib/utils/timer';
  import { goalEditor } from '$lib/stores/goalEditor.svelte';
  import { workMins } from '$lib/stores/pomodoro';
  import { startFocusMode, isActive as focusActive } from '$lib/stores/focusMode';
  import GoalEditorContent from './GoalEditorContent.svelte';
  import ConfirmDialog from './ConfirmDialog.svelte';

  const timers = createTimerRegistry();

  const AUTOSAVE_DELAY = 2000;

  interface Props {
    goal?: Goal | null;
    /** Initial body content (markdown). After mount the store owns it. */
    content?: string;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onCreateNote?: (title: string) => void | Note | Promise<void | Note>;
    // Runes-style callback props — the Svelte 5 replacement for
    // component event dispatching (#1271).
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onSave?: (detail: { title: string; content: string }) => void;
    onCancel?: () => void;
    onDelete?: () => void;
    onComplete?: () => void;
    onEdit?: () => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onContextChange?: (detail: { context: GoalContext; goal: Goal }) => void;
    /** Fired when the editor persists a field change outside the settings
     *  modal (e.g. the pomodoro popover's create-and-link-note action). */
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onGoalUpdate?: (detail: { goal: Goal }) => void;
  }

  const {
    goal = null,
    content = '',
    onCreateNote,
    onSave = undefined,
    onCancel = undefined,
    onDelete = undefined,
    onComplete = undefined,
    onEdit = undefined,
    onContextChange = undefined,
    onGoalUpdate = undefined,
  }: Props = $props();

  // ── Store sync ─────────────────────────────────────────────────────────────
  // The store is the single source of truth for the editor; props flow in one way.
  $effect(() => {
    goalEditor.goal = goal ?? null;
  });
  // Only overwrite the title when the incoming goal actually carries a
  // different one (reload, goal→goal navigation). Settings-modal saves swap
  // the goal object with the same title — mirroring unconditionally would
  // clobber in-progress title edits (#935).
  let lastSyncedGoal: { id: number | null; title: string } | null = null;
  $effect(() => {
    const id = goal?.id ?? null;
    const incoming = goal?.title ?? '';
    if (!lastSyncedGoal || lastSyncedGoal.id !== id || lastSyncedGoal.title !== incoming) {
      goalEditor.title = incoming;
    }
    lastSyncedGoal = { id, title: incoming };
  });
  $effect(() => {
    goalEditor.content = content ?? '';
  });

  // Reset transient state when navigating goal → goal without remounting
  // (the [id] page reuses this component for client-side navigation).
  let lastGoalId: number | null = null;
  $effect(() => {
    const id = goal?.id ?? null;
    if (id !== lastGoalId) {
      lastGoalId = id;
      goalEditor.deleteConfirm = false;
      goalEditor.saved = false;
      pomodoroOpen = false;
    }
  });

  // ── Energy context (#1200) ────────────────────────────────────────────────
  // ANY is the default so classification stays optional. Persisted immediately
  // via the goal update endpoint.
  let goalContext = $derived<GoalContext>(goal?.context ?? 'ANY');

  const CONTEXT_OPTIONS: GoalContext[] = ['ANY', 'MORNING', 'NIGHT'];
  const CONTEXT_LABEL_KEYS: Record<GoalContext, string> = {
    ANY: 'contextAny',
    MORNING: 'contextMorning',
    NIGHT: 'contextNight',
  };
  const CONTEXT_HINT_KEYS: Record<GoalContext, string> = {
    ANY: 'contextAnyHint',
    MORNING: 'contextMorningHint',
    NIGHT: 'contextNightHint',
  };

  async function selectContext(ctx: GoalContext) {
    if (!goal || ctx === goalContext || goalEditor.contextSaving) return;
    const prev = goalContext;
    goalContext = ctx;
    goalEditor.contextSaving = true;
    try {
      const updated = await api.goals.update(goal.id, { context: ctx });
      goalEditor.goal = updated;
      onContextChange?.({ context: ctx, goal: updated });
    } catch (e) {
      goalContext = prev;
      logger.error('[GoalEditor] context update failed:', e);
    } finally {
      goalEditor.contextSaving = false;
    }
  }

  // ── Autosave ───────────────────────────────────────────────────────────────
  let autosaveTimer: ReturnType<typeof setTimeout> | undefined;

  function triggerAutosave() {
    goalEditor.hasUnsavedChanges = true;
    clearTimeout(autosaveTimer);
    autosaveTimer = setTimeout(() => {
      if (goalEditor.title.trim()) handleSave();
      else goalEditor.hasUnsavedChanges = false;
    }, AUTOSAVE_DELAY);
  }

  // Browser-level guard: warn before closing the tab with unsaved work.
  function handleBeforeUnload(e: BeforeUnloadEvent) {
    if (!goalEditor.hasUnsavedChanges) return;
    e.preventDefault();
    e.returnValue = '';
  }

  function handleDeleteClick() {
    goalEditor.deleteConfirm = true;
  }

  // ── Zen mode (#270): sync with body class to hide layout chrome ────────────
  $effect(() => {
    if (typeof document !== 'undefined') {
      document.body.classList.toggle('zen-mode-active', goalEditor.zenMode);
    }
  });

  onDestroy(() => {
    if (typeof document !== 'undefined') document.body.classList.remove('zen-mode-active');
    timers.clearAll();
    clearTimeout(autosaveTimer);
  });

  // charCount is O(1) — instant. wordCount splits the whole document per
  // keystroke; as a display stat it trails typing by 200ms instead of adding
  // GC pressure to the hot path (same pattern as NoteEditor).
  const charCount = $derived(goalEditor.content.length);
  let wordCount = $state(0);
  $effect(() => {
    const text = goalEditor.content;
    const timer = setTimeout(() => {
      wordCount = text.trim() ? text.trim().split(/\s+/).length : 0;
    }, 200);
    return () => clearTimeout(timer);
  });

  async function handleSave() {
    if (!goalEditor.title.trim()) return;
    goalEditor.saving = true;
    onSave?.({ title: goalEditor.title.trim(), content: goalEditor.content });
    goalEditor.saving = false;
    goalEditor.saved = true;
    goalEditor.hasUnsavedChanges = false;
    timers.timeout(() => (goalEditor.saved = false), 2000);
  }

  // ── Pomodoro toolbar action (#2522) ─────────────────────────────────────────
  // Small duration picker that launches a focus session via the canonical
  // startFocusMode path — it handles the pomodoro timer override, zen mode
  // and the server-side session sync (POST /focus/sessions). When the goal
  // has a linked note the session attaches to it server-side; otherwise it
  // starts generic, and the popover offers the existing create-and-link flow.
  const POMODORO_PRESETS = [15, 25, 45, 60];

  let pomodoroOpen = $state(false);
  // The user's configured work length is the natural default; the picker only
  // applies a transient per-session override (setSessionWorkMinutes), never
  // touching the persisted pomodoro prefs (#1890).
  let pomodoroMins = $state(get(workMins));
  let linkingNote = $state(false);

  const linkedNoteId = $derived(goalEditor.goal?.note_id ?? goal?.note_id ?? null);

  function startPomodoro() {
    const mins = Math.max(5, Math.min(180, Math.round(pomodoroMins) || 25));
    pomodoroOpen = false;
    startFocusMode(linkedNoteId != null ? String(linkedNoteId) : undefined, mins);
  }

  // Offered when the goal has no linked note: reuse the page's
  // createNoteAndLink flow, then persist the new link so the session — and
  // any later save — carries it.
  async function linkNoteForFocus() {
    const g = goalEditor.goal ?? goal;
    if (!g || !onCreateNote || linkingNote) return;
    linkingNote = true;
    try {
      const created = await onCreateNote(goalEditor.title.trim() || g.title || '');
      if (created && typeof created === 'object' && 'id' in created) {
        const updated = await api.goals.update(g.id, { note_id: created.id });
        goalEditor.goal = updated;
        onGoalUpdate?.({ goal: updated });
      }
    } catch (e) {
      logger.error('[GoalEditor] linked-note creation failed:', e);
    } finally {
      linkingNote = false;
    }
  }

  function onKeydown(e: KeyboardEvent) {
    if ((e.ctrlKey || e.metaKey) && e.key === 's') {
      e.preventDefault();
      handleSave();
    }
    if (e.key === 'Escape') {
      if (goalEditor.deleteConfirm) return;
      e.preventDefault();
      e.stopPropagation();
      if (pomodoroOpen) {
        pomodoroOpen = false;
      } else if (goalEditor.zenMode) {
        goalEditor.zenMode = false;
      } else {
        onCancel?.();
      }
    }
  }
</script>

<svelte:window onkeydown={onKeydown} onbeforeunload={handleBeforeUnload} />

<div class={['editor-shell', { 'zen-mode': goalEditor.zenMode }]}>
  {#if !goalEditor.zenMode}
    <div class="toolbar">
      <div class="toolbar-left">
        {#if goal}
          <div
            class="context-selector"
            role="radiogroup"
            aria-label={$t('goalsPage.contextLabel')}
            title={$t('goalsPage.contextHelper')}
          >
            {#each CONTEXT_OPTIONS as ctx (ctx)}
              <button
                class={['context-chip', { active: goalContext === ctx }]}
                role="radio"
                aria-checked={goalContext === ctx}
                disabled={goalEditor.contextSaving}
                onclick={() => selectContext(ctx)}
                title={$t(`goalsPage.${CONTEXT_HINT_KEYS[ctx]}`)}
              >
                {#if ctx === 'MORNING'}<Sun size={12} />{:else if ctx === 'NIGHT'}<Moon
                    size={12}
                  />{:else}<Zap size={12} />{/if}
                <span>{$t(`goalsPage.${CONTEXT_LABEL_KEYS[ctx]}`)}</span>
              </button>
            {/each}
          </div>
        {/if}
      </div>

      <div class="toolbar-right">
        <span class="stat">{$t('editorStatus.words', { values: { count: wordCount } })}</span>
        <span class="stat">{$t('editorStatus.characters', { values: { count: charCount } })}</span>

        <button
          class={['toolbar-btn icon-only', { active: goalEditor.zenMode }]}
          aria-pressed={goalEditor.zenMode}
          onclick={() => (goalEditor.zenMode = !goalEditor.zenMode)}
          title={$t('goalEditor.zenMode')}
          aria-label={$t('goalEditor.zenModeShort')}
        >
          <Maximize size={14} />
        </button>

        <!-- Pomodoro action (#2522): duration picker → focus session. -->
        {#if goal}
          <div class="pomodoro-anchor">
            <button
              class={['toolbar-btn icon-only', { active: pomodoroOpen || $focusActive }]}
              onclick={() => (pomodoroOpen = !pomodoroOpen)}
              title={$t('goalEditor.pomodoro')}
              aria-label={$t('goalEditor.pomodoro')}
              aria-haspopup="dialog"
              aria-expanded={pomodoroOpen}
            >
              <Timer size={14} />
            </button>

            {#if pomodoroOpen}
              <!-- Backdrop to close the picker on outside click -->
              <div
                class="pomodoro-backdrop"
                onclick={() => (pomodoroOpen = false)}
                role="presentation"
                tabindex="-1"
              ></div>

              <div
                class="pomodoro-pop"
                role="dialog"
                aria-label={$t('goalEditor.pomodoro')}
                tabindex="-1"
              >
                <span class="pomodoro-label">{$t('goalEditor.pomodoroDuration')}</span>
                <div
                  class="pomodoro-presets"
                  role="group"
                  aria-label={$t('goalEditor.pomodoroDuration')}
                >
                  {#each POMODORO_PRESETS as mins (mins)}
                    <button
                      type="button"
                      class={['pomodoro-chip', { selected: pomodoroMins === mins }]}
                      aria-pressed={pomodoroMins === mins}
                      onclick={() => (pomodoroMins = mins)}
                    >
                      {mins}
                    </button>
                  {/each}
                  <input
                    type="number"
                    class="pomodoro-custom"
                    min="5"
                    max="180"
                    bind:value={pomodoroMins}
                    aria-label={$t('ritual.launch.minutesShort', {
                      values: { count: pomodoroMins },
                    })}
                  />
                </div>

                {#if linkedNoteId != null}
                  <span class="pomodoro-note-hint">{$t('goalEditor.pomodoroLinked')}</span>
                {:else if onCreateNote}
                  <button
                    type="button"
                    class="pomodoro-link"
                    onclick={linkNoteForFocus}
                    disabled={linkingNote}
                  >
                    <NotebookPen size={12} />
                    <span>{$t('goalEditor.pomodoroCreateNote')}</span>
                  </button>
                {/if}

                <button type="button" class="pomodoro-start" onclick={startPomodoro}>
                  <Play size={13} />
                  <span>{$t('home.startFocusMode')}</span>
                </button>
              </div>
            {/if}
          </div>
        {/if}

        <button
          class={['toolbar-btn complete-btn', { completed: goal?.is_completed }]}
          onclick={() => onComplete?.()}
          title={goal?.is_completed ? $t('goalEditor.markPending') : $t('goalsPage.completeGoal')}
        >
          <CheckCircle2 size={14} />
          <span>{goal?.is_completed ? $t('goalsPage.completed') : $t('goalsPage.complete')}</span>
        </button>

        <!-- Autosave status — saving is automatic (2s debounce, Ctrl+S forces
             an immediate flush); the button it replaces was a redundant manual
             affordance. Same states as the note editor toolbar. -->
        {#if goalEditor.saving}
          <span class={['save-state', { saving: goalEditor.saving }]} title={$t('editorStatus.saving')}>{$t('editorStatus.saving')}</span>
        {:else if goalEditor.saved}
          <span class="save-state saved" title={$t('editorStatus.savedHint')}>{$t('editorStatus.saved')}</span>
        {:else if goalEditor.hasUnsavedChanges}
          <span class="unsaved-indicator" title={$t('editorStatus.unsavedHint')}>·</span>
        {/if}

        <button
          class="toolbar-btn"
          onclick={() => onEdit?.()}
          title={$t('goalEditor.editGoalSettings')}
        >
          <Settings size={14} />
          <span>{$t('goalEditor.settings')}</span>
        </button>

        <button
          type="button"
          class="toolbar-btn delete-btn"
          onclick={handleDeleteClick}
          title={$t('goalCard.delete')}
          aria-label={$t('goalCard.delete')}
        >
          <Trash2 size={14} />
          <span>{$t('common.delete')}</span>
        </button>

        <button
          class="toolbar-btn"
          onclick={() => onCancel?.()}
          title={$t('goalEditor.close')}
          aria-label={$t('goalEditor.close')}
        >
          <X size={14} />
        </button>
      </div>
    </div>
  {/if}

  <div class="title-row">
    <input
      class="title-input"
      bind:value={goalEditor.title}
      placeholder={$t('goalEditor.titlePlaceholder')}
      aria-label={$t('goalEditor.titlePlaceholder')}
      oninput={() => triggerAutosave()}
      onkeydown={(e) => e.key === 'Enter' && handleSave()}
    />
  </div>

  <!-- Single-column editing surface at every breakpoint (#2522) — the
       properties pane was consolidated into the Settings modal. -->
  <div class="editor-body" role="region" aria-label={$t('goalEditor.editorPaneLabel')}>
    <GoalEditorContent onInput={triggerAutosave} onSave={handleSave} />
  </div>
</div>

<ConfirmDialog
  open={goalEditor.deleteConfirm}
  title={$t('goalCard.delete')}
  message={$t('goalEditor.deleteConfirmMessage', {
    values: { title: goalEditor.title || goal?.title || '' },
  })}
  confirmLabel={$t('common.delete')}
  danger
  onConfirm={() => onDelete?.()}
  onClose={() => (goalEditor.deleteConfirm = false)}
/>

<style>
  .editor-shell {
    display: flex;
    flex-direction: column;
    height: 100%;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    overflow: hidden;
  }

  .editor-shell.zen-mode {
    position: fixed;
    top: 0;
    left: 0;
    width: 100vw;
    height: 100vh;
    z-index: var(--z-tooltip);
    border: none;
    border-radius: 0;
    background: var(--bg);
    padding-top: 40px;
  }

  .toolbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 6px 20px;
    border-bottom: 1px solid var(--border);
    background: var(--surface);
    flex-shrink: 0;
    gap: var(--s3);
    position: relative;
    z-index: var(--z-sticky);
  }

  .toolbar-left,
  .toolbar-right {
    display: flex;
    align-items: center;
    gap: var(--s2);
    flex-wrap: wrap;
  }

  .context-selector {
    display: inline-flex;
    gap: 3px;
    padding: 3px;
    background: var(--surface-hover);
    border-radius: var(--r);
    border: 1px solid var(--border);
  }

  .context-chip {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 3px 9px;
    border: 1px solid transparent;
    border-radius: var(--r);
    background: transparent;
    color: var(--text-muted);
    font-size: 11px;
    font-family: var(--font-sans);
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .context-chip:hover:not(:disabled) {
    color: var(--text-primary);
  }
  .context-chip.active {
    background: var(--accent);
    color: var(--accent-contrast-text, var(--bg));
    font-weight: 600;
  }
  .context-chip:disabled {
    opacity: 0.5;
    cursor: default;
  }

  .stat {
    font-size: 11px;
    font-family: var(--font-mono);
    color: var(--text-muted);
  }

  .toolbar-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 4px 10px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: transparent;
    color: var(--text-secondary);
    font-size: 11px;
    font-family: var(--font-sans);
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .toolbar-btn:hover {
    background: var(--elevated);
    color: var(--text-primary);
  }
  .toolbar-btn.active {
    border-color: var(--text-secondary);
    color: var(--text-primary);
  }
  .toolbar-btn:disabled {
    opacity: 0.4;
    cursor: default;
  }

  .save-state {
    font-size: 11px;
    font-family: var(--font-mono);
    color: var(--text-muted);
    white-space: nowrap;
  }
  .save-state.saving {
    color: var(--text-secondary);
  }
  .save-state.saved {
    color: var(--success);
  }

  .complete-btn {
    border-color: var(--success);
    color: var(--success);
  }
  .complete-btn:hover {
    background: color-mix(in srgb, var(--success) 15%, transparent);
    color: color-mix(in srgb, var(--success) 60%, var(--text-primary));
  }
  .complete-btn.completed {
    background: var(--success);
    color: var(--surface);
  }

  .delete-btn {
    border-color: color-mix(in srgb, var(--error) 50%, var(--border));
    color: var(--error);
  }
  .delete-btn:hover {
    background: color-mix(in srgb, var(--error) 15%, transparent);
    color: color-mix(in srgb, var(--error) 60%, var(--text-primary));
    border-color: var(--error);
  }

  /* Unsaved-changes dot — same pulse as the note editor toolbar. */
  .unsaved-indicator {
    color: var(--warning);
    font-size: 18px;
    font-weight: 700;
    line-height: 1;
    animation: pulse-dot 1.5s ease-in-out infinite;
  }

  @keyframes pulse-dot {
    0%,
    100% {
      opacity: 1;
    }
    50% {
      opacity: 0.3;
    }
  }

  .title-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
    border-radius: var(--r-sm);
  }
  .title-input {
    flex: 1;
    background: transparent;
    border: none;
    outline: none;
    font-size: 22px;
    font-weight: 400;
    font-family: var(--font-sans);
    color: var(--text-primary);
    line-height: 1.3;
  }
  .title-input::placeholder {
    color: var(--text-muted);
  }

  .title-row {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 20px 24px 12px;
    border-bottom: 1px solid var(--border-light, var(--border));
    flex-shrink: 0;
  }

  /* ── Pomodoro picker (#2522) ── */
  .pomodoro-anchor {
    position: relative;
    display: inline-block;
    z-index: auto;
  }

  .pomodoro-backdrop {
    position: fixed;
    inset: 0;
    z-index: var(--z-dropdown);
    cursor: default;
  }

  .pomodoro-pop {
    position: absolute;
    top: calc(100% + 6px);
    right: 0;
    width: 220px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 10px 12px 12px;
    box-shadow: 0 10px 25px rgba(0, 0, 0, 0.4);
    z-index: var(--z-modal);
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .pomodoro-label {
    font-size: 10px;
    font-family: var(--font-mono);
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--text-muted);
  }

  .pomodoro-presets {
    display: flex;
    gap: 6px;
    align-items: stretch;
  }

  .pomodoro-chip {
    flex: 1;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    padding: 7px 0;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: transparent;
    color: var(--text-muted);
    font-size: 11px;
    font-family: var(--font-mono);
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .pomodoro-chip:hover {
    color: var(--text-primary);
    background: var(--elevated);
  }
  .pomodoro-chip.selected {
    background: var(--accent);
    border-color: var(--accent);
    color: var(--accent-contrast-text, var(--bg));
    font-weight: 600;
  }
  .pomodoro-chip:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }

  .pomodoro-custom {
    width: 56px;
    padding: 7px 6px;
    font-size: 11px;
    font-family: var(--font-mono);
    color: var(--text-primary);
    background: var(--surface-hover);
    border: 1px solid var(--border);
    border-radius: var(--r);
    text-align: center;
  }
  .pomodoro-custom:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 1px;
  }

  .pomodoro-note-hint {
    font-size: 10px;
    font-family: var(--font-mono);
    color: var(--text-muted);
  }

  .pomodoro-link {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    padding: 7px 10px;
    border: 1px dashed var(--border);
    border-radius: var(--r);
    background: transparent;
    color: var(--text-muted);
    font-size: 11px;
    font-family: var(--font-sans);
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .pomodoro-link:hover:not(:disabled) {
    color: var(--text-primary);
    border-color: var(--text-secondary);
  }
  .pomodoro-link:disabled {
    opacity: 0.5;
    cursor: default;
  }

  .pomodoro-start {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    padding: 8px 10px;
    border: 1px solid var(--accent);
    border-radius: var(--r);
    background: var(--accent);
    color: var(--accent-contrast-text, var(--bg));
    font-size: 11px;
    font-weight: 600;
    font-family: var(--font-sans);
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .pomodoro-start:hover {
    filter: brightness(1.08);
  }

  /* ── Editor body — single column at every breakpoint (#2522). ── */
  .editor-body {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
  }
</style>
