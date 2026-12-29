import { writable, get, derived } from 'svelte/store';
import { t } from 'svelte-i18n';
import { api } from '$lib/api';
import { getToken } from '$lib/stores/session';
import { logger } from '$lib/utils/logger';
import {
  loadUserSettings,
  patchUserSettings,
  userSettingsRemoteSynced,
} from '$lib/utils/userSettings';
import { showNotification } from './gamification';

export type Phase = 'work' | 'break' | 'longBreak';

export const LONG_MINS = 15;

export const workMins = writable(25);
export const breakMins = writable(5);
export const phase = writable<Phase>('work');
export const running = writable(false);
export const secondsLeft = writable(25 * 60);
export const pomodorosDone = writable(0);
let pomodoroPrefsReady = false;

// Transient per-session work-length override (e.g. focus mode launched with
// a one-off duration). NEVER persisted — it sits outside the
// workMins/breakMins subscribe-persist path, so callers get a temporary
// session length without clobbering the user's pomodoro prefs (#1890).
const sessionWorkMinutes = writable<number | null>(null);

export function setSessionWorkMinutes(mins: number | null) {
  sessionWorkMinutes.set(mins);
}

// Derived purely for total seconds based on current phase and presets
export const totalSec = derived(
  [phase, workMins, breakMins, sessionWorkMinutes],
  ([$phase, $workMins, $breakMins, $sessionWorkMinutes]) => {
    if ($phase === 'work') return ($sessionWorkMinutes ?? $workMins) * 60;
    if ($phase === 'break') return $breakMins * 60;
    return LONG_MINS * 60;
  }
);

let persistTimeout: ReturnType<typeof setTimeout> | null = null;

function debouncedPersist() {
  if (persistTimeout) clearTimeout(persistTimeout);
  // intentional: module-level store debounce — lives for the app session,
  // not bound to any component (#1003)
  persistTimeout = setTimeout(() => {
    if (pomodoroPrefsReady) persistPomodoroPrefs();
  }, 500);
}

workMins.subscribe(val => {
  // A live session override keeps its own countdown — editing the pref
  // mid-session must not resize a paused one-off session (#1890).
  if (!get(running) && get(phase) === 'work' && get(sessionWorkMinutes) === null) {
    secondsLeft.set(val * 60);
  }
  debouncedPersist();
});
breakMins.subscribe(val => {
  if (!get(running) && get(phase) === 'break') secondsLeft.set(val * 60);
  debouncedPersist();
});

function clampInt(value: unknown, min: number, max: number, fallback: number): number {
  const n = Number(value);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(min, Math.min(max, Math.round(n)));
}

let remoteMirrorSubscription: (() => void) | null = null;

function writePomodoroMirror() {
  // Read the blob at write time rather than capturing the store values: when
  // this fires after remote hydration, the blob has already been reconciled
  // and is the authoritative render cache (#1764).
  const saved = loadUserSettings().pomodoro;
  const prefs = {
    workMins: clampInt(saved?.workMins ?? get(workMins), 1, 180, 25),
    breakMins: clampInt(saved?.breakMins ?? get(breakMins), 1, 120, 5),
  };
  api.userSettings.set('pomodoro', prefs).catch((e: unknown) => {
    logger.warn('[pomodoro] remote prefs mirror failed:', e);
  });
}

function queuePomodoroMirror() {
  if (!getToken()) return;
  if (get(userSettingsRemoteSynced)) {
    writePomodoroMirror();
    return;
  }
  // Never write before the ui-preferences blob has been read and merged —
  // a stale boot cache would otherwise clobber the durable remote state.
  // When sync completes (including a later reconcile), flush once using the
  // post-merge blob.
  if (remoteMirrorSubscription) return;
  remoteMirrorSubscription = userSettingsRemoteSynced.subscribe((synced) => {
    if (!synced) return;
    remoteMirrorSubscription?.();
    remoteMirrorSubscription = null;
    if (getToken()) writePomodoroMirror();
  });
}

function persistPomodoroPrefs() {
  const prefs = {
    workMins: get(workMins),
    breakMins: get(breakMins),
  };
  patchUserSettings({ pomodoro: prefs });
  // Best-effort mirror under its own user-settings key so backend readers
  // (e.g. the ritual shortlist capacity check, #1819) can resolve the
  // configured durations without parsing the whole UI blob. Silent — the
  // local blob stays the render cache and never blocks on this write. Skip
  // while unauthenticated: a 401 here would trip the global expired-session
  // handling during first-run setup, before the wizard's auto-login exists.
  queuePomodoroMirror();
}

export function initPomodoroSettings() {
  const saved = loadUserSettings().pomodoro;
  if (saved) {
    const w = clampInt(saved.workMins, 1, 180, 25);
    const b = clampInt(saved.breakMins, 1, 120, 5);
    workMins.set(w);
    breakMins.set(b);
    if (!get(running)) {
      const currentPhase = get(phase);
      if (currentPhase === 'work') secondsLeft.set(w * 60);
      if (currentPhase === 'break') secondsLeft.set(b * 60);
    }
  }
  pomodoroPrefsReady = true;
}

let timerInterval: ReturnType<typeof setInterval> | null = null;
let audioContext: AudioContext | null = null;

