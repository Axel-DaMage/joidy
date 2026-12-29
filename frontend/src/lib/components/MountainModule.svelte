<script lang="ts">
  import { fromAction } from 'svelte/attachments';
  import { t } from 'svelte-i18n';
  import { globalProgress, globalLevel } from '$lib/stores/gamification';
  import { accentColors } from '$lib/stores/settings';
  import { inView } from '$lib/actions/inView';

  // previewStage (0-6) is only set by the dev-mode stage preview on the home
  // dashboard, to render any stage — incl. the max one — without the XP (#1822).
  const { size = 200, previewStage = null }: { size?: number; previewStage?: number | null } = $props();

  const stageIdx = $derived(
    previewStage != null
      ? Math.min(6, Math.max(0, previewStage))
      : Math.min(6, Math.floor(($globalLevel - 1) / (100 / 7)))
  );

  // Dev preview maps stage s onto a representative progress so the climber
  // advances too (#1822).
  const progress = $derived(
    previewStage != null ? (Math.min(6, Math.max(0, previewStage)) / 6) * 100 : $globalProgress
  );

  // Climber moves from base (12, 102) to summit (50, 18) along the left face OVER THE ENTIRE 1-100 levels!
  const climb = $derived(Math.min(1, progress / 100));
  const cx = $derived(12 + 38 * climb);
  const cy = $derived(102 - 84 * climb);

  // Snow cap appears above 60% global progress (Level 60+)
  const showSnow = $derived(progress >= 60);
  // Flag planted once the summit is reached (progress 100 = level cap)
  const showFlag = $derived(climb >= 1);
  // Max level: aurora + drifting clouds over the summit (#1822)
  const atMax = $derived(stageIdx === 6);

  // Decorative animations pause while the widget is off-screen (#1822).
  let onScreen = $state(true);

  const ALTITUDE_KEYS = [
    'baseCamp', 'm300', 'm600', 'deathZone', 'm1200', 'nearSummit', 'summit'
  ];

  const altLabel = $derived($t(`home.mountainStages.${ALTITUDE_KEYS[stageIdx] ?? ALTITUDE_KEYS[6]}`));

  const colors = $derived($accentColors);
  const c1 = $derived(colors[0] || 'var(--plant)');
  const c2 = $derived(colors[1] || colors[0] || 'var(--plant-2)');
  const c3 = $derived(colors[2] || colors[1] || colors[0] || 'var(--plant-3)');

  // Unique gradient id per mount (#1309)
  const uid = Math.random().toString(36).slice(2, 10);
  const glowId = `summit-glow-${uid}`;
</script>

<div
  class={['mountain-wrap', { paused: !onScreen }]}
  style="width:{size}px; height:{size}px;"
  {@attach fromAction(inView, () => (v) => (onScreen = v))}
