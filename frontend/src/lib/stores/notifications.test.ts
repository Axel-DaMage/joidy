import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { get } from 'svelte/store';

// Mock $app/env so `browser` is true and the SESSION_RESET listener registers.
vi.mock('$app/env', () => ({ browser: true, dev: false }));
// session.ts pulls in api/auth deps unrelated to this store.
vi.mock('./session', () => ({ SESSION_RESET_EVENT: 'joidy:session-reset' }));

import {
  notifications,
  notificationHistory,
  unreadNotificationCount,
  showNotification,
  recordNotification,
  markNotificationRead,
  markAllNotificationsRead,
  clearNotificationHistory,
  clearAllNotificationTimers,
  NOTIFICATION_HISTORY_KEY,
} from './notifications';

describe('notifications store', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    notifications.set([]);
    notificationHistory.set([]);
  });

  afterEach(() => {
    clearAllNotificationTimers();
    notifications.set([]);
    notificationHistory.set([]);
    localStorage.removeItem(NOTIFICATION_HISTORY_KEY);
    vi.useRealTimers();
  });

  it('assigns unique ids to notifications emitted in the same millisecond (#1500)', () => {
    // Fake timers pin Date.now() — the old `notif-${Date.now()}` ids collided
    // here, producing duplicate {#each} keys in Toast during WS bursts.
    for (let i = 0; i < 5; i++) showNotification(`msg-${i}`, 'info');
    const ids = get(notifications).map((n) => n.id);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it('caps the visible toast list at 6, keeping the newest (#1500)', () => {
    for (let i = 0; i < 10; i++) showNotification(`msg-${i}`, 'info');
    const list = get(notifications);
    expect(list).toHaveLength(6);
    expect(list.map((n) => n.message)).toEqual([
      'msg-4',
      'msg-5',
      'msg-6',
      'msg-7',
      'msg-8',
      'msg-9',
    ]);
  });

  it('still deduplicates an identical active message', () => {
    showNotification('same', 'info');
    showNotification('same', 'info');
    expect(get(notifications)).toHaveLength(1);
  });

  it('auto-dismisses after 4s', () => {
    showNotification('bye', 'info');
    vi.advanceTimersByTime(4000);
    expect(get(notifications)).toHaveLength(0);
  });
});

