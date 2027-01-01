<script lang="ts">
  import { Copy, Flag, Pause, Play, Hourglass, RotateCcw } from '$lib/icons';
  import Panel from './Panel.svelte';
  import { t } from 'svelte-i18n';
  import { logger } from '$lib/utils/logger';
  import { showNotification } from '$lib/stores/notifications';
  import {
    formatSignedDelta,
    formatStopwatch,
    lapStopwatch,
    pauseStopwatch,
    resetStopwatch,
    startStopwatch,
    stopwatch,
    stopwatchElapsed,
    type Lap,
  } from '$lib/stores/timers';

  /* The shared engine ticks at 250ms — fine for timers/alarms but a real
     stopwatch needs centiseconds sweeping at frame rate (#1762). While
     running, drive the visible digits with a local rAF loop computed from
     absolute timestamps; when paused fall back to the store-derived value. */
  let rafMs = $state<number | null>(null);
  const displayMs = $derived(
    $stopwatch.running && rafMs !== null ? rafMs : $stopwatchElapsed
  );

  $effect(() => {
    if (!$stopwatch.running || $stopwatch.startedAt === null) {
      rafMs = null;
      return;
    }
    const startedAt = $stopwatch.startedAt;
    const baseMs = $stopwatch.baseMs;
    let raf: number;
    const loop = () => {
      rafMs = baseMs + (Date.now() - startedAt);
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  });

  const laps = $derived($stopwatch.laps);
  const bestWorst = $derived.by(() => {
    if (laps.length < 2) return { fastest: null as number | null, slowest: null as number | null };
    let fastest = laps[0];
    let slowest = laps[0];
    for (const l of laps) {
      if (l.lapMs < fastest.lapMs) fastest = l;
      if (l.lapMs > slowest.lapMs) slowest = l;
    }
    return { fastest: fastest.n, slowest: slowest.n };
  });

  /** Lap n's delta vs the previous lap — positive means slower (#1663). */
  function delta(n: number): number | null {
    if (n < 2) return null;
    const cur = laps[n - 1];
    const prev = laps[n - 2];
    if (!cur || !prev) return null;
    return cur.lapMs - prev.lapMs;
  }

  /** Live segment in progress — time since the last recorded lap. */
  const currentLapMs = $derived.by(() => {
    const last = laps.length ? laps[laps.length - 1].totalMs : 0;
    return Math.max(0, displayMs - last);
  });

  const idle = $derived(!$stopwatch.running && $stopwatch.baseMs === 0 && laps.length === 0);

  async function copyLaps() {
    const text = laps
      .map((l: Lap) => `${l.n}\t${formatStopwatch(l.lapMs)}\t${formatStopwatch(l.totalMs)}`)
      .join('\n');
    try {
      await navigator.clipboard.writeText(text);
      showNotification($t('timers.stopwatch.copied'), 'info');
    } catch (e) {
      logger.warn('[timers] clipboard copy failed:', e);
    }
  }
</script>

<Panel icon={Hourglass} title={$t('timers.sections.stopwatch')} order={3} fixed>
  {#snippet actions()}
    {#if laps.length > 0}
      <button type="button" class="btn btn-ghost" onclick={copyLaps}>
        <Copy size={14} />
        {$t('timers.stopwatch.copy')}
      </button>
    {/if}
  {/snippet}

  <div class={['sw-body', { idle }]}>
    <div class="display">
      <span class={['sw-time mono', { running: $stopwatch.running }]}>{formatStopwatch(displayMs)}</span>
      <!-- Same three buttons in every state, so nothing shifts under the pointer. -->
      <div class="controls">
        <button type="button" class="btn" disabled={!$stopwatch.running} onclick={lapStopwatch}>
          <Flag size={14} />
          {$t('timers.stopwatch.lap')}
        </button>
        {#if $stopwatch.running}
          <button type="button" class="btn" onclick={pauseStopwatch}>
            <Pause size={14} />
            {$t('timers.stopwatch.pause')}
          </button>
        {:else}
          <button type="button" class="btn" onclick={startStopwatch}>
            <Play size={14} />
            {idle ? $t('timers.stopwatch.start') : $t('timers.timer.resume')}
          </button>
        {/if}
        <button
          type="button"
          class="btn btn-ghost btn-icon"
          title={$t('timers.stopwatch.reset')}
          aria-label={$t('timers.stopwatch.reset')}
          disabled={idle}
          onclick={resetStopwatch}
        >
          <RotateCcw size={15} />
        </button>
      </div>
    </div>

    {#if !idle}
      <div class="laps">
        <table>
          <thead>
            <tr class="label">
              <th>{$t('timers.stopwatch.lapCol')}</th>
              <th>{$t('timers.stopwatch.lapTime')}</th>
              <th>{$t('timers.stopwatch.delta')}</th>
              <th>{$t('timers.stopwatch.total')}</th>
            </tr>
          </thead>
          <tbody class="mono">
            <tr class="current" title={$t('timers.stopwatch.currentLap')}>
              <td>{laps.length + 1}</td>
              <td>{formatStopwatch(currentLapMs)}</td>
              <td>—</td>
              <td>{formatStopwatch(displayMs)}</td>
            </tr>
            {#each [...laps].reverse() as lap (lap.n)}
              {const d = $derived(delta(lap.n))}
              {const mark = $derived(
                lap.n === bestWorst.fastest ? 'fastest' : lap.n === bestWorst.slowest ? 'slowest' : null
              )}
              <tr class={mark} title={mark && $t(`timers.stopwatch.${mark}`)}>
                <td>
                  {lap.n}
                  {#if mark}
                    <span aria-hidden="true">{mark === 'fastest' ? '▲' : '▼'}</span>
                    <span class="visually-hidden">{$t(`timers.stopwatch.${mark}`)}</span>
                  {/if}
                </td>
                <td>{formatStopwatch(lap.lapMs)}</td>
                <td>{d === null ? '—' : formatSignedDelta(d)}</td>
                <td>{formatStopwatch(lap.totalMs)}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    {/if}
  </div>
</Panel>

<style>
  /* The panel is pinned to --hub-bottom-h: the body is a fixed-height column
     so laps always take exactly the leftover space and scroll internally. */
  .sw-body {
    display: flex;
    flex-direction: column;
    height: 100%;
  }
  .sw-body.idle {
    justify-content: center;
  }
  .display {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s2);
    padding: var(--s1) 0;
  }
  .sw-time {
    font-size: 32px;
    font-weight: 600;
    line-height: 1;
    font-variant-numeric: tabular-nums;
    color: var(--text-primary);
  }
  .sw-time.running {
    color: var(--xp-text);
  }
  .controls {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: var(--s2);
  }
  /* Chip-sized controls (~28px) matching the slimmed .segctl-btn scale; the
     40px tap target survives as a transparent overlay (#2288). */
  .controls .btn {
    position: relative;
    justify-content: center;
    min-width: 96px;
    min-height: 28px;
    padding: 0 var(--s3);
  }
  .controls .btn::before {
    content: '';
    position: absolute;
    inset: -6px;
  }
  .controls .btn-icon {
    min-width: 28px;
    width: 28px;
    height: 28px;
  }
  .laps {
    flex: 1;
    min-height: 0;
    margin-top: var(--s2);
    overflow-y: auto;
    scrollbar-gutter: stable;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    font-size: 12px;
  }
  thead {
    position: sticky;
    top: 0;
    background: var(--surface);
  }
  th,
  td {
    padding: var(--s1_5) var(--s1);
    text-align: right;
    font-weight: inherit;
    border-bottom: 1px solid var(--border-light);
  }
  th:first-child,
  td:first-child {
    text-align: left;
  }
  .current {
    color: var(--xp-text);
  }
  .fastest {
    color: var(--success);
  }
  .slowest {
    color: var(--error);
  }
</style>
