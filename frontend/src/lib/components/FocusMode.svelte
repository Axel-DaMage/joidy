<script lang="ts">
  import { fromAction } from 'svelte/attachments';
  import { onDestroy, onMount } from 'svelte';
  import { backdropIn, dialogIn, enter } from '$lib/utils/motion';
  import { goto } from '$app/navigation';
  import { Maximize, Pause, Play, Target, TriangleAlert, EyeOff, X } from '$lib/icons';
  import {
    isActive,
    focusSession,
    sessionMode,
    queuedNotifications,
    stopFocusMode,
    distractionCount,
    abandonConfirmOpen,
    requestAbandon,
    cancelAbandon,
    confirmAbandon,
  } from '$lib/stores/focusMode';
  import {
    phase,
    running,
    secondsLeft,
    totalSec,
    pomodorosDone,
    toggleTimer,
  } from '$lib/stores/pomodoro';
  import { notes, updateNote } from '$lib/stores/notes';
  import { NoteEditorComp, NoteEditorError } from '$lib/stores/notesUi';
  import { ensureNoteEditor } from '$lib/utils/notesPage';
  import { api, type Note } from '$lib/api';
  import { logger } from '$lib/utils/logger';
  import { use24HourClock, clockStyle } from '$lib/stores/settings';
  import {
    getTimezone,
    formatClock,
    getClockParts,
    getTimerParts,
    type ClockParts,
  } from '$lib/utils/clock';
  import ClockDisplay from '$lib/components/clock/ClockDisplay.svelte';
  import { everyWhenVisible } from '$lib/utils/timer';
  import { focusTrap } from '$lib/actions/focusTrap';
  import { t } from 'svelte-i18n';

  // ── Wall clock (#706) ──────────────────────────────────────────────────────
  // Large, readable clock at the top of the focus overlay. Respects the same
  // timezone (joidy-timezone localStorage) and 24h/12h preference as TimeWidget.
  let clockStr = $state('--:--:--');
  let clockParts = $state<ClockParts>(getClockParts('UTC', true));

  function updateFocusClock() {
    const tz = getTimezone();
    clockStr = formatClock(tz, $use24HourClock);
    clockParts = getClockParts(tz, $use24HourClock);
  }

  // Re-format immediately when the 24h/12h preference changes.
  $effect(() => {
    void $use24HourClock;
    updateFocusClock();
  });

  // The 1s ticker only runs while the overlay is visible — each tick does
  // Intl.DateTimeFormat work and writes $state, so an always-on interval
  // burned ~86k reactive updates/day even when focus mode was never
  // opened (#1548).
  $effect(() => {
    if (!$isActive || $sessionMode !== 'immersive') return;
    updateFocusClock();
    // Visibility-gated on top of $isActive: hidden tabs don't tick (#2532).
    return everyWhenVisible(updateFocusClock, 1000);
  });

  const R = 90;
  const CIRC = 2 * Math.PI * R;

  const progress = $derived($secondsLeft / $totalSec);
  const dashOffset = $derived(CIRC * (1 - progress));
  const timerParts = $derived(getTimerParts($secondsLeft));
  // Compact readout for the widget card (#2757) — same h:mm:ss formatting the
  // study panel uses.
  const timeLeft = $derived(
    timerParts.h > 0
      ? `${timerParts.hours}:${timerParts.minutes}:${timerParts.seconds}`
      : `${timerParts.minutes}:${timerParts.seconds}`
  );

  const PHASE_LABEL: Record<string, string> = $derived({
    work: $t('pomodoro.phase.work'),
    break: $t('pomodoro.phase.break'),
    longBreak: $t('pomodoro.phase.longBreak'),
  });

  const activeNoteTitle = $derived.by(() => {
    const session = $focusSession;
    if (!session?.noteId) return null;
    const n = $notes.find((note) => String(note.id) === String(session.noteId));
    return n?.title ?? focusNote?.title ?? null;
  });

  // ── Linked note editor (#1912) ──────────────────────────────────────────────
  // The immersive view embeds the real NoteEditor (lazy chunk shared with
  // /notes via ensureNoteEditor — never a second implementation). The note is
  // fetched fresh so deferred-content list entries still open fully loaded.
  let focusNote = $state<Note | null>(null);
  let notePaneOpen = $state(true);
  let noteLoadError = $state(false);
  let noteRequestedFor: string | null = null;

  $effect(() => {
    const noteId = $focusSession?.noteId ?? null;
    if (!$isActive || !noteId || $sessionMode !== 'immersive') {
      if (!noteId) focusNote = null;
      return;
    }
    ensureNoteEditor();
    const cached = $notes.find((n) => String(n.id) === String(noteId));
    if (cached && !focusNote) focusNote = cached;
    if (noteRequestedFor === noteId) return;
    noteRequestedFor = noteId;
    const numericId = Number(noteId);
    if (!Number.isFinite(numericId)) return;
    api.notes
      .get(numericId)
      .then((full) => {
        if (noteRequestedFor !== noteId) return;
        focusNote = full;
        noteLoadError = false;
      })
      .catch((e: unknown) => {
        if (noteRequestedFor !== noteId) return;
        logger.warn('[focusMode] linked note fetch failed:', e);
        noteLoadError = true;
      });
  });

  function handleFocusNoteSave(payload: { title: string; content: string; tags: string[] }) {
    if (!focusNote) return;
    void updateNote(focusNote.id, payload);
  }

  function collapseNotePane() {
    notePaneOpen = false;
  }

  // ── Immersive fullscreen (#1912) ─────────────────────────────────────────────
  // The overlay is already an opaque fixed layer covering all app chrome; the
  // Fullscreen API removes the browser chrome too. Best-effort — denied or
  // unsupported requests degrade to the plain overlay.
  let overlayEl = $state<HTMLDivElement | null>(null);

  $effect(() => {
    if (!$isActive || !overlayEl) return;
    if (typeof document === 'undefined') return;
    const el = overlayEl;
    if (!document.fullscreenElement && typeof el.requestFullscreen === 'function') {
      el.requestFullscreen().catch(() => {
        // Fullscreen denied/unsupported — the overlay still covers everything.
      });
    }
    return () => {
      if (document.fullscreenElement === el && typeof document.exitFullscreen === 'function') {
        document.exitFullscreen().catch(() => {});
      }
    };
  });

  let completed = $state(false);
  let earnedXp = $state(0);
  let autoStopTimeout: ReturnType<typeof setTimeout> | null = null;

  $effect(() => {
    const secLeft = $secondsLeft;
    const isWork = $phase === 'work';
    const active = $isActive;
    if (active && isWork && secLeft === 0 && !completed) {
      completed = true;
      const session = $focusSession;
      earnedXp = Math.max(5, session?.duration ?? 5);
      if (autoStopTimeout) clearTimeout(autoStopTimeout);
      autoStopTimeout = setTimeout(() => {
        stopFocusMode({ status: 'completed' });
      }, 3000);
    }
  });

  $effect(() => {
    if (!$isActive) {
      completed = false;
      earnedXp = 0;
      focusNote = null;
      noteRequestedFor = null;
      noteLoadError = false;
      notePaneOpen = true;
      if (autoStopTimeout) {
        clearTimeout(autoStopTimeout);
        autoStopTimeout = null;
      }
    }
  });

  // Esc opens the explicit abandon confirmation; while it is open, Esc is the
  // dialog's safe "stay focused" path — there is still no silent exit (#1912).
  // Widget-mode sessions don't own the keyboard: Esc belongs to the page.
  function handleKeydown(e: KeyboardEvent) {
    if (!$isActive || $sessionMode !== 'immersive') return;
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      if ($abandonConfirmOpen) {
        cancelAbandon();
      } else {
        requestAbandon();
      }
    }
  }

  onMount(() => {
    window.addEventListener('keydown', handleKeydown, true);
  });

  onDestroy(() => {
    window.removeEventListener('keydown', handleKeydown, true);
    if (autoStopTimeout) clearTimeout(autoStopTimeout);
  });

  function handleExit() {
    requestAbandon();
  }

  function handleConfirmAbandon() {
    const target = confirmAbandon();
    if (target) {
      // eslint-disable-next-line svelte/no-navigation-without-resolve -- target is a dynamic path parked by the nav guard, not a route literal
      void goto(target);
    }
  }
