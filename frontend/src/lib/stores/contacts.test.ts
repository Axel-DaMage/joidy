import { describe, it, expect, beforeEach, vi } from 'vitest';
import { get } from 'svelte/store';

const { apiMock } = vi.hoisted(() => ({
	apiMock: { contacts: { status: vi.fn() } }
}));
vi.mock('$lib/api', () => ({ api: apiMock }));

import { contactsStatus, loadContactsStatus } from './contacts';

describe('contacts store', () => {
	beforeEach(() => {
		vi.clearAllMocks();
		contactsStatus.set(null);
	});

	it('loadContactsStatus fetches and publishes the status', async () => {
		const status = { connected: true, contacts_read: true, contacts_write: false };
		apiMock.contacts.status.mockResolvedValue(status);
		await expect(loadContactsStatus()).resolves.toEqual(status);
		expect(get(contactsStatus)).toEqual(status);
	});

	it('propagates API errors without touching the store', async () => {
		apiMock.contacts.status.mockRejectedValue(new Error('down'));
		await expect(loadContactsStatus()).rejects.toThrow('down');
		expect(get(contactsStatus)).toBeNull();
	});
});
