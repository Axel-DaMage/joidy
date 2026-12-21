import { describe, it, expect, beforeEach, vi } from 'vitest';
import { get } from 'svelte/store';

// Mock $lib/api before importing the store. The factory returns a mutable api
// object so individual tests can override methods. Use vi.hoisted so the mock
// object is initialised before the hoisted vi.mock factory runs.
const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    gamification: {
      stats: vi.fn(),
      ping: vi.fn(),
      freezeStreak: vi.fn(),
    },
  },
}));

vi.mock('$lib/api', () => ({ api: apiMock }));

// Mock logger so it never touches the real environment detection.
vi.mock('$lib/utils/logger', () => ({
  logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() },
}));

// routeCache uses localStorage via $app/env; mock it to a no-op cache.
vi.mock('./routeCache', () => ({
  routeCache: {
    get: vi.fn(() => null),
    set: vi.fn(),
    invalidate: vi.fn(),
    load: vi.fn(),
    getOrFetch: vi.fn(),
    prefetch: vi.fn(),
    cache: { subscribe: vi.fn(), set: vi.fn(), update: vi.fn() },
  },
}));

import {
  totalXP,
  currentStreak,
  longestStreak,
  plantStage,
  plantStageName,
  nextStageXP,
  xpToNextStage,
  lastActivity,
  xpEvents,
  plantProgress,
  globalProgress,
  globalLevel,
  levelProgress,
  xpToNextLevel,
  streakFreezes,
  freezeBusy,
  hasServerLevel,
  serverLevel,
  serverXpToNextLevel,
  serverLevelProgress,
  celebrations,
  estimateLevel,
  MAX_LEVEL,
  loadStats,
  pingActivity,
  applyStats,
  applyGamificationResult,
  showXPGain,
  freezeStreak,
} from './gamification';
import { notifications } from './notifications';

function resetStores() {
  totalXP.set(0);
  currentStreak.set(0);
  longestStreak.set(0);
  plantStage.set(0);
  plantStageName.set('semilla');
  nextStageXP.set(100);
  xpToNextStage.set(100);
  lastActivity.set(null);
  xpEvents.set([]);
  hasServerLevel.set(false);
  serverLevel.set(1);
  serverXpToNextLevel.set(null);
  serverLevelProgress.set(null);
  streakFreezes.set(0);
  freezeBusy.set(false);
  celebrations.set([]);
  notifications.set([]);
}

describe('gamification store — initial state', () => {
  beforeEach(() => resetStores());

  it('starts with zero XP and the semilla stage', () => {
    expect(get(totalXP)).toBe(0);
    expect(get(currentStreak)).toBe(0);
    expect(get(longestStreak)).toBe(0);
    expect(get(plantStage)).toBe(0);
    expect(get(plantStageName)).toBe('semilla');
    expect(get(nextStageXP)).toBe(100);
    expect(get(xpToNextStage)).toBe(100);
    expect(get(lastActivity)).toBeNull();
    expect(get(streakFreezes)).toBe(0);
    expect(get(hasServerLevel)).toBe(false);
  });
});

