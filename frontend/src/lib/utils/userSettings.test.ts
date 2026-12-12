import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { get } from 'svelte/store';

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    userSettings: {
      get: vi.fn(),
      set: vi.fn(),
    },
  },
}));

vi.mock('$lib/api', () => ({ api: apiMock }));

vi.mock('$lib/utils/logger', () => ({
  logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() },
}));

import {
  ensureUserSettingsHydrated,
  loadUserSettings,
  mergeUserSettings,
  patchUserSettings,
  REMOTE_SETTINGS_KEY,
  userSettingsHydrated,
} from './userSettings';

const BLOB_KEY = 'joidy-user-settings-v1';
const SESSION_KEY = 'joidy_session';
const SESSION_RESET_EVENT = 'joidy:session-reset';

/** Reset the module's remote-sync state the same way logout does. */
function resetRemoteSync() {
  window.dispatchEvent(new Event(SESSION_RESET_EVENT));
}

describe('userSettings goalsUi', () => {
  beforeEach(() => {
    localStorage.clear();
    resetRemoteSync();
  });

  it('merges goalsUi subfields without dropping pinnedGoalIds (#1096)', () => {
    patchUserSettings({ goalsUi: { pinnedGoalIds: [1, 2] } });
    patchUserSettings({ goalsUi: { editorFilter: 'PINNED' } });
    patchUserSettings({ goalsUi: { editorSearch: 'darwin' } });

    const goalsUi = loadUserSettings().goalsUi;
    expect(goalsUi).toEqual({
      pinnedGoalIds: [1, 2],
      editorFilter: 'PINNED',
      editorSearch: 'darwin'
    });
  });

  it('persists editorFilter explicitly set to null ("Todos")', () => {
    patchUserSettings({ goalsUi: { editorFilter: 'ACTIVE' } });
    expect(loadUserSettings().goalsUi?.editorFilter).toBe('ACTIVE');

    patchUserSettings({ goalsUi: { editorFilter: null } });
    expect(loadUserSettings().goalsUi?.editorFilter).toBeNull();
  });

  it('does not leak values between namespaces when patching another one', () => {
    patchUserSettings({ notesUi: { search: 'x' } });
    const settings = loadUserSettings();
    expect(settings.notesUi).toEqual({ search: 'x' });
    expect(settings.goalsUi).toEqual({});
  });
});

describe('mergeUserSettings', () => {
  it('lets overlay fields win while preserving untouched base fields', () => {
    const merged = mergeUserSettings(
      { dashboard: { githubFilter: 'created', moduleId: 'planta' } },
      { dashboard: { githubFilter: 'assigned' } }
    );
    expect(merged.dashboard).toEqual({ githubFilter: 'assigned', moduleId: 'planta' });
  });

  it('merges calendarUi.layers one level deeper', () => {
    const merged = mergeUserSettings(
      { calendarUi: { view: 'month', layers: { planning: true, google: false } } },
      { calendarUi: { layers: { google: true } } }
    );
    expect(merged.calendarUi).toEqual({
      view: 'month',
      layers: { planning: true, google: true },
    });
  });

  it('keeps base-only sections when the overlay does not mention them', () => {
    const merged = mergeUserSettings(
      { notesUi: { search: 'keep' }, statusBarUi: { showAssignedPRs: true } },
      { dashboard: { githubType: 'prs' } }
    );
    expect(merged.notesUi).toEqual({ search: 'keep' });
    expect(merged.statusBarUi).toEqual({ showAssignedPRs: true });
    expect(merged.dashboard).toEqual({ githubType: 'prs' });
  });
});

