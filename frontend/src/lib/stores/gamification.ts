import { writable, derived, get } from 'svelte/store';
import { browser } from '$app/env';
import { api, type GamificationStats, type GamificationResult as GamificationResultType } from '$lib/api';
import { logger } from '$lib/utils/logger';
import { routeCache } from './routeCache';
import { SESSION_RESET_EVENT } from './session';
import { t } from 'svelte-i18n';

const GAMIFICATION_CACHE_KEY = '/dashboard/gamification';

export const totalXP       = writable(0);
export const currentStreak = writable(0);
export const longestStreak = writable(0);
export const plantStage     = writable(0);
export const plantStageName = writable<string>('semilla');
export const nextStageXP    = writable<number | null>(100);
export const xpToNextStage  = writable<number | null>(100);
export const lastActivity   = writable<string | null>(null);

export const xpEvents = writable<{ amount: number; id: string; x?: number; y?: number }[]>([]);

// ── Server-driven level economy (#1828) ──────────────────────────────────────
// `hasServerLevel` flips true once a response carries a numeric `level`. When
// absent (older backend), the derived exports below fall back to a local
// estimate so the UI keeps working against pre-#1828 responses.
export const hasServerLevel = writable(false);
export const serverLevel = writable(1);
/** `null` = the server says the level cap is reached (level 100). */
export const serverXpToNextLevel = writable<number | null>(null);
/** Progress within the current level, 0–100 (normalized in applyStats). */
export const serverLevelProgress = writable<number | null>(null);
/** Stocked freeze count for the global activity streak. */
export const streakFreezes = writable(0);
/** In-flight guard for freezeStreak(). */
export const freezeBusy = writable(false);

export const MAX_LEVEL = 100;

// Fallback level estimate for backends that don't send `level` yet. The old
// linear scale (60000 XP ≈ level 100) is kept so legacy responses still render
// plausible values — but the estimate is clamped to MAX_LEVEL - 1 so the UI
// never claims progression is maxed out. Only the server can certify the cap.
const FALLBACK_XP_PER_LEVEL = 600;

export function estimateLevel(xp: number): number {
  return Math.min(MAX_LEVEL - 1, Math.max(1, Math.floor(xp / FALLBACK_XP_PER_LEVEL) + 1));
}

function estimateLevelProgress(xp: number): number {
  return ((xp % FALLBACK_XP_PER_LEVEL) / FALLBACK_XP_PER_LEVEL) * 100;
}

function clampLevel(lvl: number): number {
  return Math.min(MAX_LEVEL, Math.max(1, Math.round(lvl)));
}

/** Current level — server value when available, local estimate otherwise. */
export const globalLevel = derived(
  [hasServerLevel, serverLevel, totalXP],
  ([$has, $lvl, $xp]) => ($has ? clampLevel($lvl) : estimateLevel($xp))
);

/** XP needed to reach the next level. `null` only at the real level cap. */
export const xpToNextLevel = derived(
  [hasServerLevel, serverXpToNextLevel, totalXP],
  ([$has, $toNext, $xp]) => {
    if ($has) return $toNext;
    // Fallback: keep the same 600-XP-per-level estimate as estimateLevel so
    // level and progress stay internally consistent.
    return FALLBACK_XP_PER_LEVEL - ($xp % FALLBACK_XP_PER_LEVEL);
  }
);

/** Progress within the current level, 0–100. */
export const levelProgress = derived(
  [hasServerLevel, serverLevelProgress, totalXP, globalLevel],
  ([$has, $prog, $xp, $lvl]) => {
    if ($has) {
      if ($prog !== null) return Math.min(100, Math.max(0, $prog));
      return $lvl >= MAX_LEVEL ? 100 : 0;
    }
    return estimateLevelProgress($xp);
  }
);

/** Whole-journey progress (0–100) across the 1–100 curve — used by the visual
 * modules (galaxy/mountain). Never reports 100 before level 100: the estimate
 * caps below the ceiling and the server path only reaches 100 at the cap. */
