<script lang="ts">
  // One-tap mood scale (#1510) — the shared emoji picker used by the
  // dashboard widget and the analytics empty state. Saving preserves the
  // existing note: POST /mood upserts the whole row, so a null note would
  // wipe e.g. the ♪ track ref attached from Spotify (#45).

  import { t } from 'svelte-i18n';
  import { MOOD_SCALE } from '$lib/utils/mood';
  import { saveMood, todayMood } from '$lib/stores/mood';
  import { showNotification } from '$lib/stores/notifications';
  import { popIn, staggerDelay } from '$lib/utils/motion';

  interface Props {
    /** Called after a mood is saved successfully (e.g. to swap the CTA for a
     *  "logged" confirmation in the analytics empty state). */
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onLogged?: (score: number) => void;
    /** ≥40px touch-target variant used by the ritual check-in step (#2086).
     *  Default keeps the compact 32px row every other consumer renders. */
    large?: boolean;
  }

  const { onLogged, large = false }: Props = $props();

  let saving = $state(false);

  async function pick(score: number) {
    // Re-tapping the already-logged score is a no-op — there is no "un-log".
    if (saving || score === $todayMood?.score) return;
    saving = true;
    try {
      const entry = await saveMood(score, $todayMood?.note ?? null);
      if (entry) {
        showNotification($t('mood.saved'), 'success');
        onLogged?.(score);
      } else {
        showNotification($t('mood.error'), 'error');
      }
    } finally {
      saving = false;
    }
  }
</script>

<div class="mood-picker" class:large role="group" aria-label={$t('mood.title')}>
  {#each MOOD_SCALE as m, i (m.score)}
    <button
      class="mood-btn"
      class:selected={$todayMood?.score === m.score}
      disabled={saving}
      in:popIn={{ delay: staggerDelay(i, { step: 30 }) }}
      aria-label={$t('mood.scoreLabel', { values: { score: m.score } })}
      aria-pressed={$todayMood?.score === m.score}
      onclick={() => pick(m.score)}>{m.emoji}</button
    >
  {/each}
</div>

<style>
  .mood-picker {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: var(--s1);
  }
  .mood-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 32px;
    height: 32px;
    padding: 0;
    background: transparent;
    border: 1px solid transparent;
    border-radius: var(--r);
    font-size: 17px;
    line-height: 1;
    cursor: pointer;
    opacity: 0.7;
    transition:
      opacity var(--t-fast),
      background var(--t-fast),
      border-color var(--t-fast),
      transform var(--t-fast);
  }
  .mood-btn:hover:not(:disabled) {
    opacity: 1;
    background: var(--hover);
    transform: translateY(-1px);
  }
  .mood-btn.selected {
    opacity: 1;
    background: var(--elevated);
    border-color: var(--border);
  }
  .mood-btn:active:not(:disabled) {
    transform: scale(0.92);
  }
  .mood-btn:disabled {
    cursor: default;
  }

  /* Ritual check-in variant (#2086): ≥40px targets and an explicit selected
     ring on the accent tokens, same as the energy scale beside it. */
  .mood-picker.large {
    gap: var(--s2);
  }
  .mood-picker.large .mood-btn {
    width: 44px;
    height: 44px;
    font-size: 22px;
  }
  .mood-picker.large .mood-btn.selected {
    background: var(--xp-tint);
    border-color: var(--accent-border);
  }
</style>