>
  <!-- Decorative SVG; .alt-tag below provides the text alternative (#1309) -->
  <svg
    viewBox="0 0 100 120"
    fill="none"
    xmlns="http://www.w3.org/2000/svg"
    class="mountain-svg"
    aria-hidden="true"
    focusable="false"
  >
    <!-- Summit glow (max level only) -->
    {#if atMax}
      <radialGradient id={glowId} cx="50%" cy="50%" r="50%">
        <stop offset="0%"   stop-color={c3} stop-opacity="0.3" />
        <stop offset="100%" stop-color={c3} stop-opacity="0" />
      </radialGradient>
      <ellipse cx="50" cy="30" rx="26" ry="16" fill="url(#{glowId})" />
    {/if}

    <!-- Ground -->
    <line x1="5" y1="104" x2="95" y2="104" stroke={c1} stroke-width="0.6" opacity="0.4"/>

    <!-- Distant ridge (left) — depth layer behind the main peak -->
    <path d="M 0,104 L 20,70 L 38,104"
      stroke={c3} stroke-width="0.8" fill="none" stroke-linejoin="round" opacity="0.25"/>

    <!-- Secondary peak (right) -->
    <path d="M 60,104 L 80,55 L 95,104"
      stroke={c2} stroke-width="1" fill="none" stroke-linejoin="round" opacity="0.35"/>

    <!-- Main mountain -->
    <path d="M 5,104 L 50,18 L 90,104"
      stroke={c1} stroke-width="1.4" fill="none" stroke-linejoin="round"/>

    <!-- Right-face ridge lines — subtle depth, same stroke language -->
    <path d="M 50,18 L 62,44 L 57,62" stroke={c1} stroke-width="0.6" fill="none" opacity="0.3" stroke-linecap="round"/>
    <path d="M 50,18 L 40,48 L 44,66" stroke={c1} stroke-width="0.6" fill="none" opacity="0.25" stroke-linecap="round"/>

    <!-- Snow cap -->
    {#if showSnow}
      <path d="M 50,18 L 39,42 L 61,42 Z"
        stroke={c3} stroke-width="0.8" fill="none" opacity="0.6"
        style="transition: opacity var(--t-enter);"/>
      <path d="M 45,42 L 48,38 L 52,41 L 55,37" stroke={c3} stroke-width="0.5" fill="none" opacity="0.35" stroke-linecap="round"/>
    {/if}

    <!-- Progress tick marks along left face -->
    {#each [0.2, 0.4, 0.6, 0.8] as tick (tick)}
      {const tx = $derived(12 + 38 * tick)}
      {const ty = $derived(102 - 84 * tick)}
      {#if climb >= tick}
        <line
          x1={tx - 3} y1={ty}
          x2={tx}     y2={ty}
          stroke={c2} stroke-width="0.7" opacity="0.5"
        />
      {/if}
    {/each}

    <!-- Aurora + drifting clouds — only over a summited peak (#1822) -->
    {#if atMax}
      <g class="aurora">
        <path d="M 24,34 C 36,24 62,24 76,32" stroke={c2} stroke-width="0.8" fill="none" stroke-linecap="round" opacity="0.4"/>
        <path d="M 30,40 C 40,32 60,32 72,38" stroke={c3} stroke-width="0.7" fill="none" stroke-linecap="round" opacity="0.35"/>
        <path d="M 36,45 C 44,39 58,39 66,44" stroke={c2} stroke-width="0.5" fill="none" stroke-linecap="round" opacity="0.3"/>
      </g>
      <g class="cloud-a" opacity="0.5">
        <ellipse cx="20" cy="22" rx="6" ry="2.2" stroke={c3} stroke-width="0.6" fill="none"/>
        <ellipse cx="25" cy="21" rx="4" ry="1.6" stroke={c3} stroke-width="0.5" fill="none"/>
      </g>
      <g class="cloud-b" opacity="0.4">
        <ellipse cx="78" cy="14" rx="5" ry="1.9" stroke={c2} stroke-width="0.6" fill="none"/>
      </g>
    {/if}

    <!-- Climber (small filled circle + tiny cross for body) -->
    <circle cx={cx} cy={cy} r="2.2" fill={c3} class="climber" />
    <line x1={cx} y1={cy + 2.5} x2={cx} y2={cy + 5} stroke={c3} stroke-width="0.8"/>
    <line x1={cx - 2} y1={cy + 3.5} x2={cx + 2} y2={cy + 3.5} stroke={c3} stroke-width="0.7"/>

    <!-- Summit flag -->
    {#if showFlag}
      <line x1="50" y1="18" x2="50" y2="10" stroke={c1} stroke-width="0.9"/>
      <polygon points="50,10 56,13 50,16" fill={c1} opacity="0.8"/>
    {/if}
  </svg>

  <div class="alt-tag mono">{$t('home.moduleStage', { values: { stage: altLabel, level: $globalLevel } })}</div>
</div>

<style>
  .mountain-wrap {
    position: relative;
    display: flex;
    align-items: center;
    justify-content: center;
  }

  .mountain-svg {
    width: 100%;
    height: 100%;
    /* No whole-scene animation: the frame, ground and peaks stay fixed;
       only inner elements (aurora, clouds, climber) move. */
  }

  /* Max level (#1822): aurora shimmer + slow cloud drift over the summit.
     Transform/opacity only; paused while off-screen. */
  .aurora {
    animation: aurora-shimmer 6s ease-in-out infinite;
    transform-origin: 50px 34px;
  }

  .cloud-a {
    animation: cloud-drift 26s linear infinite;
  }

  .cloud-b {
    animation: cloud-drift 34s linear infinite reverse;
  }

  .paused .aurora,
  .paused .cloud-a,
  .paused .cloud-b {
    animation-play-state: paused;
  }

  /* Continuous animation disabled under prefers-reduced-motion (#1309).
     Aurora bands and clouds stay rendered — static but distinct (#1822). */
  @media (prefers-reduced-motion: reduce) {
    .aurora,
    .cloud-a,
    .cloud-b {
      animation: none;
    }
  }

  .climber {
    transition: cx var(--t-grow), cy var(--t-grow);
  }

  .alt-tag {
    position: absolute;
    bottom: 4px;
    left: 50%;
    transform: translateX(-50%);
    font-size: 9px;
    color: var(--text-muted);
    letter-spacing: 0.06em;
    white-space: nowrap;
  }

  @keyframes aurora-shimmer {
    0%, 100% { opacity: 0.75; transform: translateY(0) scaleY(1); }
    50%       { opacity: 1;    transform: translateY(-2px) scaleY(1.08); }
  }

  @keyframes cloud-drift {
    0%   { transform: translateX(-14px); opacity: 0; }
    15%  { opacity: 0.5; }
    85%  { opacity: 0.5; }
    100% { transform: translateX(14px);  opacity: 0; }
  }
</style>
