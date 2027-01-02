import { writable, get } from 'svelte/store';
import { t } from 'svelte-i18n';
import { logger } from '$lib/utils/logger';
import { api, type FocusEventType, type FocusSessionStatus } from '$lib/api';
import { SESSION_RESET_EVENT } from './session';
import {
  phase, running, secondsLeft, pomodorosDone, totalSec,
  workMins, startTimer, stopTimer, resetTimer, setSessionWorkMinutes,
} from './pomodoro';
import { timerEngineActive } from './timers';
import { showNotification, showXPGain, pingActivity } from './gamification';
import { uiSidebarOpen } from './ui';
import {
  DEFAULT_FOCUS_ALLOWED_ROUTES,
  isFocusRouteAllowed,
} from '$lib/utils/focus';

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
  /** Learning Paths study link (#2719) — concept the session earns evidence
   * for; `null` on unlinked sessions. */
  conceptId: number | null;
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

/** How a live focus session presents itself (#2757):
 *  - `immersive`: the classic fullscreen takeover (overlay + zen sidebar +
 *    nav guard + notification queueing + distraction tracking).
 *  - `widget`: a floating bottom card — the app stays fully usable. Used by
 *    Learning Paths study sessions, which must not lock the UI the user is
 *    studying in. Session sync, the pomodoro link and concept_id evidence
 *    behave identically in both modes. */
export type FocusSessionMode = 'immersive' | 'widget';

export const isActive = writable(false);
export const sessionMode = writable<FocusSessionMode>('immersive');
export const config = writable<FocusModeConfig>(DEFAULT_CONFIG);
export const queuedNotifications = writable<QueuedNotification[]>([]);
export const focusSession = writable<FocusSession>({
  startTime: null,
  duration: DEFAULT_CONFIG.duration,
  noteId: null,
  conceptId: null,
  xpEarned: 0,
});

// ── Focus Mode v2 (#1912) — session sync + distraction state ──────────────────

/** Client-generated idempotency key for the live session (#1912). Stable for
 * the whole session lifetime, persisted so a retried POST or an in-flight
 * reload can't mint duplicate server sessions. */
export const sessionClientId = writable<string | null>(null);
/** Distraction events counted this session (authoritative value is adopted
 * from the backend's event ack when it returns `distraction_count`). */
export const distractionCount = writable(0);
/** Explicit-abandon flow (#1912): Esc/navigation never exits silently. */
export const abandonConfirmOpen = writable(false);
/** Route the navigation guard cancelled and parked while the abandon
 * confirmation is up — resumed after a confirmed abandon. */
export const pendingAbandonTarget = writable<string | null>(null);
/** Routes reachable mid-session without tripping the guard. The path where
 * the session started is always implicitly allowed. */
export const allowedRoutes = writable<string[]>([...DEFAULT_FOCUS_ALLOWED_ROUTES]);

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

let fallbackIdCounter = 0;

function secureRandomHex(byteLength = 8): string {
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
    const bytes = new Uint8Array(byteLength);
    crypto.getRandomValues(bytes);
    return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
  }
  fallbackIdCounter += 1;
  return `${Date.now().toString(36)}${fallbackIdCounter.toString(36)}`;
}

