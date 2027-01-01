<script lang="ts">
  // Learning Paths study panel (#2719, epic #2713): the per-concept study
  // session — managed vault note preview, study checklist, concept-linked
  // focus timer and the explicit mastery/reset actions, all driven by the
  // shared pomodoro/focus stores (no forked timer logic).
  //
  // Evidence model (#2720): mastery is always allowed, but XP scales with
  // server-verifiable evidence — checklist completion, concept-linked focus
  // sessions and edits to the managed note. The panel surfaces that model:
  // each section shows its own live evidence state rather than gating.
  import { t } from 'svelte-i18n';
  import { api, type LearnConceptDetail } from '$lib/api';
  import {
    phase,
    running,
    secondsLeft,
    totalSec,
    pomodorosDone,
    toggleTimer,
  } from '$lib/stores/pomodoro';
  import {
    isActive as focusActive,
    focusSession,
    startFocusMode,
  } from '$lib/stores/focusMode';
  import { getTimerParts } from '$lib/utils/clock';
  import { formatDate } from '$lib/utils/date';
  import { renderMarkdown } from '$lib/utils/markdown';
  import { drawerIn } from '$lib/utils/motion';
  import { logger } from '$lib/utils/logger';
  import {
    focusLinkFor,
    masteryAward,
    noteSyncKey,
    studyPanelModel,
  } from '$lib/utils/learnStudy';
  import ConfirmDialog from '$lib/components/ConfirmDialog.svelte';
  import {
    BookOpen,
    Check,
    ChevronDown,
    ChevronRight,
    Flame,
    Info,
    LoaderCircle,
    NotebookPen,
    Pause,
    Play,
    RotateCcw,
    Trash2,
    X,
  } from '$lib/icons';

  interface Props {
    detail: LearnConceptDetail | null;
    loading?: boolean;
    mutating?: boolean;
    mutationError?: string;
    onClose?: () => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onToggleItem?: ((index: number, checked: boolean) => void) | undefined;
    onMaster?: () => void;
    onReset?: () => void;
    onDeleteProgress?: () => void;
  }

  const {
    detail = null,
    loading = false,
    mutating = false,
    mutationError = '',
    onClose = undefined,
    onToggleItem = undefined,
    onMaster = undefined,
    onReset = undefined,
    onDeleteProgress = undefined,
  }: Props = $props();

  const model = $derived(studyPanelModel(detail));
  const award = $derived(masteryAward(detail));

  // ── Timer — the shared pomodoro stores own the countdown; the panel only
  // renders state and starts a concept-linked focus session (#2719). ──────────
  const timerParts = $derived(getTimerParts($secondsLeft));
  const timeLeft = $derived(
    timerParts.h > 0
      ? `${timerParts.hours}:${timerParts.minutes}:${timerParts.seconds}`
      : `${timerParts.minutes}:${timerParts.seconds}`
  );
  const phaseLabel = $derived($t(`pomodoro.phase.${$phase}`));
  const focusLink = $derived(
    detail ? focusLinkFor(detail.id, $focusActive, $focusSession.conceptId) : 'none'
  );

  function startStudySession() {
    if (!detail || !model?.canStudy || $focusActive) return;
    // Session metadata carries concept_id → its completion counts as mastery
    // evidence server-side (#2720). The pomodoro timer starts with it.
    startFocusMode(undefined, undefined, detail.id);
  }

  // ── Managed note preview — the concept note is `joidy_generated` on disk
  // (never a notes row), so it streams through the auth-gated /vault/files
  // mount and renders read-only. The managed checklist section stays in sync:
  // every study mutation regenerates the note server-side, and the open
  // preview refetches on the sync key. ────────────────────────────────────────
  let noteOpen = $state(false);
  let noteContent = $state<string | null>(null);
  let noteLoading = $state(false);
  let noteError = $state(false);

  const noteHtml = $derived(noteContent ? renderMarkdown(noteContent) : '');

  async function loadNote() {
    if (!detail?.note_path || noteLoading) return;
    noteLoading = true;
    noteError = false;
    try {
      noteContent = await api.vault.readFile(detail.note_path);
    } catch (e) {
      logger.warn('[paths] managed note fetch failed:', e);
      noteContent = null;
      noteError = true;
    } finally {
      noteLoading = false;
    }
  }

  function toggleNote() {
    noteOpen = !noteOpen;
    if (noteOpen && noteContent === null) void loadNote();
  }

  // Refetch an open preview whenever the note's generated sections change —
  // checklist toggles, mastery and resets all rewrite them (#2717).
  let lastSyncKey = $state('');
  $effect(() => {
    const key = noteSyncKey(detail);
    if (key === lastSyncKey) return;
    lastSyncKey = key;
    if (noteOpen) void loadNote();
  });

  // ── Delete progress — destructive enough to confirm (drops checklist state
  // and mastery bookkeeping; the catalog concept is never touched). ───────────
  let confirmDelete = $state(false);