describe('applyStats', () => {
  beforeEach(() => resetStores());

  it('updates all provided fields', () => {
    applyStats({
      total_xp: 1500,
      current_streak: 4,
      longest_streak: 9,
      plant_stage: 2,
      plant_stage_name: 'planton',
      next_stage_xp: 4000,
      xp_to_next_stage: 2500,
      last_activity_date: '2024-01-02',
    });
    expect(get(totalXP)).toBe(1500);
    expect(get(currentStreak)).toBe(4);
    expect(get(longestStreak)).toBe(9);
    expect(get(plantStage)).toBe(2);
    expect(get(plantStageName)).toBe('planton');
    expect(get(nextStageXP)).toBe(4000);
    expect(get(xpToNextStage)).toBe(2500);
    expect(get(lastActivity)).toBe('2024-01-02');
  });

  it('ignores undefined fields and keeps existing values', () => {
    applyStats({ total_xp: 500 });
    expect(get(totalXP)).toBe(500);
    expect(get(currentStreak)).toBe(0);
    expect(get(plantStageName)).toBe('semilla');
  });

  it('does not overwrite plant_stage_name when not provided', () => {
    applyStats({ plant_stage_name: 'brote' });
    expect(get(plantStageName)).toBe('brote');
    applyStats({ total_xp: 10 });
    expect(get(plantStageName)).toBe('brote');
  });

  it('consumes the server level economy fields (#1828)', () => {
    applyStats({
      total_xp: 1500,
      level: 12,
      xp_to_next_level: 240,
      level_progress: 60,
      streak_freezes: 2,
    });
    expect(get(hasServerLevel)).toBe(true);
    expect(get(globalLevel)).toBe(12);
    expect(get(xpToNextLevel)).toBe(240);
    expect(get(levelProgress)).toBe(60);
    expect(get(streakFreezes)).toBe(2);
  });

  it('normalizes a 0-1 level_progress fraction to percent', () => {
    applyStats({ level: 5, level_progress: 0.5 });
    expect(get(levelProgress)).toBe(50);
  });

  it('treats xp_to_next_level null as the real level cap', () => {
    applyStats({ level: MAX_LEVEL, xp_to_next_level: null, level_progress: 100 });
    expect(get(globalLevel)).toBe(MAX_LEVEL);
    expect(get(xpToNextLevel)).toBeNull();
    expect(get(levelProgress)).toBe(100);
  });

  it('keeps the fallback estimate when no server level arrives', () => {
    applyStats({ total_xp: 1500 });
    expect(get(hasServerLevel)).toBe(false);
    expect(get(globalLevel)).toBe(estimateLevel(1500));
  });
});

describe('plant stage transitions', () => {
  beforeEach(() => resetStores());

  it('semilla -> brote at 300 XP', () => {
    applyStats({ total_xp: 300, plant_stage: 1, plant_stage_name: 'brote', next_stage_xp: 1200 });
    expect(get(plantStageName)).toBe('brote');
    expect(get(plantStage)).toBe(1);
  });

  it('brote -> planton at 1200 XP', () => {
    applyStats({ total_xp: 1200, plant_stage: 2, plant_stage_name: 'planton', next_stage_xp: 4000 });
    expect(get(plantStageName)).toBe('planton');
  });

  it('planton -> joven at 4000 XP', () => {
    applyStats({ total_xp: 4000, plant_stage: 3, plant_stage_name: 'joven', next_stage_xp: 10000 });
    expect(get(plantStageName)).toBe('joven');
  });

  it('joven -> madura at 10000 XP', () => {
    applyStats({ total_xp: 10000, plant_stage: 4, plant_stage_name: 'madura', next_stage_xp: 25000 });
    expect(get(plantStageName)).toBe('madura');
  });

  it('madura -> floreciendo at 25000 XP', () => {
    applyStats({ total_xp: 25000, plant_stage: 5, plant_stage_name: 'floreciendo', next_stage_xp: 60000 });
    expect(get(plantStageName)).toBe('floreciendo');
  });

  it('floreciendo -> arbol at 60000 XP', () => {
    applyStats({ total_xp: 60000, plant_stage: 6, plant_stage_name: 'arbol', next_stage_xp: null });
    expect(get(plantStageName)).toBe('arbol');
    expect(get(nextStageXP)).toBeNull();
  });
});

