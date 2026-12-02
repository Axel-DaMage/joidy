<script lang="ts">
  // Compact mood check-in widget for the dashboard (#1510). One tap logs
  // today's mood; if an entry already exists it stays selected and tapping
  // another face updates it. The strip below mirrors the last 7 days so the
  // habit loop is visible at a glance. Sits in the left column with the same
  // ambient (borderless) treatment as the neighbouring clock/pomodoro widgets.

  import { onMount } from 'svelte';
  import { t } from 'svelte-i18n';
  import MoodPicker from './MoodPicker.svelte';
  import { ensureMoodLoaded, moodHistory, moodStats } from '$lib/stores/mood';
  import { moodEmoji, moodSlots } from '$lib/utils/mood';
  import { parseLocalDate } from '$lib/utils/date';
  import { getLocale } from '$lib/stores/locale';

  onMount(() => {
    ensureMoodLoaded();
  });

  let slots = $derived(moodSlots($moodHistory, 7));
  let weekdayFmt = $derived(new Intl.DateTimeFormat(getLocale(), { weekday: 'narrow' }));
  let hasEntries = $derived($moodStats.total_entries > 0);
</script>

<div class="mood-widget">
  <span class="mw-label label">{$t('mood.title')}</span>

  <MoodPicker />

  <div class="mw-week">
    {#each slots as s (s.date)}
      <span class="mw-day" title={s.date}>
        <span class="mw-day-face" class:empty={s.score === null}>{moodEmoji(s.score)}</span>
        <span class="mw-day-letter">{weekdayFmt.format(parseLocalDate(s.date))}</span>
      </span>
    {/each}
  </div>

  {#if hasEntries}
    <span class="mw-stats caption"
      >{$moodStats.average.toFixed(1)} {$t('mood.avg')} · {$moodStats.streak}
      {$t('mood.streak')}</span
    >
  {:else}
    <span class="mw-stats caption">{$t('mood.hint')}</span>
  {/if}
</div>

<style>
  .mood-widget {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s2);
    width: 100%;
    padding: var(--s2_5, 10px) 0;
  }
  .mw-week {
    display: flex;
    align-items: flex-end;
    gap: var(--s1);
  }
  .mw-day {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 1px;
    width: 24px;
  }
  .mw-day-face {
    font-size: 12px;
    line-height: 1.2;
  }
  .mw-day-face.empty {
    color: var(--text-muted);
    opacity: 0.5;
  }
  .mw-day-letter {
    font-size: 8px;
    font-family: var(--font-mono);
    letter-spacing: 0.05em;
    color: var(--text-muted);
    text-transform: uppercase;
  }
  .mw-stats {
    text-align: center;
  }
</style>
