import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, waitFor } from '@testing-library/svelte';
import { tick } from 'svelte';
import { get } from 'svelte/store';
import type { Note } from '$lib/api';

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    notes: {
      list: vi.fn(),
      get: vi.fn(),
      create: vi.fn(),
      update: vi.fn(),
      delete: vi.fn(),
      backlinks: vi.fn(),
      similar: vi.fn(),
    },
    folders: { list: vi.fn() },
    stats: { system: vi.fn() },
    config: { get: vi.fn() },
  },
}));

vi.mock('$app/state', () => import('$lib/testing/kitState'));
vi.mock('$app/navigation', () => import('$lib/testing/kitNavigation'));
vi.mock('$app/paths', () => import('$lib/testing/kitPaths'));
vi.mock('$lib/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('$lib/api')>();
  const { mockApi } = await import('$lib/testing/apiMock');
  return { ...mod, api: mockApi(mod.api, apiMock) };
});

import NotesPage from './+page.svelte';
import { goto } from '$app/navigation';
import { bulkMode, loadNotes, notes } from '$lib/stores/notes';
import { resetNotesUiState, sortMode } from '$lib/stores/notesUi';
import { click, fill, find, need } from '$lib/testing/dom';
import { makeNote } from '$lib/testing/fixtures';
import { completeNavigation } from '$lib/testing/kitNavigation';
import { setPage } from '$lib/testing/kitState';

const EDITOR_TIMEOUT = { timeout: 10_000 };

const fixture = () => [
  makeNote(1, 'Track Aws', { updated_at: '2026-01-03T00:00:00' }),
  makeNote(2, 'Rust ownership', { updated_at: '2026-01-02T00:00:00' }),
  makeNote(3, 'Track Kubernetes', { updated_at: '2026-01-01T00:00:00' }),
];

const rowTitles = () =>
  [...document.querySelectorAll('.file-row .file-name')].map((el) => el.textContent?.trim());

async function renderPage(path = '/notes') {
  setPage(path);
  render(NotesPage);
  await waitFor(() => expect(document.querySelectorAll('.file-row').length).toBe(3));
  // The page restores the last open note one frame after mounting.
  await new Promise((resolve) => requestAnimationFrame(resolve));
}

async function openEditor(title = 'Track Aws') {
  await renderPage();
  await click('.file-row', title);
  await waitFor(() => need('.editor-shell .title-input'), EDITOR_TIMEOUT);
}

