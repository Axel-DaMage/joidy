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
    toggleTimer,
    workMins,
  } from '$lib/stores/pomodoro';
  import {
    isActive as focusActive,
    focusSession,
    startFocusMode,
  } from '$lib/stores/focusMode';
  import { showNotification } from '$lib/stores/notifications';
  import { getTimerParts } from '$lib/utils/clock';
  import { formatDate } from '$lib/utils/date';
  import { renderMarkdown } from '$lib/utils/markdown';
  import { copyToClipboard } from '$lib/utils/clipboard';
  import { openExternal } from '$lib/utils/openExternal';
  import { drawerIn } from '$lib/utils/motion';
  import { logger } from '$lib/utils/logger';
  import {
    focusLinkFor,
    masteryAward,
    noteSyncKey,
    obsidianOpenUri,
    studyPanelModel,
    STUDY_DURATION_PRESETS,
    vaultNameFromPath,
  } from '$lib/utils/learnStudy';
  import ConfirmDialog from '$lib/components/ConfirmDialog.svelte';
  import {
    BookOpen,
    Check,
    ChevronDown,
    ChevronRight,
    ExternalLink,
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
    // `widget` mode (#2757): the session rides a floating bottom card plus the
    // status-bar timers pill — no fullscreen/zen takeover, so the panel (and
    // the note) stay usable while studying.
    startFocusMode(undefined, undefined, detail.id, 'widget');
    // The managed note IS the study surface — expand it at once so the
    // session opens on the material (the joidy:begin checklist lives inside).
    if (model.hasNote && !noteOpen) {
      noteOpen = true;
      if (noteContent === null) void loadNote();
    }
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

  // ── Direct note access (#2757) — joidy_generated files are not notes rows
  // and /vault/files forces `Content-Disposition: attachment` on .md, so the
  // deepest link that actually *opens* the note for editing is the Obsidian
  // URI (the vault's editing surface per docs/vault-format.md). Vault name =
  // basename of the configured vault_path; when it's unknown the fallback is
  // copy-path + toast. ────────────────────────────────────────────────────
  let vaultName: string | null | undefined;
  let noteOpening = $state(false);

  async function resolveVaultName(): Promise<string | null> {
    if (vaultName !== undefined) return vaultName;
    try {
      const cfg = await api.config.get();
      vaultName = vaultNameFromPath(cfg.vault_path);
    } catch (e) {
      logger.warn('[paths] vault config fetch failed:', e);
      vaultName = null;
    }
    return vaultName ?? null;
  }

  async function copyNotePath(path: string) {
    if (await copyToClipboard(path)) {
      showNotification($t('learn.study.notePathCopied'), 'info');
    }
  }

  async function openManagedNote() {
    const path = detail?.note_path;
    if (!path || noteOpening) return;
    noteOpening = true;
    try {
      const name = await resolveVaultName();
      if (name) {
        await openExternal(obsidianOpenUri(name, path), '');
      } else {
        await copyNotePath(path);
      }
    } catch (e) {
      // Protocol hand-off failed (no handler / opener blocked) — degrade to
      // the copy-path affordance instead of a dead click.
      logger.warn('[paths] managed note open failed:', e);
      await copyNotePath(path);
    } finally {
      noteOpening = false;
    }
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
        <!-- Single start affordance (#2757): while no session is live the
             primary CTA is the only entry — it adopts/resumes the shared
             timer AND mints the linked session, so a separate ghost
             play-button would be a duplicate "start". Pause stays for live
             timers; resume belongs to the focus-active state. -->
        {#if $running}
          <button class="btn btn-ghost timer-btn" onclick={toggleTimer} aria-label={$t('learn.study.pause')}>
            <Pause size={12} />
          </button>
        {:else if $focusActive}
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
      <!-- Duration picker (#2757): preset chips + custom minutes write the
           shared `workMins` pref — persisted via the pomodoro user-settings
           blob, same pattern as PomodoroWidget's duration inputs. Disabled
           while a countdown is live (mid-session resizing is a trap). -->
      <div class="duration-row">
        <span class="caption dur-caption">{$t('learn.study.duration')}</span>
        <div class="dur-presets" role="group" aria-label={$t('learn.study.duration')}>
          {#each STUDY_DURATION_PRESETS as mins (mins)}
            <button
              type="button"
              class={['dur-chip', { selected: $workMins === mins }]}
              disabled={$running || $focusActive}
              onclick={() => ($workMins = mins)}
            >{mins}</button>
          {/each}
        </div>
        <input
          class="dur-input mono"
          type="number"
          min="5"
          max="180"
          bind:value={$workMins}
          disabled={$running || $focusActive}
          aria-label={$t('learn.study.duration')}
        />
      </div>
    </section>

    <!-- Checklist — persisted via PUT /learn/concepts/{id}/items; locked
         concepts render read-only. -->
    {#if model.hasItems}
      <section class="panel-section">
        <div class="section-head label">
          {$t('learn.detail.checklist')}
          <span class="checklist-side">
            <span class="mono detail-progress">
              {$t('learn.detail.progress', { values: { done: model.checklistDone, total: model.checklistTotal } })}
            </span>
            <!-- The checklist lives inside the managed note (joidy:begin
                 id=checklist) — same direct-access affordance as the note
                 section so the file is one click away (#2757). -->
            <button
              type="button"
              class="note-open-btn"
              onclick={openManagedNote}
              disabled={!model.hasNote || noteOpening}
              title={$t('learn.study.openChecklist')}
              aria-label={$t('learn.study.openChecklist')}
            >
              <ExternalLink size={11} />
            </button>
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
        <div class="note-path-row">
          <div class="detail-note caption" title={detail.note_path}>
            {$t('learn.detail.note', { values: { path: detail.note_path } })}
          </div>
          <button
            type="button"
            class="note-open-btn"
            onclick={openManagedNote}
            disabled={noteOpening}
            title={$t('learn.study.openNote')}
            aria-label={$t('learn.study.openNote')}
          >
            <ExternalLink size={12} />
          </button>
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

  /* Duration picker (#2757): compact chip row + free-form minutes input,
     mirroring PomodoroWidget's .duration-row vocabulary. */
  .duration-row {
    display: flex;
    align-items: center;
    gap: var(--s2);
  }
  .dur-caption {
    color: var(--text-muted);
    flex-shrink: 0;
  }
  .dur-presets {
    display: flex;
    align-items: center;
    gap: 3px;
    flex: 1;
    min-width: 0;
  }
  .dur-chip {
    font-size: 9px;
    font-family: var(--font-mono);
    letter-spacing: 0.04em;
    padding: 2px 7px;
    border: 1px solid var(--border);
    border-radius: var(--r-sm);
    background: transparent;
    color: var(--text-muted);
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .dur-chip:hover:not(:disabled) {
    border-color: var(--text-muted);
    color: var(--text-primary);
  }
  .dur-chip.selected {
    border-color: var(--accent);
    color: var(--accent);
    background: color-mix(in srgb, var(--accent) 10%, transparent);
  }
  .dur-chip:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
  .dur-input {
    width: 44px;
    padding: 2px 6px;
    border: 1px solid var(--border);
    border-radius: var(--r-sm);
    background: var(--surface);
    color: var(--text-primary);
    font-size: 10px;
    text-align: center;
    outline: none;
  }
  .dur-input:focus {
    border-color: var(--accent);
  }
  .dur-input:disabled {
    opacity: 0.5;
  }

  .checklist-side {
    display: inline-flex;
    align-items: center;
    gap: var(--s1_5);
  }

  .note-path-row {
    display: flex;
    align-items: center;
    gap: var(--s1_5);
  }
  .note-path-row .detail-note {
    flex: 1;
    min-width: 0;
  }
  .note-open-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 20px;
    height: 20px;
    padding: 0;
    border: 1px solid var(--border);
    border-radius: var(--r-sm);
    background: transparent;
    color: var(--text-muted);
    cursor: pointer;
    flex-shrink: 0;
    transition: all var(--t-fast);
  }
  .note-open-btn:hover:not(:disabled) {
    border-color: var(--accent);
    color: var(--accent);
  }
  .note-open-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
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