function getAudioContext(): AudioContext | null {
  if (typeof window === 'undefined') return null;
  try {
    const Ctor =
      window.AudioContext ||
      (window as Window & { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctor) return null;
    audioContext ??= new Ctor();
    return audioContext;
  } catch {
    return null;
  }
}

export function initAudio() {
  const ctx = getAudioContext();
  if (ctx?.state === 'suspended') {
    ctx.resume().catch(() => {
      // Audio unlock is best-effort; the visual transition still completes.
    });
  }
}

function playBeep() {
  const ctx = getAudioContext();
  if (!ctx) return;
  try {
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();

    osc.type = 'sine';
    osc.frequency.setValueAtTime(600, ctx.currentTime);
    osc.frequency.exponentialRampToValueAtTime(300, ctx.currentTime + 0.3);

    gain.gain.setValueAtTime(0.1, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.4);

    osc.connect(gain);
    gain.connect(ctx.destination);

    osc.start();
    osc.stop(ctx.currentTime + 0.5);
  } catch {
    // AudioContext may be suspended — silent fail
  }
}

function showSystemNotification(title: string, body: string) {
  if (typeof window === 'undefined' || !('Notification' in window)) return;
  if (Notification.permission === 'granted') {
    try {
      new Notification(title, {
        body,
        icon: '/favicon.png',
        badge: '/favicon.png',
        tag: 'pomodoro',
      });
    } catch {
      // Notification API may not be available — silent fail
    }
  }
}

export async function requestNotificationPermission() {
  if (typeof window === 'undefined' || !('Notification' in window)) return;
  if (Notification.permission === 'default') {
    try {
      await Notification.requestPermission();
    } catch {
      // Silent fail
    }
  }
}

// Wall-clock end of the current phase (ms epoch). `secondsLeft` is derived
// from `endsAt - Date.now()` on every tick instead of decrementing per tick,
// so timer-throttled hidden tabs can't stall the countdown — the remaining
// time always reflects real elapsed time (#1306).
let endsAt = 0;

function tick() {
  const remaining = Math.max(0, Math.ceil((endsAt - Date.now()) / 1000));
  if (remaining <= 0) {
    advance(true);
    playBeep();
    return;
  }
  secondsLeft.set(remaining);
}

function handleVisibilityResync() {
  // Browsers throttle background `setInterval` to ~1/min; re-derive the
  // remaining time (and advance overdue phases) as soon as the tab is
  // visible again.
  if (document.visibilityState === 'visible') tick();
}

function newPomodoroId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `pom-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function awardPomodoroXp(durationMinutes: number) {
  api.gamification
    .pomodoro({ duration_minutes: durationMinutes, pomodoro_id: newPomodoroId() })
    .catch((e: unknown) => {
      logger.warn('[pomodoro] No se pudo registrar el XP de la sesión:', e);
    });
}

export function advance(natural = false) {
  stopTimer();
  const currentPhase = get(phase);

  if (currentPhase === 'work') {
    if (natural) {
      awardPomodoroXp(get(sessionWorkMinutes) ?? get(workMins));
    }
    // One-off session lengths die with the work phase they applied to.
    sessionWorkMinutes.set(null);
    const done = get(pomodorosDone) + 1;
    pomodorosDone.set(done);
    phase.set(done % 4 === 0 ? 'longBreak' : 'break');
    showNotification(get(t)('pomodoro.workDone'), 'success');
    showSystemNotification(get(t)('pomodoro.workDoneTitle'), get(t)('pomodoro.workDoneBody'));
  } else {
    phase.set('work');
    showNotification(get(t)('pomodoro.breakDone'), 'info');
    showSystemNotification(get(t)('pomodoro.breakDoneTitle'), get(t)('pomodoro.breakDoneBody'));
  }

  secondsLeft.set(get(totalSec));
  startTimer();
}

export function startTimer() {
  if (get(running)) return;
  initAudio();
  requestNotificationPermission();
  running.set(true);
  endsAt = Date.now() + get(secondsLeft) * 1000;
  // intentional: the pomodoro must keep ticking across page navigations —
  // cleared by stopTimer()/resetTimer(), not by component teardown (#1003)
  timerInterval = setInterval(tick, 1000);
  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', handleVisibilityResync);
  }
}

export function stopTimer() {
  if (timerInterval) {
    clearInterval(timerInterval);
    timerInterval = null;
  }
  if (typeof document !== 'undefined') {
    document.removeEventListener('visibilitychange', handleVisibilityResync);
  }
  // Freeze the remaining time at the exact pause instant — the last tick
  // may be up to a second stale.
  if (endsAt > 0 && get(running)) {
    secondsLeft.set(Math.max(0, Math.ceil((endsAt - Date.now()) / 1000)));
  }
  endsAt = 0;
  running.set(false);
}

export function toggleTimer() {
  if (get(running)) {
    stopTimer();
  } else {
    startTimer();
  }
}

export function resetTimer() {
  stopTimer();
  sessionWorkMinutes.set(null);
  phase.set('work');
  pomodorosDone.set(0);
  secondsLeft.set(get(workMins) * 60);
}

export function skipTimer() {
  advance();
}
