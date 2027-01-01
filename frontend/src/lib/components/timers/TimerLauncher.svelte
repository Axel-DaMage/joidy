<script lang="ts">
  /**
   * "New timer": one tap on a ready-made duration starts it; an exact duration
   * takes one more row. The only option left is the color swatch row — goal /
   * note linking, XP award and repeat were removed from the launcher UI
   * (they remain supported by the timer store for timers that already have
   * them; linking returns later).
   */
  import { Play, Plus, Sparkles } from '$lib/icons';
  import { t } from 'svelte-i18n';
  import { breakMins, workMins } from '$lib/stores/pomodoro';
  import { addTimer } from '$lib/stores/timers';
  import Panel from './Panel.svelte';
  import { parseDuration } from './primitives';

  const {
    quiet,
    onStarted,
  }: {
    /** Something is already running, so starting another is the secondary action. */
    quiet: boolean;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onStarted: (id: string) => void;
  } = $props();

  // Pomodoro and break follow the user's own durations; the long break is not
  // configurable (#1890).
  const presets = $derived([
    { minutes: $workMins, name: $t('timers.timer.pomodoro'), awardXp: true },
    { minutes: $breakMins, name: $t('timers.timer.shortBreak') },
    { minutes: 15, name: $t('timers.timer.longBreak') },
    { minutes: 1, name: $t('timers.launcher.oneMinute') },
    { minutes: 10, name: $t('timers.launcher.shortTask') },
    { minutes: 60, name: $t('timers.launcher.longSession') },
  ]);

  // Dense spectral ramp (red → violet → crimson → slate) so the swatch row
  // fills the launcher edge-to-edge. Dedicated to timers — denser than the
  // shared goal palette, which stays untouched for goal pickers.
  const TIMER_SWATCHES: { hex: string; nameKey: string }[] = [
    { hex: '#ef4444', nameKey: 'colorNames.red' },
    { hex: '#f97316', nameKey: 'colorNames.orange' },
    { hex: '#f59e0b', nameKey: 'colorNames.amber' },
    { hex: '#eab308', nameKey: 'colorNames.yellow' },
    { hex: '#84cc16', nameKey: 'colorNames.lime' },
    { hex: '#22c55e', nameKey: 'colorNames.green' },
    { hex: '#10b981', nameKey: 'colorNames.emerald' },
    { hex: '#06b6d4', nameKey: 'colorNames.cyan' },
    { hex: '#0ea5e9', nameKey: 'colorNames.sky' },
    { hex: '#3b82f6', nameKey: 'colorNames.blue' },
    { hex: '#6366f1', nameKey: 'colorNames.indigo' },
    { hex: '#8b5cf6', nameKey: 'colorNames.violet' },
    { hex: '#a855f7', nameKey: 'colorNames.purple' },
    { hex: '#ec4899', nameKey: 'colorNames.pink' },
    { hex: '#f43f5e', nameKey: 'colorNames.crimson' },
    { hex: '#64748b', nameKey: 'colorNames.slate' },
  ];
  const COLORS = TIMER_SWATCHES.map((p) => p.hex);
  const COLOR_NAME_BY_HEX = new Map(TIMER_SWATCHES.map((p) => [p.hex, p.nameKey]));

  let durationText = $state('');
  let label = $state('');
  let color = $state<string | null>(null);

  const durationMs = $derived(parseDuration(durationText) ?? 0);
  const durationInvalid = $derived(durationText.trim() !== '' && durationMs < 1000);

  function start(name: string, ms: number, xp = false) {
    const id = addTimer(name, ms, {
      color: color ?? undefined,
      awardXp: xp,
    });
    label = '';
    if (id) onStarted(id);
  }
</script>

