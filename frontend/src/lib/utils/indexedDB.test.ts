import { describe, it, expect, beforeEach, vi } from 'vitest';
import 'fake-indexeddb/auto';

vi.mock('$app/env', () => ({ browser: true, dev: false }));

import { makeNote } from '$lib/testing/fixtures';
import {
	openDB,
	clearUserData,
	getAllNotes,
	putNote,
	putNotes,
	deleteNote,
	addToOutbox,
	getOutbox,
	updateOutboxChange,
	removeFromOutbox,
	setMeta,
	getMeta
} from './indexedDB';

// The module caches the connection (`dbPromise`); clearUserData closes it and
// deletes the DB, giving each test a fresh schema.
beforeEach(async () => {
	await clearUserData();
});

describe('openDB', () => {
	it('creates the notes/outbox/meta stores on first open', async () => {
		const db = await openDB();
		expect(db.name).toBe('joidy');
		expect([...db.objectStoreNames].sort()).toEqual(['meta', 'notes', 'outbox']);
	});

	it('reuses the cached connection across calls', async () => {
		const a = await openDB();
		const b = await openDB();
		expect(a).toBe(b);
	});
});

describe('notes cache', () => {
	it('getAllNotes returns notes sorted by updated_at desc', async () => {
		await putNotes([
			makeNote(1, 'old', { updated_at: '2026-01-01T00:00:00' }),
			makeNote(2, 'new', { updated_at: '2026-01-03T00:00:00' }),
			makeNote(3, 'mid', { updated_at: '2026-01-02T00:00:00' })
		]);
		const all = await getAllNotes();
		expect(all.map((n) => n.id)).toEqual([2, 3, 1]);
	});

	it('putNote updates an existing entry in place', async () => {
		await putNote(makeNote(1, 'v1'));
		await putNote(makeNote(1, 'v2', { title: 'v2' }));
		const all = await getAllNotes();
		expect(all).toHaveLength(1);
		expect(all[0].title).toBe('v2');
	});

	it('deleteNote removes the entry', async () => {
		await putNotes([makeNote(1, 'a'), makeNote(2, 'b')]);
		await deleteNote(1);
		expect((await getAllNotes()).map((n) => n.id)).toEqual([2]);
	});
});

describe('outbox', () => {
	it('addToOutbox returns an autoincrement id and getOutbox is FIFO', async () => {
		const id1 = await addToOutbox({
			type: 'create',
			note: makeNote(1, 'a'),
			timestamp: 2,
			retries: 0
		});
		const id2 = await addToOutbox({
			type: 'update',
			note: makeNote(2, 'b'),
			timestamp: 1,
			retries: 0
		});
		expect(id1).toBeGreaterThan(0);
		expect(id2).toBeGreaterThan(id1);
		// Sorted by timestamp, not insertion order.
		const outbox = await getOutbox();
		expect(outbox.map((c) => c.timestamp)).toEqual([1, 2]);
	});

	it('updateOutboxChange persists retries on the same entry id', async () => {
		const id = await addToOutbox({
			type: 'delete',
			note: makeNote(1, 'a'),
			timestamp: 1,
			retries: 0
		});
		await updateOutboxChange({
			id,
			type: 'delete',
			note: makeNote(1, 'a'),
			timestamp: 1,
			retries: 3
		});
		expect((await getOutbox())[0].retries).toBe(3);
	});

	it('removeFromOutbox drops the entry', async () => {
		const id = await addToOutbox({
			type: 'create',
			note: makeNote(1, 'a'),
			timestamp: 1,
			retries: 0
		});
		await removeFromOutbox(id);
		expect(await getOutbox()).toEqual([]);
	});
});

describe('meta', () => {
	it('setMeta/getMeta round-trips arbitrary values', async () => {
		expect(await getMeta('lastSyncAt')).toBeNull();
		await setMeta('lastSyncAt', '2026-01-01T00:00:00Z');
		await setMeta('count', 42);
		expect(await getMeta<string>('lastSyncAt')).toBe('2026-01-01T00:00:00Z');
		expect(await getMeta<number>('count')).toBe(42);
	});
});

describe('clearUserData', () => {
	it('drops the whole database so nothing survives logout (#1305)', async () => {
		await putNote(makeNote(1, 'a'));
		await setMeta('k', 'v');
		await clearUserData();
		// After the drop the next open starts from an empty schema again.
		expect(await getAllNotes()).toEqual([]);
		expect(await getMeta('k')).toBeNull();
	});
});