describe('remote persistence sync (#1764)', () => {
  beforeEach(() => {
    localStorage.clear();
    resetRemoteSync();
    apiMock.userSettings.get.mockReset();
    apiMock.userSettings.set.mockReset();
    apiMock.userSettings.set.mockResolvedValue({ key: REMOTE_SETTINGS_KEY, value: {} });
    localStorage.setItem(SESSION_KEY, JSON.stringify({ token: 'tok' }));
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('does not push while unauthenticated', async () => {
    localStorage.removeItem(SESSION_KEY);
    patchUserSettings({ dashboard: { activityTab: 'github' } });
    await ensureUserSettingsHydrated();
    await vi.advanceTimersByTimeAsync(2000);
    expect(apiMock.userSettings.get).not.toHaveBeenCalled();
    expect(apiMock.userSettings.set).not.toHaveBeenCalled();
    expect(get(userSettingsHydrated)).toBe(true);
  });

  it('hydrates remote values over the local cache (remote wins per field)', async () => {
    patchUserSettings({
      dashboard: { githubFilter: 'created', moduleId: 'planta' },
      notesUi: { search: 'keep' },
    });
    apiMock.userSettings.get.mockResolvedValue({
      key: REMOTE_SETTINGS_KEY,
      value: { dashboard: { githubFilter: 'assigned', githubType: 'prs' } },
    });

    await ensureUserSettingsHydrated();

    const blob = loadUserSettings();
    // Remote-defined fields win…
    expect(blob.dashboard?.githubFilter).toBe('assigned');
    expect(blob.dashboard?.githubType).toBe('prs');
    // …but local-only fields survive the merge.
    expect(blob.dashboard?.moduleId).toBe('planta');
    expect(blob.notesUi?.search).toBe('keep');
    expect(get(userSettingsHydrated)).toBe(true);
  });

  it('flushes pre-hydration writes once the merge settles', async () => {
    // A persistence effect firing before hydration must not push defaults.
    patchUserSettings({ dashboard: { activityTab: 'github' } });
    await vi.advanceTimersByTimeAsync(2000);
    expect(apiMock.userSettings.set).not.toHaveBeenCalled();

    apiMock.userSettings.get.mockResolvedValue({ key: REMOTE_SETTINGS_KEY, value: null });
    await ensureUserSettingsHydrated();
    await vi.advanceTimersByTimeAsync(1100);

    expect(apiMock.userSettings.set).toHaveBeenCalledWith(
      REMOTE_SETTINGS_KEY,
      expect.objectContaining({
        dashboard: expect.objectContaining({ activityTab: 'github' }),
      })
    );
  });

  it('seeds the remote blob from the local cache when remote is empty', async () => {
    patchUserSettings({ statusBarUi: { showAssignedIssues: true } });
    apiMock.userSettings.get.mockResolvedValue({ key: REMOTE_SETTINGS_KEY, value: null });

    await ensureUserSettingsHydrated();
    await vi.advanceTimersByTimeAsync(1100);

    expect(apiMock.userSettings.set).toHaveBeenCalledWith(
      REMOTE_SETTINGS_KEY,
      expect.objectContaining({
        statusBarUi: expect.objectContaining({ showAssignedIssues: true }),
      })
    );
  });

  it('debounces post-hydration patches into a single remote write', async () => {
    apiMock.userSettings.get.mockResolvedValue({ key: REMOTE_SETTINGS_KEY, value: {} });
    await ensureUserSettingsHydrated();
    await vi.advanceTimersByTimeAsync(1100);
    apiMock.userSettings.set.mockClear();

    patchUserSettings({ dashboard: { githubState: 'open' } });
    patchUserSettings({ dashboard: { githubSearch: 'abc' } });
    await vi.advanceTimersByTimeAsync(1100);

    expect(apiMock.userSettings.set).toHaveBeenCalledTimes(1);
    expect(apiMock.userSettings.set).toHaveBeenCalledWith(
      REMOTE_SETTINGS_KEY,
      expect.objectContaining({
        dashboard: expect.objectContaining({ githubState: 'open', githubSearch: 'abc' }),
      })
    );
  });

  it('still flags hydrated when the remote fetch fails', async () => {
    apiMock.userSettings.get.mockRejectedValue(new Error('boom'));
    await ensureUserSettingsHydrated();
    expect(get(userSettingsHydrated)).toBe(true);
  });

  it('never pushes an unreconciled blob after a failed hydration', async () => {
    apiMock.userSettings.get.mockRejectedValue(new Error('boom'));
    patchUserSettings({ dashboard: { activityTab: 'github' } });
    await ensureUserSettingsHydrated();

    // Boot gate settles so the app is not blocked…
    expect(get(userSettingsHydrated)).toBe(true);
    // …but no remote write may happen — not on flush…
    await vi.advanceTimersByTimeAsync(5000);
    expect(apiMock.userSettings.set).not.toHaveBeenCalled();

    // …and not after later patches either (read-before-write only).
    patchUserSettings({ dashboard: { githubFilter: 'assigned' } });
    patchUserSettings({ notesUi: { search: 'x' } });
    await vi.advanceTimersByTimeAsync(5000);
    expect(apiMock.userSettings.set).not.toHaveBeenCalled();
  });

  it('reconciles read-before-write on a later patch once the API recovers', async () => {
    apiMock.userSettings.get.mockRejectedValueOnce(new Error('boom'));
    await ensureUserSettingsHydrated();
    expect(get(userSettingsHydrated)).toBe(true);
    expect(apiMock.userSettings.set).not.toHaveBeenCalled();

    // API recovers: the next patch fires a reconcile GET, merges remote,
    // then is allowed to flush the reconciled blob.
    apiMock.userSettings.get.mockResolvedValue({
      key: REMOTE_SETTINGS_KEY,
      value: { dashboard: { githubType: 'prs' } },
    });
    patchUserSettings({ dashboard: { githubFilter: 'assigned' } });

    await vi.advanceTimersByTimeAsync(0); // reconcile read settles
    await vi.advanceTimersByTimeAsync(1100); // debounced PUT fires

    expect(apiMock.userSettings.get).toHaveBeenCalledTimes(2);
    expect(apiMock.userSettings.set).toHaveBeenCalledTimes(1);
    expect(apiMock.userSettings.set).toHaveBeenCalledWith(
      REMOTE_SETTINGS_KEY,
      expect.objectContaining({
        dashboard: expect.objectContaining({
          githubFilter: 'assigned', // local edit kept…
          githubType: 'prs', // …and remote field merged in
        }),
      })
    );
  });

  it('re-gates hydration when authentication appears after an unauthenticated call', async () => {
    localStorage.removeItem(SESSION_KEY);
    await ensureUserSettingsHydrated();
    expect(get(userSettingsHydrated)).toBe(true);
    expect(apiMock.userSettings.get).not.toHaveBeenCalled();

    // Login: the next call performs the real remote read and closes the
    // gate while it is in flight so writes cannot race reconciliation.
    localStorage.setItem(SESSION_KEY, JSON.stringify({ token: 'tok' }));
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    let resolveGet: (v: unknown) => void = () => {};
    apiMock.userSettings.get.mockReturnValue(
      new Promise((resolve) => {
        resolveGet = resolve;
      })
    );
    const pending = ensureUserSettingsHydrated();
    expect(get(userSettingsHydrated)).toBe(false);

    resolveGet({ key: REMOTE_SETTINGS_KEY, value: { statusBarUi: { showAssignedPRs: true } } });
    await pending;
    expect(get(userSettingsHydrated)).toBe(true);
    expect(loadUserSettings().statusBarUi?.showAssignedPRs).toBe(true);
  });

  it('does not resurrect the purged blob after a session reset mid-hydrate', async () => {
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    let resolveGet: (v: unknown) => void = () => {};
    apiMock.userSettings.get.mockReturnValue(
      new Promise((resolve) => {
        resolveGet = resolve;
      })
    );
    const pending = ensureUserSettingsHydrated();

    // Logout purge + generation bump while the fetch is in flight.
    localStorage.clear();
    resetRemoteSync();
    expect(get(userSettingsHydrated)).toBe(false);

    resolveGet({
      key: REMOTE_SETTINGS_KEY,
      value: { dashboard: { githubFilter: 'assigned' } },
    });
    await pending;

    expect(localStorage.getItem(BLOB_KEY)).toBeNull();
    expect(get(userSettingsHydrated)).toBe(false);
    await vi.advanceTimersByTimeAsync(2000);
    expect(apiMock.userSettings.set).not.toHaveBeenCalled();
  });
});