export function queueNotificationIfActive(
  message: string,
  type: QueuedNotification['type'] = 'info',
  href?: string
) {
  // Widget-mode sessions don't capture the UI — toasts render normally.
  if (!get(isActive) || get(sessionMode) === 'widget') {
    showNotification(message, type, href);
    return;
  }
  if (isNotificationAllowed(message, type)) {
    showNotification(message, type, href);
    return;
  }
  const id = `fq-${Date.now()}-${secureRandomHex()}`;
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

export function startFocusMode(
  noteId?: string,
  durationMins?: number,
  conceptId?: number,
  mode: FocusSessionMode = 'immersive'
) {
  // The pomodoro prefs are the single source of truth for the default
  // session length; durationMins is a one-off override (e.g. the ritual's
  // launch step lets the user pick the first pomodoro length).
  const dur = clampInt(durationMins ?? get(workMins), 5, 180, get(workMins));
  const isTimerRunning = get(running);
  const isWorkPhase = get(phase) === 'work';
  const totalSeconds = get(totalSec);
  const currentSecLeft = get(secondsLeft);
  const hasProgress = isWorkPhase && currentSecLeft > 0 && currentSecLeft < totalSeconds;
  // Finished pomodoros are session progress too: a work phase paused at full
  // length with pomodorosDone > 0 is mid-cycle — resetting it would zero the
  // count and throw away real progress (#2484).
  const hasFinishedPomodoros = get(pomodorosDone) > 0;
  const isSessionActive =
    isTimerRunning || hasProgress || hasFinishedPomodoros || !isWorkPhase;
  // The /timers engine is an independent clock: a running countdown, an
  // accumulating stopwatch or a snoozed/ringing alarm already owns the user's
  // time. Entering focus must adopt it — never resetTimer() and never mint a
  // competing pomodoro over it (#2484).
  const engineActive = get(timerEngineActive);

  if (!isSessionActive && !engineActive) {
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
  } else if (!isTimerRunning && !engineActive) {
    startTimer();
  }

  // Zen mode (sidebar collapse) belongs to the immersive takeover — a widget
  // session leaves the app chrome alone (#2757).
  if (mode === 'immersive') activateZenMode();

  // Re-entering focus mid-session (e.g. re-launch from the status bar) keeps
  // the running session's identity — a second POST /focus/sessions would mint
  // a duplicate server row for the same pomodoro (#1912).
  const alreadyActive = get(isActive);
  sessionStartPath =
    typeof window !== 'undefined' ? window.location.pathname : sessionStartPath;
  // A resumed mid-session record wins over the caller's link: the server row
  // it maps to already carries that concept_id — a different one would be
  // silently dropped by the client_session_id dedup anyway (#2719).
  const linkedConceptId = alreadyActive
    ? get(focusSession).conceptId
    : (loadActiveSessionRecord()?.conceptId ?? conceptId ?? null);
  if (!alreadyActive) {
    distractionCount.set(0);
    resetDistractionState();
    beginSessionSync(noteId ?? null, dur, linkedConceptId);
  }
  focusSession.set({
    startTime: alreadyActive ? (get(focusSession).startTime ?? Date.now()) : Date.now(),
    duration: dur,
    noteId: noteId ?? null,
    // A re-entered session keeps its original link — the server row was
    // minted at first start and `beginSessionSync` does not re-run.
    conceptId: linkedConceptId,
    xpEarned: alreadyActive ? get(focusSession).xpEarned : 0,
  });
  queuedNotifications.set([]);
  sessionMode.set(mode);
  isActive.set(true);
  logger.info(
    `[focusMode] Started focus session (${dur} min)${noteId ? ` for note ${noteId}` : ''}${linkedConceptId != null ? ` linked to concept ${linkedConceptId}` : ''}${isSessionActive || engineActive ? ' (preserving timer state)' : ''}`
  );
}

export function stopFocusMode(options?: { stopTimer?: boolean; status?: FocusSessionStatus }) {
  if (!get(isActive)) return;
  const status = options?.status ?? 'abandoned';
  const session = get(focusSession);
  const wasRunning = get(running);
  if (options?.stopTimer) {
    stopTimer();
  }
  let xpEarned = 0;
  const elapsedSeconds = session.startTime !== null
    ? Math.max(0, Math.round((Date.now() - session.startTime) / 1000))
    : 0;
  if (status === 'completed' && session.startTime !== null) {
    const elapsedMin = Math.max(1, Math.round((Date.now() - session.startTime) / 60000));
    xpEarned = Math.min(elapsedMin, session.duration);
    if (wasRunning && xpEarned < 5) xpEarned = 5;
  }
  // Enqueue the finish call BEFORE clearing the session identity so the job
  // resolves the right path id even after the module state resets (#1912).
  endSessionSync(status, elapsedSeconds);
  pingActivity().catch((e) => logger.error('[focusMode] pingActivity failed:', e));
  if (xpEarned > 0) {
    showXPGain(xpEarned);
  }
  focusSession.update((s) => ({ ...s, xpEarned }));
  deactivateZenMode();
  deliverQueuedNotifications();
  isActive.set(false);
  sessionMode.set('immersive');
  abandonConfirmOpen.set(false);
  pendingAbandonTarget.set(null);
  resetDistractionState();
  distractionCount.set(0);
  logger.info(`[focusMode] Stopped focus session (${status}). XP earned: ${xpEarned}`);
}

// ── Focus Mode v2 (#1912) — backend session sync ──────────────────────────────
//
// Lifecycle: POST /focus/sessions on start (client_session_id is the
// idempotency key), POST …/events per distraction, POST …/finish on stop.
// All calls run through a serialized chain so events never overtake the
// start POST, and every job fails soft — focus mode must keep working fully
// offline and never break the pomodoro flow it wraps.

const ACTIVE_SESSION_KEY = 'joidy-focus-session-v2';

interface ActiveSessionRecord {
  clientSessionId: string;
  startedAt: number;
  noteId: string | null;
  conceptId: number | null;
  plannedMinutes: number;
}

/** Per-session sync context. `serverId` is populated by the serialized start
 * POST inside syncChain — later jobs (events/finish) read it at run time, so
 * they always see the id the backend assigned. The backend's
 * /focus/sessions/{session_id}/* routes take an int; when start hasn't
 * succeeded there is no server session to attach events to, so jobs skip. */
interface SessionSyncContext {
  clientId: string;
  serverId: number | null;
}

let sessionCtx: SessionSyncContext | null = null;
let syncChain: Promise<unknown> = Promise.resolve();
let sessionStartPath: string | null = null;

function newClientSessionId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `focus-${Date.now()}-${secureRandomHex(12)}`;
}