describe('level derivation (#1828)', () => {
  beforeEach(() => resetStores());

  it('plantProgress is 100 when nextStageXP is null', () => {
    applyStats({ total_xp: 60000, plant_stage: 6, next_stage_xp: null });
    expect(get(plantProgress)).toBe(100);
  });

  it('plantProgress computes percentage within current stage range', () => {
    // stage 0: prev=0, next=100, xp=50 -> 50%
    applyStats({ total_xp: 50, plant_stage: 0, next_stage_xp: 100 });
    expect(get(plantProgress)).toBe(50);
  });

  it('fallback estimate never reports level 100 before the real cap', () => {
    // Even absurd XP amounts must not display a "maxed" level — only the
    // server can certify level 100.
    applyStats({ total_xp: 500000 });
    expect(get(globalLevel)).toBe(MAX_LEVEL - 1);
    expect(get(globalProgress)).toBeLessThan(100);
  });

  it('fallback level and intra-level progress stay consistent', () => {
    // 900 XP → level 2 (600/level), 300 into the level → 50%
    applyStats({ total_xp: 900 });
    expect(get(globalLevel)).toBe(2);
    expect(get(levelProgress)).toBeCloseTo(50, 1);
    expect(get(xpToNextLevel)).toBe(300);
  });

  it('server level wins over the estimate', () => {
    applyStats({ total_xp: 900, level: 40, xp_to_next_level: 120, level_progress: 25 });
    expect(get(globalLevel)).toBe(40);
    expect(get(xpToNextLevel)).toBe(120);
    expect(get(levelProgress)).toBe(25);
  });

  it('globalProgress stays below 100 below level 100 and reaches it at the cap', () => {
    applyStats({ level: 50, level_progress: 0 });
    expect(get(globalProgress)).toBeGreaterThan(0);
    expect(get(globalProgress)).toBeLessThan(100);
    applyStats({ level: MAX_LEVEL, level_progress: 100 });
    expect(get(globalProgress)).toBe(100);
  });
});

describe('loadStats', () => {
  beforeEach(() => {
    resetStores();
    apiMock.gamification.stats.mockReset();
  });

  it('applies stats returned by the API', async () => {
    apiMock.gamification.stats.mockResolvedValue({
      total_xp: 750,
      current_streak: 2,
      longest_streak: 5,
      plant_stage: 1,
      plant_stage_name: 'brote',
      next_stage_xp: 1200,
      xp_to_next_stage: 450,
      last_activity_date: '2024-03-01',
    });
    await loadStats();
    expect(get(totalXP)).toBe(750);
    expect(get(plantStageName)).toBe('brote');
    expect(get(currentStreak)).toBe(2);
  });

  it('applies the level economy fields when the backend sends them', async () => {
    apiMock.gamification.stats.mockResolvedValue({
      total_xp: 4200,
      current_streak: 3,
      longest_streak: 9,
      plant_stage: 3,
      plant_stage_name: 'joven',
      next_stage_xp: 10000,
      xp_to_next_stage: 5800,
      last_activity_date: '2024-03-01',
      level: 22,
      xp_to_next_level: 310,
      level_progress: 45,
      streak_freezes: 1,
    });
    await loadStats();
    expect(get(globalLevel)).toBe(22);
    expect(get(xpToNextLevel)).toBe(310);
    expect(get(levelProgress)).toBe(45);
    expect(get(streakFreezes)).toBe(1);
  });

  it('does not throw when the API fails', async () => {
    apiMock.gamification.stats.mockRejectedValue(new Error('network'));
    await expect(loadStats()).resolves.toBeUndefined();
    expect(get(totalXP)).toBe(0);
  });
});

