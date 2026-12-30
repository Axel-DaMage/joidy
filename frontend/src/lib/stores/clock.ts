// Shared 1-second wall clock (#1271 — extracted from +layout.svelte). The
// readable starts its interval on the first subscriber and clears it when
// the last one unsubscribes, so the tick cannot leak across
// mount/destroy boundaries. `currentTime`/`currentDate` are the localized
// status-bar readouts derived from it.
import { derived, readable } from 'svelte/store';
import { browser } from '$app/env';
import { locale as localeStore } from '$lib/stores/locale';
import { use24HourClock } from '$lib/stores/settings';
import { everyWhenVisible } from '$lib/utils/timer';

export const now = readable<Date>(new Date(), (set) => {
  if (!browser) return () => {};
  // Paused while the tab is hidden; the catch-up tick on resume repaints
  // the status-bar clock immediately (#2532).
  return everyWhenVisible(() => set(new Date()), 1000);
});

export const currentTime = derived(
  [now, localeStore, use24HourClock],
  ([$now, $locale, $use24HourClock]) =>
    $now.toLocaleTimeString($locale, {
      hour: $use24HourClock ? '2-digit' : 'numeric',
      minute: '2-digit',
      second: '2-digit',
      hour12: !$use24HourClock,
    })
);

export const currentDate = derived([now, localeStore], ([$now, $locale]) =>
  $now.toLocaleDateString($locale, {
    weekday: 'short',
    day: '2-digit',
    month: 'short',
  })
);
