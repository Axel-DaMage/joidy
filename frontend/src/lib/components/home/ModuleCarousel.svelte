<script lang="ts">
  import { fly } from 'svelte/transition';
  import { ChevronLeft, ChevronRight } from '$lib/icons';
  import Plant from '$lib/components/Plant.svelte';
  import GalaxyModule from '$lib/components/GalaxyModule.svelte';
  import MountainModule from '$lib/components/MountainModule.svelte';
  import CityModule from '$lib/components/CityModule.svelte';
  import OrbitModule from '$lib/components/OrbitModule.svelte';
  import { lastActivity } from '$lib/stores/gamification';
  import { devMode } from '$lib/stores/settings';
  import { MODULES } from './modules';
  import { t } from 'svelte-i18n';

  interface Props {
    // moduleIdx/slideDir are bindable: the dashboard page snapshots them and
    // persists the selected moduleId in UserSettings.
    moduleIdx?: number;
    slideDir?: number;
  }

  let { moduleIdx = $bindable(0), slideDir = $bindable(1) }: Props = $props();

  // #1822 — dev-mode stage preview: force any module stage (0-6, incl. max)
  // without needing the XP. null = real progression.
  let previewStage = $state<number | null>(null);

  function prevModule() {
    slideDir = -1;
    moduleIdx = (moduleIdx - 1 + MODULES.length) % MODULES.length;
  }
  function nextModule() {
    slideDir = 1;
    moduleIdx = (moduleIdx + 1) % MODULES.length;
  }

  const isWilted = $derived.by(() => {
    if (!$lastActivity) return false;
    const last = new Date($lastActivity);
    if (isNaN(last.getTime())) return false;
    return (Date.now() - last.getTime()) / 86400000 > 2;
  });

  // Responsive module size — smaller on narrow viewports
  let moduleSize = $state(160);
  function updateModuleSize() {
    if (typeof window === 'undefined') return;
    moduleSize = window.innerWidth <= 480 ? 110 : window.innerWidth <= 768 ? 130 : 160;
  }
  $effect(() => {
    if (typeof window === 'undefined') return;
    updateModuleSize();
    window.addEventListener('resize', updateModuleSize);
    return () => window.removeEventListener('resize', updateModuleSize);
  });
</script>

<div class="widget-centered">
  <div class="module-nav">
    <button
      class="nav-arrow"
      onclick={prevModule}
      title={$t('common.previous')}
      aria-label={$t('common.previous')}><ChevronLeft size={14} /></button
    >
    <span class="module-label mono"
      >{$t(`home.modules.${MODULES[moduleIdx].label}`).toUpperCase()}</span
    >
    <button
      class="nav-arrow"
      onclick={nextModule}
      title={$t('common.next')}
      aria-label={$t('common.next')}><ChevronRight size={14} /></button
    >
  </div>
  <div class="module-viewport">
    {#key moduleIdx}
      <div class="module-slide" in:fly={{ x: slideDir * 40, duration: 220, opacity: 0 }}>
        {#if MODULES[moduleIdx].id === 'planta'}
          <Plant size={moduleSize} wilted={isWilted} {previewStage} />
        {:else if MODULES[moduleIdx].id === 'galaxia'}
          <GalaxyModule size={moduleSize} {previewStage} />
        {:else if MODULES[moduleIdx].id === 'montana'}
          <MountainModule size={moduleSize} {previewStage} />
        {:else if MODULES[moduleIdx].id === 'ciudad'}
          <CityModule size={moduleSize} {previewStage} />
        {:else if MODULES[moduleIdx].id === 'orbita'}
          <OrbitModule size={moduleSize} {previewStage} />
        {/if}
      </div>
    {/key}
  </div>
  <div class="module-dots">
    {#each MODULES as _, idx (idx)}
      <button
        class="dot"
        class:active={idx === moduleIdx}
        onclick={() => {
          slideDir = idx > moduleIdx ? 1 : -1;
          moduleIdx = idx;
        }}
        aria-label={$t(`home.modules.${MODULES[idx].label}`)}
      ></button>
    {/each}
  </div>
  {#if $devMode}
    <!-- #1822 — dev-only stage preview, incl. the max stage (6) -->
    <div class="stage-preview">
      <span class="stage-preview-label mono">{$t('home.stagePreview')}</span>
      {#each [0, 1, 2, 3, 4, 5, 6] as s (s)}
        <button
          class="stage-btn mono"
          class:active={previewStage === s}
          onclick={() => (previewStage = previewStage === s ? null : s)}
          aria-label={$t('home.stagePreviewLabel', { values: { n: s } })}
          title={$t('home.stagePreviewLabel', { values: { n: s } })}
        >{s}</button>
      {/each}
    </div>
  {/if}
</div>

<style>
  .widget-centered {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 8px;
    width: 100%;
    padding: 10px 0;
  }

  /* ── Module navigation ── */
  .module-nav {
    display: flex;
    align-items: center;
    gap: 10px;
    width: 100%;
    justify-content: center;
  }

  .module-label {
    font-size: 10px;
    color: var(--text-muted);
    letter-spacing: 0.1em;
    min-width: 80px;
    text-align: center;
  }

  .nav-arrow {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 24px;
    height: 24px;
    background: transparent;
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-muted);
    cursor: pointer;
    transition: all var(--t-fast);
    flex-shrink: 0;
  }
  .nav-arrow:hover {
    border-color: var(--text-muted);
    color: var(--text-secondary);
  }
  .nav-arrow:active {
    transform: scale(0.93);
  }

  .module-viewport {
    width: 170px;
    height: 170px;
    position: relative;
    overflow: hidden;
    display: flex;
    align-items: center;
    justify-content: center;
  }

  .module-slide {
    position: absolute;
    inset: 0;
    display: flex;
    align-items: center;
    justify-content: center;
  }

  .module-dots {
    display: flex;
    gap: 6px;
    align-items: center;
  }

  .dot {
    width: 5px;
    height: 5px;
    border-radius: 50%;
    background: color-mix(in srgb, var(--text-primary) 20%, transparent);
    border: none;
    padding: 0;
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .dot.active {
    background: var(--text-secondary);
    width: 14px;
    border-radius: 3px;
  }

  /* #1822 — dev-mode stage preview row */
  .stage-preview {
    display: flex;
    align-items: center;
    gap: 4px;
  }

  .stage-preview-label {
    font-size: 8px;
    color: var(--text-muted);
    letter-spacing: 0.08em;
    margin-right: 2px;
    text-transform: uppercase;
  }

  .stage-btn {
    width: 16px;
    height: 16px;
    display: flex;
    align-items: center;
    justify-content: center;
    background: transparent;
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-muted);
    font-size: 8px;
    padding: 0;
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .stage-btn:hover {
    border-color: var(--text-muted);
    color: var(--text-secondary);
  }
  .stage-btn.active {
    border-color: var(--text-secondary);
    color: var(--text-primary);
  }

  /* ── Responsive ── */
  @media (max-width: 1024px) {
    .module-viewport {
      width: 140px;
      height: 140px;
    }
  }

  @media (max-width: 768px) {
    .module-viewport {
      width: 130px;
      height: 130px;
    }
  }

  @media (max-width: 480px) {
    .module-viewport {
      width: 110px;
      height: 110px;
    }

    .module-label {
      min-width: 60px;
      font-size: 9px;
    }
  }
</style>
