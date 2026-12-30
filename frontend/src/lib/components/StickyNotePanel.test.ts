import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup, fireEvent, waitFor, within } from '@testing-library/svelte';
import { tick } from 'svelte';
import { get, type Writable } from 'svelte/store';

const { createNoteMock, notifyMock } = vi.hoisted(() => ({
	createNoteMock: vi.fn(),
	notifyMock: vi.fn(),
}));

// The store is replaced by bare writables + real mutators — persistence and
// hydration are covered by stores/stickyNote.test.ts.
vi.mock('$lib/stores/stickyNote', async () => {
	const { writable, get: getStore } = await import('svelte/store');
	const draft = writable('');
	const open = writable(false);
	return {
		STICKY_NOTE_STORAGE_KEY: 'joidy.stickyNote',
		stickyNoteDraft: draft,
		stickyNoteOpen: open,
		setStickyNoteDraft: (d: string) => draft.set(d),
		setStickyNoteOpen: (o: boolean) => open.set(o),
		toggleStickyNote: () => open.set(!getStore(open)),
		clearStickyNoteDraft: () => draft.set(''),
		resetStickyNote: () => {
			draft.set('');
			open.set(false);
		},
	};
});

vi.mock('$lib/stores/notes', () => ({ createNote: createNoteMock }));
vi.mock('$lib/stores/notifications', () => ({ showNotification: notifyMock }));

vi.mock('$lib/stores/setupWizard', async () => {
	const { writable } = await import('svelte/store');
	return { setupWizardOpen: writable(false) };
});

vi.mock('$lib/utils/motion', () => ({
	enter: () => ({ duration: 0 }),
	backdropIn: () => ({ duration: 0 }),
	dialogIn: () => ({ duration: 0 }),
	MOTION_DURATION: { fade: 0, enter: 0, grow: 0 },
}));

import { stickyNoteDraft, stickyNoteOpen } from '$lib/stores/stickyNote';
import StickyNotePanel from './StickyNotePanel.svelte';

const CHIP_NAME = /Expandir nota adhesiva/;

function setState(draft: string, open: boolean) {
	(stickyNoteDraft as Writable<string>).set(draft);
	(stickyNoteOpen as Writable<boolean>).set(open);
}

describe('StickyNotePanel — collapsed preview chip (#2498)', () => {
	beforeEach(() => {
		vi.clearAllMocks();
		cleanup();
		setState('', false);
		createNoteMock.mockResolvedValue({ id: 'n1', title: 'x' });
	});

	it('shows a draft-preview chip when minimized with parked text', async () => {
		setState('first line\nsecond line', false);
		const { getByRole, queryByRole } = render(StickyNotePanel);
		await tick();

		const chip = getByRole('button', { name: CHIP_NAME });
		expect(chip.getAttribute('aria-expanded')).toBe('false');
		expect(chip.getAttribute('aria-controls')).toBe('sticky-note-panel');
		expect(chip.textContent).toContain('first line');
		expect(chip.textContent).toContain('second line');
		expect(queryByRole('dialog')).toBeNull();
	});

	it('hides the chip when minimized with an empty or blank draft', async () => {
		setState('   \n  ', false);
		const { queryByRole, queryByText } = render(StickyNotePanel);
		await tick();
		expect(queryByRole('button', { name: CHIP_NAME })).toBeNull();
		expect(queryByRole('dialog')).toBeNull();
		expect(queryByText('sticky-note-chip')).toBeNull();
	});

	it('truncates a long draft in the chip preview', async () => {
		setState('x'.repeat(300), false);
		const { getByRole } = render(StickyNotePanel);
		await tick();
		const chip = getByRole('button', { name: CHIP_NAME });
		const preview = chip.querySelector('.sticky-note-chip-text');
		expect(preview?.textContent?.length).toBeLessThan(200);
		expect(preview?.textContent).toMatch(/…$/);
	});

	it('expands the panel when the chip is clicked', async () => {
		setState('parked draft', false);
		const { getByRole, queryByRole } = render(StickyNotePanel);
		await tick();

		await fireEvent.click(getByRole('button', { name: CHIP_NAME }));
		await tick();

		expect(get(stickyNoteOpen)).toBe(true);
		expect(getByRole('dialog')).toBeTruthy();
		expect(queryByRole('button', { name: CHIP_NAME })).toBeNull();
	});

	it('reopens from the chip via the Ctrl+Shift+N global toggle', async () => {
		setState('parked draft', false);
		render(StickyNotePanel);
		await tick();

		await fireEvent.keyDown(window, { key: 'N', ctrlKey: true, shiftKey: true });
		await tick();
		expect(get(stickyNoteOpen)).toBe(true);
	});

	it('minimizes back to the chip on Escape and on the header button', async () => {
		setState('parked draft', true);
		const { getByRole, queryByRole } = render(StickyNotePanel);
		await tick();

		await fireEvent.keyDown(getByRole('dialog'), { key: 'Escape' });
		await tick();
		expect(get(stickyNoteOpen)).toBe(false);
		expect(getByRole('button', { name: CHIP_NAME })).toBeTruthy();

		// Back up, then the header minimize button collapses to the chip too.
		setState('parked draft', true);
		await tick();
		await fireEvent.click(getByRole('button', { name: 'Minimizar nota' }));
		await tick();
		expect(getByRole('button', { name: CHIP_NAME })).toBeTruthy();
		expect(queryByRole('dialog')).toBeNull();
	});
});

