import { describe, it, expect, vi, beforeEach } from 'vitest';
import { get } from 'svelte/store';
import type { Note } from '$lib/api';
import type { OutboxChange } from '$lib/utils/indexedDB';

// #1304 — offline `create` uses a temp negative id. After the server `create`
// succeeds the temp IDB copy must be removed and queued update/delete entries
// retargeted to the real id, otherwise the note duplicates and its edits are
// dropped after MAX_RETRIES as silent 404s.

const { apiMock, idb } = vi.hoisted(() => ({
  apiMock: {
    notes: {
      create: vi.fn(),
      update: vi.fn(),
      delete: vi.fn(),
    },
  },
  idb: {
    openDB: vi.fn(async () => ({})),
    getAllNotes: vi.fn(async () => []),
    putNote: vi.fn(async () => {}),
    putNotes: vi.fn(async () => {}),
    deleteNote: vi.fn(async () => {}),
    addToOutbox: vi.fn(async () => 1),
    getOutbox: vi.fn(async () => [] as OutboxChange[]),
    removeFromOutbox: vi.fn(async () => {}),
    updateOutboxChange: vi.fn(async () => {}),
    setMeta: vi.fn(async () => {}),
    getMeta: vi.fn(async () => null),
    clearUserData: vi.fn(async () => {}),
  },
}));

vi.mock('$lib/api', () => ({ api: apiMock }));
vi.mock('$lib/utils/indexedDB', () => idb);
vi.mock('$lib/utils/logger', () => ({
  logger: { error: vi.fn(), warn: vi.fn(), info: vi.fn(), log: vi.fn(), debug: vi.fn() },
}));

import { processOutbox, queueChange, onTempIdRemap, syncStatus } from './offlineSync';

const tempNote: Note = {
  id: -123,
  title: 'Offline note',
  content: 'draft',
  source: 'manual',
  source_path: null,
  tags: [],
  created_at: '2025-01-01T00:00:00Z',
  updated_at: '2025-01-01T00:00:00Z',
};

const realNote: Note = { ...tempNote, id: 42 };

const outboxEntries: OutboxChange[] = [
  { id: 1, type: 'create', note: tempNote, timestamp: 1, retries: 0 },
  {
    id: 2,
    type: 'update',
    note: { ...tempNote, content: 'edited offline' },
    timestamp: 2,
    retries: 0,
  },
];

describe('processOutbox — temp id remap (#1304)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    apiMock.notes.create.mockResolvedValue(realNote);
    apiMock.notes.update.mockResolvedValue({ ...realNote, content: 'edited offline' });
  });

  it('removes the temp IDB copy and retargets queued edits to the real id', async () => {
    idb.getOutbox.mockResolvedValue(outboxEntries);

    const remapped: [number, Note][] = [];
    onTempIdRemap((tempId, real) => {
      remapped.push([tempId, real]);
    });

    await processOutbox();

    // create → real note cached, temp copy deleted
    expect(apiMock.notes.create).toHaveBeenCalledTimes(1);
    expect(idb.putNote).toHaveBeenCalledWith(realNote);
    expect(idb.deleteNote).toHaveBeenCalledWith(-123);

    // the queued update was rewritten to the real id and persisted
    expect(idb.updateOutboxChange).toHaveBeenCalledWith(
      expect.objectContaining({ id: 2, note: expect.objectContaining({ id: 42 }) })
    );
    expect(apiMock.notes.update).toHaveBeenCalledWith(42, expect.any(Object));
    expect(apiMock.notes.update).not.toHaveBeenCalledWith(-123, expect.anything());

    // both outbox entries consumed; in-memory remap notified
    expect(idb.removeFromOutbox).toHaveBeenCalledWith(1);
    expect(idb.removeFromOutbox).toHaveBeenCalledWith(2);
    expect(remapped).toEqual([[-123, realNote]]);
  });
});

