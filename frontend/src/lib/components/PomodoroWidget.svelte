<script lang="ts">
  import { RotateCcw, SkipForward } from '$lib/icons';
    import { t } from 'svelte-i18n';

  // ── Timer ──────────────────────────────────────────────────────────────────
  import {
    phase,
    running,
    secondsLeft,
    pomodorosDone,
    totalSec,
    workMins,
    breakMins,
    toggleTimer,
    resetTimer,
    skipTimer,
  } from '$lib/stores/pomodoro';
  import { clockStyle } from '$lib/stores/settings';
  import { getTimerParts } from '$lib/utils/clock';
  import ClockDisplay from '$lib/components/clock/ClockDisplay.svelte';

  // Ring geometry — r=58, circ=2π×58≈364.4
  const R = 58;
  const CIRC = 2 * Math.PI * R;

  const progress = $derived($secondsLeft / $totalSec);
  const dashOffset = $derived(CIRC * (1 - progress));
  const timerParts = $derived(getTimerParts($secondsLeft));

  // Unique per-instance id — avoids #pomodoroRingBlend collisions on
  // double-mount (#1309)
  const ringGradId = `pomodoroRingBlend-${Math.random().toString(36).slice(2, 8)}`;

  const PHASE_LABEL: Record<string, string> = $derived({
    work: $t('pomodoro.phase.work'),
    break: $t('pomodoro.phase.break'),
    longBreak: $t('pomodoro.phase.longBreak'),
  });

  const timeLeft = $derived(
    timerParts.h > 0
      ? `${timerParts.hours}:${timerParts.minutes}:${timerParts.seconds}`
      : `${timerParts.minutes}:${timerParts.seconds}`
  );
  const timerLabel = $derived(
    $t('a11y.pomodoroTime', {
      values: { phase: PHASE_LABEL[$phase] ?? $phase, time: timeLeft },
    })
  );
</script>

