import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, waitFor, createEvent } from '@testing-library/svelte';
import { get } from 'svelte/store';
import type { CalendarTask } from '$lib/api';

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    google: {
      calendarEvents: vi.fn(),
      calendarStatus: vi.fn(),
      calendars: vi.fn(),
    },
    calendarTasks: {
      list: vi.fn(),
      dayMetrics: vi.fn(),
      create: vi.fn(),
      update: vi.fn(),
      toggleDone: vi.fn(),
      remove: vi.fn(),
    },
    goals: { list: vi.fn() },
    ai: { planSuggest: vi.fn() },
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

import CalendarPage from './+page.svelte';
import { appHeaderTabs } from '$lib/stores/appHeader';
import { notificationHistory } from '$lib/stores/notifications';
import { click, fill, find, need } from '$lib/testing/dom';
import { makeCalendarTask } from '$lib/testing/fixtures';
import { setPage } from '$lib/testing/kitState';
import { localDayKey } from '$lib/utils/date';

const CREATE = '.day-detail button.create-btn';

let tasks: CalendarTask[];

async function openCalendar(connected = true) {
  apiMock.google.calendarStatus.mockResolvedValue({
    connected,
    calendars: 0,
    cached_events: 0,
    last_synced_at: connected ? new Date().toISOString() : null,
  });
  render(CalendarPage);
  await waitFor(() => expect(find('.loading-state')).toBeNull());
}

async function openToday() {
  await openCalendar();
  // Today is selected on entry — the detail panel is already open.
  await waitFor(() => need(CREATE));
}

beforeEach(() => {
  cleanup();
  vi.clearAllMocks();
  localStorage.clear();
  sessionStorage.clear();
  notificationHistory.set([]);
  setPage('/calendar');

  tasks = [];
  apiMock.google.calendarEvents.mockResolvedValue([]);
  apiMock.google.calendars.mockResolvedValue([]);
  apiMock.goals.list.mockResolvedValue([]);
  apiMock.calendarTasks.dayMetrics.mockResolvedValue([]);
  apiMock.calendarTasks.list.mockImplementation(async (query: { unscheduled?: boolean }) =>
    tasks.filter((task) => (task.date === null) === Boolean(query.unscheduled))
  );
  apiMock.calendarTasks.create.mockImplementation(async (body: Partial<CalendarTask>) =>
    makeCalendarTask(99, body.title ?? '', body)
  );
  apiMock.calendarTasks.update.mockImplementation(
    async (id: number, body: Partial<CalendarTask>) => ({
      ...tasks.find((task) => task.id === id),
      ...body,
    })
  );
  apiMock.calendarTasks.toggleDone.mockImplementation(async (id: number) => ({
    ...tasks.find((task) => task.id === id),
    done: true,
  }));
  apiMock.calendarTasks.remove.mockResolvedValue(undefined);
});

describe('/calendar — views', () => {
  it('shows the empty state when Google is not linked and there are no tasks', async () => {
    await openCalendar(false);
    expect(need('.empty-state-title').textContent).toBe('Google no está conectado');
    expect(find('.day-grid')).toBeNull();
  });

  it('renders the month grid with today highlighted', async () => {
    await openCalendar();
    expect(document.querySelectorAll('.weekday-row .weekday')).toHaveLength(7);
    expect(document.querySelectorAll('.day-grid .day-cell').length).toBeGreaterThanOrEqual(28);
    expect(document.querySelectorAll('.day-cell.today')).toHaveLength(1);
  });

  it('switches between month, week and agenda from the header tabs', async () => {
    await openCalendar();
    expect(get(appHeaderTabs)?.activeId).toBe('month');

    get(appHeaderTabs)?.onSelect('week');
    await waitFor(() => expect(document.querySelectorAll('.time-grid .tg-col')).toHaveLength(7));
    expect(get(appHeaderTabs)?.activeId).toBe('week');

    get(appHeaderTabs)?.onSelect('agenda');
    // Days without items collapse, so an empty range shows only its caption (#2091).
    await waitFor(() => need('.agenda-view'));

    get(appHeaderTabs)?.onSelect('month');
    await waitFor(() => need('.day-grid'));
  });

  it('selects today on entry and moves the selection on click', async () => {
    await openCalendar();
    expect(need('.day-cell.today').classList.contains('selected')).toBe(true);
    expect(find(CREATE)).not.toBeNull();
    const heading = need('.day-detail h4').textContent;

    await click('.day-cell:not(.out):not(.today)');
    await waitFor(() =>
      expect(need('.day-cell.today').classList.contains('selected')).toBe(false)
    );
    expect(need('.day-detail h4').textContent).not.toBe(heading);
    expect(find(CREATE)).not.toBeNull();
  });
});