export const globalProgress = derived(
  [globalLevel, levelProgress],
  ([$lvl, $prog]) =>
    Math.min(100, Math.max(0, (($lvl - 1) + $prog / 100) / (MAX_LEVEL - 1)) * 100)
);

// Drop gamification state on session reset (logout / 401) so the next user
// on the same browser profile never sees the previous user's XP (#1305).
if (browser) {
  window.addEventListener(SESSION_RESET_EVENT, () => {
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
    celebrations.set([]);
  });
}

// Must match PLANT_STAGES thresholds in api/services/gamification_engine.py
const STAGE_THRESHOLDS = [0, 300, 1200, 4000, 10000, 25000, 60000];

export const plantProgress = derived(
  [totalXP, nextStageXP, plantStage],
  ([$xp, $next, $stage]) => {
    if ($next === null) return 100;
    const prev = STAGE_THRESHOLDS[$stage] ?? 0;
    const range = ($next - prev) || 1;
    return Math.min(100, Math.round((($xp - prev) / range) * 100));
  }
);

export async function loadStats(): Promise<void> {
  // Try cache first for instant display
  const cached = routeCache.get<GamificationStats>(GAMIFICATION_CACHE_KEY);
  if (cached) {
    applyStats(cached);
  }

  try {
    const stats: GamificationStats = await api.gamification.stats();
    applyStats(stats);
    routeCache.set(GAMIFICATION_CACHE_KEY, stats);
  } catch (e) {
    logger.error('[gamification] Failed to load stats:', e);
  }
}

export async function pingActivity(): Promise<void> {
  try {
    const result = await api.gamification.ping();
    const prevLevel = get(globalLevel);
    const stats: Partial<GamificationStats> = {
      total_xp: result.total_xp,
      current_streak: result.current_streak,
      longest_streak: result.longest_streak ?? get(longestStreak),
      plant_stage: result.plant_stage,
      plant_stage_name: result.plant_stage_name,
      next_stage_xp: result.next_stage_xp ?? get(nextStageXP),
      xp_to_next_stage: result.xp_to_next_stage ?? get(xpToNextStage),
      last_activity_date: result.last_activity_date ?? null,
      level: result.level,
      xp_to_next_level: result.xp_to_next_level,
      level_progress: result.level_progress,
      streak_freezes: result.streak_freezes,
    };
    applyStats(stats);
    routeCache.set(GAMIFICATION_CACHE_KEY, { ...getFullStats(), ...stats } as GamificationStats);
    if (result.xp_awarded > 0) {
      showXPGain(result.xp_awarded);
    }
    // The daily ping is where most streak milestones and level-ups land (#1828).
    maybeCelebrateLevelUp(result, prevLevel);
    if (result.milestone_reached) celebrateMilestone(result.milestone_reached);
  } catch (e) {
    logger.error('[gamification] pingActivity failed:', e);
  }
}

function getFullStats(): GamificationStats {
  return {
    total_xp: get(totalXP),
    current_streak: get(currentStreak),
    longest_streak: get(longestStreak),
    plant_stage: get(plantStage),
    plant_stage_name: get(plantStageName),
    next_stage_xp: get(nextStageXP),
    xp_to_next_stage: get(xpToNextStage),
    last_activity_date: get(lastActivity),
    ...(get(hasServerLevel)
      ? {
          level: get(serverLevel),
          xp_to_next_level: get(serverXpToNextLevel),
          level_progress: get(serverLevelProgress),
        }
      : {}),
    streak_freezes: get(streakFreezes),
  };
}

/**
 * Normalize a server `level_progress` value to 0–100 percent. The contract is
 * percent-based, but a 0–1 fraction is tolerated defensively (a value > 0 and
 * <= 1 is treated as a fraction).
 */
function normalizeLevelProgress(value: number): number {
  const pct = value > 0 && value <= 1 ? value * 100 : value;
  return Math.min(100, Math.max(0, pct));
}

