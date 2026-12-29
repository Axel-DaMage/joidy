<script lang="ts">
  import { fromAction } from 'svelte/attachments';
  import { t } from 'svelte-i18n';
  import { globalProgress, globalLevel } from '$lib/stores/gamification';
  import { inView } from '$lib/actions/inView';

  // previewStage (0-6) is only set by the dev-mode stage preview on the home
  // dashboard, to render any stage — incl. the max one — without the XP (#1822).
  const { size = 200, previewStage = null }: { size?: number; previewStage?: number | null } = $props();

  // Fibonacci / golden-angle spiral — same arrangement as sunflower seeds,
  // produces a natural galaxy-disc distribution without any randomness.
  const N = 64;
  const GOLDEN = 137.508 * (Math.PI / 180);
  const ALL_STARS = Array.from({ length: N }, (_, i) => {
    const t  = i / N;
    const r  = Math.sqrt(t) * 42;
    const θ  = i * GOLDEN;
    const x  = 50 + r * Math.cos(θ);
    const y  = 60 + r * Math.sin(θ) * 0.52; // squish into disc
    // Core stars bigger; outer ones tiny
    const sr = i === 0 ? 2.4 : i < 4 ? 1.4 : 0.35 + ((i * 7) % 9) / 9 * 0.55;
    const op = i < 5 ? 1 : 0.5 + ((i * 3) % 7) / 7 * 0.5;
    return { x, y, r: sr, op };
  });

  const STAGE_KEYS = [
    'darkNebula', 'protostar', 'youngStar', 'solarSystem',
    'starCluster', 'spiralGalaxy', 'knownUniverse',
  ];

  // Dev preview maps stage s onto a representative progress so the disc
  // density advances too (#1822).
  const progress    = $derived(previewStage != null ? (Math.min(6, Math.max(0, previewStage)) / 6) * 100 : $globalProgress);
  const visibleCount = $derived(Math.max(3, Math.floor((progress / 100) * N)));
  const stars        = $derived(ALL_STARS.slice(0, visibleCount));
  const stageIdx     = $derived(
    previewStage != null
      ? Math.min(6, Math.max(0, previewStage))
      : Math.min(6, Math.floor(($globalLevel - 1) / (100 / 7)))
  );
  const stageLabel   = $derived($t(`home.galaxyStages.${STAGE_KEYS[stageIdx] ?? STAGE_KEYS[6]}`));
  const coreSize     = $derived(2 + stageIdx * 0.6);
  // Max level: full spiral galaxy — rotating arms, twinkling stars,
  // occasional shooting star (#1822).
  const atMax        = $derived(stageIdx === 6);

  // Decorative animations pause while the widget is off-screen (#1822).
  let onScreen = $state(true);

  // Unique gradient id per mount — a hardcoded id collides when several
  // instances of this component coexist on the same page (#1309).
  const uid = Math.random().toString(36).slice(2, 10);
  const glowId = `core-glow-${uid}`;
</script>

<div
  class={['galaxy-wrap', { paused: !onScreen }]}
  style="width:{size}px; height:{size}px;"
  {@attach fromAction(inView, () => (v) => (onScreen = v))}
