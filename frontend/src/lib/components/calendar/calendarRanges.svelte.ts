/**
 * View-range derivations for the calendar page (#1271): every view derives
 * its range from the single navigation anchor (`anchorKey`). i18n-dependent
 * labels stay in the page — `$t`/`$locale` auto-subscriptions only work in
 * `.svelte` files.
 */
import { parseLocalDate } from '$lib/utils/date';
import { addDays, monthCells, weekDayKeys, type CalendarView, type DayItem } from './types';

export const AGENDA_DAYS = 14;

export interface CalendarRangesDeps {
  getView: () => CalendarView;
  getAnchorKey: () => string;
  getItemsByDay: () => Map<string, DayItem[]>;
}

export function createCalendarRanges(deps: CalendarRangesDeps) {
  const anchorDate = $derived(parseLocalDate(deps.getAnchorKey()));
  const viewYear = $derived(anchorDate.getFullYear());
  const viewMonth = $derived(anchorDate.getMonth());
  const gridCells = $derived(monthCells(viewYear, viewMonth));
  const weekKeys = $derived(weekDayKeys(deps.getAnchorKey()));
  const agendaDays = $derived(
    Array.from({ length: AGENDA_DAYS }, (_, i) => {
      const key = addDays(deps.getAnchorKey(), i);
      return { date: parseLocalDate(key), key, items: deps.getItemsByDay().get(key) ?? [] };
    })
  );

  // Union of every view's visible day range — bounds the cached-events and
  // task fetches so we never pull the whole table. The year bounds only join
  // in year view: elsewhere they would stretch day-metrics past its cap.
  const fetchRange = $derived.by(() => {
    const firsts = [gridCells[0]?.key, weekKeys[0], deps.getAnchorKey(), agendaDays[0]?.key].filter(
      (k): k is string => k !== undefined
    );
    const lasts = [
      gridCells[gridCells.length - 1]?.key,
      weekKeys[6],
      deps.getAnchorKey(),
      agendaDays[agendaDays.length - 1]?.key,
    ].filter((k): k is string => k !== undefined);
    if (deps.getView() === 'year') {
      firsts.push(`${viewYear}-01-01`);
      lasts.push(`${viewYear}-12-31`);
    }
    return {
      start: firsts.reduce((a, b) => (b < a ? b : a)),
      end: lasts.reduce((a, b) => (b > a ? b : a)),
    };
  });

  return {
    get anchorDate() {
      return anchorDate;
    },
    get viewYear() {
      return viewYear;
    },
    get viewMonth() {
      return viewMonth;
    },
    get gridCells() {
      return gridCells;
    },
    get weekKeys() {
      return weekKeys;
    },
    get agendaDays() {
      return agendaDays;
    },
    get fetchRange() {
      return fetchRange;
    },
  };
}

export type CalendarRanges = ReturnType<typeof createCalendarRanges>;