beforeEach(async () => {
  vi.clearAllMocks();
  resetNotesUiState();
  bulkMode.set(false);
  sortMode.set('edit-new');

  const stored = fixture();
  const byId = (id: number) => stored.find((n) => n.id === id) as Note;
  apiMock.notes.list.mockResolvedValue(stored);
  apiMock.notes.get.mockImplementation(async (id: number) => byId(id));
  apiMock.notes.update.mockImplementation(async (id: number, patch: Partial<Note>) => ({
    ...byId(id),
    ...patch,
    gamification: { xp_awarded: 0, total_xp: 0 },
  }));
  apiMock.notes.backlinks.mockResolvedValue([]);
  apiMock.notes.similar.mockResolvedValue([]);
  apiMock.folders.list.mockResolvedValue({ folders: [] });
  apiMock.stats.system.mockResolvedValue({ notes: 3 });
  apiMock.config.get.mockResolvedValue({ obsidian_vault_path: '', daily_notes_folder: '' });
  // The store keeps its loaded flag for the module's lifetime.
  await loadNotes(undefined, true);
  localStorage.clear();
  sessionStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('/notes — list', () => {
  it('lists every note with its count', async () => {
    await renderPage();
    expect(rowTitles()).toEqual(['Track Aws', 'Rust ownership', 'Track Kubernetes']);
    await waitFor(() => expect(need('.list-meta').textContent).toMatch(/3\s+notas/));
  });

  it('filters by search, shows the empty state on no match and restores on clear', async () => {
    await renderPage();
    const search = 'input.search-input[placeholder="Buscar..."]';

    await fill(search, 'Track');
    await waitFor(() => expect(rowTitles()).toEqual(['Track Aws', 'Track Kubernetes']));

    await fill(search, 'zzz_no_match');
    await waitFor(() => expect(rowTitles()).toEqual([]));
    expect(find('.empty-msg')).not.toBeNull();

    await fill(search, '');
    await waitFor(() => expect(rowTitles()).toHaveLength(3));
  });
});

describe('/notes — toolbar', () => {
  it('exposes every action', async () => {
    await renderPage();
    for (const label of [
      'Crear nota',
      'Crear carpeta',
      'Cambiar orden',
      'Comprimir todo',
      'Modo selección múltiple',
    ]) {
      expect(find(`button[aria-label="${label}"]`), label).not.toBeNull();
    }
  });

  it('opens a blank editor from the create button', async () => {
    await renderPage();
    await click('button[aria-label="Crear nota"]');
    await waitFor(() => need('.editor-shell .title-input'), EDITOR_TIMEOUT);
    expect(need<HTMLInputElement>('.title-input').value).toBe('');
    expect(find('.toolbar-btn.danger-btn')).toBeNull();
  });

  it('sorts the list from the order menu', async () => {
    await renderPage();
    await click('button[aria-label="Cambiar orden"]');
    await click('#notes-sort-menu .sort-btn', '(A-Z)');
    await waitFor(() =>
      expect(rowTitles()).toEqual(['Rust ownership', 'Track Aws', 'Track Kubernetes'])
    );
    expect(find('#notes-sort-menu')).toBeNull();
  });

  it('toggles bulk selection', async () => {
    await renderPage();
    const toggle = need('button[aria-label="Modo selección múltiple"]');
    await fireEvent.click(toggle);
    expect(toggle.getAttribute('aria-pressed')).toBe('true');
    expect(find('.select-all')).not.toBeNull();
    await fireEvent.click(toggle);
    expect(toggle.getAttribute('aria-pressed')).toBe('false');
    expect(find('.select-all')).toBeNull();
  });
});

describe('/notes — opening and closing the editor', () => {
  it('opens the clicked note and records it in the URL', async () => {
    await openEditor('Rust ownership');
    expect(need<HTMLInputElement>('.title-input').value).toBe('Rust ownership');
    expect(goto).toHaveBeenCalledWith('/notes?id=2', { reset: false });
  });

  it('closes with the close button', async () => {
    await openEditor();
    await click('.toolbar-btn[aria-label="Cerrar"]');
    await waitFor(() => expect(find('.editor-shell')).toBeNull());
    expect(goto).toHaveBeenLastCalledWith('/notes');
  });

  // Kit 3 never delivers the initial load to afterNavigate, so ?id= has to be
  // consumed on mount.
  it('opens a direct ?id= deep link', async () => {
    await renderPage('/notes?id=3');
    await waitFor(
      () => expect(need<HTMLInputElement>('.title-input').value).toBe('Track Kubernetes'),
      EDITOR_TIMEOUT
    );
  });

  it('follows ?id= on client-side navigation', async () => {
    await renderPage();
    completeNavigation('/notes?id=2');
    await waitFor(
      () => expect(need<HTMLInputElement>('.title-input').value).toBe('Rust ownership'),
      EDITOR_TIMEOUT
    );
  });
});

describe('/notes — note editor', () => {
  it('renders the editing chrome without a manual save button', async () => {
    await openEditor();
    for (const label of [
      'Negrita',
      'Cursiva',
      'Título 1',
      'Enlace',
      'Eliminar nota',
      'Nota anterior',
      'Siguiente nota',
    ]) {
      expect(find(`.toolbar-btn[aria-label="${label}"]`), label).not.toBeNull();
    }
    expect(find('.tag-input')).not.toBeNull();
    expect(find('.toolbar .stat')).not.toBeNull();
    expect(find('.toolbar-btn', 'Exportar')).not.toBeNull();
    expect(find('.toolbar-btn.save-btn')).toBeNull();
  });

  it('autosaves a title edit after the debounce', async () => {
    await openEditor();
    vi.useFakeTimers();
    await fill('.title-input', 'Track Aws v2');
    expect(find('.unsaved-indicator')).not.toBeNull();
    expect(apiMock.notes.update).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(2000);
    expect(apiMock.notes.update).toHaveBeenCalledWith(
      1,
      expect.objectContaining({ title: 'Track Aws v2' })
    );
    await tick();
    expect(find('.save-state.saved')).not.toBeNull();
    expect(get(notes).find((n) => n.id === 1)?.title).toBe('Track Aws v2');
  });

  it('adds a tag with Enter', async () => {
    await openEditor();
    await fill('.tag-input', 'cloud');
    await fireEvent.keyDown(need('.tag-input'), { key: 'Enter' });
    await waitFor(() => expect(find('.tag-chip', 'cloud')).not.toBeNull());
  });

  it('toggles preview mode', async () => {
    await openEditor();
    await click('.toolbar-btn', 'Vista previa');
    await waitFor(() => expect(find('.preview')).not.toBeNull());
    await click('.toolbar-btn[aria-label="Vista previa"]');
    await waitFor(() => expect(find('.preview')).toBeNull());
  });

  it('enters zen mode and leaves it with Escape', async () => {
    await openEditor();
    await click('.toolbar-btn[aria-label="Modo Zen"]');
    expect(need('.editor-shell').classList.contains('zen-mode')).toBe(true);
    await fireEvent.keyDown(window, { key: 'Escape' });
    expect(need('.editor-shell').classList.contains('zen-mode')).toBe(false);
  });

  it('offers the three export options', async () => {
    await openEditor();
    await click('.toolbar-btn', 'Exportar');
    const items = [...document.querySelectorAll('.export-dropdown-menu .dropdown-item')];
    expect(items.map((el) => el.textContent?.trim())).toEqual([
      expect.stringContaining('Descargar Markdown'),
      expect.stringContaining('Descargar HTML'),
      expect.stringContaining('Copiar Markdown'),
    ]);
  });

  it('asks before deleting and only deletes on confirmation', async () => {
    apiMock.notes.delete.mockResolvedValue({});
    await openEditor();
    const deleteButton = '.toolbar-btn.danger-btn[aria-label="Eliminar nota"]';

    await click(deleteButton);
    expect(need('.modal-title').textContent).toBe('Eliminar');
    expect(need('.delete-modal-desc').textContent).toBe('Esta acción no se puede deshacer.');
    await click('.modal .btn-ghost', 'Cancelar');
    await waitFor(() => expect(find('.modal-overlay')).toBeNull());
    expect(apiMock.notes.delete).not.toHaveBeenCalled();

    await click(deleteButton);
    await click('.modal .btn-danger');
    await waitFor(() => expect(find('.editor-shell')).toBeNull());
    expect(apiMock.notes.delete).toHaveBeenCalledWith(1);
  });

  it('walks the visited-note history with previous/next', async () => {
    await openEditor();
    const title = () => need<HTMLInputElement>('.title-input').value;
    const isDisabled = (label: string) =>
      need<HTMLButtonElement>(`.toolbar-btn[aria-label="${label}"]`).disabled;
    expect(isDisabled('Nota anterior')).toBe(true);
    expect(isDisabled('Siguiente nota')).toBe(true);

    await click('.file-row', 'Rust ownership');
    await waitFor(() => expect(title()).toBe('Rust ownership'));
    await click('.toolbar-btn[aria-label="Nota anterior"]');
    await waitFor(() => expect(title()).toBe('Track Aws'));
    await click('.toolbar-btn[aria-label="Siguiente nota"]');
    await waitFor(() => expect(title()).toBe('Rust ownership'));
  });

  it('opens and closes the icon customizer', async () => {
    await openEditor();
    await click('.note-icon-btn[aria-label="Personalizar icono"]');
    await waitFor(() => expect(find('.folder-modal-title', 'Personalizar icono')).not.toBeNull());
    await click('.folder-modal-btns button', 'Cerrar');
    await waitFor(() => expect(find('.folder-modal-title')).toBeNull());
  });
});