>
  <!-- Decorative SVG; .stage-tag below provides the text alternative (#1309) -->
  <svg
    viewBox="0 0 100 120"
    fill="none"
    xmlns="http://www.w3.org/2000/svg"
    class="galaxy-svg"
    aria-hidden="true"
    focusable="false"
  >
    <!-- Ambient glow behind core -->
    <radialGradient id={glowId} cx="50%" cy="50%" r="50%">
      <stop offset="0%"   stop-color="var(--plant-glow)" stop-opacity="0.35" />
      <stop offset="100%" stop-color="var(--plant-glow)" stop-opacity="0" />
    </radialGradient>
    <ellipse cx="50" cy="60" rx="{12 + stageIdx * 3}" ry="{7 + stageIdx * 1.8}" fill="url(#{glowId})" />

    <!-- Dashed guide rings — same stroke language as OrbitModule (#1822) -->
    <ellipse cx="50" cy="60" rx="30" ry="15.6"
      stroke="var(--plant)" stroke-width="0.35" stroke-dasharray="2 1.5" opacity="0.22"/>
    <ellipse cx="50" cy="60" rx="42" ry="21.8"
      stroke="var(--plant-secondary)" stroke-width="0.35" stroke-dasharray="2 1.5" opacity="0.16"/>

    <!-- Spiral arms emerge once the cluster becomes a galaxy (stage >= 4);
         the whole disc rotates slowly at max level -->
    <g class={{ spin: atMax }}>
      {#if stageIdx >= 4}
        <path d="M50 60 C58 56 66 53 73 47 C79 42 82 37 83 31"
          stroke="var(--plant-secondary)" stroke-width="1.1" stroke-linecap="round" opacity="0.45"/>
        <path d="M50 60 C42 64 34 67 27 73 C21 78 18 83 17 89"
          stroke="var(--plant-tertiary)" stroke-width="1.1" stroke-linecap="round" opacity="0.45"/>
      {/if}
      {#if stageIdx >= 5}
        <path d="M50 60 C57 63 63 67 68 73 C72 78 74 83 74 88"
          stroke="var(--plant)" stroke-width="0.9" stroke-linecap="round" opacity="0.3"/>
        <path d="M50 60 C43 57 37 53 32 47 C28 42 26 37 26 32"
          stroke="var(--plant-secondary)" stroke-width="0.9" stroke-linecap="round" opacity="0.3"/>
      {/if}

      <!-- Stars -->
      {#each stars as s, i (i)}
        <circle
          cx={s.x} cy={s.y} r={s.r}
          fill={i % 3 === 0 ? 'var(--plant)' : i % 3 === 1 ? 'var(--plant-secondary)' : 'var(--plant-tertiary)'}
          opacity={s.op}
          class={{ twinkle: atMax && i % 4 === 0 }}
          style="transition: opacity var(--t-grow) {i * 8}ms; animation-delay: {(i * 0.53) % 3.2}s"
        />
      {/each}
    </g>

    <!-- Max-level halo — static distinction that survives reduced motion -->
    {#if atMax}
      <ellipse cx="50" cy="60" rx="45" ry="23.5"
        stroke="var(--plant-tertiary)" stroke-width="0.4" stroke-dasharray="1 2.5" opacity="0.4"/>
      <!-- Occasional shooting star crossing the disc (outer g holds the
           base position so the CSS animation can own `transform`) -->
      <g transform="translate(82 26)">
        <g class="shooting">
          <line x1="0" y1="0" x2="-7" y2="3.5" stroke="var(--plant-secondary)" stroke-width="0.7" stroke-linecap="round"/>
          <circle cx="0" cy="0" r="0.9" fill="var(--plant-secondary)"/>
        </g>
      </g>
    {/if}

    <!-- Core star — always visible, pulses -->
    <circle cx="50" cy="60" r={coreSize} fill="var(--plant-secondary)" class="core-pulse" />
  </svg>

  <div class="stage-tag mono">{$t('home.moduleStage', { values: { stage: stageLabel, level: $globalLevel } })}</div>
</div>

<style>
  .galaxy-wrap {
    position: relative;
    display: flex;
    align-items: center;
    justify-content: center;
  }

  .galaxy-svg {
    width: 100%;
    height: 100%;
  }

  .core-pulse {
    animation: pulse 3s ease-in-out infinite;
    transform-origin: 50px 60px;
  }

  /* Max level (#1822): slow disc rotation, twinkling stars and a rare
     shooting star. All transform/opacity only; paused while off-screen. */
  .spin {
    animation: gal-spin 140s linear infinite;
    transform-origin: 50px 60px;
  }

  .twinkle {
    animation: twinkle 3.2s ease-in-out infinite;
  }

  .shooting {
    animation: shooting-star 9s linear infinite;
    opacity: 0;
  }

  .paused .spin,
  .paused .twinkle,
  .paused .shooting,
  .paused .core-pulse {
    animation-play-state: paused;
  }

  /* Continuous animations disabled under prefers-reduced-motion (#1309).
     The dashed halo + spiral arms remain visible so the max stage still
     reads distinctly without motion (#1822). */
  @media (prefers-reduced-motion: reduce) {
    .core-pulse,
    .spin,
    .twinkle {
      animation: none;
    }
    .shooting {
      animation: none;
      opacity: 0;
    }
  }

  .stage-tag {
    position: absolute;
    bottom: 4px;
    left: 50%;
    transform: translateX(-50%);
    font-size: 9px;
    color: var(--text-muted);
    letter-spacing: 0.06em;
    white-space: nowrap;
  }

  @keyframes pulse {
    0%, 100% { opacity: 0.8; }
    50%       { opacity: 1; transform: scale(1.3); }
  }

  @keyframes gal-spin {
    to { transform: rotate(360deg); }
  }

  @keyframes twinkle {
    0%, 100% { opacity: 0.3; }
    50%       { opacity: 1; }
  }

  @keyframes shooting-star {
    0%   { transform: translate(0, 0);       opacity: 0; }
    4%   { opacity: 0.9; }
    12%  { transform: translate(-34px, 17px); opacity: 0; }
    100% { transform: translate(-34px, 17px); opacity: 0; }
  }
</style>
