<script lang="ts">
  import { fromAction } from 'svelte/attachments';
  import { t } from 'svelte-i18n';
  import { globalLevel } from '$lib/stores/gamification';
  import { inView } from '$lib/actions/inView';

  // previewStage (0-6) is only set by the dev-mode stage preview on the home
  // dashboard, to render any stage — incl. the max one — without the XP (#1822).
  const { size = 200, previewStage = null }: { size?: number; previewStage?: number | null } = $props();

  // Buildings per stage: [x, width, height, windows_cols, windows_rows]
  // x=left edge, all relative to viewBox 0 0 100 120, ground at y=100
  const BUILDINGS_BY_STAGE: [number, number, number, number, number][][] = [
    // 0: semilla — 1 tiny shed
    [[42, 16, 14, 1, 1]],
    // 1: brote — 3 small buildings
    [[18, 14, 18, 1, 2], [40, 18, 22, 2, 2], [68, 14, 16, 1, 2]],
    // 2: plantón — 5 buildings
    [[8, 12, 20, 1, 2], [24, 16, 28, 2, 3], [44, 12, 24, 1, 2], [60, 18, 32, 2, 3], [82, 10, 18, 1, 2]],
    // 3: joven — 7 buildings
    [[5, 11, 22, 1, 2], [18, 14, 30, 1, 3], [33, 16, 38, 2, 4], [50, 12, 26, 1, 3], [63, 18, 45, 2, 4], [82, 12, 28, 1, 3], [92, 8, 18, 1, 2]],
    // 4: madura — 9 buildings, central tower
    [[3, 10, 24, 1, 2], [14, 12, 32, 1, 3], [27, 14, 40, 2, 4], [40, 10, 28, 1, 3], [50, 16, 60, 2, 6], [67, 12, 36, 1, 4], [79, 14, 42, 2, 4], [89, 10, 26, 1, 3], [95, 5, 14, 1, 2]],
    // 5: floreciendo — 11 buildings
    [[2, 9, 26, 1, 3], [12, 11, 34, 1, 4], [23, 13, 44, 2, 5], [35, 10, 30, 1, 3], [45, 6, 52, 1, 5], [51, 18, 68, 3, 7], [70, 12, 48, 2, 5], [82, 13, 38, 2, 4], [90, 10, 28, 1, 3], [96, 4, 18, 1, 2]],
    // 6: árbol — full skyline
    [[1, 8, 28, 1, 3], [10, 10, 36, 1, 4], [20, 12, 46, 2, 5], [31, 9, 32, 1, 4], [40, 6, 55, 1, 6], [46, 20, 78, 3, 8], [67, 11, 50, 2, 5], [78, 13, 40, 2, 4], [87, 10, 30, 1, 3], [94, 5, 20, 1, 2]],
  ];

  // A few fixed sky dots — cheap depth, same everywhere (#1822 style pass)
  const SKY_DOTS = [
    { x: 12, y: 16, r: 0.6 }, { x: 30, y: 9, r: 0.5 }, { x: 55, y: 6, r: 0.7 },
    { x: 68, y: 18, r: 0.5 }, { x: 90, y: 10, r: 0.6 }, { x: 45, y: 14, r: 0.4 },
  ];

  const stageIdx = $derived(
    previewStage != null
      ? Math.min(6, Math.max(0, previewStage))
      : Math.min(6, Math.floor(($globalLevel - 1) / (100 / 7)))
  );
  const buildings = $derived(BUILDINGS_BY_STAGE[stageIdx] ?? BUILDINGS_BY_STAGE[0]);
  // Max level: lit windows flicker, a rooftop beacon blinks and a light
  // moves along the street (#1822).
  const atMax = $derived(stageIdx === 6);

  // Decorative animations pause while the widget is off-screen (#1822).
  let onScreen = $state(true);

  function windowsFor(x: number, bw: number, bh: number, cols: number, rows: number) {
    const wins: { x: number; y: number }[] = [];
    const padX = 3, padY = 4;
    const cellW = (bw - padX * 2) / cols;
    const cellH = (bh - padY * 2) / rows;
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        wins.push({
          x: x + padX + c * cellW + cellW * 0.2,
          y: 100 - bh + padY + r * cellH + cellH * 0.2,
        });
      }
    }
    return wins;
  }

  // Top-center of the tallest building at the current stage — the beacon mast
  const tallest = $derived(
    buildings.reduce((a, b) => (b[2] > a[2] ? b : a), buildings[0])
  );
</script>

<div
  class={['city-wrap', { paused: !onScreen }]}
  style="width:{size}px; height:{size}px;"
  {@attach fromAction(inView, () => (v) => (onScreen = v))}