export function applyStats(stats: Partial<GamificationStats>): void {
  if (stats.total_xp !== undefined)       totalXP.set(stats.total_xp);
  if (stats.current_streak !== undefined) currentStreak.set(stats.current_streak);
  if (stats.longest_streak !== undefined) longestStreak.set(stats.longest_streak);
  if (stats.plant_stage !== undefined)    plantStage.set(stats.plant_stage);
  if (stats.plant_stage_name)             plantStageName.set(stats.plant_stage_name);
  if (stats.next_stage_xp !== undefined)  nextStageXP.set(stats.next_stage_xp);
  if (stats.xp_to_next_stage !== undefined) xpToNextStage.set(stats.xp_to_next_stage);
  if (stats.last_activity_date !== undefined) lastActivity.set(stats.last_activity_date);
  // #1828 — only flip into server-driven mode once a real level arrives; the
  // other fields are meaningless without it.
  if (typeof stats.level === 'number' && Number.isFinite(stats.level)) {
    hasServerLevel.set(true);
    serverLevel.set(clampLevel(stats.level));
  }
  if (stats.xp_to_next_level !== undefined) serverXpToNextLevel.set(stats.xp_to_next_level);
  if (stats.level_progress !== undefined && stats.level_progress !== null) {
    serverLevelProgress.set(normalizeLevelProgress(stats.level_progress));
  }
  if (stats.streak_freezes !== undefined) streakFreezes.set(stats.streak_freezes);
}

// Track XP-gain auto-dismiss timers per event id so they can be cancelled on
// teardown, preventing callbacks firing on a stale store and avoiding timer
// accumulation across rapid navigation (#413).
const xpTimers = new Map<string, ReturnType<typeof setTimeout>>();

/**
 * Show a floating "+N XP" indicator.
 *
 * `x`/`y` are client (pixel) coordinates — e.g. `MouseEvent.clientX/Y` or a
 * point derived from `getBoundingClientRect()`. `XPBar` positions the float
 * in viewport *percentages*, so they are converted here (#1309): passing raw
 * pixels produced `left: 500%` and the float rendered off-viewport.
 */
export function showXPGain(amount: number, x?: number, y?: number): void {
  const id = `xp-${Date.now()}-${Math.random()}`;
  let px: number | undefined;
  let py: number | undefined;
  if (typeof window !== 'undefined' && x !== undefined && y !== undefined) {
    px = Math.min(100, Math.max(0, (x / window.innerWidth) * 100));
    py = Math.min(100, Math.max(0, (y / window.innerHeight) * 100));
  }
  xpEvents.update(evts => [...evts, { amount, id, x: px, y: py }]);
  // intentional: auto-dismiss one-shot on a module store; tracked in
  // xpTimers and bulk-cleared by clearAllXpTimers() (#1003)
  const timer = setTimeout(() => {
    xpEvents.update(evts => evts.filter(e => e.id !== id));
    xpTimers.delete(id);
  }, 2200);
  xpTimers.set(id, timer);
}

/** Cancel all pending XP-gain timers (e.g. on teardown/logout). */
export function clearAllXpTimers(): void {
  for (const timer of xpTimers.values()) clearTimeout(timer);
  xpTimers.clear();
}

// ── Celebrations (#1828) ─────────────────────────────────────────────────────
// Lightweight, non-blocking celebration events (level-ups, streak milestones)
// rendered by XPBar as a one-shot burst — the animation *is* the mechanic
// (Duolingo measured +1.7% D7 retention from milestone celebrations alone).
export interface Celebration {
  kind: 'level' | 'milestone';
  /** The level reached or the streak-day milestone hit. */
  value: number;
  id: string;
}
export const celebrations = writable<Celebration[]>([]);

const celebrationTimers = new Map<string, ReturnType<typeof setTimeout>>();

function pushCelebration(kind: Celebration['kind'], value: number): void {
  const id = `celebration-${kind}-${value}-${Date.now()}`;
  celebrations.update(cs => [...cs, { kind, value, id }]);
  // intentional: auto-dismiss one-shot on a module store; tracked in
  // celebrationTimers and bulk-cleared by clearAllCelebrationTimers()
  const timer = setTimeout(() => {
    celebrations.update(cs => cs.filter(c => c.id !== id));
    celebrationTimers.delete(id);
  }, 3200);
  celebrationTimers.set(id, timer);
}

