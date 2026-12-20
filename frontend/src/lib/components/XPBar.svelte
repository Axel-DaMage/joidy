<script lang="ts">
  import {
    totalXP,
    globalLevel,
    xpToNextLevel,
    levelProgress,
    plantStageName,
    xpEvents,
    celebrations,
    MAX_LEVEL,
  } from '$lib/stores/gamification';
  import { t } from 'svelte-i18n';

  const nextLevel = $derived(Math.min($globalLevel + 1, MAX_LEVEL));
  const progressPct = $derived(Math.min(100, Math.max(0, $levelProgress)));
</script>

<div class="xp-bar-wrapper">
  <div class="xp-meta">
    <div class="xp-badge">{$t('common.level')} {$globalLevel}</div>
    <div class="xp-stats">
      <span class="xp-current">{$totalXP.toLocaleString()}</span>
      {#if $xpToNextLevel !== null}
        <span class="xp-to-next"
          >{$t('gamification.xpToNextLevel', {
            values: { xp: $xpToNextLevel.toLocaleString(), level: nextLevel },
          })}</span
        >
      {:else}
        <span class="xp-to-next xp-max">{$t('gamification.maxLevel')}</span>
      {/if}
    </div>
  </div>
  <div
    class="progress-track"
    role="progressbar"
    aria-valuemin={0}
    aria-valuemax={100}
    aria-valuenow={Math.round(progressPct)}
    aria-valuetext={$t('gamification.levelProgressText', {
      values: { level: $globalLevel, progress: Math.round(progressPct) },
    })}
    aria-label={$t('a11y.xpProgress')}
  >
    <div class="progress-fill" style="width: {progressPct}%">
      <div class="progress-glow"></div>
    </div>
  </div>
  <!-- Plant stage is secondary info now — the level is the real economy (#1828) -->
  <div class="xp-secondary">
    <span class="xp-plant"
      >{$t('gamification.plantStage', { values: { stage: $plantStageName } })}</span
    >
  </div>
</div>

<!-- Floating XP events (visual only — announced via the live region below) -->
{#each $xpEvents as evt (evt.id)}
  <div
    class="xp-float"
    aria-hidden="true"
    style="
      left: {evt.x ?? 50}%;
      top: {evt.y ?? 60}%;
      transform: translateX(-50%);
    "
  >
    +{evt.amount} XP
  </div>
{/each}

<!-- Level-up / streak-milestone celebration bursts (#1828). Non-blocking,
     auto-dismissing; the toast carries the screen-reader announcement. -->
{#each $celebrations as c (c.id)}
  <div class="xp-celebrate xp-celebrate-{c.kind}" aria-hidden="true">
    {#if c.kind === 'level'}
      {$t('gamification.levelUp', { values: { level: c.value } })}
    {:else}
      {$t('gamification.streakMilestone', { values: { days: c.value } })}
    {/if}
  </div>
{/each}

<!-- Screen-reader announcement for XP gains (#1309) -->
<div class="visually-hidden" aria-live="polite">
  {#each $xpEvents as evt (evt.id)}
    <span>+{evt.amount} XP</span>
  {/each}
</div>

<style>
  .xp-bar-wrapper {
    display: flex;
    flex-direction: column;
    gap: 8px;
    width: 100%;
    padding: 12px;
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(255, 255, 255, 0.05);
    border-radius: var(--r);
    backdrop-filter: blur(5px);
  }

  .xp-meta {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
  }

  .xp-badge {
    background: var(--accent-gradient, var(--xp));
    color: var(--accent-contrast-text, var(--bg));
    font-size: 10px;
    font-weight: 800;
    padding: 2px 6px;
    border-radius: 4px;
    font-family: var(--font-mono);
    white-space: nowrap;
  }

  .xp-stats {
    display: flex;
    align-items: baseline;
    gap: 6px;
    min-width: 0;
  }

  .xp-current {
    font-family: var(--font-mono);
    font-size: 16px;
    color: var(--text-primary);
    font-weight: 600;
    text-shadow: 0 0 10px color-mix(in srgb, var(--xp) 35%, transparent);
  }
  .xp-current::after {
    content: ' XP';
    font-size: 10px;
    color: var(--text-muted);
  }

  .xp-to-next {
    font-family: var(--font-mono);
    font-size: 10px;
    color: var(--text-muted);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .xp-max {
    color: var(--xp);
    font-weight: 700;
  }

  .progress-track {
    height: 6px;
    background: rgba(255, 255, 255, 0.05);
    border-radius: 3px;
    overflow: hidden;
    position: relative;
  }

  .progress-fill {
    height: 100%;
    background: linear-gradient(90deg, var(--xp-dark, var(--xp-2)) 0%, var(--xp) 55%, var(--xp-3) 100%);
    border-radius: 3px;
    transition: width 0.6s cubic-bezier(0.34, 1.56, 0.64, 1);
    position: relative;
  }

  .progress-glow {
    position: absolute;
    top: 0;
    right: 0;
    width: 20px;
    height: 100%;
    background: white;
    box-shadow: 0 0 15px 5px white;
    opacity: 0.3;
  }

  .xp-secondary {
    display: flex;
    justify-content: flex-end;
  }

  .xp-plant {
    font-size: 9px;
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.08em;
  }

  .xp-float {
    position: fixed;
    pointer-events: none;
    color: var(--xp);
    font-weight: 800;
    font-family: var(--font-mono);
    font-size: 18px;
    z-index: var(--z-toast);
    animation: xp-float-anim 1s ease-out forwards;
    text-shadow: 0 0 10px color-mix(in srgb, var(--xp) 45%, transparent);
  }

  @keyframes xp-float-anim {
    0% { transform: translate(-50%, 0) scale(0.5); opacity: 0; }
    20% { transform: translate(-50%, -20px) scale(1.2); opacity: 1; }
    100% { transform: translate(-50%, -60px) scale(1); opacity: 0; }
  }

  /* Celebration burst — a single, non-blocking pop above the bar. Motion is
     collapsed globally by the app.css prefers-reduced-motion block. */
  .xp-celebrate {
    position: fixed;
    left: 50%;
    top: 30%;
    transform: translateX(-50%);
    pointer-events: none;
    color: var(--xp);
    font-weight: 800;
    font-family: var(--font-mono);
    font-size: 20px;
    text-align: center;
    z-index: var(--z-toast);
    animation: xp-celebrate-anim 2.4s var(--ease-out, ease-out) forwards;
    text-shadow: 0 0 18px color-mix(in srgb, var(--xp) 60%, transparent);
    white-space: nowrap;
  }

  @keyframes xp-celebrate-anim {
    0% { transform: translate(-50%, 10px) scale(0.6); opacity: 0; }
    15% { transform: translate(-50%, 0) scale(1.08); opacity: 1; }
    25% { transform: translate(-50%, 0) scale(1); opacity: 1; }
    80% { transform: translate(-50%, -10px) scale(1); opacity: 1; }
    100% { transform: translate(-50%, -18px) scale(0.98); opacity: 0; }
  }
</style>