describe('notification history (#1900)', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    notifications.set([]);
    notificationHistory.set([]);
  });

  afterEach(() => {
    clearAllNotificationTimers();
    notifications.set([]);
    notificationHistory.set([]);
    localStorage.removeItem(NOTIFICATION_HISTORY_KEY);
    vi.useRealTimers();
  });

  it('appends every emitted toast to history, newest first', () => {
    showNotification('first', 'info');
    showNotification('second', 'success', '/notes');
    const history = get(notificationHistory);
    expect(history).toHaveLength(2);
    expect(history[0].message).toBe('second');
    expect(history[0].type).toBe('success');
    expect(history[0].href).toBe('/notes');
    expect(history[0].read).toBe(false);
    expect(history[1].message).toBe('first');
  });

  it('does not record deduplicated messages in history', () => {
    showNotification('same', 'info');
    showNotification('same', 'info');
    expect(get(notificationHistory)).toHaveLength(1);
  });

  it('keeps history after the toast auto-dismisses', () => {
    showNotification('bye', 'info');
    vi.advanceTimersByTime(4000);
    expect(get(notifications)).toHaveLength(0);
    expect(get(notificationHistory)).toHaveLength(1);
  });

  it('recordNotification appends without firing a toast', () => {
    recordNotification('silent event', 'info', '/notes');
    expect(get(notifications)).toHaveLength(0);
    const history = get(notificationHistory);
    expect(history).toHaveLength(1);
    expect(history[0].message).toBe('silent event');
    expect(history[0].href).toBe('/notes');
  });

  it('caps history at 100 entries, dropping the oldest', () => {
    for (let i = 0; i < 110; i++) recordNotification(`msg-${i}`, 'info');
    const history = get(notificationHistory);
    expect(history).toHaveLength(100);
    expect(history[0].message).toBe('msg-109');
    expect(history[99].message).toBe('msg-10');
  });

  it('assigns unique ids to history entries created in the same millisecond', () => {
    for (let i = 0; i < 5; i++) recordNotification(`msg-${i}`, 'info');
    const ids = get(notificationHistory).map((e) => e.id);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it('does not reuse persisted ids after reload', async () => {
    recordNotification('old', 'info');
    const oldId = get(notificationHistory)[0].id;
    vi.resetModules();
    const mod = await import('./notifications');
    mod.recordNotification('new', 'info');
    const history = get(mod.notificationHistory);
    const ids = history.map((e) => e.id);
    expect(new Set(ids).size).toBe(ids.length);
    expect(ids).toContain(oldId);
  });

  it('repairs duplicate ids when hydrating from localStorage', async () => {
    const make = (message: string, createdAt: number) => ({
      id: 'hist-1',
      message,
      type: 'info',
      createdAt,
      read: false,
    });
    localStorage.setItem(
      NOTIFICATION_HISTORY_KEY,
      JSON.stringify([make('newer', 2), make('older', 1)])
    );
    vi.resetModules();
    const mod = await import('./notifications');
    const history = get(mod.notificationHistory);
    expect(history).toHaveLength(2);
    expect(new Set(history.map((e) => e.id)).size).toBe(2);
    expect(history.map((e) => e.message)).toEqual(['newer', 'older']);
  });

  it('persists history to localStorage', () => {
    showNotification('persisted', 'success');
    const raw = localStorage.getItem(NOTIFICATION_HISTORY_KEY);
    expect(raw).not.toBeNull();
    const stored = JSON.parse(raw!);
    expect(stored).toHaveLength(1);
    expect(stored[0].message).toBe('persisted');
    expect(stored[0].type).toBe('success');
  });

  it('hydrates history from localStorage on module load', async () => {
    const entry = {
      id: 'hist-old',
      message: 'from previous session',
      type: 'info',
      href: '/streaks',
      createdAt: 1700000000000,
      read: true,
    };
    localStorage.setItem(NOTIFICATION_HISTORY_KEY, JSON.stringify([entry]));
    vi.resetModules();
    const mod = await import('./notifications');
    expect(get(mod.notificationHistory)).toEqual([entry]);
  });

  it('drops malformed entries when hydrating from localStorage', async () => {
    localStorage.setItem(
      NOTIFICATION_HISTORY_KEY,
      JSON.stringify([
        { id: 'ok', message: 'fine', type: 'info', createdAt: 1, read: false },
        { id: 42, message: 'bad id' },
        'not an object',
        null,
      ])
    );
    vi.resetModules();
    const mod = await import('./notifications');
    const history = get(mod.notificationHistory);
    expect(history).toHaveLength(1);
    expect(history[0].id).toBe('ok');
  });

  it('returns empty history when stored JSON is corrupt', async () => {
    localStorage.setItem(NOTIFICATION_HISTORY_KEY, '{broken json');
    vi.resetModules();
    const mod = await import('./notifications');
    expect(get(mod.notificationHistory)).toEqual([]);
  });

  it('markNotificationRead marks a single entry and updates the unread count', () => {
    recordNotification('a', 'info');
    recordNotification('b', 'info');
    expect(get(unreadNotificationCount)).toBe(2);
    const id = get(notificationHistory)[1].id;
    markNotificationRead(id);
    expect(get(notificationHistory)[1].read).toBe(true);
    expect(get(notificationHistory)[0].read).toBe(false);
    expect(get(unreadNotificationCount)).toBe(1);
  });

  it('markAllNotificationsRead clears the unread badge', () => {
    recordNotification('a', 'info');
    recordNotification('b', 'error');
    markAllNotificationsRead();
    expect(get(unreadNotificationCount)).toBe(0);
    expect(get(notificationHistory).every((e) => e.read)).toBe(true);
  });

  it('clearNotificationHistory empties the list and persists the wipe', () => {
    recordNotification('a', 'info');
    clearNotificationHistory();
    expect(get(notificationHistory)).toEqual([]);
    expect(JSON.parse(localStorage.getItem(NOTIFICATION_HISTORY_KEY)!)).toEqual([]);
  });

  it('wipes history, toasts and the storage key on session reset', () => {
    showNotification('leak me not', 'info');
    recordNotification('silent', 'info');
    expect(get(notificationHistory).length).toBeGreaterThan(0);
    window.dispatchEvent(new Event('joidy:session-reset'));
    expect(get(notifications)).toEqual([]);
    expect(get(notificationHistory)).toEqual([]);
    expect(localStorage.getItem(NOTIFICATION_HISTORY_KEY)).toBeNull();
  });
});