/** Cancel all pending celebration timers (e.g. on teardown/logout). */
export function clearAllCelebrationTimers(): void {
  for (const timer of celebrationTimers.values()) clearTimeout(timer);
  celebrationTimers.clear();
}

import { notifications, showNotification, dismissNotification } from './notifications';
export { notifications, showNotification, dismissNotification };

function celebrateLevelUp(level: number): void {
  pushCelebration('level', level);
  showNotification(get(t)('gamification.levelUp', { values: { level } }), 'level');
}

function celebrateMilestone(days: number): void {
  pushCelebration('milestone', days);
  showNotification(get(t)('gamification.streakMilestone', { values: { days } }), 'level');
}

/**
 * Fire a level-up celebration when the result warrants one (#1828): trust
 * `level_changed` when the backend sends it, otherwise detect a rise across
 * server-provided levels. Without a server `level` there is nothing
 * trustworthy to celebrate — the fallback estimate must never fire fake
 * level-ups.
 */
function maybeCelebrateLevelUp(result: GamificationResultType, prevLevel: number): void {
  const newLevel = get(globalLevel);
  if (result.level_changed === true || (result.level !== undefined && newLevel > prevLevel)) {
    celebrateLevelUp(newLevel);
  }
}

export function applyGamificationResult(result: GamificationResultType, x?: number, y?: number): void {
  const prevStage = get(plantStage);
  const prevLevel = get(globalLevel);

  applyStats({
    total_xp: result.total_xp,
    current_streak: result.current_streak,
    longest_streak: result.longest_streak,
    plant_stage: result.plant_stage,
    plant_stage_name: result.plant_stage_name,
    next_stage_xp: result.next_stage_xp,
    xp_to_next_stage: result.xp_to_next_stage,
    last_activity_date: result.last_activity_date,
    level: result.level,
    xp_to_next_level: result.xp_to_next_level,
    level_progress: result.level_progress,
    streak_freezes: result.streak_freezes,
  });

  if (result.xp_awarded > 0) {
    showXPGain(result.xp_awarded, x, y);
  }

  maybeCelebrateLevelUp(result, prevLevel);

  // Streak-milestone celebration (7/30/100/365d…). `milestone_reached` existed
  // in the contract but was never surfaced — now it is.
  if (result.milestone_reached) {
    celebrateMilestone(result.milestone_reached);
  }

  if (result.plant_stage_changed || result.plant_stage > prevStage) {
    showNotification(
      get(t)('gamification.plantEvolved', { values: { stage: result.plant_stage_name } }),
      'level'
    );
  }

  if (result.streak_changed && result.current_streak > 0) {
    showNotification(
      get(t)('gamification.streakDays', { values: { days: result.current_streak } }),
      'success'
    );
  }
}

/**
 * Consume one stocked freeze to protect the global activity streak (#1828).
 * Returns true on success; surfaces its own error toast on failure — a 404
 * from a backend that predates the freeze instrument lands here too.
 */
export async function freezeStreak(): Promise<boolean> {
  if (get(freezeBusy)) return false;
  freezeBusy.set(true);
  try {
    const res = await api.gamification.freezeStreak();
    if (typeof res.streak_freezes === 'number' && Number.isFinite(res.streak_freezes)) {
      streakFreezes.set(Math.max(0, res.streak_freezes));
    }
    if (res.ok === false) {
      showNotification(res.message || get(t)('gamification.freezeError'), 'error');
      return false;
    }
    showNotification(res.message || get(t)('gamification.freezeUsed'), 'success');
    return true;
  } catch (e) {
    logger.error('[gamification] freezeStreak failed:', e);
    showNotification(get(t)('gamification.freezeError'), 'error');
    return false;
  } finally {
    freezeBusy.set(false);
  }
}
