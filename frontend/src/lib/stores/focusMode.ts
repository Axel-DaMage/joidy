import { writable, get } from 'svelte/store';
import { logger } from '$lib/utils/logger';
import {
  phase, running, secondsLeft, pomodorosDone, totalSec,
  workMins, startTimer, stopTimer, resetTimer, setSessionWorkMinutes,
} from './pomodoro';
import { showNotification, showXPGain, pingActivity } from './gamification';
import { uiSidebarOpen } from './ui';

export interface FocusModeConfig {
  duration: number;
  breakDuration: number;
  cyclesBeforeLongBreak: number;
  allowedNotifications: string[];
}

export interface FocusSession {
  startTime: number | null;
  duration: number;
  noteId: string | null;
  xpEarned: number;
}

export interface QueuedNotification {
  id: string;
  message: string;
  type: 'info' | 'success' | 'level' | 'error';
  /** Click-through target preserved across focus-mode queueing (#1900). */
  href?: string;
  queuedAt: number;
}

const DEFAULT_CONFIG: FocusModeConfig = {
  duration: 25,
  breakDuration: 5,
  cyclesBeforeLongBreak: 4,
  allowedNotifications: [],
};

const STORAGE_KEY = 'joidy-focus-mode-config';

export const isActive = writable(false);
export const config = writable<FocusModeConfig>(DEFAULT_CONFIG);
export const queuedNotifications = writable<QueuedNotification[]>([]);
export const focusSession = writable<FocusSession>({
  startTime: null,
  duration: DEFAULT_CONFIG.duration,
  noteId: null,
  xpEarned: 0,
});

function clampInt(value: unknown, min: number, max: number, fallback: number): number {
  const n = Number(value);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(min, Math.min(max, Math.round(n)));
}

function loadConfig(): FocusModeConfig {
  if (typeof localStorage === 'undefined') return DEFAULT_CONFIG;
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULT_CONFIG;
    const parsed = JSON.parse(raw) as Partial<FocusModeConfig>;
    return {
      duration: clampInt(parsed.duration, 1, 180, DEFAULT_CONFIG.duration),
      breakDuration: clampInt(parsed.breakDuration, 1, 120, DEFAULT_CONFIG.breakDuration),
      cyclesBeforeLongBreak: clampInt(parsed.cyclesBeforeLongBreak, 1, 20, DEFAULT_CONFIG.cyclesBeforeLongBreak),
      allowedNotifications: Array.isArray(parsed.allowedNotifications)
        ? parsed.allowedNotifications.filter((n) => typeof n === 'string')
        : [],
    };
  } catch {
    return DEFAULT_CONFIG;
  }
}

function persistConfig() {
  if (typeof localStorage === 'undefined') return;
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(get(config)));
  } catch {
    // Ignore storage failures
  }
}

export function initFocusModeConfig() {
  config.set(loadConfig());
}

export function updateConfig(patch: Partial<FocusModeConfig>) {
  config.update((c) => {
    const next = { ...c, ...patch };
    if (patch.duration !== undefined) next.duration = clampInt(patch.duration, 1, 180, c.duration);
    if (patch.breakDuration !== undefined) next.breakDuration = clampInt(patch.breakDuration, 1, 120, c.breakDuration);
    if (patch.cyclesBeforeLongBreak !== undefined) {
      next.cyclesBeforeLongBreak = clampInt(patch.cyclesBeforeLongBreak, 1, 20, c.cyclesBeforeLongBreak);
    }
    return next;
  });
  persistConfig();
}

// NOTE: there is intentionally no `config.subscribe(() => persistConfig())`
// here — subscriptions fire synchronously on subscribe with DEFAULT_CONFIG,
// which would overwrite the saved config in localStorage before
// initFocusModeConfig() gets a chance to read it (#1305). updateConfig()
// already persists on every change.

function isNotificationAllowed(message: string, type: string): boolean {
  const cfg = get(config);
  if (cfg.allowedNotifications.length === 0) return false;
  return cfg.allowedNotifications.some(
    (allowed) =>
      allowed.toLowerCase() === type.toLowerCase() ||
      message.toLowerCase().includes(allowed.toLowerCase())
  );
}

