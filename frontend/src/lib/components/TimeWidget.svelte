<script lang="ts">
  import { onMount, onDestroy, tick } from 'svelte';
  import { use24HourClock } from '$lib/stores/settings';
  import { getTimezone, formatClock, getClockParts, type ClockParts } from '$lib/utils/clock';
  import { everyWhenVisible } from '$lib/utils/timer';
  import ClockDisplay from '$lib/components/clock/ClockDisplay.svelte';
  import { t } from 'svelte-i18n';

  // ── Timezone ───────────────────────────────────────────────────────────────
  const TZ_MAP: Record<string, string> = {
    chile: 'America/Santiago',
    españa: 'Europe/Madrid',
    mexico: 'America/Mexico_City',
    méxico: 'America/Mexico_City',
    argentina: 'America/Argentina/Buenos_Aires',
    colombia: 'America/Bogota',
    peru: 'America/Lima',
    perú: 'America/Lima',
    venezuela: 'America/Caracas',
    ecuador: 'America/Guayaquil',
    uruguay: 'America/Montevideo',
    brasil: 'America/Sao_Paulo',
    brazil: 'America/Sao_Paulo',
    usa: 'America/New_York',
    eeuu: 'America/New_York',
    uk: 'Europe/London',
    alemania: 'Europe/Berlin',
    francia: 'Europe/Paris',
    japon: 'Asia/Tokyo',
    japón: 'Asia/Tokyo',
    china: 'Asia/Shanghai',
    australia: 'Australia/Sydney',
    utc: 'UTC',
  };

  const TZ_PRESETS = $derived([
    [$t('widgets.countries.chile'), 'America/Santiago'],
    [$t('widgets.countries.spain'), 'Europe/Madrid'],
    [$t('widgets.countries.mexico'), 'America/Mexico_City'],
    [$t('widgets.countries.argentina'), 'America/Argentina/Buenos_Aires'],
    [$t('widgets.countries.colombia'), 'America/Bogota'],
    [$t('widgets.countries.peru'), 'America/Lima'],
    [$t('widgets.countries.brazil'), 'America/Sao_Paulo'],
    ['🌐 UTC', 'UTC'],
  ] as const);

  const uid = $props.id();
  const tzErrorId = `${uid}-tz-error`;

  let timezone = $state('UTC');
  let showTzPicker = $state(false);
  let tzInput = $state('');
  let tzError = $state('');
  let tzInputEl = $state<HTMLInputElement | undefined>(undefined);
  let clockBtnEl = $state<HTMLButtonElement | undefined>(undefined);
  let tzPickerWasOpen = $state(false);

  // Focus moves into the picker when it opens and returns to the clock
  // button when it closes (#1307).
  $effect(() => {
    if (showTzPicker) {
      tzPickerWasOpen = true;
      tick().then(() => tzInputEl?.focus());
    } else if (tzPickerWasOpen) {
      tzPickerWasOpen = false;
      tzError = '';
      tick().then(() => clockBtnEl?.focus());
    }
  });

  function initTimezone() {
    timezone = getTimezone();
  }

  function setTimezone(tz: string) {
    try {
      new Intl.DateTimeFormat(undefined, { timeZone: tz });
      timezone = tz;
      localStorage.setItem('joidy-timezone', tz);
      showTzPicker = false;
      tzInput = '';
      tzError = '';
      updateClock();
    } catch {
      tzError = $t('widgets.invalidTimezone');
    }
  }

  function applyTzInput() {
    const raw = tzInput.trim().toLowerCase();
    const mapped = TZ_MAP[raw];
    setTimezone(mapped ?? tzInput.trim());
  }

  // ── Clock ──────────────────────────────────────────────────────────────────
  let clockStr = $state('--:--:--');
  let clockParts: ClockParts = $state(getClockParts('UTC', true));

  function updateClock() {
    clockStr = formatClock(timezone, $use24HourClock);
    clockParts = getClockParts(timezone, $use24HourClock);
  }

  let stopClock: (() => void) | null = null;

  onMount(() => {
    initTimezone();
    updateClock();
    // Paused while the tab is hidden; the catch-up tick on resume repaints
    // the clock immediately (#2532).
    stopClock = everyWhenVisible(updateClock, 1000);
  });

  onDestroy(() => {
    stopClock?.();
  });

  $effect(() => {
    void $use24HourClock;
    updateClock();
  });