</script>

{#if $isActive}
  {#if $sessionMode === 'immersive'}
  <div
    class="focus-overlay"
    role="dialog"
    aria-modal="true"
    aria-label={$t('focus.modeLabel')}
    tabindex="-1"
    {@attach fromAction(focusTrap)}
    bind:this={overlayEl}
    in:backdropIn
    out:backdropIn
  >
    <!-- Minimal HUD: clock, timer readout, distraction counter, exit.
         Everything else is hidden — this is the only chrome (#1912). -->
    <header class="focus-hud">
      <div class="hud-clock mono" aria-label={$t('focus.clock')} title={clockStr}>
        <ClockDisplay mode="clock" size="sm" {...clockParts} />
      </div>

      <div class="hud-center">
        {#if activeNoteTitle}
          <div class="hud-note-title" in:backdropIn>
            <Target size={13} />
            <span class="note-title-text">{activeNoteTitle}</span>
          </div>
        {:else}
          <div class="hud-note-title placeholder">
            <Target size={13} />
            <span class="note-title-text">{$t('focus.session')}</span>
          </div>
        {/if}
      </div>

      <div class="hud-right">
        <div class="hud-timer" aria-live="off">
          <ClockDisplay mode="timer" {progress} {...timerParts} size="sm" />
          <span class="phase-label mono">{PHASE_LABEL[$phase] ?? ''}</span>
        </div>

        {#if $distractionCount > 0}
          <div
            class="distraction-badge"
            role="status"
            title={$t('focus.distractionWarning')}
          >
            <EyeOff size={12} />
            <span class="mono">{$distractionCount}</span>
            <span class="badge-label">{$t('focus.distractions')}</span>
          </div>
        {/if}

        <button class="hud-exit" onclick={handleExit} aria-label={$t('focus.exit')} title={$t('focus.exit')}>
          <X size={14} />
        </button>
      </div>
    </header>

    {#if $distractionCount > 0 && $phase === 'work'}
      <div class="streak-warning" role="alert" in:backdropIn>
        <TriangleAlert size={12} />
        {$t('focus.streakAtRisk')}
      </div>
    {/if}

    <div class="focus-body">
      {#if $focusSession?.noteId && notePaneOpen && !completed}
        <div class="focus-editor-wrap">
          {#if $NoteEditorComp && focusNote}
            {const Editor = $derived($NoteEditorComp)}
            {#key focusNote.id}
              <Editor
                note={focusNote}
                onSave={handleFocusNoteSave}
                onCancel={collapseNotePane}
              />
            {/key}
          {:else if $NoteEditorError || noteLoadError}
            <div class="editor-loading caption editor-load-error">
              <span>{$t('common.loadFailed')}</span>
              <button class="btn btn-ghost" onclick={() => { noteRequestedFor = null; ensureNoteEditor(); }}
                >{$t('common.retry')}</button
              >
            </div>
          {:else}
            <div class="editor-loading caption">{$t('notesPage.editorLoading')}</div>
          {/if}
        </div>
      {:else if !completed}
        <div class="focus-center">
          <div
            class="ring-wrap"
            in:enter={{ scale: 0.92 }}
          >
            {#if $clockStyle === 'circular'}
              <!-- Circular style owns the dial: it renders its own progress ring -->
              <ClockDisplay mode="timer" {progress} {...timerParts} />
              <div class="ring-overlay dots-overlay">
                <span class="phase-label mono">{PHASE_LABEL[$phase] ?? ''}</span>
                <div class="pomo-dots">
                  {#each [0, 1, 2, 3] as i (i)}
                    <span class={['pdot', { lit: i < $pomodorosDone % 4 }]}></span>
                  {/each}
                </div>
              </div>
            {:else}
              <svg width="220" height="220" viewBox="0 0 220 220" class="ring-svg">
                <defs>
                  <linearGradient id="focusRingBlend" x1="0%" y1="0%" x2="100%" y2="100%">
                    <stop offset="0%" stop-color="var(--xp)" />
                    <stop offset="52%" stop-color="var(--xp-2)" />
                    <stop offset="100%" stop-color="var(--xp-3)" />
                  </linearGradient>
                </defs>
                <circle cx="110" cy="110" r={R} stroke="var(--border)" stroke-width="5" fill="none" />
                <circle
                  cx="110"
                  cy="110"
                  r={R}
                  stroke="url(#focusRingBlend)"
                  stroke-width="5"
                  fill="none"
                  stroke-linecap="round"
                  stroke-dasharray={CIRC}
                  stroke-dashoffset={dashOffset}
                  transform="rotate(-90 110 110)"
                  style="transition: stroke-dashoffset var(--t-grow);"
                />
              </svg>
              <div class="ring-overlay">
                <span class="timer"><ClockDisplay mode="timer" {progress} {...timerParts} /></span>
                <span class="phase-label mono">{PHASE_LABEL[$phase] ?? ''}</span>
                <div class="pomo-dots">
                  {#each [0, 1, 2, 3] as i (i)}
                    <span class={['pdot', { lit: i < $pomodorosDone % 4 }]}></span>
                  {/each}
                </div>
              </div>
            {/if}
          </div>

          <button class={['ctrl-main', { active: $running }]} onclick={toggleTimer}>
            {$running ? $t('timers.timer.pause') : $t('timers.timer.resume')}
          </button>

          {#if $focusSession?.noteId && !notePaneOpen}
            <button class="reopen-note" onclick={() => (notePaneOpen = true)}>
              {$t('focus.showNote')}
            </button>
          {/if}
        </div>
      {:else}
        <div
          class="completion"
          in:enter={{ scale: 0.9 }}
        >
          <div class="completion-badge">
            <Target size={28} />
          </div>
          <span class="completion-title">{$t('focus.sessionComplete')}</span>
          <span class="completion-xp mono">+{earnedXp} XP</span>
        </div>
      {/if}
    </div>

    <footer class="focus-footer">
      {#if $queuedNotifications.length > 0}
        <div class="queued-count" title={$t('focus.queuedNotifications')}>
          {$t('focus.queuedCount', { values: { count: $queuedNotifications.length } })}
        </div>
      {/if}
    </footer>
  </div>
  {:else}
    <!-- Widget mode (#2757): the session runs as a floating bottom card —
         no overlay, no keyboard capture, no nav guard. The user keeps
         studying in the app while the linked pomodoro counts; the same
         pomodoro mirror also surfaces in the status-bar timers widget. -->
    <div
      class="focus-widget"
      role="dialog"
      aria-label={$t('focus.modeLabel')}
      tabindex="-1"
      in:enter={{ y: 8 }}
    >
      {#if completed}
        <div class="fw-done">
          <Target size={14} />
          <span class="fw-done-xp mono">+{earnedXp} XP</span>
        </div>
      {:else}
        <span class="fw-title">
          <Target size={12} />
          <span class="fw-title-text">{activeNoteTitle ?? $t('focus.session')}</span>
        </span>
        <span class="fw-time mono" role="timer" aria-label={PHASE_LABEL[$phase] ?? ''}>
          {timeLeft}
        </span>
        <span class="fw-phase mono">{PHASE_LABEL[$phase] ?? ''}</span>
        <div class="fw-actions">
          <button
            type="button"
            class="fw-btn"
            onclick={toggleTimer}
            aria-label={$running ? $t('timers.timer.pause') : $t('timers.timer.resume')}
            title={$running ? $t('timers.timer.pause') : $t('timers.timer.resume')}
          >
            {#if $running}<Pause size={12} />{:else}<Play size={12} />{/if}
          </button>
          <button
            type="button"
            class="fw-btn"
            onclick={() => sessionMode.set('immersive')}
            aria-label={$t('focus.expand')}
            title={$t('focus.expand')}
          >
            <Maximize size={12} />
          </button>
          <button
            type="button"
            class="fw-btn fw-stop"
            onclick={handleExit}
            aria-label={$t('focus.exit')}
            title={$t('focus.exit')}
          >
            <X size={12} />
          </button>
        </div>
      {/if}
    </div>
  {/if}

  <!-- Explicit abandon confirmation (#1912): Esc, the exit button and the
       navigation guard all land here — there is no silent way out. Shared by
       both presentation modes as a sibling of the overlay/widget; its layer
       sits above --z-tooltip (the takeover's own layer) so the card is always
       clickable over the fullscreen shell (#2757 e2e). -->
  {#if $abandonConfirmOpen}
    <div
      class="abandon-scrim"
      in:backdropIn
      role="presentation"
    >
      <div
        class="abandon-card"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="abandon-title"
        aria-describedby="abandon-desc"
        {@attach fromAction(focusTrap, () => ({ initialFocus: '.abandon-actions .btn', restoreFocus: false }))}
        in:dialogIn
      >
        <div class="abandon-icon"><TriangleAlert size={22} /></div>
        <h2 id="abandon-title" class="abandon-title">{$t('focus.abandonTitle')}</h2>
        <p id="abandon-desc" class="abandon-desc">
          {$t('focus.abandonDesc', { values: { count: $distractionCount } })}
        </p>
        <div class="abandon-actions">
          <button class="btn" type="button" onclick={cancelAbandon}>
            {$t('focus.abandonStay')}
          </button>
          <button class="btn abandon-danger" type="button" onclick={handleConfirmAbandon}>
            {$t('focus.abandonConfirm')}
          </button>
        </div>
      </div>
    </div>
  {/if}
{/if}

<style>
  .focus-overlay {
    position: fixed;
    inset: 0;
    z-index: var(--z-tooltip);
    display: flex;
    flex-direction: column;
    background: var(--bg);
  }

  /* ── HUD (#1912) ── */
  .focus-hud {
    display: flex;
    align-items: center;
    gap: var(--s3);
    padding: var(--s2) var(--s4);
    border-bottom: 1px solid var(--border);
    flex-shrink: 0;
    min-height: 44px;
  }
  .hud-clock {
    font-size: 15px;
    font-weight: 300;
    color: var(--text-secondary);
    letter-spacing: 0.06em;
    line-height: 1;
    user-select: none;
    flex-shrink: 0;
  }
  .hud-center {
    flex: 1;
    min-width: 0;
    display: flex;
    justify-content: center;
  }
  .hud-note-title {
    display: flex;
    align-items: center;
    gap: 8px;
    color: var(--text-secondary);
    font-size: 13px;
    max-width: 100%;
  }
  .hud-note-title.placeholder {
    color: var(--text-muted);
  }
  .note-title-text {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    max-width: 380px;
  }
  .hud-right {
    display: flex;
    align-items: center;
    gap: var(--s3);
    flex-shrink: 0;
  }
  .hud-timer {
    display: flex;
    align-items: center;
    gap: var(--s2);
  }
  .hud-timer .phase-label {
    font-size: 10px;
  }
  .distraction-badge {
    display: flex;
    align-items: center;
    gap: 5px;
    padding: 3px 10px;
    border: 1px solid var(--border);
    border-radius: var(--r-full);
    background: var(--surface);
    color: var(--warning, var(--xp));
    font-size: 11px;
  }
  .badge-label {
    color: var(--text-muted);
    font-size: 10px;
  }
  .hud-exit {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 28px;
    height: 28px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: transparent;
    color: var(--text-muted);
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .hud-exit:hover {
    color: var(--text-primary);
    border-color: var(--text-muted);
    background: var(--elevated);
  }
  .hud-exit:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }
  .streak-warning {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    padding: 4px 12px;
    font-size: 11px;
    color: var(--warning, var(--xp));
    background: color-mix(in srgb, var(--warning, var(--xp)) 8%, transparent);
    border-bottom: 1px solid var(--border);
    flex-shrink: 0;
  }

  /* ── Body ── */
  .focus-body {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }
  .focus-editor-wrap {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
    overflow-y: auto;
    background: var(--bg);
  }
  .editor-loading {
    padding: 24px;
    text-align: center;
    color: var(--text-muted);
  }
  .editor-load-error {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 10px;
  }
  .focus-center {
    flex: 1;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: var(--s5);
    padding: var(--s6);
  }
  .focus-footer {
    display: flex;
    justify-content: center;
    padding: var(--s2);
    flex-shrink: 0;
    min-height: 24px;
  }

  .ring-wrap {
    position: relative;
    width: 220px;
    height: 220px;
    flex-shrink: 0;
  }
  .ring-svg {
    display: block;
  }
  .ring-overlay {
    position: absolute;
    inset: 0;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 6px;
  }
  /* When the circular style owns the dial, the label/dots hug the ring's
     lower inner edge instead of covering the centered readout. */
  .ring-overlay.dots-overlay {
    justify-content: flex-end;
    padding-bottom: 40px;
  }
  .timer {
    font-size: 48px;
    font-weight: 300;
    color: var(--text-primary);
    line-height: 1;
    letter-spacing: 0.04em;
  }
  /* El esqueleto HH:MM:SS (#1093) right-alinea los dígitos para contextos de
     ancho fijo; dentro del anillo la lectura debe quedar VISUALMENTE centrada
     (mismo fix que PomodoroWidget): anulamos la caja reservada y el ghost. */
  .ring-overlay :global(.clock-frame.mode-timer) {
    min-width: 0;
  }
  .ring-overlay :global(.seg-ghost) {
    display: none;
  }
  .phase-label {
    font-size: 11px;
    font-weight: 500;
    color: var(--text-muted);
    letter-spacing: 0.14em;
  }
  .pomo-dots {
    display: flex;
    gap: 6px;
    margin-top: 4px;
  }
  .pdot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--border);
    transition: background var(--t-normal);
  }
  .pdot.lit {
    background: var(--xp);
  }
  .ctrl-main {
    padding: 8px 28px;
    font-size: 13px;
    font-family: var(--font-sans);
    border: 1px solid var(--xp);
    border-radius: var(--r);
    background: var(--xp);
    color: var(--xp-contrast-text, var(--bg));
    cursor: pointer;
    transition: all var(--t-fast);
    min-width: 100px;
  }
  .ctrl-main:hover {
    background: var(--xp-2);
    border-color: var(--xp-2);
  }
  .ctrl-main.active {
    background: var(--xp-2);
    border-color: var(--xp-2);
  }
  .ctrl-main.active:hover {
    background: var(--xp-3);
    border-color: var(--xp-3);
  }
  .reopen-note {
    padding: 6px 16px;
    font-size: 12px;
    font-family: var(--font-sans);
    color: var(--text-muted);
    background: transparent;
    border: 1px solid var(--border);
    border-radius: var(--r);
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .reopen-note:hover {
    color: var(--text-primary);
    border-color: var(--text-muted);
    background: var(--elevated);
  }
  .completion {
    flex: 1;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: var(--s3);
    padding: var(--s5) 0;
  }
  .completion-badge {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 64px;
    height: 64px;
    border-radius: 50%;
    background: color-mix(in srgb, var(--xp) 15%, transparent);
    border: 2px solid var(--xp);
    color: var(--xp);
  }
  .completion-title {
    font-size: 20px;
    font-weight: 500;
    color: var(--text-primary);
  }
  .completion-xp {
    font-size: 18px;
    font-weight: 600;
    color: var(--xp);
  }
  .queued-count {
    font-size: 11px;
    color: var(--text-muted);
    padding: 4px 12px;
    border: 1px solid var(--border);
    border-radius: var(--r-full);
    background: var(--elevated);
  }

  /* ── Abandon confirmation (#1912) ── */
  .abandon-scrim {
    position: fixed;
    inset: 0;
    /* Above the takeover itself: .focus-overlay already occupies
       --z-tooltip, so the shared scrim needs the next tier up — an equal
       z-index relies on DOM order, which compositing can reorder when the
       overlay's in/out transitions promote it to its own layer (#2757 e2e). */
    z-index: var(--z-spotlight);
    display: flex;
    align-items: center;
    justify-content: center;
    background: color-mix(in srgb, var(--bg) 72%, transparent);
    backdrop-filter: blur(4px);
    -webkit-backdrop-filter: blur(4px);
  }
  .abandon-card {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s3);
    max-width: 380px;
    width: calc(100% - 48px);
    padding: var(--s5);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    text-align: center;
  }
  .abandon-icon {
    color: var(--warning, var(--xp));
  }
  .abandon-title {
    margin: 0;
    font-size: 16px;
    font-weight: 600;
    color: var(--text-primary);
  }
  .abandon-desc {
    margin: 0;
    font-size: 12px;
    color: var(--text-secondary);
    line-height: 1.5;
  }
  .abandon-actions {
    display: flex;
    gap: var(--s2);
    margin-top: var(--s2);
  }
  .abandon-danger {
    background: var(--error);
    border-color: var(--error);
    color: var(--surface);
  }
  .abandon-danger:hover {
    opacity: 0.85;
    background: var(--error);
    border-color: var(--error);
    color: var(--surface);
  }

  /* ── Widget mode (#2757) — floating bottom card in the same fixed-overlay
     family as .sticky-note-panel / .update-toast-stack. ── */
  .focus-widget {
    position: fixed;
    right: var(--s4);
    bottom: calc(var(--statusbar-h) + var(--s3));
    z-index: var(--z-dropdown);
    display: flex;
    align-items: center;
    gap: var(--s2);
    max-width: calc(100vw - var(--s6));
    padding: var(--s2) var(--s3);
    background: var(--elevated);
    border: 1px solid var(--xp);
    border-radius: var(--r);
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
    color: var(--text-secondary);
  }
  /* ≤768px the statusbar is hidden and the nav rail becomes the bottom bar —
     lift the card above it (mirrors .sticky-note-panel). */
  @media (max-width: 768px) {
    .focus-widget {
      bottom: calc(60px + var(--s3) + env(safe-area-inset-bottom, 0px));
    }
  }
  @media (max-height: 500px) and (orientation: landscape) {
    .focus-widget {
      bottom: var(--s3);
    }
  }

  .fw-title {
    display: inline-flex;
    align-items: center;
    gap: var(--s1_5);
    color: var(--xp);
    min-width: 0;
  }
  .fw-title-text {
    color: var(--text-secondary);
    font-size: 11px;
    max-width: 140px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .fw-time {
    font-size: 13px;
    color: var(--text-primary);
    font-variant-numeric: tabular-nums;
    line-height: 1;
  }
  .fw-phase {
    font-size: 9px;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--text-muted);
  }
  .fw-actions {
    display: flex;
    align-items: center;
    gap: 2px;
  }
  .fw-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 22px;
    height: 22px;
    border: none;
    border-radius: var(--r-sm);
    background: transparent;
    color: var(--text-muted);
    cursor: pointer;
    transition:
      color var(--t-fast),
      background var(--t-fast);
  }
  .fw-btn:hover {
    color: var(--text-primary);
    background: var(--surface-hover);
  }
  .fw-btn.fw-stop:hover {
    color: var(--error);
  }
  .fw-done {
    display: inline-flex;
    align-items: center;
    gap: var(--s1_5);
    color: var(--xp);
  }
  .fw-done-xp {
    font-size: 13px;
    font-weight: 600;
    color: var(--xp);
  }
</style>
