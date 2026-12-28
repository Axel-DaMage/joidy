import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, waitFor } from '@testing-library/svelte';
import type { PersonalStreak } from '$lib/api';

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    personalStreaks: {
      list: vi.fn(),
      stats: vi.fn(),
      checkin: vi.fn(),
      delete: vi.fn(),
    },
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

import StreaksPage from './+page.svelte';
import { click, fill, find, need } from '$lib/testing/dom';
import { makeStreak } from '$lib/testing/fixtures';
import { setPage } from '$lib/testing/kitState';

const LAZY_TIMEOUT = { timeout: 10_000 };

const names = () =>
  [...document.querySelectorAll('.streak-item .item-name')].map((el) => el.textContent);
const row = (name: string) => need('.streak-item', name);

beforeEach(async () => {
  cleanup();
  vi.clearAllMocks();
  localStorage.clear();
  sessionStorage.clear();
  setPage('/streaks');

  const streaks: PersonalStreak[] = [
    makeStreak(1, 'Drink Water'),
    makeStreak(2, 'Read'),
    makeStreak(3, 'Ritual Diario', { is_system: true, system_key: 'daily_ritual' }),
    makeStreak(4, 'Old habit', { is_archived: true }),
  ];
  apiMock.personalStreaks.list.mockResolvedValue(streaks);
  apiMock.personalStreaks.checkin.mockImplementation(async (id: number) => ({
    ...streaks.find((s) => s.id === id),
    today_checked: true,
    current_streak: 4,
  }));
  apiMock.personalStreaks.delete.mockResolvedValue(undefined);
  apiMock.personalStreaks.stats.mockResolvedValue({
    total_active: 3,
    total_archived: 1,
    longest_ever: 5,
    longest_name: 'Drink Water',
    total_checkins: 40,
    checkin_rate: 0,
    days_tracked: 10,
  });
  render(StreaksPage);
  await waitFor(() => expect(names()).toHaveLength(3));
});

describe('/streaks — list', () => {
  it('shows the header, main controls and global summary', async () => {
    expect(need('.list-title').textContent).toMatch(/rachas/i);
    expect(find('button[aria-label="Crear nueva racha"]')).not.toBeNull();
    await waitFor(() => {
      const summary = need('.no-selection').textContent ?? '';
      expect(summary).toMatch(/resumen\s+global/i);
      expect(summary).toMatch(/3\s+Activas/i);
      expect(summary).toMatch(/1\s+Archivadas/i);
      expect(summary).toMatch(/r[ée]cord/i);
    });
  });

  it('filters by name', async () => {
    await fill('input[placeholder="Buscar racha..."]', 'drink');
    await waitFor(() => expect(names()).toEqual(['Drink Water']));
    await fill('input[placeholder="Buscar racha..."]', 'zzz_no_match');
    await waitFor(() => expect(names()).toEqual([]));
  });

  it('toggles between active and archived streaks', async () => {
    await click('button[aria-label="Ver rachas archivadas"]');
    await waitFor(() => expect(names()).toEqual(['Old habit']));
    await click('button[aria-label="Volver a rachas activas"]');
    await waitFor(() => expect(names()).toHaveLength(3));
  });

  it('pins the system streak first with locked controls (#1815)', async () => {
    expect(names()[0]).toBe('Ritual Diario');
    const system = row('Ritual Diario');
    expect(system.dataset.system).toBe('true');
    expect(system.querySelector('.system-badge')).not.toBeNull();
    expect(system.querySelector('button[aria-label*="Eliminar racha"]')).toBeNull();
    expect(system.querySelector<HTMLButtonElement>('.item-action-btn.locked')?.disabled).toBe(true);

    system.querySelector<HTMLButtonElement>('.streak-item-main')?.click();
    await waitFor(() => expect(need<HTMLButtonElement>('.counter-ring').disabled).toBe(true));
  });
});

describe('/streaks — detail panel', () => {
  it('shows the selected streak and returns to the summary', async () => {
    await click('.streak-item-main', 'Drink Water');
    await waitFor(() => expect(need('.detail-content').getAttribute('aria-label')).toBe('Drink Water'));
    const labels = [...document.querySelectorAll('.metric .label')].map((el) => el.textContent);
    expect(labels).toEqual(['Actual', 'Mejor', 'Check-ins']);

    await click('.detail-actions button[aria-label="Volver al menú"]');
    await waitFor(() => expect(find('.detail-content')).toBeNull());
  });

  it('checks in once and disables the ring for the day', async () => {
    await click('.streak-item-main', 'Drink Water');
    await waitFor(() => need('.counter-ring'));
    await click('.counter-ring');
    await waitFor(() => expect(need<HTMLButtonElement>('.counter-ring').disabled).toBe(true));
    expect(need('.counter-num').textContent).toBe('4');
    expect(apiMock.personalStreaks.checkin).toHaveBeenCalledExactlyOnceWith(1, {
      check_date: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/),
    });
  });
});

describe('/streaks — bulk actions', () => {
  it('checks in every eligible streak, skipping system and archived ones', async () => {
    await click('.welcome-actions button', 'Check-in de todas');
    await waitFor(() =>
      expect(need<HTMLButtonElement>('.welcome-actions button', 'Check-in de todas').disabled).toBe(true)
    );
    expect(apiMock.personalStreaks.checkin.mock.calls.map(([id]) => id)).toEqual([1, 2]);
  });

  it('opens a random streak', async () => {
    await click('.welcome-actions button', 'Racha random');
    await waitFor(() => expect(names()).toContain(need('.detail-content').getAttribute('aria-label')));
  });
});

describe('/streaks — modals', () => {
  it('opens and cancels the create modal', async () => {
    await click('button[aria-label="Crear nueva racha"]');
    await waitFor(() => need('.modal-panel'), LAZY_TIMEOUT);
    expect(need('.modal-title').textContent).toMatch(/nueva racha/i);
    expect(find('#streak-modal-name')).not.toBeNull();
    expect(find('.modal-footer button', 'Crear Racha')).not.toBeNull();
    await click('.modal-footer button', 'Cancelar');
    await waitFor(() => expect(find('.modal-panel')).toBeNull());
  });

  it('opens the edit modal prefilled', async () => {
    row('Read').querySelector<HTMLButtonElement>('button[aria-label*="Editar racha"]')?.click();
    await waitFor(() => need('.modal-panel'), LAZY_TIMEOUT);
    expect(need('.modal-title').textContent).toMatch(/editar racha/i);
    expect(need<HTMLInputElement>('#streak-modal-name').value).toBe('Read');
  });

  it('asks before deleting and keeps the streak on cancel', async () => {
    row('Read').querySelector<HTMLButtonElement>('button[aria-label*="Eliminar racha"]')?.click();
    await waitFor(() => need('.delete-modal'));
    expect(need('.delete-modal').textContent).toContain('Esta acción no se puede deshacer.');
    await click('.delete-modal .btn-cancel');
    await waitFor(() => expect(find('.delete-modal')).toBeNull());
    expect(apiMock.personalStreaks.delete).not.toHaveBeenCalled();
    expect(names()).toContain('Read');
  });
});
