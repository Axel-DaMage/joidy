import { describe, it, expect, vi, afterEach } from 'vitest';

const { openUrlMock, isTauriMock } = vi.hoisted(() => ({
  openUrlMock: vi.fn(async () => undefined),
  isTauriMock: vi.fn(() => false),
}));

vi.mock('@tauri-apps/plugin-opener', () => ({ openUrl: openUrlMock }));
vi.mock('@tauri-apps/api/core', () => ({ isTauri: isTauriMock }));

import { openExternal } from './openExternal';

afterEach(() => {
  vi.restoreAllMocks();
  vi.clearAllMocks();
  isTauriMock.mockReturnValue(false);
});

describe('openExternal', () => {
  it('uses window.open in a plain browser with the given features', async () => {
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(null);
    await openExternal('https://accounts.google.com/o/oauth2/auth', '');
    expect(openSpy).toHaveBeenCalledWith('https://accounts.google.com/o/oauth2/auth', '_blank', '');
    expect(openUrlMock).not.toHaveBeenCalled();
  });

  it('defaults to noopener,noreferrer in a plain browser', async () => {
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(null);
    await openExternal('https://github.com/login/device');
    expect(openSpy).toHaveBeenCalledWith(
      'https://github.com/login/device',
      '_blank',
      'noopener,noreferrer'
    );
  });

  it('opens the system default browser through tauri-plugin-opener in Tauri', async () => {
    isTauriMock.mockReturnValue(true);
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(null);
    await openExternal('https://www.strava.com/oauth/authorize');
    expect(openUrlMock).toHaveBeenCalledWith('https://www.strava.com/oauth/authorize');
    expect(openSpy).not.toHaveBeenCalled();
  });

  it('propagates opener failures so connect flows can surface them', async () => {
    isTauriMock.mockReturnValue(true);
    openUrlMock.mockRejectedValueOnce(new Error('opener denied'));
    await expect(openExternal('https://example.com')).rejects.toThrow('opener denied');
  });

  it('ignores empty URLs', async () => {
    isTauriMock.mockReturnValue(true);
    await openExternal('');
    expect(openUrlMock).not.toHaveBeenCalled();
  });
});
