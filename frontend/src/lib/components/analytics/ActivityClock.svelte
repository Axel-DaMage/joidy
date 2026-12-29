<script lang="ts">
  import { scaleQuantize } from 'd3-scale';
  import { Clock } from '$lib/icons';
  import ChartCard from './ChartCard.svelte';
  import ChartTooltip from './ChartTooltip.svelte';
  import type { AnalyticsOverview } from '$lib/api';
  import { hoursFromCells } from '$lib/utils/insights';
  import { use24HourClock } from '$lib/stores/settings';
  import { arrowDelta, focusMark, isActivation, markPos } from './chartA11y';
  import { t } from 'svelte-i18n';

  // Radial 24h activity clock (#1499): one bar per hour around a clock face,
  // length = events, color = intensity quintile. Scope toggle splits the
  // seasonality cells into weekdays vs weekend.
  type Seasonality = AnalyticsOverview['seasonality'];

  const { seasonality }: { seasonality?: Seasonality } = $props();

  const TICK_HOURS = [0, 3, 6, 9, 12, 15, 18, 21];

  // The dial is sized from its container: the radii are proportional to the
  // shorter side while text keeps a constant pixel size.
  let boxW = $state(0);
  let boxH = $state(0);
  const SIZE = $derived(Math.max(160, Math.min(boxW, boxH)));
  const C = $derived(SIZE / 2);
  const LABEL_R = $derived(C - 24);
  const R0 = $derived(SIZE * 0.17);
  const MAX_LEN = $derived(Math.max(20, LABEL_R - 18 - R0));
  const STROKE = $derived(Math.max(5, Math.min(14, SIZE * 0.034)));

  type Scope = 'all' | 'weekday' | 'weekend';
  let scope = $state<Scope>('all');
  const SCOPES: Scope[] = ['all', 'weekday', 'weekend'];

  const cells = $derived(seasonality?.cells ?? []);
  const hours = $derived(
    hoursFromCells(
      cells,
      scope === 'all' ? undefined : scope === 'weekday' ? (wd) => wd < 5 : (wd) => wd >= 5
    )
  );
  const max = $derived(Math.max(1, ...hours));
  const total = $derived(hours.reduce((a, b) => a + b, 0));
  const levelScale = $derived(scaleQuantize<number>().domain([0, max]).range([1, 2, 3, 4, 5]));
  const peakHour = $derived(hours.indexOf(max));

  function angle(hour: number): number {
    // Hour 0 at the top, clockwise — like a real clock face.
    return (hour * 15 - 90) * (Math.PI / 180);
  }
  function point(hour: number, r: number): { x: number; y: number } {
    const a = angle(hour);
    return { x: C + r * Math.cos(a), y: C + r * Math.sin(a) };
  }
  function barLen(count: number): number {
    if (count <= 0) return 0;
    // Minimum visible stub so tiny values still read as "some activity".
    return Math.max(STROKE, (count / max) * MAX_LEN);
  }
  function levelOf(count: number): number {
    return count <= 0 ? 0 : levelScale(count);
  }
  function fmtHour(h: number): string {
    if ($use24HourClock) return `${String(h).padStart(2, '0')}:00`;
    return h === 0 ? '12am' : h < 12 ? `${h}am` : h === 12 ? '12pm' : `${h - 12}pm`;
  }

  // ── Hover ──────────────────────────────────────────────────────────────────
  let wrapEl = $state<HTMLDivElement | null>(null);
  let tip = $state<{ x: number; y: number; hour: number; count: number } | null>(null);
  // Roving tabindex (#2289): the peak hour is the dial's only Tab stop; arrow
  // keys cycle through the 24 hour marks.
  let focusHour = $state<number | null>(null);

  function onBar(e: MouseEvent | FocusEvent | KeyboardEvent, hour: number) {
    if (!wrapEl) return;
    const { x, y } = markPos(e, wrapEl);
    tip = { x, y, hour, count: hours[hour] };
  }

  function onKey(e: KeyboardEvent, hour: number) {
    if (isActivation(e)) {
      e.preventDefault();
      if (tip?.hour === hour) tip = null;
      else onBar(e, hour);
      return;
    }
    const delta = arrowDelta(e);
    if (!delta) return;
    e.preventDefault();
    focusMark(wrapEl, `.clk-hit[data-h="${(hour + delta + 24) % 24}"]`);
  }
</script>