export function queueNotificationIfActive(
  message: string,
  type: QueuedNotification['type'] = 'info',
  href?: string
) {
  if (!get(isActive)) {
    showNotification(message, type, href);
    return;
  }
  if (isNotificationAllowed(message, type)) {
    showNotification(message, type, href);
    return;
  }
  const id = `fq-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
  queuedNotifications.update((q) => [...q, { id, message, type, href, queuedAt: Date.now() }]);
}

function deliverQueuedNotifications() {
  const queued = get(queuedNotifications);
  if (queued.length === 0) return;
  logger.info(`[focusMode] Delivering ${queued.length} queued notification(s)`);
  for (const n of queued) {
    // intentional: fires on the notifications store, not component state —
    // delivery must complete even if the focus overlay unmounted (#1003)
    setTimeout(() => showNotification(n.message, n.type, n.href), 100);
  }
  queuedNotifications.set([]);
}

let savedSidebarState: boolean | null = null;

function activateZenMode() {
  savedSidebarState = get(uiSidebarOpen);
  uiSidebarOpen.set(false);
}

function deactivateZenMode() {
  if (savedSidebarState !== null) {
    uiSidebarOpen.set(savedSidebarState);
    savedSidebarState = null;
  }
}

export function startFocusMode(noteId?: string, durationMins?: number) {
  // The pomodoro prefs are the single source of truth for the default
  // session length; durationMins is a one-off override (e.g. the ritual's
  // launch step lets the user pick the first pomodoro length).
  const dur = clampInt(durationMins ?? get(workMins), 5, 180, get(workMins));
  const isTimerRunning = get(running);
  const isWorkPhase = get(phase) === 'work';
  const totalSeconds = get(totalSec);
  const currentSecLeft = get(secondsLeft);
  const hasProgress = isWorkPhase && currentSecLeft > 0 && currentSecLeft < totalSeconds;
  const isSessionActive = isTimerRunning || hasProgress || !isWorkPhase;

  if (!isSessionActive) {
    // Reset first: it clears phase/counters AND any stale session override.
    resetTimer();
    // A one-off length is a transient per-session override — never written
    // to workMins/breakMins, so the persisted pomodoro prefs survive focus
    // sessions (#1890). It must be applied after resetTimer() (which clears
    // overrides) and before startTimer() so totalSec/secondsLeft use it.
    setSessionWorkMinutes(durationMins !== undefined ? dur : null);
    phase.set('work');
    secondsLeft.set(dur * 60);
    pomodorosDone.set(0);
    startTimer();
  } else if (!isTimerRunning) {
    startTimer();
  }

  activateZenMode();
  focusSession.set({
    startTime: Date.now(),
    duration: dur,
    noteId: noteId ?? null,
    xpEarned: 0,
  });
  queuedNotifications.set([]);
  isActive.set(true);
  logger.info(
    `[focusMode] Started focus session (${dur} min)${noteId ? ` for note ${noteId}` : ''}${isSessionActive ? ' (preserving timer state)' : ''}`
  );
}

export function stopFocusMode(options?: { stopTimer?: boolean }) {
  if (!get(isActive)) return;
  const session = get(focusSession);
  const wasRunning = get(running);
  if (options?.stopTimer) {
    stopTimer();
  }
  let xpEarned = 0;
  if (session.startTime !== null) {
    const elapsedMin = Math.max(1, Math.round((Date.now() - session.startTime) / 60000));
    xpEarned = Math.min(elapsedMin, session.duration);
    if (wasRunning && xpEarned < 5) xpEarned = 5;
  }
  pingActivity().catch((e) => logger.error('[focusMode] pingActivity failed:', e));
  if (xpEarned > 0) {
    showXPGain(xpEarned);
  }
  focusSession.update((s) => ({ ...s, xpEarned }));
  deactivateZenMode();
  deliverQueuedNotifications();
  isActive.set(false);
  logger.info(`[focusMode] Stopped focus session. XP earned: ${xpEarned}`);
}