</script>

<svelte:window onkeydown={(e) => e.key === 'Escape' && (showTzPicker = false)} />

<div class="time-widget">
  <div class="clock-row">
    {#if showTzPicker}
      <div class="tz-picker" role="dialog" aria-label={$t('widgets.changeTimezone')}>
        <div class="tz-input-row">
          <input
            class="tz-input mono"
            bind:this={tzInputEl}
            bind:value={tzInput}
            placeholder={$t('widgets.timezonePlaceholder')}
            aria-label={$t('widgets.timezonePlaceholder')}
            aria-invalid={tzError ? 'true' : undefined}
            aria-describedby={tzError ? tzErrorId : undefined}
            oninput={() => {
              if (tzError) tzError = '';
            }}
            onkeydown={(e) => e.key === 'Enter' && applyTzInput()}
          />
          <button
            class="tz-close-ui"
            onclick={() => (showTzPicker = false)}
            title={$t('widgets.close')}
            aria-label={$t('widgets.close')}>✕</button
          >
        </div>
        {#if tzError}<span id={tzErrorId} class="tz-error" role="alert">{tzError}</span>{/if}
        <div class="tz-presets">
          {#each TZ_PRESETS as [label, tz] (tz)}
            <button class="tz-preset mono" onclick={() => setTimezone(tz)}>{label}</button>
          {/each}
        </div>
      </div>
    {:else}
      <button
        class="clock mono"
        bind:this={clockBtnEl}
        onclick={() => (showTzPicker = true)}
        title={$t('widgets.changeTimezone')}
        aria-haspopup="dialog"
        aria-expanded={showTzPicker}
        aria-label="{clockStr} — {$t('widgets.changeTimezone')}"
      >
        <ClockDisplay mode="clock" {...clockParts} />
      </button>
    {/if}
  </div>
</div>

<style>
  .time-widget {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    width: 100%;
    padding: 10px 0;
    border-top: 1px solid var(--border-light, var(--border));
    border-bottom: 1px solid var(--border-light, var(--border));
  }

  .clock-row {
    width: 100%;
    display: flex;
    justify-content: center;
    min-height: 28px;
    align-items: center;
  }

  .clock {
    font-size: 22px;
    font-weight: 300;
    color: var(--text-primary);
    letter-spacing: 0.08em;
    cursor: pointer;
    transition: color var(--t-fast);
    background: transparent;
    border: none;
    padding: 0;
  }
  .clock:hover {
    color: var(--xp);
  }

  .tz-picker {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 8px;
    width: 100%;
    padding: 0 12px;
  }

  .tz-input-row {
    display: flex;
    align-items: center;
    gap: 6px;
    width: 100%;
  }

  .tz-input {
    width: 100%;
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 5px 10px;
    font-size: 12px;
    color: var(--text-primary);
    outline: none;
    text-align: center;
  }
  .tz-input:focus {
    border-color: var(--xp-2);
  }
  .tz-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }
  .tz-input[aria-invalid='true'] {
    border-color: var(--error);
  }
  .tz-input::placeholder {
    color: var(--text-muted);
  }

  .tz-error {
    font-size: 10px;
    color: var(--error);
    font-family: var(--font-mono);
  }

  .tz-presets {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
    justify-content: center;
  }

  .tz-preset {
    padding: 2px 7px;
    font-size: 10px;
    background: transparent;
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-secondary);
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .tz-preset:hover {
    background: var(--elevated);
    color: var(--text-primary);
  }
  .tz-preset:hover {
    border-color: color-mix(in srgb, var(--xp) 45%, var(--border));
    color: var(--xp);
  }

  .tz-close-ui {
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-muted);
    font-size: 14px;
    width: 26px;
    height: 26px;
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    flex-shrink: 0;
    transition: all var(--t-fast);
  }
  .tz-close-ui:hover {
    background: var(--hover);
    border-color: color-mix(in srgb, var(--xp-2) 45%, var(--border));
    color: var(--xp-2);
  }
</style>
