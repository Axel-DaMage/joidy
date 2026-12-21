import { writable, derived } from 'svelte/store';
import { browser } from '$app/env';
import { SESSION_RESET_EVENT } from './session';

export interface Notification {
  id: string;
  message: string;
  type: 'info' | 'success' | 'level' | 'error';
  /** Optional link target rendered inside the toast (#1200 inbox shortcut). */
  href?: string;
}

/**
 * Persistent history entry (#1900). Every emitted notification also lands
 * here — newest first — so the header bell can reopen past events after the
 * 4s toast lifetime. Entries carry user content (note titles, conflict
 * names), so the key is registered in `USER_DATA_KEYS` (session.ts) and the
 * store is wiped on SESSION_RESET_EVENT alongside the toasts.
 */
export interface NotificationHistoryEntry {
  id: string;
  message: string;
  type: 'info' | 'success' | 'level' | 'error';
  href?: string;
  createdAt: number;
  read: boolean;
}

export const NOTIFICATION_HISTORY_KEY = 'joidy-notification-history';
// Hard bound on the persisted list — same flood-safety rationale as
// MAX_NOTIFICATIONS for the toast list (#1500).
const MAX_HISTORY_ENTRIES = 100;

// History ids must stay unique across page reloads: the old `hist-${counter}`
// scheme restarted the counter at 0 on every load, so new entries collided
// with persisted ones and `{#each ... (entry.id)}` crashed the notification
// panel with `each_key_duplicate`. (#1935)
let nextHistoryId = 0;
function generateHistoryId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `hist-${crypto.randomUUID()}`;
  }
  return `hist-${Date.now().toString(36)}-${++nextHistoryId}-${Math.random().toString(36).slice(2, 10)}`;
}