<Panel icon={Plus} title={$t('timers.launcher.title')} order={1} fixed>

  <div class="launcher">
    <div class="presets" role="group" aria-label={$t('timers.timer.presets')}>
      {#each presets as p (p.name)}
        <button
          type="button"
          class="preset-tile"
          title={p.awardXp ? $t('timers.timer.awardXpHint') : undefined}
          onclick={() => start(label.trim() || p.name, p.minutes * 60_000, p.awardXp)}
        >
          <span class="preset-time mono">{p.minutes}<small>min</small></span>
          <span class="preset-name">
            {#if p.awardXp}<Sparkles size={11} />{/if}{p.name}
          </span>
        </button>
      {/each}
    </div>

    <form
      class="custom"
      onsubmit={(e) => {
        e.preventDefault();
        if (durationMs >= 1000) start(label.trim(), durationMs);
      }}
    >
      <span class="label">{$t('timers.launcher.custom')}</span>
      <input
        class={['input duration', { invalid: durationInvalid }]}
        type="text"
        placeholder={$t('timers.launcher.durationPlaceholder')}
        aria-label={$t('timers.launcher.durationPlaceholder')}
        aria-invalid={durationInvalid}
        bind:value={durationText}
      />
      <input
        class="input name"
        type="text"
        maxlength="80"
        placeholder={$t('timers.launcher.namePlaceholder')}
        aria-label={$t('timers.launcher.namePlaceholder')}
        bind:value={label}
      />
      <button
        type="submit"
        class={['btn start', { 'btn-primary': !quiet }]}
        disabled={durationMs < 1000}
      >
        <Play size={14} />
        {$t('timers.timer.start')}
      </button>
    </form>

    <div class="color-row">
      <span class="label">{$t('timers.timer.color')}</span>
      <div class="swatches" role="group" aria-label={$t('timers.timer.color')}>
        {#each [null, ...COLORS] as c (c)}
          <button
            type="button"
            class={['swatch', { on: color === c }]}
            style:--swatch={c ?? 'var(--xp)'}
            title={c ? $t(COLOR_NAME_BY_HEX.get(c) ?? 'timers.timer.colorDefault') : $t('timers.timer.colorDefault')}
            aria-label={c ? $t(COLOR_NAME_BY_HEX.get(c) ?? 'timers.timer.colorDefault') : $t('timers.timer.colorDefault')}
            aria-pressed={color === c}
            onclick={() => (color = c)}
          ></button>
        {/each}
      </div>
    </div>
  </div>
</Panel>

<style>
  .launcher {
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    /* Panel height is pinned (--hub-bottom-h), so spread the rows. The bottom
       padding keeps the last row's tap-target ::before overlays inside the
       panel-body scrollport — without it they protrude ~6px and force a
       vertical scrollbar on the fixed-height panel. */
    min-height: 100%;
    justify-content: space-between;
    padding-bottom: 8px;
  }
  .color-row {
    display: flex;
    align-items: center;
    gap: var(--s3);
  }
  .presets {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(118px, 1fr));
    gap: var(--s2);
  }
  .preset-tile {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s1);
    padding: var(--s2);
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--elevated);
    color: var(--text-primary);
    cursor: pointer;
  }
  .preset-tile:hover {
    border-color: var(--xp);
    background: color-mix(in srgb, var(--xp) 8%, var(--elevated));
  }
  .preset-time {
    font-size: 20px;
    font-weight: 600;
    line-height: 1;
  }
  .preset-time small {
    margin-left: 3px;
    font-size: 11px;
    font-weight: 400;
    color: var(--text-muted);
  }
  .preset-name {
    display: inline-flex;
    align-items: center;
    gap: var(--s1);
    font-size: 12px;
    color: var(--text-secondary);
  }
  .custom {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--s3);
  }
  /* Chip scale: override the global .input padding (8px 12px → ~35px tall)
     so the fields match the 28px controls beside them. */
  .duration,
  .name {
    padding: 4px 10px;
    font-size: 12px;
  }
  .duration {
    flex: 0 1 160px;
    width: auto;
    min-height: 28px;
    font-family: var(--font-mono);
  }
  .duration.invalid {
    border-color: var(--error);
  }
  .name {
    flex: 1 1 160px;
    width: auto;
    min-height: 28px;
  }
  /* Chip-sized (~28px) matching the slimmed timers controls (#2710); the
     40px tap target survives as a transparent overlay (#2288). */
  .start {
    position: relative;
    min-height: 28px;
    padding: 0 var(--s3);
  }
  /* Vertical-only overlay: the button sits flush on the form's right edge, so
     a horizontal inset would protrude past .panel-body and force an x-scroll.
     The button is already ~84px wide — the 40px tap target only needs height. */
  .start::before {
    content: '';
    position: absolute;
    inset: -6px 0;
  }
  /* Swatches stretch to fill the row edge-to-edge: flex:1 claims the width
     left of the "Color" label so space-between distributes real gaps. The
     right padding contains the last swatch's tap-target ::before overlay —
     flush against the panel edge it would protrude ~6px and force an
     x-scrollbar on the fixed-height panel-body (#2706 pattern). */
  .swatches {
    display: flex;
    flex: 1;
    min-width: 0;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: var(--s1);
    min-height: 28px;
    padding-right: 6px;
  }
  .swatch {
    width: 28px;
    height: 28px;
    flex-shrink: 0;
    position: relative;
    padding: 5px;
    border: 1px solid transparent;
    border-radius: 50%;
    background: var(--swatch) content-box;
    background-clip: content-box;
    cursor: pointer;
  }
  /* 40px tap target (#2288): transparent overlay grows the hit area
     without growing the 28px visual. */
  .swatch::before {
    content: '';
    position: absolute;
    inset: -6px;
    border-radius: 50%;
  }
  .swatch:hover {
    border-color: var(--border);
  }
  .swatch.on {
    border-color: var(--text-primary);
  }
  @media (pointer: coarse), (max-width: 640px) {
    .swatch {
      width: 40px;
      height: 40px;
      padding: 9px;
    }
    .swatches {
      flex-wrap: wrap;
    }
  }
  @media (max-width: 640px) {
    .presets {
      grid-template-columns: repeat(3, 1fr);
    }
    .start {
      flex: 1 1 100%;
      justify-content: center;
    }
  }
</style>