function saveActiveSessionRecord(record: ActiveSessionRecord) {
  if (typeof localStorage === 'undefined') return;
  try {
    localStorage.setItem(ACTIVE_SESSION_KEY, JSON.stringify(record));
  } catch {
    // storage failures are non-fatal
  }
}

function loadActiveSessionRecord(): ActiveSessionRecord | null {
  if (typeof localStorage === 'undefined') return null;
  try {
    const raw = localStorage.getItem(ACTIVE_SESSION_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<ActiveSessionRecord>;
    if (typeof parsed.clientSessionId !== 'string' || !parsed.clientSessionId) return null;
    // Stale records (older than 12h) are abandoned sessions, not resumes.
    if (typeof parsed.startedAt === 'number' && Date.now() - parsed.startedAt > 12 * 3600_000) {
      return null;
    }
    return {
      clientSessionId: parsed.clientSessionId,
      startedAt: typeof parsed.startedAt === 'number' ? parsed.startedAt : Date.now(),
      noteId: typeof parsed.noteId === 'string' ? parsed.noteId : null,
      conceptId: typeof parsed.conceptId === 'number' ? parsed.conceptId : null,
      plannedMinutes: typeof parsed.plannedMinutes === 'number' ? parsed.plannedMinutes : 0,
    };
  } catch {
    return null;
  }
}

function clearActiveSessionRecord() {
  if (typeof localStorage === 'undefined') return;
  try {
    localStorage.removeItem(ACTIVE_SESSION_KEY);
  } catch {
    // ignore
  }
}

function enqueueSync(job: () => Promise<unknown>) {
  syncChain = syncChain.then(job).catch((e: unknown) => {
    logger.warn('[focusMode] session sync failed (offline-safe):', e);
  });
}

function beginSessionSync(noteId: string | null, plannedMinutes: number, conceptId: number | null) {
  // Reuse a persisted id when the previous session never finished cleanly —
  // the backend dedupes on client_session_id, so a retry can't duplicate (#1912).
  // `conceptId` arrives already resolved by the caller (prior record wins).
  const prior = loadActiveSessionRecord();
  const clientId = prior?.clientSessionId ?? newClientSessionId();
  const ctx: SessionSyncContext = { clientId, serverId: null };
  sessionCtx = ctx;
  sessionClientId.set(clientId);
  saveActiveSessionRecord({
    clientSessionId: clientId,
    startedAt: Date.now(),
    noteId,
    conceptId,
    plannedMinutes,
  });
  // SessionStart.note_id is `int | None` server-side — only a numeric id
  // survives coercion.
  const noteIdNum = noteId != null ? Number(noteId) : NaN;
  enqueueSync(async () => {
    const res = await api.focus.startSession({
      client_session_id: clientId,
      note_id: Number.isFinite(noteIdNum) ? noteIdNum : null,
      concept_id: conceptId,
      planned_minutes: plannedMinutes,
    });
    if (ctx === sessionCtx) {
      ctx.serverId = typeof res?.id === 'number' && Number.isFinite(res.id) ? res.id : null;
    }
  });
}

function endSessionSync(status: FocusSessionStatus, elapsedSeconds: number) {
  const pomodoros = get(pomodorosDone);
  // Capture the context NOW — sessionCtx is cleared synchronously below,
  // before the enqueued job ever runs. The job reads ctx.serverId at run
  // time, after the serialized start POST has had its chance to populate it.
  const ctx = sessionCtx;
  enqueueSync(async () => {
    const id = ctx?.serverId;
    if (id == null) return;
    const res = await api.focus.finishSession(id, {
      status,
      elapsed_seconds: elapsedSeconds,
      pomodoros_done: pomodoros,
    });
    // The finish response carries the server-side clean-session XP bonus:
    // { xp_awarded, xp_events, message } merged onto the session payload.
    const awarded = res?.xp_awarded;
    if (typeof awarded === 'number' && awarded > 0) {
      focusSession.update((s) => ({ ...s, xpEarned: Math.max(s.xpEarned, awarded) }));
    }
  });
  sessionCtx = null;
  sessionClientId.set(null);
  sessionStartPath = null;
  clearActiveSessionRecord();
}

// ── Distraction events (#1912) ────────────────────────────────────────────────
// Dedup rules: a single "away episode" (window blur and/or tab hide until
// focus/visible) produces at most one `blur` and one `idle` event; `return`
// closes the episode and is sent but never counted locally. The same event
// type inside a 2s window (e.g. a nav click spammed twice) collapses.

const DISTRACTION_TYPES: ReadonlySet<FocusEventType> = new Set(['blur', 'nav', 'idle']);
const EVENT_DEDUP_MS = 2000;
const IDLE_THRESHOLD_MS = 5 * 60 * 1000;

let awaySince: number | null = null;
let idleTimer: ReturnType<typeof setTimeout> | null = null;
let idleSentForEpisode = false;
const lastEventAt: Partial<Record<FocusEventType, number>> = {};

function resetDistractionState() {
  awaySince = null;
  idleSentForEpisode = false;
  if (idleTimer) {
    clearTimeout(idleTimer);
    idleTimer = null;
  }
  for (const k of Object.keys(lastEventAt) as FocusEventType[]) {
    delete lastEventAt[k];
  }
}

export function recordDistraction(type: FocusEventType, metadata?: Record<string, unknown>) {
  // Widget-mode sessions mint no distraction events (#2757).
  if (!get(isActive) || get(sessionMode) !== 'immersive') return;
  const now = Date.now();
  if (now - (lastEventAt[type] ?? -Infinity) < EVENT_DEDUP_MS) return;
  lastEventAt[type] = now;
  if (DISTRACTION_TYPES.has(type)) {
    distractionCount.update((c) => c + 1);
  }
  const ctx = sessionCtx;
  enqueueSync(async () => {
    const id = ctx?.serverId;
    if (id == null) return;
    const res = await api.focus.sendEvent(id, {
      type,
      occurred_at: new Date().toISOString(),
      metadata,
    });
    // Adopt the server's authoritative count when it reports one.
    if (typeof res?.distraction_count === 'number') {
      distractionCount.set(res.distraction_count);
    }
  });
}

/** OS-level nag for a blur episode — fires while the user is away from the
 * window, where in-app toasts can't reach. Permission is requested by the
 * pomodoro flow; silent no-op when unavailable/denied (#1912). */
function sendFocusNag() {
  if (typeof window === 'undefined' || !('Notification' in window)) return;
  if (Notification.permission !== 'granted') return;
  try {
    new Notification(get(t)('focus.nagTitle'), {
      body: get(t)('focus.nagBody'),
      icon: '/favicon.png',
      badge: '/favicon.png',
      tag: 'focus-nag',
    });
  } catch {
    // Notification API unavailable — silent fail
  }
}

function handleAway() {
  // Distraction episodes belong to immersive lockdown — a widget-mode study
  // session expects the user to keep working across apps (#2757).
  if (!get(isActive) || get(sessionMode) !== 'immersive' || awaySince !== null) return;
  awaySince = Date.now();
  recordDistraction('blur');
  sendFocusNag();
  idleTimer = setTimeout(() => {
    if (awaySince !== null && !idleSentForEpisode) {
      idleSentForEpisode = true;
      recordDistraction('idle', { away_ms: Date.now() - awaySince });
    }
  }, IDLE_THRESHOLD_MS);
}

function handleReturn() {
  if (awaySince === null) return;
  const awayMs = Date.now() - awaySince;
  awaySince = null;
  if (idleTimer) {
    clearTimeout(idleTimer);
    idleTimer = null;
  }
  recordDistraction('return', { away_ms: awayMs });
}

/**
 * Wire window blur/focus + tab visibility to the distraction counter.
 * Called once from the app shell's onMount; returns the cleanup.
 */
export function initFocusDistractionTracking(): () => void {
  if (typeof window === 'undefined' || typeof document === 'undefined') {
    return () => {};
  }
  const onVisibility = () => {
    if (document.visibilityState === 'hidden') handleAway();
    else handleReturn();
  };
  window.addEventListener('blur', handleAway);
  window.addEventListener('focus', handleReturn);
  document.addEventListener('visibilitychange', onVisibility);
  return () => {
    window.removeEventListener('blur', handleAway);
    window.removeEventListener('focus', handleReturn);
    document.removeEventListener('visibilitychange', onVisibility);
  };
}

// ── Route allowlist + explicit abandon flow (#1912) ───────────────────────────

export function setFocusAllowedRoutes(routes: string[]) {
  allowedRoutes.set([...routes]);
}

/** Guard predicate used by the layout's beforeNavigate hook. */
export function isFocusRouteAllowedNow(pathname: string): boolean {
  return isFocusRouteAllowed(pathname, get(allowedRoutes), sessionStartPath);
}

/** Open the abandon confirmation (Esc, exit button, or the nav guard). */
export function requestAbandon(target?: string | null) {
  if (!get(isActive)) return;
  if (target !== undefined) pendingAbandonTarget.set(target);
  abandonConfirmOpen.set(true);
}

export function cancelAbandon() {
  abandonConfirmOpen.set(false);
  pendingAbandonTarget.set(null);
}

/**
 * Confirmed abandon: finishes the session as `abandoned` and returns the
 * parked navigation target (if the guard triggered it) so the caller can
 * resume that navigation.
 */
export function confirmAbandon(): string | null {
  const target = get(pendingAbandonTarget);
  abandonConfirmOpen.set(false);
  pendingAbandonTarget.set(null);
  stopFocusMode({ status: 'abandoned' });
  return target;
}

// ── Session reset (#2284) ────────────────────────────────────────────────────

/**
 * Drop every per-user piece of focus-session state on logout/session reset:
 * the persisted record (ACTIVE_SESSION_KEY is also in USER_DATA_KEYS), the
 * sync context — so a queued sync job can never attach events/finish to the
 * previous account's server session — and the live UI state, so the next
 * user can't inherit an in-flight focus session. Unlike stopFocusMode() this
 * enqueues no finish call: with credentials gone it would only 401.
 */
function resetFocusSessionState() {
  sessionCtx = null;
  sessionClientId.set(null);
  sessionStartPath = null;
  clearActiveSessionRecord();
  resetDistractionState();
  isActive.set(false);
  sessionMode.set('immersive');
  focusSession.set({
    startTime: null,
    duration: get(config).duration,
    noteId: null,
    conceptId: null,
    xpEarned: 0,
  });
  queuedNotifications.set([]);
  abandonConfirmOpen.set(false);
  pendingAbandonTarget.set(null);
  distractionCount.set(0);
  deactivateZenMode();
}

if (typeof window !== 'undefined') {
  window.addEventListener(SESSION_RESET_EVENT, resetFocusSessionState);
}