describe('/calendar — tasks', () => {
  const today = localDayKey(new Date());

  it('creates a task on the selected day through the full editor', async () => {
    await openToday();
    await click(CREATE);
    await waitFor(() => need('.editor-form'));
    await fill('.editor-form input[aria-label="Título de la tarea"]', 'Escribir tests');
    await click('.editor-form button.editor-save');
    await waitFor(() => need('.day-detail .event-summary', 'Escribir tests'));
    expect(apiMock.calendarTasks.create).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Escribir tests', date: today }),
      { silent: true }
    );
  });

  it('renames a task inline', async () => {
    tasks = [makeCalendarTask(1, 'Original', { date: today })];
    await openToday();
    await click('.day-detail button.event-summary', 'Original');
    await waitFor(() => need('.editor-form'));
    await fill('.editor-form input[aria-label="Título de la tarea"]', 'Renombrada');
    await click('.editor-form button.editor-save');
    await waitFor(() => need('.day-detail .event-summary', 'Renombrada'));
  });

  it('completes a task', async () => {
    tasks = [makeCalendarTask(1, 'Pendiente', { date: today })];
    await openToday();
    await click('.day-detail button[aria-label="Completar tarea"]');
    await waitFor(() =>
      expect(need('.day-detail .event-item', 'Pendiente').classList.contains('done')).toBe(true)
    );
  });

  it('deletes a task', async () => {
    tasks = [makeCalendarTask(1, 'Sobrante', { date: today })];
    await openToday();
    await click('.day-detail .event-item button[aria-label="Eliminar"]');
    await waitFor(() => expect(find('.day-detail .event-item')).toBeNull());
    expect(apiMock.calendarTasks.remove.mock.calls[0][0]).toBe(1);
  });

  it('adds an unscheduled task from the tray', async () => {
    await openCalendar();
    await fill('.tray-add-input', 'Algún día');
    await click('.tray-add button[aria-label="Añadir tarea"]');
    await waitFor(() => need('.unscheduled-tray .tray-task', 'Algún día'));
    expect(apiMock.calendarTasks.create).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Algún día', date: null })
    );
  });

  it('returns a scheduled task to the tray when dropped there', async () => {
    tasks = [makeCalendarTask(1, 'Mover', { date: today })];
    await openCalendar();
    await fireEvent.dragStart(need('.day-cell .chip', 'Mover'));
    await fireEvent.drop(need('.unscheduled-tray'));
    await waitFor(() => need('.unscheduled-tray .tray-task', 'Mover'));
  });
});

describe('/calendar — timed drag & drop', () => {
  const today = localDayKey(new Date());
  const PX_PER_HOUR = 40;

  /** jsdom has no layout: the column spans 24h from y=0, blocks sit at `blockTop`. */
  function mockLayout(blockTop = 0) {
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
      this: HTMLElement
    ) {
      return this.classList.contains('tg-block')
        ? new DOMRect(0, blockTop, 100, PX_PER_HOUR)
        : new DOMRect(0, 0, 100, 24 * PX_PER_HOUR);
    });
  }

  function drag(type: 'dragStart' | 'dragOver' | 'drop', el: Element, hour = 0) {
    const event = createEvent[type](el);
    Object.defineProperty(event, 'clientY', { value: hour * PX_PER_HOUR });
    return fireEvent(el, event);
  }

  async function openDay() {
    await openCalendar();
    get(appHeaderTabs)?.onSelect('day');
    await waitFor(() => need('.tg-col'));
  }

  afterEach(() => vi.restoreAllMocks());

  it('moves a block to the dropped hour, keeping its duration', async () => {
    tasks = [
      makeCalendarTask(1, 'Bloque', { date: today, start_time: '17:00:00', end_time: '18:30:00' }),
    ];
    mockLayout(17 * PX_PER_HOUR);
    await openDay();
    // Grabbed half an hour below its top edge.
    await drag('dragStart', need('.tg-block', 'Bloque'), 17.5);
    await drag('dragOver', need('.tg-col'), 14.75);
    expect(need('.tg-preview').textContent?.trim()).toBe('14:15–15:45');
    await drag('drop', need('.tg-col'), 14.75);
    expect(apiMock.calendarTasks.update).toHaveBeenCalledWith(
      1,
      {
        date: today,
        start_time: '14:15:00',
        end_time: '15:45:00',
      },
      { silent: true }
    );
    expect(find('.tg-preview')).toBeNull();
  });

  it('gives an unscheduled task the hour it is dropped on', async () => {
    tasks = [makeCalendarTask(1, 'Suelta')];
    mockLayout();
    await openDay();
    await drag('dragStart', need('.unscheduled-tray .tray-task', 'Suelta'));
    await drag('drop', need('.tg-col'), 14.5);
    expect(apiMock.calendarTasks.update).toHaveBeenCalledWith(
      1,
      {
        date: today,
        start_time: '14:30:00',
        end_time: null,
      },
      { silent: true }
    );
  });

  it('clears the time when dropped on the all-day strip', async () => {
    tasks = [makeCalendarTask(1, 'Bloque', { date: today, start_time: '17:00:00' })];
    mockLayout(17 * PX_PER_HOUR);
    await openDay();
    await drag('dragStart', need('.tg-block', 'Bloque'), 17);
    await drag('drop', need('.tg-allday-cell'));
    expect(apiMock.calendarTasks.update).toHaveBeenCalledWith(
      1,
      {
        date: today,
        start_time: null,
        end_time: null,
      },
      { silent: true }
    );
  });
});

describe('/calendar — AI disabled', () => {
  it('reports planning as unavailable and stays usable', async () => {
    apiMock.ai.planSuggest.mockResolvedValue({
      suggestions: [],
      available: false,
      reason: 'disabled',
    });
    await openCalendar();
    await click('button.plan-btn');
    await waitFor(() =>
      expect(get(notificationHistory)[0]?.message).toContain(
        'La planificación con IA no está configurada'
      )
    );
    // Today stays selected — the detail panel remains usable.
    expect(find(CREATE)).not.toBeNull();
  });
});