</script>

<aside class="study-panel" in:drawerIn aria-label={$t('learn.study.panelTitle')}>
  {#if loading && !detail}
    <div class="panel-loading caption">
      <LoaderCircle size={14} class="spin" />
      {$t('learn.loadingGraph')}
    </div>
  {:else if detail && model}
    <div class="panel-head">
      <span class="state-tag" data-state={detail.state}>{$t(`learn.states.${detail.state}`)}</span>
      <button class="panel-close" onclick={() => onClose?.()} aria-label={$t('common.close')}>
        <X size={12} />
      </button>
    </div>
    <h4 class="panel-title">{detail.title}</h4>
    {#if detail.summary}<p class="panel-summary caption">{detail.summary}</p>{/if}
    {#if detail.state === 'mastered' && (model.masteredAt || model.resetCount > 0)}
      <div class="panel-meta caption mono">
        {#if model.masteredAt}
          <span>{$t('learn.study.masteredAt', { values: { date: formatDate(model.masteredAt) } })}</span>
        {/if}
        {#if model.resetCount > 0}
          <span>{$t('learn.study.resetCount', { values: { count: model.resetCount } })}</span>
        {/if}
      </div>
    {/if}

    <!-- Timer — shared pomodoro stores; a concept-linked focus session is the
         only study evidence the timer can mint (#2720). -->
    <section class="panel-section">
      <div class="section-head label">
        <span class="section-title"><Flame size={11} />{$t('learn.study.timer')}</span>
        <span class="mono timer-read" data-phase={$phase} role="timer" aria-label={phaseLabel}>
          {timeLeft}
        </span>
      </div>
      <div class="timer-row">
        {#if $running}
          <button class="btn btn-ghost timer-btn" onclick={toggleTimer} aria-label={$t('learn.study.pause')}>
            <Pause size={12} />
          </button>
        {:else if $focusActive || $secondsLeft < $totalSec || $pomodorosDone > 0}
          <button class="btn btn-ghost timer-btn" onclick={toggleTimer} aria-label={$t('learn.study.resume')}>
            <Play size={12} />
          </button>
        {/if}
        {#if !$focusActive}
          {#if model.canStudy}
            <button class="btn btn-primary focus-btn" onclick={startStudySession}>
              <Flame size={12} />
              {$t('learn.study.startFocus')}
            </button>
          {:else}
            <span class="caption locked-hint">{$t('learn.study.focusLockedHint')}</span>
          {/if}
        {:else}
          <span class="caption focus-state" data-link={focusLink}>
            {#if focusLink === 'linked'}
              {$t('learn.study.focusLinked')}
            {:else if focusLink === 'other'}
              {$t('learn.study.focusOther')}
            {:else}
              {$t('learn.study.focusUnlinked')}
            {/if}
          </span>
        {/if}
      </div>
    </section>

    <!-- Checklist — persisted via PUT /learn/concepts/{id}/items; locked
         concepts render read-only. -->
    {#if model.hasItems}
      <section class="panel-section">
        <div class="section-head label">
          {$t('learn.detail.checklist')}
          <span class="mono detail-progress">
            {$t('learn.detail.progress', { values: { done: model.checklistDone, total: model.checklistTotal } })}
          </span>
        </div>
        <ul class="detail-items">
          {#each detail.study_items as item, i (i)}
            <li>
              <label class={{ disabled: !model.checklistEnabled }}>
                <input
                  type="checkbox"
                  checked={detail.done_items.includes(i)}
                  disabled={!model.checklistEnabled || mutating}
                  onchange={(e) => onToggleItem?.(i, e.currentTarget.checked)}
                />
                <span class="caption">{item}</span>
              </label>
            </li>
          {/each}
        </ul>
      </section>
    {:else}
      <p class="caption no-items">{$t('learn.study.noItems')}</p>
    {/if}

    {#if detail.prerequisite_ids.length > 0}
      <div class="detail-prereqs caption">
        {$t('learn.detail.prereqCount', { values: { count: detail.prerequisite_ids.length } })}
      </div>
    {/if}

    <!-- Managed vault note — path + on-demand preview of the file Joidy owns
         (joidy_generated → no notes row, no /notes route target). -->
    <section class="panel-section note-section">
      <button class="note-toggle" onclick={toggleNote} aria-expanded={noteOpen} disabled={!model.hasNote}>
        {#if noteOpen}<ChevronDown size={12} />{:else}<ChevronRight size={12} />{/if}
        <BookOpen size={12} />
        <span class="note-toggle-label">{$t('learn.study.note')}</span>
      </button>
      {#if !model.hasNote}
        <p class="caption note-hint">{$t('learn.study.noteMissing')}</p>
      {:else}
        <div class="detail-note caption" title={detail.note_path}>
          {$t('learn.detail.note', { values: { path: detail.note_path } })}
        </div>
        {#if noteOpen}
          <div class="note-body">
            {#if noteLoading && noteContent === null}
              <span class="caption note-hint"><LoaderCircle size={12} class="spin" /> {$t('learn.study.noteLoading')}</span>
            {:else if noteError}
              <span class="caption note-error">{$t('learn.study.noteError')}</span>
              <button class="btn btn-ghost" onclick={loadNote}>{$t('common.retry')}</button>
            {:else if noteHtml}
              <!-- eslint-disable-next-line svelte/no-at-html-tags -- renderMarkdown output is DOMPurify-sanitized -->
              <div class="note-render preview">{@html noteHtml}</div>
            {/if}
          </div>
        {/if}
      {/if}
    </section>

    <!-- Evidence model — static hint; the live counters sit in each section. -->
    <p class="evidence-hint caption">
      <Info size={11} />
      {$t('learn.study.evidence')}
    </p>

    {#if award}
      <p class="award caption">
        <NotebookPen size={11} />
        {$t('learn.study.xpAwarded', { values: { xp: award.xp_awarded } })}
      </p>
    {/if}

    {#if mutationError}<p class="detail-error caption">{mutationError}</p>{/if}

    <div class="detail-actions">
      {#if model.canMaster}
        <button class="btn btn-primary" disabled={mutating} onclick={() => onMaster?.()}>
          <Check size={13} />
          {$t('learn.detail.markMastered')}
        </button>
      {:else if model.canReset}
        <button class="btn btn-ghost" disabled={mutating} onclick={() => onReset?.()}>
          <RotateCcw size={12} />
          {$t('learn.detail.reset')}
        </button>
        <button class="btn btn-ghost danger" disabled={mutating} onclick={() => (confirmDelete = true)}>
          <Trash2 size={12} />
          {$t('learn.study.deleteProgress')}
        </button>
      {:else}
        <span class="caption locked-hint">{$t('learn.detail.lockedHint')}</span>
      {/if}
    </div>
  {:else}
    <div class="panel-loading caption">{$t('learn.loadError')}</div>
  {/if}
</aside>

<ConfirmDialog
  open={confirmDelete}
  title={$t('learn.study.deleteTitle')}
  message={$t('learn.study.deleteMessage')}
  confirmLabel={$t('learn.study.deleteProgress')}
  danger
  portal
  onConfirm={() => onDeleteProgress?.()}
  onClose={() => (confirmDelete = false)}
/>

<style>
  .study-panel {
    position: absolute;
    top: var(--s3);
    right: var(--s3);
    bottom: var(--s3);
    width: min(380px, 92%);
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    padding: var(--s3);
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    overflow-y: auto;
    z-index: 5;
  }

  .panel-loading {
    margin: auto;
    color: var(--text-muted);
    display: flex;
    align-items: center;
    gap: var(--s2);
  }

  .panel-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
  }

  .panel-close {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 20px;
    height: 20px;
    border: none;
    background: transparent;
    color: var(--text-muted);
    cursor: pointer;
    border-radius: var(--r-sm);
  }
  .panel-close:hover {
    color: var(--text-primary);
    background: var(--elevated);
  }

  .state-tag {
    font-size: 8px;
    font-family: var(--font-mono);
    letter-spacing: 0.06em;
    text-transform: uppercase;
    padding: 1px 6px;
    border-radius: var(--r-sm);
    width: fit-content;
    border: 1px solid var(--border);
    color: var(--text-secondary);
  }
  .state-tag[data-state='available'] {
    color: var(--accent);
    border-color: var(--accent);
  }
  .state-tag[data-state='mastered'] {
    color: var(--success);
    border-color: var(--success);
  }
  .state-tag[data-state='locked'] {
    color: var(--text-muted);
    border-style: dashed;
  }

  .panel-title {
    margin: 0;
    font-size: 14px;
    color: var(--text-primary);
  }

  .panel-summary {
    margin: 0;
    color: var(--text-secondary);
  }

  .panel-meta {
    display: flex;
    gap: var(--s3);
    color: var(--text-muted);
    font-size: 10px;
  }

  .panel-section {
    border-top: 1px solid var(--border-light);
    padding-top: var(--s2);
    display: flex;
    flex-direction: column;
    gap: var(--s1_5);
  }

  .section-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    color: var(--text-muted);
  }
  .section-title {
    display: inline-flex;
    align-items: center;
    gap: var(--s1_5);
  }

  .timer-read {
    font-size: 13px;
    color: var(--text-primary);
  }
  .timer-read[data-phase='break'],
  .timer-read[data-phase='longBreak'] {
    color: var(--success);
  }

  .timer-row {
    display: flex;
    align-items: center;
    gap: var(--s2);
  }
  .timer-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    padding: var(--s1_5) var(--s2);
  }
  .focus-btn {
    display: inline-flex;
    align-items: center;
    gap: var(--s1_5);
  }
  .focus-state[data-link='linked'] {
    color: var(--success);
  }
  .focus-state[data-link='unlinked'],
  .focus-state[data-link='other'] {
    color: var(--text-muted);
    font-style: italic;
  }

  .detail-progress {
    font-size: 10px;
  }

  .detail-items {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: var(--s1);
  }
  .detail-items label {
    display: flex;
    align-items: flex-start;
    gap: var(--s2);
    cursor: pointer;
    color: var(--text-secondary);
  }
  .detail-items label.disabled {
    cursor: not-allowed;
    opacity: 0.55;
  }
  .detail-items input {
    margin-top: 2px;
    accent-color: var(--accent);
  }

  .no-items {
    color: var(--text-muted);
    font-style: italic;
    margin: 0;
  }

  .detail-prereqs {
    color: var(--text-muted);
  }

  .note-toggle {
    display: flex;
    align-items: center;
    gap: var(--s1_5);
    padding: 0;
    border: none;
    background: transparent;
    color: var(--text-muted);
    font-size: 10px;
    font-family: var(--font-mono);
    letter-spacing: 0.04em;
    text-transform: uppercase;
    cursor: pointer;
    width: fit-content;
  }
  .note-toggle:hover:not(:disabled) {
    color: var(--text-primary);
  }
  .note-toggle:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .detail-note {
    color: var(--text-muted);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .note-hint {
    color: var(--text-muted);
    display: inline-flex;
    align-items: center;
    gap: var(--s1_5);
    margin: 0;
  }
  .note-error {
    color: var(--danger, var(--xp));
    margin: 0;
  }

  .note-body {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
    border: 1px solid var(--border-light);
    border-radius: var(--r);
    padding: var(--s2);
    max-height: 260px;
    overflow-y: auto;
    font-size: 12px;
  }
  .note-render {
    color: var(--text-secondary);
    line-height: 1.5;
  }
  .note-render :global(h1),
  .note-render :global(h2),
  .note-render :global(h3) {
    font-size: 13px;
    margin: var(--s1_5) 0 var(--s1);
    color: var(--text-primary);
  }
  .note-render :global(p) {
    margin: 0 0 var(--s1_5);
  }
  .note-render :global(ul),
  .note-render :global(ol) {
    margin: 0 0 var(--s1_5);
    padding-left: var(--s4);
  }

  .evidence-hint {
    display: flex;
    align-items: flex-start;
    gap: var(--s1_5);
    color: var(--text-muted);
    margin: 0;
  }

  .award {
    display: flex;
    align-items: center;
    gap: var(--s1_5);
    color: var(--xp);
    margin: 0;
  }

  .detail-error {
    color: var(--danger, var(--xp));
    margin: 0;
  }

  .detail-actions {
    display: flex;
    align-items: center;
    gap: var(--s2);
    margin-top: auto;
    padding-top: var(--s2);
  }
  .detail-actions .btn {
    display: inline-flex;
    align-items: center;
    gap: var(--s1_5);
  }
  .detail-actions .btn.danger {
    color: var(--danger, var(--xp));
  }
  .locked-hint {
    color: var(--text-muted);
    font-style: italic;
  }

  :global(.spin) {
    animation: study-spin 1s linear infinite;
  }
  @keyframes study-spin {
    to {
      transform: rotate(360deg);
    }
  }

  @media (max-width: 768px) {
    .study-panel {
      top: var(--s2);
      right: var(--s2);
      bottom: var(--s2);
      width: min(340px, 96%);
    }
  }
</style>
