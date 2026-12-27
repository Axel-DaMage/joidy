import { describe, it, expect, beforeEach, vi } from 'vitest';

// Mock $app/env so `browser` is true; jsdom provides storage.
vi.mock('$app/env', () => ({ browser: true, dev: false }));

// session.ts → $lib/utils/indexedDB; IndexedDB is unavailable in jsdom.
vi.mock('$lib/utils/indexedDB', () => ({ clearUserData: vi.fn() }));

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    sync: {
      conflicts: vi.fn(),
      resolve: vi.fn(),
      status: vi.fn(),
    },
  },
}));

vi.mock('$lib/api', () => ({ api: apiMock }));
vi.mock('./notifications', () => ({ showNotification: vi.fn() }));

import { syncStore } from './sync';
import { showNotification } from './notifications';

describe('syncStore.resolveConflict — merge content guard (#2151)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    apiMock.sync.resolve.mockResolvedValue({ status: 'resolved' });
    apiMock.sync.conflicts.mockResolvedValue({ conflicts: [], count: 0 });
  });

  it("rejects 'merge' without merged content before hitting the API", async () => {
    const ok = await syncStore.resolveConflict(7, 'merge');
    expect(ok).toBe(false);
    expect(apiMock.sync.resolve).not.toHaveBeenCalled();
    expect(showNotification).toHaveBeenCalledWith(expect.any(String), 'error');
  });

  it("rejects 'merge' with blank merged content", async () => {
    const ok = await syncStore.resolveConflict(7, 'merge', '   ');
    expect(ok).toBe(false);
    expect(apiMock.sync.resolve).not.toHaveBeenCalled();
  });

  it('posts merge resolutions that carry content', async () => {
    const ok = await syncStore.resolveConflict(7, 'merge', 'merged body');
    expect(ok).toBe(true);
    expect(apiMock.sync.resolve).toHaveBeenCalledWith(7, 'merge', 'merged body');
  });

  it('keep_local passes through without merged content', async () => {
    const ok = await syncStore.resolveConflict(7, 'keep_local');
    expect(ok).toBe(true);
    expect(apiMock.sync.resolve).toHaveBeenCalledWith(7, 'keep_local', undefined);
  });
});