<div class="pomodoro">
  <!-- Phase title — role="status" announces transitions politely (#1309) -->
  <span class="visually-hidden" role="status">{PHASE_LABEL[$phase]}</span>

  <!-- Big ring (the 'circular' clock style owns its own dial — #707) -->
  <div class="ring-wrap" role="timer" aria-label={timerLabel}>
    {#if $clockStyle === 'circular'}
      <ClockDisplay mode="timer" {progress} {...timerParts} />
      <div class="ring-overlay dots-overlay">
        <div
          class="pomo-dots"
          role="img"
          aria-label={$t('widgets.pomodorosDone', {
            values: { done: $pomodorosDone % 4, total: 4 },
          })}
        >
          {#each Array(4) as _, i (i)}
            <span class={['pdot', { lit: i < $pomodorosDone % 4 }]} aria-hidden="true"></span>
          {/each}
        </div>
      </div>
    {:else}
      <svg viewBox="0 0 150 150" class="ring-svg" aria-hidden="true" focusable="false">
        <defs>
          <linearGradient id={ringGradId} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stop-color="var(--xp)" />
            <stop offset="52%" stop-color="var(--xp-2)" />
            <stop offset="100%" stop-color="var(--xp-3)" />
          </linearGradient>
        </defs>
        <!-- Background track -->
        <circle cx="75" cy="75" r={R} stroke="var(--border)" stroke-width="4" fill="none" />
        <!-- Progress arc -->
        <circle
          cx="75"
          cy="75"
          r={R}
          stroke="url(#{ringGradId})"
          stroke-width="4"
          fill="none"
          stroke-linecap="round"
          stroke-dasharray={CIRC}
          stroke-dashoffset={dashOffset}
          transform="rotate(-90 75 75)"
          style="transition: stroke-dashoffset var(--t-grow);"
        />
      </svg>

      <!-- Overlay: styled timer readout + dots only -->
      <div class="ring-overlay">
        <span class="timer"><ClockDisplay mode="timer" {progress} {...timerParts} /></span>
        <div
          class="pomo-dots"
          role="img"
          aria-label={$t('widgets.pomodorosDone', {
            values: { done: $pomodorosDone % 4, total: 4 },
          })}
        >
          {#each Array(4) as _, i (i)}
            <span class={['pdot', { lit: i < $pomodorosDone % 4 }]} aria-hidden="true"></span>
          {/each}
        </div>
      </div>
    {/if}
  </div>

  <div class="controls-row">
    <button class={['ctrl-main', { active: $running }]} onclick={toggleTimer}>
      {$running ? $t('widgets.pause') : $t('widgets.start')}
    </button>
    <button
      class="ctrl-icon"
      onclick={resetTimer}
      title={$t('widgets.reset')}
      aria-label={$t('widgets.reset')}><RotateCcw size={11} /></button
    >
    <button
      class="ctrl-icon"
      onclick={skipTimer}
      title={$t('widgets.skip')}
      aria-label={$t('widgets.skip')}><SkipForward size={11} /></button
    >
  </div>

  <div class="duration-row">
    <div class={['dur-input-wrap', { disabled: $running }]}>
      <input
        type="number"
        min="1"
        max="180"
        class="dur-input mono"
        bind:value={$workMins}
        disabled={$running}
        aria-label={$t('widgets.workMinutes')}
      />
      <span class="dur-label" aria-hidden="true">{$t('pomodoro.workMin')}</span>
    </div>
    <span class="dur-sep" aria-hidden="true">·</span>
    <div class={['dur-input-wrap', { disabled: $running }]}>
      <input
        type="number"
        min="1"
        max="120"
        class="dur-input mono"
        bind:value={$breakMins}
        disabled={$running}
        aria-label={$t('widgets.breakMinutes')}
      />
      <span class="dur-label" aria-hidden="true">{$t('pomodoro.breakMin')}</span>
    </div>
  </div>
</div>

<style>
  .pomodoro {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 8px;
    padding: 10px 0;
    width: 100%;
  }

  /* ── Ring ── */
  .ring-wrap {
    position: relative;
    /* Escalas con la altura del viewport: en pantallas bajas el anillo
       encoge en vez de desbordar el marco del widget. */
    width: min(150px, 22vh);
    height: min(150px, 22vh);
    max-width: 100%;
    flex-shrink: 0;
  }

  .ring-svg {
    display: block;
    width: 100%;
    height: 100%;
  }

  .ring-overlay {
    position: absolute;
    inset: 0;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 3px;
  }

  /* When the circular style owns the dial, the dots hug the ring's lower
     inner edge instead of covering the centered readout. */
  .ring-overlay.dots-overlay {
    justify-content: flex-end;
    padding-bottom: 26px;
  }

  /* Cajón de lectura estándar: todos los estilos de reloj ocupan la misma
     caja vertical (34px) dentro del anillo; los estilos con padding,
     sombras o columnas (flip, material, binary) se escalan a la altura
     equivalente de una línea de texto. */
  .timer {
    display: flex;
    align-items: center;
    justify-content: center;
    height: 34px;
    max-width: 100%;
    overflow: hidden;
    font-size: 30px;
    font-weight: 300;
    color: var(--text-primary);
    line-height: 1;
    letter-spacing: 0.04em;
  }

  .timer :global(.flip-clock) {
    font-size: 0.62em;
  }
  .timer :global(.binary-clock) {
    font-size: 0.66em;
  }
  .timer :global(.material-clock) {
    font-size: 0.7em;
    padding: 0.1em 0.3em;
  }
  .timer :global(.flip-card) {
    padding: 0.06em 0.08em;
    box-shadow: none;
  }

  /* El esqueleto HH:MM:SS (#1093) right-alinea los dígitos para contextos de
     ancho fijo (barra de estado); dentro del anillo la lectura debe quedar
     VISUALMENTE centrada: anulamos la caja reservada y el ghost de horas,
     así MM:SS queda centrado y solo re-centra al cruzar 1h. */
  .ring-overlay :global(.clock-frame.mode-timer) {
    min-width: 0;
  }
  .ring-overlay :global(.seg-ghost) {
    display: none;
  }

  .pomo-dots {
    display: flex;
    gap: 5px;
    margin-top: 2px;
  }

  .pdot {
    width: 5px;
    height: 5px;
    border-radius: 50%;
    /* Hollow vs filled: completed count is perceivable without color (#1309) */
    background: transparent;
    border: 1px solid var(--border);
    transition: all var(--t-normal);
  }
  .pdot.lit {
    background: var(--xp);
    border-color: var(--xp);
    transform: scale(1.2);
  }

  /* ── Controls ── */
  .controls-row {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .ctrl-main {
    padding: 5px 20px;
    font-size: 12px;
    font-family: var(--font-sans);
    border: 1px solid var(--xp);
    border-radius: var(--r);
    background: var(--xp);
    color: var(--xp-contrast-text, var(--bg));
    cursor: pointer;
    transition: all var(--t-fast);
    min-width: 80px;
  }
  .ctrl-main:hover {
    background: var(--xp-2);
    border-color: var(--xp-2);
  }
  .ctrl-main.active {
    background: var(--xp-2);
    border-color: var(--xp-2);
    color: var(--xp-contrast-text, var(--bg));
  }
  .ctrl-main.active:hover {
    background: var(--xp-3);
    border-color: var(--xp-3);
  }

  .ctrl-icon {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 28px;
    height: 28px;
    background: transparent;
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-muted);
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .ctrl-icon:hover {
    color: var(--text-secondary);
    background: var(--elevated);
  }

  /* ── Duration hints ── */
  .duration-row {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .dur-input-wrap {
    display: flex;
    align-items: center;
    gap: 2px;
    padding: 0 4px;
    border-radius: 2px;
    transition: background var(--t-fast);
  }
  .dur-input-wrap:not(.disabled):hover {
    background: var(--elevated);
  }
  .dur-input-wrap.disabled {
    opacity: 0.4;
  }

  .dur-input {
    width: 24px;
    background: transparent;
    border: none;
    color: var(--text-primary);
    font-size: 11px;
    outline: none;
    text-align: right;
    appearance: textfield;
    -moz-appearance: textfield;
  }
  .dur-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }
  .dur-input::-webkit-outer-spin-button,
  .dur-input::-webkit-inner-spin-button {
    -webkit-appearance: none;
    margin: 0;
  }
  .dur-input:disabled {
    cursor: not-allowed;
  }

  .dur-label {
    font-size: 9px;
    color: var(--text-muted);
    transition: color var(--t-fast);
  }
  .dur-input-wrap:not(.disabled):hover .dur-label {
    color: var(--text-secondary);
  }

  .dur-sep {
    font-size: 9px;
    color: var(--text-muted);
  }

  @media (max-width: 480px) {
    .timer {
      font-size: 26px;
    }
    .ctrl-main {
      padding: 5px var(--s3_5);
      min-width: 64px;
    }
  }

  /* Pantallas bajas: compactar el resto del widget junto al anillo. */
  @media (max-height: 560px) {
    .pomodoro {
      gap: 5px;
      padding: 6px 0;
    }
    .timer {
      height: 28px;
      font-size: 24px;
    }
  }
</style>