describe('pingActivity', () => {
  beforeEach(() => {
    resetStores();
    apiMock.gamification.ping.mockReset();
  });

  it('applies ping result and shows XP gain when awarded', async () => {
    apiMock.gamification.ping.mockResolvedValue({
      xp_awarded: 15,
      total_xp: 115,
      current_streak: 1,
      plant_stage: 0,
      plant_stage_name: 'semilla',
      plant_stage_changed: false,
      streak_changed: true,
      milestone_reached: null,
      message: 'daily activity',
      next_stage_xp: 100,
      xp_to_next_stage: 0,
      last_activity_date: '2024-04-01',
    });
    await pingActivity();
    expect(get(totalXP)).toBe(115);
    expect(get(currentStreak)).toBe(1);
    expect(get(xpEvents).length).toBe(1);
    expect(get(xpEvents)[0].amount).toBe(15);
  });

  it('propagates level fields from the ping result', async () => {
    apiMock.gamification.ping.mockResolvedValue({
      xp_awarded: 15,
      total_xp: 115,
      current_streak: 1,
      plant_stage: 0,
      plant_stage_name: 'semilla',
      plant_stage_changed: false,
      streak_changed: true,
      milestone_reached: null,
      message: 'daily activity',
      level: 7,
      xp_to_next_level: 55,
      level_progress: 30,
      streak_freezes: 2,
    });
    await pingActivity();
    expect(get(globalLevel)).toBe(7);
    expect(get(xpToNextLevel)).toBe(55);
    expect(get(levelProgress)).toBe(30);
    expect(get(streakFreezes)).toBe(2);
  });

  it('celebrates level-ups and milestones reported by the ping', async () => {
    apiMock.gamification.ping.mockResolvedValue({
      xp_awarded: 15,
      total_xp: 5000,
      current_streak: 7,
      plant_stage: 0,
      plant_stage_name: 'semilla',
      plant_stage_changed: false,
      streak_changed: true,
      milestone_reached: 7,
      message: 'daily activity',
      level: 9,
      level_changed: true,
      xp_to_next_level: 55,
      level_progress: 5,
    });
    await pingActivity();
    const notifs = get(notifications);
    expect(notifs.some((n) => n.type === 'level' && n.message.includes('9'))).toBe(true);
    expect(notifs.some((n) => n.type === 'level' && n.message.includes('7'))).toBe(true);
    expect(get(celebrations).some((c) => c.kind === 'level')).toBe(true);
    expect(get(celebrations).some((c) => c.kind === 'milestone' && c.value === 7)).toBe(true);
  });

  it('does not show XP event when no XP awarded', async () => {
    apiMock.gamification.ping.mockResolvedValue({
      xp_awarded: 0,
      total_xp: 100,
      current_streak: 1,
      plant_stage: 0,
      plant_stage_name: 'semilla',
      plant_stage_changed: false,
      streak_changed: false,
      milestone_reached: null,
      message: 'no gain',
    });
    await pingActivity();
    expect(get(xpEvents).length).toBe(0);
  });

  it('does not throw when the API fails', async () => {
    apiMock.gamification.ping.mockRejectedValue(new Error('boom'));
    await expect(pingActivity()).resolves.toBeUndefined();
  });
});

describe('applyGamificationResult', () => {
  beforeEach(() => resetStores());

  function baseResult(overrides: Partial<Parameters<typeof applyGamificationResult>[0]> = {}) {
    return {
      xp_awarded: 50,
      total_xp: 3050,
      current_streak: 7,
      plant_stage: 2,
      plant_stage_name: 'planton',
      plant_stage_changed: false,
      streak_changed: false,
      milestone_reached: null,
      message: 'ok',
      ...overrides,
    };
  }

  it('updates XP, streak and plant stage from a result', () => {
    applyGamificationResult(
      baseResult({ plant_stage_changed: true, streak_changed: true, milestone_reached: 7 })
    );
    expect(get(totalXP)).toBe(3050);
    expect(get(currentStreak)).toBe(7);
    expect(get(plantStage)).toBe(2);
    expect(get(plantStageName)).toBe('planton');
    expect(get(xpEvents).length).toBe(1);
  });

  it('shows a notification when the plant stage changed', () => {
    applyGamificationResult(
      baseResult({ xp_awarded: 10, total_xp: 310, plant_stage: 1, plant_stage_name: 'brote', plant_stage_changed: true })
    );
    const notifs = get(notifications);
    expect(notifs.length).toBeGreaterThanOrEqual(1);
    expect(notifs.some((n) => n.message.includes('brote'))).toBe(true);
  });

  it('shows a notification when the streak changed', () => {
    applyGamificationResult(
      baseResult({ xp_awarded: 5, total_xp: 5, current_streak: 3, plant_stage: 0, plant_stage_name: 'semilla', streak_changed: true })
    );
    const notifs = get(notifications);
    expect(notifs.some((n) => n.message.includes('3'))).toBe(true);
  });

  it('does not show stage notification when stage unchanged', () => {
    applyGamificationResult(
      baseResult({ xp_awarded: 5, total_xp: 5, current_streak: 0, plant_stage: 0, plant_stage_name: 'semilla' })
    );
    const notifs = get(notifications);
    expect(notifs.every((n) => !n.message.includes('evolucion'))).toBe(true);
  });

  it('celebrates a server level-up via level_changed', () => {
    applyGamificationResult(
      baseResult({ total_xp: 5000, level: 12, level_changed: true, level_progress: 5 })
    );
    expect(get(globalLevel)).toBe(12);
    const notifs = get(notifications);
    expect(notifs.some((n) => n.type === 'level' && n.message.includes('12'))).toBe(true);
    expect(get(celebrations).some((c) => c.kind === 'level' && c.value === 12)).toBe(true);
  });

  it('detects a level rise even without an explicit level_changed flag', () => {
    applyStats({ level: 8, xp_to_next_level: 100, level_progress: 90 });
    applyGamificationResult(baseResult({ total_xp: 5000, level: 9 }));
    expect(get(celebrations).some((c) => c.kind === 'level' && c.value === 9)).toBe(true);
  });

  it('does not fire a level-up celebration without a server level', () => {
    applyGamificationResult(baseResult({ total_xp: 5000 }));
    expect(get(celebrations).every((c) => c.kind !== 'level')).toBe(true);
  });

  it('celebrates a streak milestone via milestone_reached', () => {
    applyGamificationResult(baseResult({ milestone_reached: 30 }));
    const notifs = get(notifications);
    expect(notifs.some((n) => n.type === 'level' && n.message.includes('30'))).toBe(true);
    expect(get(celebrations).some((c) => c.kind === 'milestone' && c.value === 30)).toBe(true);
  });

  it('celebrations auto-dismiss after their timeout', () => {
    vi.useFakeTimers();
    applyGamificationResult(
      baseResult({ total_xp: 5000, level: 9, level_changed: true })
    );
    expect(get(celebrations).length).toBe(1);
    vi.advanceTimersByTime(3200);
    expect(get(celebrations).length).toBe(0);
    vi.useRealTimers();
  });
});