describe('StickyNotePanel — save keeps the draft (#2498)', () => {
	beforeEach(() => {
		vi.clearAllMocks();
		cleanup();
		setState('', false);
		createNoteMock.mockResolvedValue({ id: 'n1', title: 'x' });
	});

	it('creates a note but retains the draft text afterwards', async () => {
		setState('keep jotting\nsecond line', true);
		const { getByRole } = render(StickyNotePanel);
		await tick();

		await fireEvent.click(getByRole('button', { name: 'Guardar' }));
		await waitFor(() => expect(createNoteMock).toHaveBeenCalledTimes(1));

		expect(createNoteMock.mock.calls[0][0]).toBe('keep jotting');
		expect(createNoteMock.mock.calls[0][1]).toBe('keep jotting\nsecond line');
		expect(get(stickyNoteDraft)).toBe('keep jotting\nsecond line');
		expect(notifyMock).toHaveBeenCalledWith('¡Nota creada!', 'success');
	});

	it('does not clear the draft when the save fails', async () => {
		createNoteMock.mockResolvedValue(null);
		setState('unsaved text', true);
		const { getByRole } = render(StickyNotePanel);
		await tick();

		await fireEvent.click(getByRole('button', { name: 'Guardar' }));
		await waitFor(() => expect(createNoteMock).toHaveBeenCalledTimes(1));

		expect(get(stickyNoteDraft)).toBe('unsaved text');
		expect(notifyMock).toHaveBeenCalledWith('No se pudo crear la nota', 'error');
	});
});

describe('StickyNotePanel — explicit draft clear (#2498)', () => {
	beforeEach(() => {
		vi.clearAllMocks();
		cleanup();
		setState('', false);
	});

	it('gates clearing behind ConfirmDialog and respects Cancel', async () => {
		setState('draft to keep', true);
		const { getByRole } = render(StickyNotePanel);
		await tick();

		await fireEvent.click(getByRole('button', { name: 'Vaciar nota adhesiva' }));
		await tick();

		const overlay = document.body.querySelector('.modal-overlay');
		expect(overlay).toBeTruthy();
		expect(within(overlay as HTMLElement).getByText('¿Vaciar la nota adhesiva?')).toBeTruthy();
		expect(get(stickyNoteDraft)).toBe('draft to keep');

		await fireEvent.click(within(overlay as HTMLElement).getByRole('button', { name: 'Cancelar' }));
		await tick();
		expect(get(stickyNoteDraft)).toBe('draft to keep');
	});

	it('empties the draft only after confirming', async () => {
		setState('draft to clear', true);
		const { getByRole } = render(StickyNotePanel);
		await tick();

		await fireEvent.click(getByRole('button', { name: 'Vaciar nota adhesiva' }));
		await tick();

		const overlay = document.body.querySelector('.modal-overlay') as HTMLElement;
		await fireEvent.click(
			within(overlay).getByRole('button', { name: 'Vaciar nota adhesiva' })
		);
		await waitFor(() => expect(get(stickyNoteDraft)).toBe(''));
	});

	it('disables the clear button when the draft is empty', async () => {
		setState('', true);
		const { getByRole } = render(StickyNotePanel);
		await tick();
		expect(
			(getByRole('button', { name: 'Vaciar nota adhesiva' }) as HTMLButtonElement).disabled
		).toBe(true);
	});
});
