import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup, fireEvent } from '@testing-library/svelte';
import { tick } from 'svelte';

vi.mock('./DynamicIcon.svelte', () => ({ default: () => null }));

import GithubWidget from './GithubWidget.svelte';

function makeIssue(id: number, state: string, title: string) {
  return {
    id,
    number: id,
    title,
    repo: 'acme/repo',
    url: `https://github.com/acme/repo/issues/${id}`,
    state,
  };
}

function makePr(id: number, state: string, merged_at: string | null = null, title = `PR ${id}`) {
  return {
    id,
    number: id,
    title,
    repo: 'acme/repo',
    url: `https://github.com/acme/repo/pull/${id}`,
    state,
    merged_at,
  };
}

const ISSUES = [
  makeIssue(1, 'open', 'Fix login flow'),
  makeIssue(2, 'closed', 'Deploy pipeline broken'),
];

const PRS = [
  makePr(10, 'open'),
  makePr(11, 'closed', '2026-01-02T00:00:00Z'),
];

// #1670 — secondary filters live behind an overflow toggle; open the popover
// before querying its rows.
async function openFilters(container: HTMLElement) {
  fireEvent.click(container.querySelector('.gh-filter-toggle')!);
  await tick();
}

function stateButtons(container: HTMLElement) {
  const rows = container.querySelectorAll('.gh-filters-stack .gh-filters');
  return rows[rows.length - 1].querySelectorAll('button');
}

async function clickState(container: HTMLElement, index: number) {
  await openFilters(container);
  fireEvent.click(stateButtons(container)[index]);
  await tick();
}

describe('GithubWidget — filtros de estado y búsqueda (#1094)', () => {
  beforeEach(() => {
    cleanup();
  });

  it('muestra todos los items por defecto (estado = Todas)', () => {
    const { container } = render(GithubWidget, {
      githubConnected: true,
      githubIssues: ISSUES,
      githubPRs: PRS,
      onSetFilter: vi.fn(),
      onSetType: vi.fn(),
    });
    expect(container.querySelectorAll('.gh-item').length).toBe(4);
  });

  it('filtra por Abiertas', async () => {
    const { container } = render(GithubWidget, {
      githubConnected: true,
      githubIssues: ISSUES,
      githubPRs: PRS,
      onSetFilter: vi.fn(),
      onSetType: vi.fn(),
    });
    await clickState(container, 1);
    expect(container.querySelectorAll('.gh-item').length).toBe(2);
  });

  it('filtra por Cerradas excluyendo PRs mergeados', async () => {
    const { container } = render(GithubWidget, {
      githubConnected: true,
      githubIssues: ISSUES,
      githubPRs: PRS,
      onSetFilter: vi.fn(),
      onSetType: vi.fn(),
    });
    await clickState(container, 2);
    const items = container.querySelectorAll('.gh-item');
    expect(items.length).toBe(1);
    expect(items[0].getAttribute('href')).toContain('/issues/2');
  });

  it('filtra por Mergeados', async () => {
    const { container } = render(GithubWidget, {
      githubConnected: true,
      githubIssues: ISSUES,
      githubPRs: PRS,
      onSetFilter: vi.fn(),
      onSetType: vi.fn(),
    });
    await clickState(container, 3);
    const items = container.querySelectorAll('.gh-item');
    expect(items.length).toBe(1);
    expect(items[0].getAttribute('href')).toContain('/pull/11');
  });

  it('busca por texto en título, repo y número', async () => {
    const { container } = render(GithubWidget, {
      githubConnected: true,
      githubIssues: ISSUES,
      githubPRs: PRS,
      onSetFilter: vi.fn(),
      onSetType: vi.fn(),
    });
    const input = container.querySelector('.gh-search') as HTMLInputElement;
    fireEvent.input(input, { target: { value: 'deploy' } });
    await tick();
    expect(container.querySelectorAll('.gh-item').length).toBe(1);
    fireEvent.input(input, { target: { value: '#10' } });
    await tick();
    const items = container.querySelectorAll('.gh-item');
    expect(items.length).toBe(1);
    expect(items[0].getAttribute('href')).toContain('/pull/10');
  });

  it('muestra mensaje cuando ningún item pasa los filtros', async () => {
    const { container } = render(GithubWidget, {
      githubConnected: true,
      githubIssues: ISSUES,
      githubPRs: PRS,
      onSetFilter: vi.fn(),
      onSetType: vi.fn(),
    });
    const input = container.querySelector('.gh-search') as HTMLInputElement;
    fireEvent.input(input, { target: { value: 'zzz-sin-coincidencias' } });
    await tick();
    expect(container.querySelectorAll('.gh-item').length).toBe(0);
    expect(container.querySelector('.github-list .empty-state')).not.toBeNull();
  });

  // #1164 — ghState/ghSearch son props bindeables: el dashboard las restaura
  // de UserSettings y el widget debe respetarlas al montar.
  it('respeta ghState y ghSearch restaurados por el padre', () => {
    const { container } = render(GithubWidget, {
      githubConnected: true,
      githubIssues: ISSUES,
      githubPRs: PRS,
      ghState: 'open',
      ghSearch: 'login',
      onSetFilter: vi.fn(),
      onSetType: vi.fn(),
    });
    const items = container.querySelectorAll('.gh-item');
    expect(items.length).toBe(1);
    expect(items[0].getAttribute('href')).toContain('/issues/1');
  });
});

