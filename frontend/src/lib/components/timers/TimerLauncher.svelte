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
  import { GOAL_COLOR_PRESETS } from '$lib/utils/goalColors';
  import Panel from './Panel.svelte';
  import TimeSpinBox from './TimeSpinBox.svelte';
  import { hmsToMs } from './primitives';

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

  const HMS_FIELDS = [
    { key: 'h', max: 23, label: 'timers.timer.hours', unit: 'timers.timer.hoursShort' },
    { key: 'm', max: 59, label: 'timers.timer.minutes', unit: 'timers.timer.minutesShort' },
    { key: 's', max: 59, label: 'timers.timer.seconds', unit: 'timers.timer.secondsShort' },
  ] as const;
  const COLORS = ['#f59e0b', '#10b981', '#06b6d4', '#8b5cf6', '#ec4899', '#ef4444'];
  // Swatch aria-labels must announce color names, not raw hex (#2296).
  const COLOR_NAME_BY_HEX = new Map(GOAL_COLOR_PRESETS.map((p) => [p.hex, p.nameKey]));

  const hms = $state({ h: 0, m: 5, s: 0 });
  let label = $state('');
  let color = $state<string | null>(null);

  const durationMs = $derived(hmsToMs(hms.h, hms.m, hms.s));

  function start(name: string, ms: number, xp = false) {
    const id = addTimer(name, ms, {
      color: color ?? undefined,
      awardXp: xp,
    });
    label = '';
    if (id) onStarted(id);
  }
</script>

<Panel icon={Plus} title={$t('timers.launcher.title')} order={1}>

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
      <div class="hms">
        {#each HMS_FIELDS as f (f.key)}
          <TimeSpinBox
            bind:value={hms[f.key]}
            max={f.max}
            ariaLabel={$t(f.label)}
            stepUpLabel={$t('timers.timer.stepUp')}
            stepDownLabel={$t('timers.timer.stepDown')}
          />
          <span class="caption">{$t(f.unit)}</span>
        {/each}
      </div>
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
    padding: var(--s3) var(--s2);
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
    font-size: 24px;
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
  .hms {
    display: flex;
    align-items: center;
    gap: var(--s1_5);
  }
  .name {
    flex: 1 1 160px;
    width: auto;
    min-height: 40px;
  }
  .start {
    min-height: 40px;
  }
  .swatches {
    display: flex;
    align-items: center;
    gap: var(--s1);
    min-height: 40px;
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