>
  <!-- Decorative SVG; .city-tag below provides the text alternative (#1309) -->
  <svg
    viewBox="0 0 100 120"
    fill="none"
    xmlns="http://www.w3.org/2000/svg"
    class="city-svg"
    aria-hidden="true"
    focusable="false"
  >
    <!-- Sky dots -->
    {#each SKY_DOTS as d (d.x)}
      <circle cx={d.x} cy={d.y} r={d.r} fill="var(--plant-tertiary)" opacity="0.4"/>
    {/each}

    <!-- Moon / night atmosphere -->
    <circle cx="82" cy="22" r="8" fill="var(--plant-secondary)" opacity="0.06"/>
    <circle cx="82" cy="22" r="6" stroke="var(--plant-secondary)" stroke-width="0.6" fill="none" opacity="0.4"/>
    <circle cx="80" cy="21" r="5" fill="var(--bg)" />

    <!-- Ground + faint reflection line for depth -->
    <line x1="0" y1="100" x2="100" y2="100" stroke="var(--plant)" stroke-width="0.7" opacity="0.4"/>
    <line x1="0" y1="102.5" x2="100" y2="102.5" stroke="var(--plant)" stroke-width="0.4" opacity="0.15"/>

    <!-- Buildings -->
    {#each buildings as [bx, bw, bh, cols, rows], bi (bi)}
      <rect
        x={bx} y={100 - bh} width={bw} height={bh}
        stroke={bi % 2 === 0 ? 'var(--plant)' : 'var(--plant-secondary)'} stroke-width="0.8" fill="var(--bg)"
        style="transition: height var(--t-grow) {bi * 80}ms, y var(--t-grow) {bi * 80}ms"
      />
      <!-- Rooftop ledge — keeps the skyline from looking like bare boxes -->
      <line
        x1={bx} y1={100 - bh} x2={bx + bw} y2={100 - bh}
        stroke={bi % 2 === 0 ? 'var(--plant)' : 'var(--plant-secondary)'}
        stroke-width="0.5" opacity="0.6"
      />
      <!-- Windows -->
      {#each windowsFor(bx, bw, bh, cols, rows) as w, wi (wi)}
        <rect
          x={w.x} y={w.y}
          width={Math.max(0, (bw - 6) / cols * 0.55)}
          height={Math.max(0, (bh - 8) / rows * 0.5)}
          fill="var(--plant-tertiary)" opacity="0.4"
          class={{ lit: atMax && (bi * 7 + wi) % 4 === 0 }}
          style="animation-delay: {((bi * 7 + wi) % 5) * 0.9}s"
        />
      {/each}
    {/each}

    <!-- Max level: beacon on the tallest tower + a light moving along the street -->
    {#if atMax}
      <line
        x1={tallest[0] + tallest[1] / 2} y1={100 - tallest[2]}
        x2={tallest[0] + tallest[1] / 2} y2={100 - tallest[2] - 7}
        stroke="var(--plant-secondary)" stroke-width="0.6"
      />
      <circle
        cx={tallest[0] + tallest[1] / 2} cy={100 - tallest[2] - 8}
        r="1.1" fill="var(--plant-tertiary)" class="beacon"
      />
      <circle cx="0" cy="98.5" r="0.9" fill="var(--plant-tertiary)" class="road-light"/>
      <circle cx="0" cy="101" r="0.6" fill="var(--plant-secondary)" class="road-light-slow"/>
    {/if}
  </svg>

  <div class="city-tag mono">{$t('home.cityStage', { values: { level: $globalLevel } })}</div>
</div>

<style>
  .city-wrap {
    position: relative;
    display: flex;
    align-items: center;
    justify-content: center;
  }

  .city-svg {
    width: 100%;
    height: 100%;
  }

  /* Max level (#1822): a subset of windows flickers, the beacon blinks and
     two lights cross the street. Transform/opacity only; paused off-screen. */
  .lit {
    animation: window-flicker 4.4s ease-in-out infinite;
  }

  .beacon {
    animation: beacon-blink 2.2s ease-in-out infinite;
  }

  .road-light {
    animation: road-sweep 7s linear infinite;
  }

  .road-light-slow {
    animation: road-sweep 11s linear infinite;
    animation-delay: -5s;
  }

  .paused .lit,
  .paused .beacon,
  .paused .road-light,
  .paused .road-light-slow {
    animation-play-state: paused;
  }

  /* Reduced motion: windows stay lit statically and the beacon is solid —
     the max stage still reads distinctly without motion (#1822). */
  @media (prefers-reduced-motion: reduce) {
    .lit {
      animation: none;
      opacity: 0.9;
    }
    .beacon {
      animation: none;
      opacity: 1;
    }
    .road-light,
    .road-light-slow {
      animation: none;
      opacity: 0;
    }
  }

  .city-tag {
    position: absolute;
    bottom: 4px;
    left: 50%;
    transform: translateX(-50%);
    font-size: 9px;
    color: var(--text-muted);
    letter-spacing: 0.06em;
    white-space: nowrap;
  }

  @keyframes window-flicker {
    0%, 100% { opacity: 0.25; }
    45%       { opacity: 0.95; }
    60%       { opacity: 0.6; }
    75%       { opacity: 0.9; }
  }

  @keyframes beacon-blink {
    0%, 100% { opacity: 0.2; }
    50%       { opacity: 1; }
  }

  @keyframes road-sweep {
    0%   { transform: translateX(-10px); opacity: 0; }
    8%   { opacity: 0.9; }
    92%  { opacity: 0.9; }
    100% { transform: translateX(110px); opacity: 0; }
  }
</style>
