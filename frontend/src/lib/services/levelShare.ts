// Level-milestone share CTA (#1271 — extracted from +layout.svelte).
// Milestones that warrant a shareable achievement card (#1513). The CTA
// stays visible in the header — dashboard only — until the milestone is
// shared once (device-level pref, #1673 utils).
import { derived, get, writable } from 'svelte/store';
import { t } from 'svelte-i18n';
import { globalLevel, totalXP } from '$lib/stores/gamification';
import { openShare } from '$lib/stores/shareAchievement';
import { loadPref, savePref } from '$lib/utils/persistedState';

export const LEVEL_MILESTONES = [10, 25, 50, 75, 100];

export const lastSharedMilestone = writable(
  loadPref<number>('dashboard', 'sharedLevelMilestone', 0, {
    isValid: (v) => typeof v === 'number' && v >= 0,
  })
);

export const highestMilestoneReached = derived(globalLevel, ($globalLevel) =>
  LEVEL_MILESTONES.reduce((max, m) => ($globalLevel >= m ? m : max), 0)
);

export const hasUnsharedMilestone = derived(
  [highestMilestoneReached, lastSharedMilestone],
  ([$highest, $lastShared]) => $highest > $lastShared
);

export function shareLevel() {
  const milestone = get(highestMilestoneReached);
  lastSharedMilestone.set(milestone);
  savePref('dashboard', 'sharedLevelMilestone', milestone);
  openShare({
    title: get(t)('home.levelReached'),
    icon: 'TrendingUp',
    value: `NVL ${get(globalLevel)}`,
    subtitle: `${get(totalXP).toLocaleString()} XP`,
    color: 'var(--xp)',
  });
}