// #2147 — the retry counter was only kept in a local variable, so it reset
// to 0 on every pass and MAX_RETRIES never fired; and `break` on the first
// failure head-of-line blocked every later queued edit.
describe('processOutbox — retries + head-of-line (#2147)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    apiMock.notes.create.mockResolvedValue(realNote);
    apiMock.notes.update.mockResolvedValue(realNote);
    apiMock.notes.delete.mockResolvedValue(undefined);
  });

  it('persists the incremented retry counter and keeps processing later entries', async () => {
    const failing: OutboxChange = {
      id: 10,
      type: 'update',
      note: { ...realNote, id: 7 },
      timestamp: 1,
      retries: 2,
    };
    const ok: OutboxChange = { id: 11, type: 'delete', note: realNote, timestamp: 2, retries: 0 };
    idb.getOutbox.mockResolvedValue([failing, ok]);
    apiMock.notes.update.mockRejectedValue(new Error('server 500'));

    await processOutbox();

    expect(idb.updateOutboxChange).toHaveBeenCalledWith(
      expect.objectContaining({ id: 10, retries: 3 })
    );
    // The later change still synced — no head-of-line blocking.
    expect(apiMock.notes.delete).toHaveBeenCalledWith(realNote.id);
    expect(idb.removeFromOutbox).toHaveBeenCalledWith(11);
    expect(idb.removeFromOutbox).not.toHaveBeenCalledWith(10);
  });

  it('drops a change once it reaches MAX_RETRIES', async () => {
    const poisoned: OutboxChange = {
      id: 20,
      type: 'update',
      note: realNote,
      timestamp: 1,
      retries: 4,
    };
    idb.getOutbox.mockResolvedValue([poisoned]);
    apiMock.notes.update.mockRejectedValue(new Error('gone'));

    await processOutbox();

    expect(idb.removeFromOutbox).toHaveBeenCalledWith(20);
    expect(idb.updateOutboxChange).not.toHaveBeenCalled();
  });
});

// #2147 — long offline sessions used to append one full-snapshot `update`
// per autosave; queueChange now collapses entries per note id.
describe('queueChange — coalescing (#2147)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    idb.getOutbox.mockResolvedValue([]);
    idb.addToOutbox.mockResolvedValue(1);
  });

  it('queues a fresh change when the outbox has nothing for the note', async () => {
    await queueChange('update', realNote);
    expect(idb.addToOutbox).toHaveBeenCalledWith(
      expect.objectContaining({ type: 'update', note: realNote })
    );
  });

  it('folds a repeated update into the queued update instead of appending', async () => {
    const queued: OutboxChange = {
      id: 30,
      type: 'update',
      note: { ...realNote, content: 'v1' },
      timestamp: 1,
      retries: 0,
    };
    idb.getOutbox.mockResolvedValue([queued]);

    await queueChange('update', { ...realNote, content: 'v2' });

    expect(idb.addToOutbox).not.toHaveBeenCalled();
    expect(idb.updateOutboxChange).toHaveBeenCalledWith(
      expect.objectContaining({ id: 30, note: expect.objectContaining({ content: 'v2' }) })
    );
  });

  it('folds an update into a queued create (create+update → create)', async () => {
    const queued: OutboxChange = { id: 31, type: 'create', note: tempNote, timestamp: 1, retries: 0 };
    idb.getOutbox.mockResolvedValue([queued]);

    await queueChange('update', { ...tempNote, content: 'edited' });

    expect(idb.addToOutbox).not.toHaveBeenCalled();
    expect(idb.updateOutboxChange).toHaveBeenCalledWith(
      expect.objectContaining({
        id: 31,
        type: 'create',
        note: expect.objectContaining({ content: 'edited' }),
      })
    );
  });

  it('drops the whole queue on create+delete for a note never synced', async () => {
    const created: OutboxChange = { id: 40, type: 'create', note: tempNote, timestamp: 1, retries: 0 };
    const edited: OutboxChange = { id: 41, type: 'update', note: tempNote, timestamp: 2, retries: 0 };
    idb.getOutbox.mockResolvedValue([created, edited]);

    await queueChange('delete', tempNote);

    expect(idb.addToOutbox).not.toHaveBeenCalled();
    expect(idb.removeFromOutbox).toHaveBeenCalledWith(40);
    expect(idb.removeFromOutbox).toHaveBeenCalledWith(41);
  });

  it('queues the delete but drops superseded updates for a synced note', async () => {
    const edited: OutboxChange = { id: 42, type: 'update', note: realNote, timestamp: 1, retries: 0 };
    idb.getOutbox.mockResolvedValue([edited]);

    await queueChange('delete', realNote);

    expect(idb.removeFromOutbox).toHaveBeenCalledWith(42);
    expect(idb.addToOutbox).toHaveBeenCalledWith(expect.objectContaining({ type: 'delete' }));
  });

  // #2283 — an update queued after a delete used to append behind the delete
  // and re-`putNote` the deleted note into IndexedDB: the ghost reappeared
  // offline and the flush update 404'd until dropped after MAX_RETRIES.
  it('drops an update queued after a delete — no outbox entry, no ghost in IDB', async () => {
    const deleted: OutboxChange = {
      id: 50,
      type: 'delete',
      note: realNote,
      timestamp: 1,
      retries: 0,
    };
    idb.getOutbox.mockResolvedValue([deleted]);

    await queueChange('update', { ...realNote, content: 'edit after delete' });

    expect(idb.addToOutbox).not.toHaveBeenCalled();
    expect(idb.putNote).not.toHaveBeenCalled();
    // The queued delete survives untouched.
    expect(idb.removeFromOutbox).not.toHaveBeenCalledWith(50);
    expect(idb.updateOutboxChange).not.toHaveBeenCalled();
  });

  it('rejects when the change cannot be durably queued', async () => {
    idb.addToOutbox.mockRejectedValue(new Error('quota'));
    await expect(queueChange('update', realNote)).rejects.toThrow('quota');
  });
});

