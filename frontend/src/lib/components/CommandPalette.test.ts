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