describe('freezeStreak (#1828)', () => {
  beforeEach(() => {
    resetStores();
    apiMock.gamification.freezeStreak.mockReset();
  });

  it('consumes a freeze and updates the stocked count', async () => {
    streakFreezes.set(2);
    apiMock.gamification.freezeStreak.mockResolvedValue({
      ok: true,
      streak_freezes: 1,
      message: 'Freeze equipped',
    });
    await expect(freezeStreak()).resolves.toBe(true);
    expect(get(streakFreezes)).toBe(1);
    expect(get(notifications).some((n) => n.message === 'Freeze equipped')).toBe(true);
  });

  it('surfaces a failure when the server reports ok=false', async () => {
    streakFreezes.set(1);
    apiMock.gamification.freezeStreak.mockResolvedValue({
      ok: false,
      streak_freezes: 0,
      message: 'No freezes left',
    });
    await expect(freezeStreak()).resolves.toBe(false);
    expect(get(streakFreezes)).toBe(0);
    expect(get(notifications).some((n) => n.type === 'error')).toBe(true);
  });

  it('shows an error toast when the endpoint is missing (404 on old backends)', async () => {
    apiMock.gamification.freezeStreak.mockRejectedValue(new Error('API POST /gamification/streak/freeze → 404'));
    await expect(freezeStreak()).resolves.toBe(false);
    expect(get(notifications).some((n) => n.type === 'error')).toBe(true);
    expect(get(freezeBusy)).toBe(false);
  });

  it('ignores re-entrant calls while a freeze is in flight', async () => {
    streakFreezes.set(2);
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    let resolve: (value: unknown) => void = () => {};
    apiMock.gamification.freezeStreak.mockReturnValue(
      new Promise((r) => (resolve = r))
    );
    const first = freezeStreak();
    await expect(freezeStreak()).resolves.toBe(false);
    expect(apiMock.gamification.freezeStreak).toHaveBeenCalledTimes(1);
    resolve({ ok: true, streak_freezes: 1 });
    await first;
  });
});

describe('showXPGain', () => {
  beforeEach(() => resetStores());

  it('adds an XP event and removes it after the timeout', () => {
    vi.useFakeTimers();
    showXPGain(25);
    expect(get(xpEvents).length).toBe(1);
    expect(get(xpEvents)[0].amount).toBe(25);
    vi.advanceTimersByTime(2200);
    expect(get(xpEvents).length).toBe(0);
    vi.useRealTimers();
  });
});
