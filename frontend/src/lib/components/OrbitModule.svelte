<script lang="ts">
  import { fromAction } from 'svelte/attachments';
  import { t } from 'svelte-i18n';
  import { globalLevel } from '$lib/stores/gamification';
  import { onMount } from 'svelte';
  import { inView } from '$lib/actions/inView';

  // previewStage (0-6) is only set by the dev-mode stage preview on the home
  // dashboard, to render any stage — incl. the max one — without the XP (#1822).
  const { size = 200, previewStage = null }: { size?: number; previewStage?: number | null } = $props();

  // Unique ids per mount — hardcoded orbit-N ids collide across instances (#1309).
  const uid = Math.random().toString(36).slice(2, 10);

  // Continuous SMIL orbits must stop under prefers-reduced-motion (#1309,
  // WCAG 2.2.2). SMIL cannot be disabled from CSS, so the <animateMotion>
  // elements are only rendered when the user allows motion.
  let motionOk = $state(true);

  // SMIL also ignores `animation-play-state`, so off-screen pausing goes
  // through the SVG timeline API instead (#1822).
  let svgEl = $state<SVGSVGElement | null>(null);
  function setOrbitPaused(paused: boolean) {
    if (!svgEl) return;
    if (paused) svgEl.pauseAnimations?.();
    else svgEl.unpauseAnimations?.();
  }

  onMount(() => {
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    motionOk = !mq.matches;
    const onChange = (e: MediaQueryListEvent) => (motionOk = !e.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  });

  // Orbits scaled so the outermost (Saturn, rx=42) fits in the 100×100 viewBox
  // center=(50,50), max radius ~44 to leave a 3px margin on each side
  const PLANETS = [
    ['mercury',  12, 4.5,  2,    4, 0  ],
    ['venus',    18, 6.5,  2.5,  7, 60 ],
    ['earth',    25, 9,    3,    11, 130],
    ['mars',     31, 11,   2.5,  18, 200],
    ['jupiter',  37, 13.5, 4,    28, 290],
    ['saturn',   42, 15.5, 3.5,  40, 45 ],
  ] as const;

  // 100 levels / 6 planets ≈ 16.6 levels per planet
  const planetCount = $derived(
    previewStage != null
      ? Math.min(6, Math.max(1, previewStage + 1))
      : Math.min(6, Math.max(1, Math.floor(($globalLevel - 1) / (100 / 6)) + 1))
  );
  const visiblePlanets = $derived(PLANETS.slice(0, planetCount));
  // Max level = same stage boundary the other modules use (stage 6, lvl ≥87):
  // a slowly rotating corona ring around the sun (#1822).
  const atMax = $derived(
    previewStage != null
      ? Math.min(6, Math.max(0, previewStage)) === 6
      : Math.min(6, Math.floor(($globalLevel - 1) / (100 / 7))) === 6
  );
</script>

<div
  class={['orbit-wrap', { 'at-max': atMax }]}
  style="width:{size}px; height:{size}px;"
  {@attach fromAction(inView, () => (v) => setOrbitPaused(!v))}
>
  <!-- Decorative SVG; .orbit-tag below provides the text alternative (#1309) -->
  <svg
    bind:this={svgEl}
    viewBox="0 0 100 100"
    fill="none"
    xmlns="http://www.w3.org/2000/svg"
    class="orbit-svg"
    aria-hidden="true"
    focusable="false"
  >
    <!-- Sun glow — slightly wider at max level -->
    <circle cx="50" cy="50" r={atMax ? 11 : 9} fill="var(--plant-secondary)" opacity={atMax ? 0.12 : 0.08}/>
    <circle cx="50" cy="50" r="5"  fill="var(--plant-secondary)" class="sun-pulse"/>

    <!-- Max-level flourish: a slowly rotating corona ring (static under
         reduced motion — the ring still marks the cap) -->
    {#if atMax}
      <g class="corona">
        <circle cx="50" cy="50" r="8"
          stroke="var(--plant-tertiary)" stroke-width="0.5"
          stroke-dasharray="2.5 3" fill="none" opacity="0.55"/>
      </g>
    {/if}

    <!-- Orbit ellipses + planets -->
    {#each visiblePlanets as [name, rx, ry, pr, period], i (name)}
      <!-- Draw orbit path -->
      <path id="orbit-{uid}-{i}"
        d="M {50-rx},50 A {rx},{ry} 0 1,0 {50+rx},50 A {rx},{ry} 0 1,0 {50-rx},50"
        stroke={i % 2 === 0 ? 'var(--plant)' : 'var(--plant-secondary)'} stroke-width="0.35" stroke-dasharray="2 1.5" fill="none" opacity="0.25"/>

      <!-- Planet group following the path -->
      <g>
        <circle cx="0" cy="0" r={pr} fill={i % 3 === 0 ? 'var(--plant)' : i % 3 === 1 ? 'var(--plant-secondary)' : 'var(--plant-tertiary)'} opacity="0.9"/>
        {#if i === 5}
          <!-- Saturn ring -->
          <ellipse cx="0" cy="0" rx={pr + 2.5} ry="1.3"
            stroke="var(--plant-tertiary)" stroke-width="0.5" fill="none" opacity="0.55"/>
        {/if}
        <!-- Native SVG path animation for perfect elliptical tracking without deformation -->
        {#if motionOk}
          <animateMotion dur="{period}s" repeatCount="indefinite" begin="-{period * 0.17 * i}s">
            <mpath href="#orbit-{uid}-{i}"/>
          </animateMotion>
        {/if}
      </g>
    {/each}
  </svg>

  <div class="orbit-tag mono">{$t('home.orbitStage', { values: { level: $globalLevel, count: visiblePlanets.length } })}</div>
</div>

<style>
  .orbit-wrap {
    position: relative;
    display: flex;
    align-items: center;
    justify-content: center;
  }

  .orbit-svg { width: 100%; height: 100%; }

  .sun-pulse {
    animation: sun-glow 2.5s ease-in-out infinite;
    transform-origin: 50px 50px;
  }

  /* Max-level flourish (#1822) — transform-only, disabled below for
     prefers-reduced-motion like the rest of the module's motion. */
  .corona {
    animation: corona-spin 32s linear infinite;
    transform-origin: 50px 50px;
  }

  /* Continuous animation disabled under prefers-reduced-motion (#1309) */
  @media (prefers-reduced-motion: reduce) {
    .sun-pulse,
    .corona {
      animation: none;
    }
  }

  .orbit-tag {
    position: absolute;
    bottom: 2px;
    left: 50%;
    transform: translateX(-50%);
    font-size: 9px;
    color: var(--text-muted);
    letter-spacing: 0.06em;
    white-space: nowrap;
  }

  @keyframes sun-glow {
    0%, 100% { opacity: 0.85; }
    50%       { opacity: 1;   }
  }

  @keyframes corona-spin {
    to { transform: rotate(360deg); }
  }
</style>
