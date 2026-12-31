import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup, fireEvent, screen } from '@testing-library/svelte';
import { tick } from 'svelte';
import { get } from 'svelte/store';
import { t } from 'svelte-i18n';

// Palette actions navigate through goto — mocked so tests assert the URL
// contract instead of driving a real router.
const gotoMock = vi.hoisted(() => vi.fn());
vi.mock('$app/navigation', () => ({
  goto: gotoMock,
}));

// DynamicIcon pulls the pack-reactive icon layer — irrelevant to these tests.
vi.mock('./DynamicIcon.svelte', () => ({
  default: () => null,
}));

import CommandPalette from './CommandPalette.svelte';
import { notes } from '$lib/stores/notes';
import { isOpen, open } from '$lib/stores/commandPalette';
import { registerEditorActions } from '$lib/stores/editorActions';
import type { Note } from '$lib/api';

function makeNote(overrides: Partial<Note> = {}): Note {
  return {
    id: 1,
    title: 'Reactive note',
    content: 'body',
    source: 'manual',
    source_path: null,
    tags: [],
    created_at: '2024-01-01T00:00:00',
    updated_at: '2024-01-01T00:00:00',
    ...overrides,
  };
}

async function openPalette() {
  open();
  await tick();
  await screen.findByRole('combobox');
}

describe('CommandPalette — reactive note results (#1271)', () => {
  beforeEach(() => {
    cleanup();
    notes.set([]);
    isOpen.set(false);
    gotoMock.mockClear();
  });

  it('lists notes added to the store while the palette stays open', async () => {
    render(CommandPalette);
    await openPalette();

    // The query is untouched — only a *tracked* store read can re-run the
    // derived and surface the new note. The old `get(notes)` read was
    // invisible to the runes graph and would keep serving stale results.
    notes.set([makeNote({ id: 42, title: 'Reactive note' })]);
    await tick();

    expect(await screen.findByText('Reactive note')).toBeTruthy();
  });

  it('lists tags from notes that arrive after the palette opened', async () => {
    render(CommandPalette);
    await openPalette();

    notes.set([makeNote({ id: 7, title: 'Tagged', tags: ['deep-work'] })]);
    await tick();

    const input = screen.getByRole('combobox');
    await fireEvent.input(input, { target: { value: '#deep' } });

    expect(await screen.findByText('#deep-work')).toBeTruthy();
  });
});

describe('CommandPalette — deterministic deep-link intents (#1271)', () => {
  beforeEach(() => {
    cleanup();
    notes.set([]);
    isOpen.set(false);
    gotoMock.mockClear();
  });

  it('create goal navigates to /goals?new=1 without a timed window event', async () => {
    const dispatchSpy = vi.fn();
    window.addEventListener('joidy:new-goal', dispatchSpy);

    render(CommandPalette);
    await openPalette();

    const label = get(t)('commandPalette.items.createGoal');
    const item = await screen.findByText(label);
    await fireEvent.click(item);

    expect(gotoMock).toHaveBeenCalledWith('/goals?new=1');

    // Regression guard: the old implementation raced navigation against a
    // 100ms setTimeout dispatch — nothing may be dispatched anymore.
    await new Promise((r) => setTimeout(r, 150));
    expect(dispatchSpy).not.toHaveBeenCalled();
    window.removeEventListener('joidy:new-goal', dispatchSpy);
  });

  it('create streak navigates to /streaks?new=1 without a timed window event', async () => {
    const dispatchSpy = vi.fn();
    window.addEventListener('joidy:new-streak', dispatchSpy);

    render(CommandPalette);
    await openPalette();

    const label = get(t)('commandPalette.items.createStreak');
    const item = await screen.findByText(label);
    await fireEvent.click(item);

    expect(gotoMock).toHaveBeenCalledWith('/streaks?new=1');

    await new Promise((r) => setTimeout(r, 150));
    expect(dispatchSpy).not.toHaveBeenCalled();
    window.removeEventListener('joidy:new-streak', dispatchSpy);
  });

  it('export notes navigates to /notes?export=1 without a timed window event', async () => {
    const dispatchSpy = vi.fn();
    window.addEventListener('joidy:export-notes', dispatchSpy);

    render(CommandPalette);
    await openPalette();

    const label = get(t)('commandPalette.items.exportNotes');
    const item = await screen.findByText(label);
    await fireEvent.click(item);

    expect(gotoMock).toHaveBeenCalledWith('/notes?export=1');

    // Regression guard: the old implementation raced navigation against a
    // 150ms setTimeout dispatch — nothing may be dispatched anymore; the
    // notes page consumes ?export=1 as a deep-link instead.
    await new Promise((r) => setTimeout(r, 150));
    expect(dispatchSpy).not.toHaveBeenCalled();
    window.removeEventListener('joidy:export-notes', dispatchSpy);
  });
});

