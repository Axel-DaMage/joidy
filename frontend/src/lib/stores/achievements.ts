import { writable, get } from 'svelte/store';
import { browser } from '$app/env';
import { api } from '$lib/api';
import { getToken, session } from '$lib/stores/session';
import { logger } from '$lib/utils/logger';

export interface Achievement {
  id: string;
  titleKey: string;
  descriptionKey: string;
  icon: string;
  unlocked: boolean;
  unlockedAt?: string;
}

const ACHIEVEMENTS_CONFIG: Omit<Achievement, 'unlocked' | 'unlockedAt'>[] = [
  {
    id: 'first_note',
    titleKey: 'achievements.first_note.title',
    descriptionKey: 'achievements.first_note.description',
    icon: 'FileText',
  },
  { id: 'ten_notes', titleKey: 'achievements.ten_notes.title', descriptionKey: 'achievements.ten_notes.description', icon: 'Files' },
  { id: 'fifty_notes', titleKey: 'achievements.fifty_notes.title', descriptionKey: 'achievements.fifty_notes.description', icon: 'Library' },
  { id: 'first_goal', titleKey: 'achievements.first_goal.title', descriptionKey: 'achievements.first_goal.description', icon: 'Target' },
  {
    id: 'goal_completed',
    titleKey: 'achievements.goal_completed.title',
    descriptionKey: 'achievements.goal_completed.description',
    icon: 'CircleCheckBig',
  },
  { id: 'week_streak', titleKey: 'achievements.week_streak.title', descriptionKey: 'achievements.week_streak.description', icon: 'Flame' },
  { id: 'month_streak', titleKey: 'achievements.month_streak.title', descriptionKey: 'achievements.month_streak.description', icon: 'Trophy' },
  { id: 'first_tag', titleKey: 'achievements.first_tag.title', descriptionKey: 'achievements.first_tag.description', icon: 'Tag' },
  { id: 'ten_skills', titleKey: 'achievements.ten_skills.title', descriptionKey: 'achievements.ten_skills.description', icon: 'Zap' },
  {
    id: 'plant_sprout',
    titleKey: 'achievements.plant_sprout.title',
    descriptionKey: 'achievements.plant_sprout.description',
    icon: 'Sprout',
  },
  {
    id: 'plant_tree',
    titleKey: 'achievements.plant_tree.title',
    descriptionKey: 'achievements.plant_tree.description',
    icon: 'TreeDeciduous',
  },
  {
    id: 'first_concept_mastered',
    titleKey: 'achievements.first_concept_mastered.title',
    descriptionKey: 'achievements.first_concept_mastered.description',
    icon: 'GraduationCap',
  },
  {
    id: 'ten_concepts_mastered',
    titleKey: 'achievements.ten_concepts_mastered.title',
    descriptionKey: 'achievements.ten_concepts_mastered.description',
    icon: 'Medal',
  },
  {
    id: 'path_complete',
    titleKey: 'achievements.path_complete.title',
    descriptionKey: 'achievements.path_complete.description',
    icon: 'Route',
  },
];

const STORAGE_KEY = 'joidy-achievements';

type UnlockMap = Record<string, string>;

function loadLocalUnlocked(): UnlockMap {
  if (!browser) return {};
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved) {
      return JSON.parse(saved) as UnlockMap;
    }
  } catch {
    /* malformed JSON — return empty */
  }
  return {};
}

function saveLocalUnlocked(map: UnlockMap) {
  if (!browser) return;
  localStorage.setItem(STORAGE_KEY, JSON.stringify(map));
}

function toUnlockMap(achievements: Achievement[]): UnlockMap {
  const map: UnlockMap = {};
  achievements.forEach((a) => {
    if (a.unlocked && a.unlockedAt) {
      map[a.id] = a.unlockedAt;
    }
  });
  return map;
}