function loadHistory(): NotificationHistoryEntry[] {
  if (!browser) return [];
  try {
    const raw = localStorage.getItem(NOTIFICATION_HISTORY_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const entries = parsed.filter(
      (e): e is NotificationHistoryEntry =>
        typeof e === 'object' &&
        e !== null &&
        typeof (e as NotificationHistoryEntry).id === 'string' &&
        typeof (e as NotificationHistoryEntry).message === 'string' &&
        typeof (e as NotificationHistoryEntry).createdAt === 'number' &&
        typeof (e as NotificationHistoryEntry).read === 'boolean'
    );
    // Repair duplicate ids from older builds so the panel can render.
    const used = new Set(entries.map((e) => e.id));
    const seen = new Set<string>();
    return entries.map((e) => {
      if (!seen.has(e.id)) {
        seen.add(e.id);
        return e;
      }
      let id = generateHistoryId();
      while (used.has(id) || seen.has(id)) id = generateHistoryId();
      used.add(id);
      seen.add(id);
      return { ...e, id };
    });
  } catch {
    return [];
  }
}

export const notificationHistory = writable<NotificationHistoryEntry[]>(loadHistory());
export const unreadNotificationCount = derived(notificationHistory, (entries) =>
  entries.reduce((count, e) => count + (e.read ? 0 : 1), 0)
);

if (browser) {
  // Persist on every mutation (subscribe fires synchronously). Storage can
  // throw (private mode, quota) — degrade to in-memory history, never crash.
  notificationHistory.subscribe((entries) => {
    try {
      localStorage.setItem(NOTIFICATION_HISTORY_KEY, JSON.stringify(entries));
    } catch {
      /* best-effort persistence */
    }
  });
}

/**
 * Append an entry to the persistent history WITHOUT firing a toast — used by
 * the WS handler for message types that never toast (#1900).
 */
export function recordNotification(
  message: string,
  type: NotificationHistoryEntry['type'] = 'info',
  href?: string
): void {
  const entry: NotificationHistoryEntry = {
    id: generateHistoryId(),
    message,
    type,
    href,
    createdAt: Date.now(),
    read: false,
  };
  notificationHistory.update((h) => [entry, ...h].slice(0, MAX_HISTORY_ENTRIES));
}

export function markNotificationRead(id: string): void {
  notificationHistory.update((h) =>
    h.map((e) => (e.id === id && !e.read ? { ...e, read: true } : e))
  );
}

export function markAllNotificationsRead(): void {
  notificationHistory.update((h) => h.map((e) => (e.read ? e : { ...e, read: true })));
}

export function clearNotificationHistory(): void {
  notificationHistory.set([]);
}

export const notifications = writable<Notification[]>([]);

// Monotonic ids: `notif-${Date.now()}` collides when several WS messages land
// in the same millisecond → duplicate {#each} keys in Toast (#1500).
let nextNotificationId = 0;
// Hard bound on the toast list — safety net so no flood path (a missed
// coalescing case, a buggy emitter) can grow it without limit (#1500).
const MAX_NOTIFICATIONS = 6;

// Deduplication map to prevent identical toasts flooding during quick parallel requests
const activeNotifications = new Set<string>();
// Per-message dedup timers — a shared timer would let a newer notification
// cancel the cleanup of an older message, permanently muting it (#1305).
const dedupTimers = new Map<string, ReturnType<typeof setTimeout>>();
// Track auto-dismiss timers per notification id so they can be cancelled on
// manual dismiss or shutdown (prevents callbacks firing on a stale store and
// avoids accumulating timers across rapid navigation, #413).
const dismissTimers = new Map<string, ReturnType<typeof setTimeout>>();

export function showNotification(
  message: string,
  type: 'info' | 'success' | 'level' | 'error' = 'info',
  href?: string
): void {
  // If this exact notification is already active, ignore it
  if (activeNotifications.has(message)) {
    return;
  }

  activeNotifications.add(message);
  // Allow duplicate alerts only after 3 seconds. Each message owns its timer
  // so firing message B cannot leak message A's dedup entry (#1305).
  // intentional: store-level self-dismissing one-shot; module lifetime,
  // bulk-cleared by clearAllNotificationTimers() (#1003)
  dedupTimers.set(
    message,
    setTimeout(() => {
      activeNotifications.delete(message);
      dedupTimers.delete(message);
    }, 3000)
  );

  // Single choke point (#1900): every toast that survives dedup also lands
  // in the persistent history — deduped repeats are intentionally skipped so
  // a flood cannot spam the archive either.
  recordNotification(message, type, href);

  const id = `notif-${++nextNotificationId}`;
  notifications.update(ns => [...ns, { id, message, type, href }].slice(-MAX_NOTIFICATIONS));
  // intentional: auto-dismiss one-shot on a module store; tracked in
  // dismissTimers and bulk-cleared by clearAllNotificationTimers() (#1003)
  const timer = setTimeout(() => {
    notifications.update(ns => ns.filter(n => n.id !== id));
    dismissTimers.delete(id);
  }, 4000);
  dismissTimers.set(id, timer);
}

export function dismissNotification(id: string): void {
  const timer = dismissTimers.get(id);
  if (timer) {
    clearTimeout(timer);
    dismissTimers.delete(id);
  }
  notifications.update(ns => ns.filter(n => n.id !== id));
}

/** Cancel all pending notification timers (e.g. on teardown/logout). */
export function clearAllNotificationTimers(): void {
  for (const timer of dedupTimers.values()) clearTimeout(timer);
  dedupTimers.clear();
  // Clearing the timers also drops the only cleanup path for these entries.
  activeNotifications.clear();
  for (const timer of dismissTimers.values()) clearTimeout(timer);
  dismissTimers.clear();
}

// Drop pending toasts + history on session reset (logout / 401) — messages
// can embed user content (note titles, conflict names) that must not leak to
// the next user on the same browser profile (#1325, #1900).
if (browser) {
  window.addEventListener(SESSION_RESET_EVENT, () => {
    clearAllNotificationTimers();
    notifications.set([]);
    notificationHistory.set([]);
    // The subscribe above just re-persisted `[]` — remove the key entirely
    // so nothing survives the reset.
    try {
      localStorage.removeItem(NOTIFICATION_HISTORY_KEY);
    } catch {
      /* best-effort cleanup */
    }
  });
}
