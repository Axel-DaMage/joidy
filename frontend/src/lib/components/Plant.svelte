<script lang="ts">
  import { fromAction } from 'svelte/attachments';
  import { plantStageName, globalLevel } from '$lib/stores/gamification';
  import { accentColors } from '$lib/stores/settings';
  import { inView } from '$lib/actions/inView';
  import { t } from 'svelte-i18n';

  // wilted if no activity for 3+ days — passed as prop.
  // previewStage (0-6) is only set by the dev-mode stage preview on the home
  // dashboard, to render any stage — incl. the max one — without the XP (#1822).
  const {
    wilted = false,
    size = 200,
    previewStage = null,
  }: { wilted?: boolean; size?: number; previewStage?: number | null } = $props();

  // Map 1-100 level to 0-6 visual stages (100 / 7 ≈ 14.3)
  const stage = $derived(
    previewStage != null
      ? Math.min(6, Math.max(0, previewStage))
      : Math.min(6, Math.floor(($globalLevel - 1) / (100 / 7)))
  );
  const stageName = $derived($plantStageName);
  const atMax = $derived(stage === 6);

  // Decorative animations pause while the widget is off-screen (#1822).
  let onScreen = $state(true);

  const colors = $derived($accentColors);
  const c1 = $derived(colors[0] || 'var(--plant)');
  const c2 = $derived(colors[1] || colors[0] || 'var(--plant-2)');
  const c3 = $derived(colors[2] || colors[1] || colors[0] || 'var(--plant-3)');

  // Falling petals for the max-stage bonsai. dx/dy are CSS vars consumed by
  // the petal-fall keyframes; dy drops each petal to just below the ground line.
  const PETALS = [
    { x: 30, y: 62, dx: -8, dy: 40, delay: 0, dur: 5.4 },
    { x: 42, y: 48, dx: 6, dy: 54, delay: 1.5, dur: 6.2 },
    { x: 56, y: 40, dx: -5, dy: 62, delay: 2.7, dur: 5.7 },
    { x: 67, y: 54, dx: 9, dy: 48, delay: 0.9, dur: 6.9 },
    { x: 50, y: 44, dx: -3, dy: 58, delay: 3.8, dur: 6.0 },
  ];
</script>

<div
  class={['plant-container', { wilted, paused: !onScreen }]}
  style="width:{size}px; height:{size}px;"
  role="img"
  aria-label={$t('plant.stageLabel', { values: { stage: stageName, level: $globalLevel } })}
  title={$t('plant.stageLabel', { values: { stage: stageName, level: $globalLevel } })}
  {@attach fromAction(inView, () => (v) => (onScreen = v))}