function toAchievements(map: UnlockMap): Achievement[] {
  return ACHIEVEMENTS_CONFIG.map((a) => ({
    ...a,
    unlocked: !!map[a.id],
    unlockedAt: map[a.id] || undefined,
  }));
}

function emptyAchievements(): Achievement[] {
  return ACHIEVEMENTS_CONFIG.map((a) => ({ ...a, unlocked: false }));
}

function createAchievementsStore() {
  const { subscribe, set, update } = writable<Achievement[]>(
    browser ? toAchievements(loadLocalUnlocked()) : emptyAchievements()
  );

  let syncing = false;
  let hadSession = false;
  let onlineHooked = false;

  async function pushUnlock(achievementId: string, unlockedAt?: string): Promise<boolean> {
    try {
      await api.achievements.unlock(achievementId, unlockedAt);
      return true;
    } catch (e) {
      logger.warn(`[achievements] Unlock "${achievementId}" not synced, kept locally:`, e);
      return false;
    }
  }

  async function sync(): Promise<void> {
    if (!browser || syncing) return;
    if (!getToken()) return;
    syncing = true;
    try {
      const records = await api.achievements.list();
      const merged: UnlockMap = {};
      for (const r of records) {
        if (r.unlocked_at) merged[r.achievement_key] = r.unlocked_at;
      }
      // Local unlocks absent from the server (offline unlocks or legacy
      // localStorage data) are pushed so the DB becomes authoritative.
      // Pushed in parallel — pushUnlock already degrades per-call on
      // failure, so a serial loop only added N round-trips (#1548).
      const local = loadLocalUnlocked();
      const pending = Object.entries(local).filter(([key]) => !(key in merged));
      await Promise.all(pending.map(([key, at]) => pushUnlock(key, at)));
      for (const [key, at] of Object.entries(local)) {
        merged[key] = merged[key] ?? at;
      }
      saveLocalUnlocked(merged);
      set(toAchievements(merged));
    } catch (e) {
      logger.warn('[achievements] Server sync failed, using local achievements:', e);
    } finally {
      syncing = false;
    }
  }

  function hookOnlineResync() {
    if (!browser || onlineHooked) return;
    onlineHooked = true;
    window.addEventListener('online', () => {
      sync().catch((e) => logger.error('[achievements] Online re-sync failed:', e));
    });
  }

  if (browser) {
    hookOnlineResync();
    // Sync when a session appears (app load with session or fresh login).
    session.subscribe((s) => {
      if (s && !hadSession) {
        hadSession = true;
        sync().catch((e) => logger.error('[achievements] Post-login sync failed:', e));
      } else if (!s) {
        hadSession = false;
        // Drop in-memory unlocks on logout so the next user on this browser
        // profile never sees the previous user's achievements (#1325).
        set(emptyAchievements());
      }
    });
  }

  return {
    subscribe,
    init() {
      set(browser ? toAchievements(loadLocalUnlocked()) : emptyAchievements());
    },
    unlock(achievementId: string) {
      let unlockedAt: string | undefined;
      update((achievements) => {
        const idx = achievements.findIndex((a) => a.id === achievementId);
        if (idx !== -1 && !achievements[idx].unlocked) {
          unlockedAt = new Date().toISOString();
          const updated = [...achievements];
          updated[idx] = {
            ...updated[idx],
            unlocked: true,
            unlockedAt,
          };
          saveLocalUnlocked(toUnlockMap(updated));
          return updated;
        }
        return achievements;
      });
      if (unlockedAt && browser && getToken()) {
        pushUnlock(achievementId, unlockedAt).catch((e) =>
          logger.error('[achievements] Unlock sync failed:', e)
        );
      }
    },
    getUnlockedCount(): number {
      return get({ subscribe }).filter((a) => a.unlocked).length;
    },
    isUnlocked(achievementId: string): boolean {
      return get({ subscribe }).find((a) => a.id === achievementId)?.unlocked || false;
    },
  };
}

export const achievements = createAchievementsStore();