// #2282 — the re-entrancy guard checked syncStatus before the first await but
// only set 'syncing' after it, so two overlapping triggers (background timer,
// `online` event, SW message, forceSync) both passed and replayed the same
// outbox, duplicating creates/updates/deletes.
describe('processOutbox — re-entrancy guard (#2282)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    idb.getOutbox.mockReset();
    syncStatus.set('idle');
    apiMock.notes.create.mockResolvedValue(realNote);
    apiMock.notes.update.mockResolvedValue(realNote);
    apiMock.notes.delete.mockResolvedValue(undefined);
  });

  it('runs exactly one outbox pass for two overlapping triggers', async () => {
    // First getOutbox stays pending so the second call overlaps mid-flight;
    // every later read (refreshPendingCount, the follow-up flush) is empty.
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    let resolveOutbox!: (entries: OutboxChange[]) => void;
    idb.getOutbox
      .mockImplementationOnce(
        () =>
          new Promise<OutboxChange[]>((resolve) => {
            resolveOutbox = resolve;
          })
      )
      .mockResolvedValue([]);

    const first = processOutbox();
    const second = processOutbox(); // must bail before touching the outbox

    expect(idb.getOutbox).toHaveBeenCalledTimes(1);

    resolveOutbox([{ id: 1, type: 'create', note: tempNote, timestamp: 1, retries: 0 }]);
    await Promise.all([first, second]);

    // One pass → exactly one create, no duplicated replay.
    expect(apiMock.notes.create).toHaveBeenCalledTimes(1);
    expect(idb.removeFromOutbox).toHaveBeenCalledWith(1);
    expect(get(syncStatus)).toBe('idle');

    // The guard released: a later trigger flushes normally again.
    await processOutbox();
    expect(idb.getOutbox).toHaveBeenCalledTimes(3); // pass + refreshPendingCount + this call
  });

  it('returns syncStatus to idle/error on every exit path', async () => {
    // Empty outbox → idle.
    idb.getOutbox.mockResolvedValue([]);
    await processOutbox();
    expect(get(syncStatus)).toBe('idle');

    // Outbox read failure → error.
    idb.getOutbox.mockRejectedValue(new Error('idb gone'));
    await processOutbox();
    expect(get(syncStatus)).toBe('error');

    // A failing change → error, and the guard is released for the next run.
    idb.getOutbox.mockResolvedValue([
      { id: 5, type: 'update', note: realNote, timestamp: 1, retries: 0 },
    ]);
    apiMock.notes.update.mockRejectedValue(new Error('500'));
    await processOutbox();
    expect(get(syncStatus)).toBe('error');

    // Durable-layer throw escaping the per-change catch → error + release.
    idb.getOutbox.mockResolvedValue([
      { id: 7, type: 'update', note: realNote, timestamp: 1, retries: 0 },
    ]);
    idb.updateOutboxChange.mockRejectedValueOnce(new Error('idb write'));
    await expect(processOutbox()).rejects.toThrow('idb write');
    expect(get(syncStatus)).toBe('error');

    // Back to healthy → idle; the guard never latched on any path.
    idb.getOutbox.mockResolvedValue([]);
    await processOutbox();
    expect(get(syncStatus)).toBe('idle');
  });
});