>
  <svg
    viewBox="0 0 100 120"
    fill="none"
    xmlns="http://www.w3.org/2000/svg"
    class="plant-svg"
    aria-hidden="true"
    focusable="false"
  >
    <!-- Stage 0: Seed -->
    {#if stage === 0}
      <!-- Ground line -->
      <line x1="20" y1="100" x2="80" y2="100" stroke={c1} stroke-width="0.8" opacity="0.4"/>
      <g class="plant-body">
      <!-- Seed oval -->
      <ellipse cx="50" cy="96" rx="8" ry="5" stroke={c1} stroke-width="1.2" fill="none"/>
      <!-- Two sprouting dots -->
      <circle cx="46" cy="89" r="1.5" fill={c2} opacity="0.6"/>
      <circle cx="54" cy="87" r="1.5" fill={c2} opacity="0.6"/>
      </g>

    <!-- Stage 1: Sprout -->
    {:else if stage === 1}
      <line x1="20" y1="100" x2="80" y2="100" stroke={c1} stroke-width="0.8" opacity="0.4"/>
      <g class="plant-body">
      <!-- Stem -->
      <path d="M50 100 C50 92 50 85 50 78" stroke={c1} stroke-width="1.4" stroke-linecap="round"/>
      <!-- Left leaf -->
      <path d="M50 86 C44 82 38 80 36 84 C38 88 44 88 50 86" stroke={c2} stroke-width="1" fill="none" stroke-linecap="round"/>
      <!-- Right leaf -->
      <path d="M50 82 C56 78 62 76 64 80 C62 84 56 84 50 82" stroke={c3} stroke-width="1" fill="none" stroke-linecap="round"/>
      </g>

    <!-- Stage 2: Seedling -->
    {:else if stage === 2}
      <line x1="20" y1="100" x2="80" y2="100" stroke={c1} stroke-width="0.8" opacity="0.4"/>
      <g class="plant-body">
      <path d="M50 100 C50 90 50 80 50 68" stroke={c1} stroke-width="1.5" stroke-linecap="round"/>
      <!-- 4 leaves, alternating -->
      <path d="M50 92 C43 88 38 85 36 89 C38 93 43 92 50 92" stroke={c2} stroke-width="1" fill="none" stroke-linecap="round"/>
      <path d="M50 87 C57 83 62 80 64 84 C62 88 57 88 50 87" stroke={c3} stroke-width="1" fill="none" stroke-linecap="round"/>
      <path d="M50 80 C43 76 37 74 36 78 C38 82 43 81 50 80" stroke={c2} stroke-width="1" fill="none" stroke-linecap="round"/>
      <path d="M50 75 C57 71 63 69 65 73 C63 77 57 76 50 75" stroke={c3} stroke-width="1" fill="none" stroke-linecap="round"/>
      </g>

    <!-- Stage 3: Young plant -->
    {:else if stage === 3}
      <line x1="20" y1="100" x2="80" y2="100" stroke={c1} stroke-width="0.8" opacity="0.4"/>
      <g class="plant-body">
      <!-- Main stem -->
      <path d="M50 100 C50 88 50 75 50 62" stroke={c1} stroke-width="1.8" stroke-linecap="round"/>
      <!-- Side branch left -->
      <path d="M50 80 C45 76 40 72 36 74" stroke={c1} stroke-width="1.2" stroke-linecap="round"/>
      <!-- Side branch right -->
      <path d="M50 73 C55 68 60 64 65 66" stroke={c1} stroke-width="1.2" stroke-linecap="round"/>
      <!-- Leaves on main -->
      <path d="M50 92 C43 88 37 86 36 90 C38 94 43 93 50 92" stroke={c2} stroke-width="1" fill="none" stroke-linecap="round"/>
      <path d="M50 85 C57 81 63 79 64 83 C62 87 57 86 50 85" stroke={c3} stroke-width="1" fill="none" stroke-linecap="round"/>
      <!-- Leaves on branches -->
      <path d="M38 73 C34 69 31 66 33 63 C36 65 38 69 38 73" stroke={c2} stroke-width="0.9" fill="none" stroke-linecap="round"/>
      <path d="M63 65 C67 61 70 59 68 56 C65 58 63 62 63 65" stroke={c3} stroke-width="0.9" fill="none" stroke-linecap="round"/>
      <!-- Top leaves -->
      <path d="M50 68 C44 63 39 61 38 65 C40 69 45 68 50 68" stroke={c2} stroke-width="1" fill="none" stroke-linecap="round"/>
      <path d="M50 63 C56 58 61 57 62 61 C60 65 55 64 50 63" stroke={c3} stroke-width="1" fill="none" stroke-linecap="round"/>
      </g>

    <!-- Stage 4: Young tree — first real trunk, canopy forming -->
    {:else if stage === 4}
      <line x1="15" y1="100" x2="85" y2="100" stroke={c1} stroke-width="0.8" opacity="0.4"/>
      <g class="plant-body">
      <!-- Woody trunk with a lighter grain line for depth -->
      <path d="M50 100 C49 90 48 76 50 64" stroke={c1} stroke-width="2.4" stroke-linecap="round"/>
      <path d="M49.7 96 C49.4 88 49 78 50 70" stroke={c2} stroke-width="0.8" opacity="0.5" stroke-linecap="round"/>
      <!-- Scaffold branches -->
      <path d="M49.4 82 C44 77 38 74 32.5 75.5" stroke={c1} stroke-width="1.3" stroke-linecap="round"/>
      <path d="M49.8 74 C55 69 61 66 67 67" stroke={c1} stroke-width="1.3" stroke-linecap="round"/>
      <!-- Canopy: overlapping leaf-mass blobs -->
      <path d="M35 62 C30 62 26.5 58.5 28 54 C29.5 49.5 34 48 37.5 50 C39 45.5 44.5 43.5 48.5 45.5 C46.5 48.5 46 53 48 56 C45.5 60 39.5 62 35 62 Z" stroke={c2} stroke-width="1.1" fill="none" stroke-linejoin="round"/>
      <path d="M65 60 C70 60 73.5 56.5 72 52 C70.5 47.5 66 46 62.5 48 C61 43.5 55.5 41.5 51.5 43.5 C53.5 46.5 54 51 52 54 C54.5 58 60.5 60 65 60 Z" stroke={c3} stroke-width="1.1" fill="none" stroke-linejoin="round" opacity="0.85"/>
      <path d="M50 52 C44.5 52 40.5 48.5 42 44 C43.5 39.5 47.5 38 50 40 C52.5 38 56.5 39.5 58 44 C59.5 48.5 55.5 52 50 52 Z" stroke={c2} stroke-width="1.2" fill="none" stroke-linejoin="round"/>
      <!-- Trailing low leaves -->
      <path d="M48.5 91 C42.5 87 37.5 86 35.5 90 C37.5 94 43.5 93 48.5 91" stroke={c2} stroke-width="1" fill="none" stroke-linecap="round"/>
      <path d="M50.5 87 C56.5 83 61.5 82 63.5 86 C61.5 90 55.5 89 50.5 87" stroke={c3} stroke-width="1" fill="none" stroke-linecap="round"/>
      </g>

    <!-- Stage 5: Mature tree — taller trunk, full canopy, first blossoms -->
    {:else if stage === 5}
      <line x1="10" y1="100" x2="90" y2="100" stroke={c1} stroke-width="0.8" opacity="0.4"/>
      <g class="plant-body">
      <!-- Trunk -->
      <path d="M50 100 C49 88 48 74 50 60" stroke={c1} stroke-width="2.7" stroke-linecap="round"/>
      <path d="M49.6 95 C49.2 86 48.8 76 50 68" stroke={c2} stroke-width="0.9" opacity="0.5" stroke-linecap="round"/>
      <!-- Branches -->
      <path d="M49.4 78 C43 72 35 68 28 69" stroke={c1} stroke-width="1.5" stroke-linecap="round"/>
      <path d="M50 70 C57 64 65 61 72 62" stroke={c1} stroke-width="1.5" stroke-linecap="round"/>
      <path d="M50 64 C46 60 42 57 38 56" stroke={c1} stroke-width="1.2" stroke-linecap="round"/>
      <!-- Canopy: three overlapping leaf masses -->
      <path d="M38 63 C31 63 26.5 58.5 28.5 53 C30.5 47.5 35.5 46 39 48 C40.5 44 45 42.5 48 44.5 C46.5 47 46 50.5 47.5 53.5 C45.5 58.5 42 63 38 63 Z" stroke={c2} stroke-width="1.2" fill="none" stroke-linejoin="round"/>
      <path d="M62 62 C69 62 73.5 57.5 71.5 52 C69.5 46.5 64.5 45 61 47 C59.5 43 55 41.5 52 43.5 C53.5 46 54 49.5 52.5 52.5 C54.5 57.5 58 62 62 62 Z" stroke={c3} stroke-width="1.2" fill="none" stroke-linejoin="round" opacity="0.85"/>
      <path d="M50 50 C42.5 50 37.5 45.5 39.5 39.5 C41.5 33.5 46.5 32 50 34 C53.5 32 58.5 33.5 60.5 39.5 C62.5 45.5 57.5 50 50 50 Z" stroke={c2} stroke-width="1.3" fill="none" stroke-linejoin="round"/>
      <!-- Blossoms along the canopy edge -->
      <circle cx="30" cy="52" r="2.6" stroke={c3} stroke-width="0.8" fill="none"/>
      <circle cx="30" cy="52" r="0.9" fill={c3} opacity="0.7"/>
      <circle cx="38" cy="44" r="2.3" stroke={c2} stroke-width="0.8" fill="none"/>
      <circle cx="38" cy="44" r="0.8" fill={c2} opacity="0.7"/>
      <circle cx="50" cy="33" r="2.8" stroke={c3} stroke-width="0.9" fill="none"/>
      <circle cx="50" cy="33" r="1" fill={c3} opacity="0.7"/>
      <circle cx="62" cy="43" r="2.3" stroke={c2} stroke-width="0.8" fill="none"/>
      <circle cx="62" cy="43" r="0.8" fill={c2} opacity="0.7"/>
      <circle cx="70" cy="52" r="2.6" stroke={c3} stroke-width="0.8" fill="none"/>
      <circle cx="70" cy="52" r="0.9" fill={c3} opacity="0.7"/>
      <circle cx="57" cy="57" r="2.2" stroke={c2} stroke-width="0.8" fill="none"/>
      <circle cx="57" cy="57" r="0.8" fill={c2} opacity="0.7"/>
      </g>

    <!-- Stage 6: Bonsai — gnarled trunk, layered pads, blossoms, falling petals -->
    {:else if stage === 6}
      <line x1="10" y1="100" x2="90" y2="100" stroke={c1} stroke-width="0.8" opacity="0.4"/>
      <g class="plant-body">
      <!-- Gnarled trunk (stroke-width="3" is the test contract) -->
      <path d="M50 100 C48 94 43 88 45.5 80 C48 72 56 68 55 60" stroke={c1} stroke-width="3" stroke-linecap="round"/>
      <path d="M49 96 C47 90 45.5 85 47 79" stroke={c2} stroke-width="1" opacity="0.45" stroke-linecap="round"/>
      <!-- Branch forks feeding the pads -->
      <path d="M48 79 C41 74 35 71 29 72" stroke={c1} stroke-width="1.6" stroke-linecap="round"/>
      <path d="M53.5 66 C60 61 66 59 72 60" stroke={c1} stroke-width="1.6" stroke-linecap="round"/>
      <!-- Root hints -->
      <path d="M49 100 C45.5 103.5 41.5 104.5 39 103.5" stroke={c1} stroke-width="0.8" opacity="0.5" stroke-linecap="round"/>
      <path d="M51 100 C54.5 103.5 58.5 104.5 61 103.5" stroke={c1} stroke-width="0.8" opacity="0.5" stroke-linecap="round"/>
      <!-- Layered bonsai pads (double outline = foliage depth), gently swaying at max -->
      <g class="max-canopy">
        <ellipse cx="31" cy="64" rx="15" ry="6" stroke={c2} stroke-width="1.3" fill="none"/>
        <ellipse cx="31" cy="64" rx="9" ry="3.5" stroke={c3} stroke-width="0.7" fill="none" opacity="0.5"/>
        <ellipse cx="68" cy="55" rx="14" ry="5.5" stroke={c3} stroke-width="1.3" fill="none"/>
        <ellipse cx="68" cy="55" rx="8" ry="3" stroke={c2} stroke-width="0.7" fill="none" opacity="0.5"/>
        <ellipse cx="52" cy="42" rx="13" ry="6" stroke={c2} stroke-width="1.4" fill="none"/>
        <ellipse cx="52" cy="42" rx="7.5" ry="3.5" stroke={c3} stroke-width="0.7" fill="none" opacity="0.5"/>
        <!-- Blossoms -->
        <circle cx="24" cy="62" r="2" stroke={c3} stroke-width="0.7" fill="none" opacity="0.9"/>
        <circle cx="75" cy="53" r="2" stroke={c2} stroke-width="0.7" fill="none" opacity="0.9"/>
        <circle cx="58" cy="39.5" r="2.2" stroke={c3} stroke-width="0.7" fill="none" opacity="0.9"/>
        <circle cx="45" cy="44" r="1.8" stroke={c2} stroke-width="0.7" fill="none" opacity="0.9"/>
      </g>
      <!-- Falling petals — only at the max stage (#1822) -->
      {#if atMax}
        {#each PETALS as p, i (i)}
          <g transform="translate({p.x} {p.y})">
            <path
              class="petal"
              d="M0 -1.8 C1.5 -1.2 1.5 1.2 0 1.8 C-1.5 1.2 -1.5 -1.2 0 -1.8 Z"
              stroke={i % 2 === 0 ? c3 : c2}
              stroke-width="0.6"
              fill="none"
              opacity="0"
              style="--dx: {p.dx}px; --dy: {p.dy}px; animation-delay: {p.delay}s; animation-duration: {p.dur}s"
            />
          </g>
        {/each}
      {/if}
      </g>
    {/if}
  </svg>
</div>

<style>
  .plant-container {
    position: relative;
    display: flex;
    align-items: center;
    justify-content: center;
  }

  .plant-svg {
    width: 100%;
    height: 100%;
  }

  /* Breathe/wilt live on .plant-body (the foliage group), NOT on the whole
     SVG — the ground line and the widget frame stay fixed while only the
     plant itself sways. */
  .plant-body {
    animation: breathe 4s ease-in-out infinite;
    transform-origin: 50px 100px;
  }

  .wilted .plant-body {
    animation: wilt 6s ease-in-out infinite;
    opacity: 0.6;
  }

  /* Max stage (#1822): canopy sway + falling petals. Both are transform/
     opacity only, and pause while the widget is off-screen. */
  .max-canopy {
    animation: canopy-sway 7s ease-in-out infinite;
    transform-origin: 50px 66px;
  }

  .petal {
    animation: petal-fall 6s linear infinite;
  }

  .paused .plant-body,
  .paused .max-canopy,
  .paused .petal {
    animation-play-state: paused;
  }

  /* Continuous animations disabled under prefers-reduced-motion (#1309).
     Petals rest at their landing spot so the max stage still reads
     distinctly without motion (#1822). */
  @media (prefers-reduced-motion: reduce) {
    .plant-body,
    .wilted .plant-body,
    .max-canopy {
      animation: none;
    }

    .petal {
      animation: none;
      opacity: 0.55;
      transform: translate(var(--dx, 0px), var(--dy, 0px)) rotate(30deg);
    }
  }

  @keyframes breathe {
    0%, 100% { transform: scale(1) translateY(0); }
    50%       { transform: scale(1.015) translateY(-2px); }
  }

  @keyframes wilt {
    0%, 100% { transform: rotate(0deg) translateY(0); }
    30%       { transform: rotate(-1.5deg) translateY(1px); }
    70%       { transform: rotate(1deg) translateY(0.5px); }
  }

  @keyframes canopy-sway {
    0%, 100% { transform: rotate(0deg); }
    50%       { transform: rotate(1.1deg); }
  }

  @keyframes petal-fall {
    0%   { transform: translate(0, 0) rotate(0deg); opacity: 0; }
    12%  { opacity: 0.85; }
    80%  { opacity: 0.8; }
    100% {
      transform: translate(var(--dx, 6px), var(--dy, 40px)) rotate(55deg);
      opacity: 0;
    }
  }
</style>