<ChartCard title={$t('analyticsPage.slides.seasonality')}>
  {#snippet icon()}<Clock size={13} />{/snippet}
  {#snippet actions()}
    <div class="clk-scope">
      {#each SCOPES as s (s)}
        <button
          type="button"
          class={['clk-scope-btn', { active: scope === s }]}
          onclick={() => (scope = s)}>{$t(`analyticsPage.clock.${s}`)}</button
        >
      {/each}
    </div>
  {/snippet}

  {#if total === 0}
    <div class="chart-empty">
      <Clock size={22} style="opacity:0.25" />
      <span>{$t('analyticsPage.seasonality.empty')}</span>
    </div>
  {:else}
    <div class="clk-wrap" bind:this={wrapEl} bind:clientWidth={boxW} bind:clientHeight={boxH}>
      <svg
        width={SIZE}
        height={SIZE}
        role="group"
        aria-label={$t('analyticsPage.slides.seasonality')}
        style:--stroke="{STROKE}px"
      >
        <circle cx={C} cy={C} r={R0 - 8} class="clk-face" />

        {#each TICK_HOURS as h (h)}
          {const p = $derived(point(h, LABEL_R))}
          <text x={p.x} y={p.y + 3} class="tick" text-anchor="middle">{fmtHour(h)}</text>
        {/each}

        {#each hours as count, h (h)}
          {const trackEnd = $derived(point(h, R0 + MAX_LEN))}
          {const barEnd = $derived(point(h, R0 + barLen(count)))}
          {const barStart = $derived(point(h, R0))}
          <line
            x1={barStart.x}
            y1={barStart.y}
            x2={trackEnd.x}
            y2={trackEnd.y}
            class="clk-track"
          />
          {#if count > 0}
            <line
              x1={barStart.x}
              y1={barStart.y}
              x2={barEnd.x}
              y2={barEnd.y}
              class="clk-bar lv{levelOf(count)}"
            />
          {/if}
          <line
            x1={barStart.x}
            y1={barStart.y}
            x2={trackEnd.x}
            y2={trackEnd.y}
            class="clk-hit"
            data-h={h}
            role="button"
            tabindex={(focusHour ?? peakHour) === h ? 0 : -1}
            aria-label={$t('analyticsPage.a11y.clockBar', {
              values: { hour: fmtHour(h), xp: count.toLocaleString() },
            })}
            onmouseenter={(e) => onBar(e, h)}
            onmousemove={(e) => onBar(e, h)}
            onmouseleave={() => (tip = null)}
            onfocus={(e) => {
              focusHour = h;
              onBar(e, h);
            }}
            onblur={() => (tip = null)}
            onkeydown={(e) => onKey(e, h)}
          />
        {/each}

        <text x={C} y={C - 2} class="clk-peak" text-anchor="middle"
          >{total > 0 ? fmtHour(peakHour) : '—'}</text
        >
        <text x={C} y={C + 16} class="clk-peak-label" text-anchor="middle"
          >{$t('analyticsPage.clock.peakLabel')}</text
        >
      </svg>

      <ChartTooltip x={tip?.x ?? 0} y={tip?.y ?? 0} visible={!!tip} placeBelow={(tip?.y ?? 0) < 60}>
        {#if tip}
          <span class="tt-title">{fmtHour(tip.hour)}</span>
          <span class="tt-row"
            >{$t('analyticsPage.heatmap.xpOn', { values: { xp: tip.count.toLocaleString() } })}</span
          >
        {/if}
      </ChartTooltip>
    </div>
  {/if}
</ChartCard>

<style>
  .clk-wrap {
    position: relative;
    flex: 1;
    min-height: 0;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  svg {
    display: block;
    flex-shrink: 0;
  }
  .clk-face {
    fill: color-mix(in srgb, var(--text-primary) 4%, transparent);
    stroke: var(--border);
    stroke-width: 1;
  }
  .tick {
    fill: var(--text-muted);
    font-size: 10px;
    font-family: var(--font-mono);
  }
  .clk-track {
    stroke: color-mix(in srgb, var(--text-primary) 7%, transparent);
    stroke-width: var(--stroke);
    stroke-linecap: round;
  }
  .clk-bar {
    stroke-width: var(--stroke);
    stroke-linecap: round;
    transition: all var(--t-normal);
  }
  .clk-hit {
    stroke: transparent;
    stroke-width: calc(var(--stroke) + 4px);
    stroke-linecap: round;
  }
  .clk-hit:focus-visible {
    outline: 1px solid var(--text-secondary);
    outline-offset: 1px;
  }
  .lv1 {
    stroke: color-mix(in srgb, var(--xp) 30%, transparent);
  }
  .lv2 {
    stroke: color-mix(in srgb, var(--xp) 48%, transparent);
  }
  .lv3 {
    stroke: color-mix(in srgb, var(--xp) 65%, transparent);
  }
  .lv4 {
    stroke: color-mix(in srgb, var(--xp) 85%, transparent);
  }
  .lv5 {
    stroke: var(--xp);
  }
  .clk-peak {
    fill: var(--text-primary);
    font-size: 20px;
    font-weight: 700;
    font-family: var(--font-mono);
  }
  .clk-peak-label {
    fill: var(--text-muted);
    font-size: 10px;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    font-family: var(--font-mono);
  }
  .clk-scope {
    display: flex;
    gap: 4px;
  }
  .clk-scope-btn {
    padding: 2px 8px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: transparent;
    color: var(--text-muted);
    font-size: 10px;
    font-weight: 700;
    font-family: var(--font-mono);
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .clk-scope-btn:hover {
    color: var(--text-secondary);
    border-color: var(--text-muted);
  }
  .clk-scope-btn.active {
    background: color-mix(in srgb, var(--xp) 12%, transparent);
    color: var(--xp);
    border-color: var(--xp);
  }
  .chart-empty {
    flex: 1;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 8px;
    color: var(--text-muted);
    font-size: 12px;
    text-align: center;
    min-height: 160px;
  }
</style>