describe('CommandPalette — editor command group (#2558)', () => {
	beforeEach(() => {
		cleanup();
		notes.set([]);
		isOpen.set(false);
		gotoMock.mockClear();
	});

	it('lists editor commands only while an editor handle is registered', async () => {
		render(CommandPalette);
		await openPalette();

		// No handle → no editor group rows.
		const saveLabel = get(t)('commands.editor.save');
		expect(screen.queryByText(saveLabel)).toBeNull();

		const dispatch = vi.fn();
		const unregister = registerEditorActions({ dispatch });
		await tick();

		// Registered → registry commands surface under the Editor group.
		expect(await screen.findByText(saveLabel)).toBeTruthy();
		expect(await screen.findByText(get(t)('commands.editor.format.bold'))).toBeTruthy();

		unregister();
		await tick();
		expect(screen.queryByText(saveLabel)).toBeNull();
	});

	it('clicking an editor command dispatches through the registered handle', async () => {
		const dispatch = vi.fn();
		const unregister = registerEditorActions({ dispatch });

		render(CommandPalette);
		await openPalette();

		const item = await screen.findByText(get(t)('commands.editor.toggleZen'));
		await fireEvent.click(item);

		expect(dispatch).toHaveBeenCalledWith('editor.toggleZen');
		unregister();
	});

	it('hides commands the editor reports unavailable', async () => {
		const unregister = registerEditorActions({
			dispatch: vi.fn(),
			isAvailable: (id) => id !== 'editor.delete',
		});

		render(CommandPalette);
		await openPalette();

		expect(screen.queryByText(get(t)('commands.editor.delete'))).toBeNull();
		expect(await screen.findByText(get(t)('commands.editor.save'))).toBeTruthy();
		unregister();
	});
});

describe('CommandPalette — title/tag note matching without body scans (#2021)', () => {
  beforeEach(() => {
    cleanup();
    notes.set([]);
    isOpen.set(false);
    gotoMock.mockClear();
  });

  it('never reads note.content on open or keystrokes and ignores body-only matches', async () => {
    let contentReads = 0;
    const note = makeNote({ id: 1, title: 'Quarterly roadmap', tags: ['planning'] });
    Object.defineProperty(note, 'content', {
      configurable: true,
      enumerable: true,
      get() {
        contentReads++;
        return 'secret-body-only-token';
      },
    });
    notes.set([note]);

    render(CommandPalette);
    await openPalette();

    const input = screen.getByRole('combobox');
    await fireEvent.input(input, { target: { value: 'secret-body' } });
    await tick();

    expect(contentReads).toBe(0);
    expect(screen.queryByText('Quarterly roadmap')).toBeNull();
  });

  it('matches notes by title (fuzzy/case-insensitive) and by tag, preferring title matches', async () => {
    notes.set([
      makeNote({ id: 1, title: 'Alpha log', tags: ['architecture'] }),
      makeNote({ id: 2, title: 'System Architecture', tags: ['docs'] }),
      makeNote({ id: 3, title: 'Unrelated entry', tags: ['misc'] }),
    ]);

    render(CommandPalette);
    await openPalette();

    const input = screen.getByRole('combobox');
    await fireEvent.input(input, { target: { value: 'arch' } });
    await tick();

    const options = screen.getAllByRole('option').map((el) => el.textContent ?? '');
    const titleIdx = options.findIndex((text) => text.includes('System Architecture'));
    const tagIdx = options.findIndex((text) => text.includes('Alpha log'));

    expect(titleIdx).toBeGreaterThanOrEqual(0);
    expect(tagIdx).toBeGreaterThan(titleIdx);
    expect(screen.queryByText('Unrelated entry')).toBeNull();

    // Fuzzy subsequence on title still works.
    await fireEvent.input(input, { target: { value: 'syar' } });
    await tick();
    expect(await screen.findByText('System Architecture')).toBeTruthy();
  });

  it('stays fast across keystrokes on a large 600-note corpus without scanning bodies', async () => {
    let contentReads = 0;
    const largeBody = 'Lorem ipsum dolor sit amet. '.repeat(600); // ~16.8 KB per note
    const corpus: Note[] = Array.from({ length: 600 }, (_, i) => {
      const n = makeNote({
        id: i + 1,
        title: i === 550 ? 'Needle Architecture Spec' : `Daily Journal Entry ${i + 1}`,
        tags: i === 550 ? ['needle', 'perf'] : [`tag-${i % 25}`],
      });
      Object.defineProperty(n, 'content', {
        configurable: true,
        enumerable: true,
        get() {
          contentReads++;
          return largeBody;
        },
      });
      return n;
    });
    notes.set(corpus);

    render(CommandPalette);
    await openPalette();

    const input = screen.getByRole('combobox');
    const keystrokes = ['n', 'ne', 'nee', 'need', 'needl', 'needle'];
    const start = performance.now();
    for (const value of keystrokes) {
      await fireEvent.input(input, { target: { value } });
      await tick();
    }
    const elapsedMs = performance.now() - start;

    expect(contentReads).toBe(0);
    expect(await screen.findByText('Needle Architecture Spec')).toBeTruthy();
    // Generous ceiling for CI/jsdom while still catching O(corpus) regressions.
    expect(elapsedMs).toBeLessThan(1000);
  });
});