describe('GithubWidget — visual refactor (#1670)', () => {
  beforeEach(() => {
    cleanup();
  });

  function baseProps(extra: Record<string, unknown> = {}) {
    return {
      githubConnected: true,
      githubIssues: ISSUES,
      githubPRs: PRS,
      onSetFilter: vi.fn(),
      onSetType: vi.fn(),
      ...extra,
    };
  }

  it('mantiene los filtros secundarios ocultos tras un toggle de overflow', async () => {
    const { container } = render(GithubWidget, baseProps());
    // Por defecto no hay menú ni botonera visible — solo tabs + búsqueda + toggle.
    expect(container.querySelector('.gh-filter-menu')).toBeNull();
    const toggle = container.querySelector('.gh-filter-toggle') as HTMLButtonElement;
    expect(toggle).not.toBeNull();
    expect(toggle.getAttribute('aria-expanded')).toBe('false');

    fireEvent.click(toggle);
    await tick();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    const menu = container.querySelector('.gh-filter-menu');
    expect(menu).not.toBeNull();
    // Tres grupos (tipo, origen, estado) con sus botoneras completas.
    expect(menu!.querySelectorAll('.gh-filter-group').length).toBe(3);
    expect(menu!.querySelectorAll('.filter-btn').length).toBe(9);

    // Escape cierra el popover.
    fireEvent.keyDown(window, { key: 'Escape' });
    await tick();
    expect(container.querySelector('.gh-filter-menu')).toBeNull();
  });

  it('mueve el foco al diálogo de filtros al abrir y lo devuelve al toggle al cerrar (#2056)', async () => {
    const { container } = render(GithubWidget, baseProps());
    const toggle = container.querySelector('.gh-filter-toggle') as HTMLButtonElement;
    toggle.focus();

    fireEvent.click(toggle);
    await tick();
    await tick();

    const menu = container.querySelector('#gh-filter-menu') as HTMLElement;
    expect(menu).not.toBeNull();
    expect(menu.contains(document.activeElement)).toBe(true);

    // Escape closes and restores focus to the toggle button.
    fireEvent.keyDown(window, { key: 'Escape' });
    await tick();
    expect(container.querySelector('#gh-filter-menu')).toBeNull();
    expect(document.activeElement).toBe(toggle);

    // Reopen and close via backdrop click — focus also returns to the toggle.
    fireEvent.click(toggle);
    await tick();
    await tick();
    expect(container.querySelector('#gh-filter-menu')!.contains(document.activeElement)).toBe(true);

    fireEvent.click(container.querySelector('.gh-filter-backdrop')!);
    await tick();
    expect(container.querySelector('#gh-filter-menu')).toBeNull();
    expect(document.activeElement).toBe(toggle);

    // If focus already left the popover (e.g. Shift+Tab into search), Escape
    // closes the popover without stealing focus back to the toggle.
    fireEvent.click(toggle);
    await tick();
    const search = container.querySelector('.gh-search') as HTMLInputElement;
    search.focus();
    expect(document.activeElement).toBe(search);

    fireEvent.keyDown(window, { key: 'Escape' });
    await tick();
    expect(container.querySelector('#gh-filter-menu')).toBeNull();
    expect(document.activeElement).toBe(search);
  });

  it('marca el toggle con un punto cuando hay filtros activos', () => {
    const { container } = render(GithubWidget, baseProps({ ghType: 'prs' }));
    expect(container.querySelector('.gh-filter-toggle .gh-filter-dot')).not.toBeNull();
  });

  it('renderiza notas recientes como filas limpias (.rn-item) en su tab', () => {
    const notes = [
      {
        id: 1,
        title: 'Nota uno',
        content: '',
        source: 'vault',
        source_path: 'a/uno.md',
        tags: [],
        created_at: '2026-01-01T10:00:00Z',
        updated_at: '2026-01-02T10:00:00Z',
      },
      {
        id: 2,
        title: 'Nota dos',
        content: '',
        source: 'vault',
        source_path: 'a/dos.md',
        tags: [],
        created_at: '2026-01-03T10:00:00Z',
        updated_at: '2026-01-03T10:00:00Z',
      },
    ];
    const { container } = render(
      GithubWidget,
      baseProps({ activeTab: 'recent-notes', recentNotes: notes })
    );
    const rows = container.querySelectorAll('.recent-notes-list .rn-item');
    expect(rows.length).toBe(2);
    expect(rows[0].querySelector('.rn-title')!.textContent).toBe('Nota uno');
    // Sin NoteCard ni tarjetas multi-columna: solo filas.
    expect(container.querySelector('.note-card')).toBeNull();
  });

  it('muestra la carpeta vault-relativa (.rn-folder) junto al título', () => {
    const notes = [
      {
        id: 1,
        title: 'Nota en carpeta',
        content: '',
        source: 'vault',
        source_path: '/vault/Diario/2024-01-01.md',
        tags: [],
        created_at: '2026-01-01T10:00:00Z',
        updated_at: '2026-01-02T10:00:00Z',
      },
      {
        id: 2,
        title: 'Nota anidada',
        content: '',
        source: 'vault',
        source_path: '/vault/Proyectos/Joidy/spec.md',
        tags: [],
        created_at: '2026-01-03T10:00:00Z',
        updated_at: '2026-01-03T10:00:00Z',
      },
    ];
    const { container } = render(
      GithubWidget,
      baseProps({ activeTab: 'recent-notes', recentNotes: notes })
    );
    const folders = container.querySelectorAll('.rn-item .rn-folder');
    expect(folders.length).toBe(2);
    expect(folders[0].textContent).toBe('Diario');
    expect(folders[1].textContent).toBe('Proyectos/Joidy');
  });

  it('omite .rn-folder para notas en la raíz del vault o sin source_path', () => {
    const notes = [
      {
        id: 1,
        title: 'Nota raíz',
        content: '',
        source: 'vault',
        source_path: '/vault/suelta.md',
        tags: [],
        created_at: '2026-01-01T10:00:00Z',
        updated_at: '2026-01-02T10:00:00Z',
      },
      {
        id: 2,
        title: 'Nota sin path',
        content: '',
        source: 'joidy',
        source_path: null,
        tags: [],
        created_at: '2026-01-03T10:00:00Z',
        updated_at: '2026-01-03T10:00:00Z',
      },
    ];
    const { container } = render(
      GithubWidget,
      baseProps({ activeTab: 'recent-notes', recentNotes: notes })
    );
    expect(container.querySelectorAll('.recent-notes-list .rn-item').length).toBe(2);
    expect(container.querySelector('.rn-folder')).toBeNull();
  });
});
