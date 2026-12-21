<script lang="ts">
  import { xpEvents, celebrations } from '$lib/stores/gamification';
  import { t } from 'svelte-i18n';
</script>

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
