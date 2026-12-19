/**
 * AI plan suggestions (#1237, #1271): fetch + accept/dismiss flow for the
 * planner's "suggest a plan" action. Suggestions render as ghost pills on
 * the grids via `byDay`; accepting one writes the slot back to the task.
 */
import { get } from 'svelte/store';
import { t } from 'svelte-i18n';
import { api, type PlanSuggestion } from '$lib/api';
import { logger } from '$lib/utils/logger';
import { showNotification } from '$lib/stores/notifications';
import type { CalendarData } from './calendarData.svelte';
import { localTimeZone, planSuggestionsByDay } from './types';

export interface PlanSuggestionsDeps {
  data: CalendarData;
  /**
   * Fetch bounds — the month grid's first/last cell. The visible range is
   * bounded by the grid (~42d): in year view fetchRange spans a full year,
   * which the backend planning cap (62d) would reject.
   */
  getBounds: () => { start: string; end: string };
}

export function createPlanSuggestions(deps: PlanSuggestionsDeps) {
  let suggestions = $state<PlanSuggestion[]>([]);
  let loading = $state(false);
  let applying = $state(false);
  const byDay = $derived(planSuggestionsByDay(suggestions));

  function taskTitle(taskId: number): string {
    return deps.data.tasks.find((t) => t.id === taskId)?.title ?? `#${taskId}`;
  }

  async function suggest(): Promise<void> {
    if (loading) return;
    loading = true;
    suggestions = [];
    try {
      const bounds = deps.getBounds();
      const res = await api.ai.planSuggest({
        week_start: bounds.start,
        week_end: bounds.end,
        timezone: localTimeZone,
      });
      if (!res.available) {
        showNotification(get(t)('calendar.planUnavailable'), 'info');
        return;
      }
      if (res.suggestions.length === 0) {
        showNotification(get(t)('calendar.planEmpty'), 'info');
        return;
      }
      suggestions = res.suggestions;
    } catch (e) {
      logger.error(e);
      showNotification(get(t)('calendar.planError'), 'error');
    } finally {
      loading = false;
    }
  }

  async function accept(sugg: PlanSuggestion): Promise<void> {
    try {
      const updated = await api.calendarTasks.update(sugg.task_id, {
        date: sugg.date,
        start_time: `${sugg.start_time.slice(0, 5)}:00`,
        end_time: sugg.end_time ? `${sugg.end_time.slice(0, 5)}:00` : null,
      });
      deps.data.applyTask(updated);
      suggestions = suggestions.filter((s) => s !== sugg);
    } catch (e) {
      logger.error(e);
      showNotification(get(t)('calendar.taskUpdateError'), 'error');
    }
  }

  async function acceptAll(): Promise<void> {
    if (applying) return;
    applying = true;
    try {
      for (const sugg of [...suggestions]) {
        await accept(sugg);
      }
      if (suggestions.length === 0) {
        showNotification(get(t)('calendar.planApplied'), 'success');
      }
    } finally {
      applying = false;
    }
  }

  function dismiss(): void {
    suggestions = [];
  }

  return {
    get suggestions() {
      return suggestions;
    },
    get loading() {
      return loading;
    },
    get applying() {
      return applying;
    },
    get byDay() {
      return byDay;
    },
    taskTitle,
    suggest,
    accept,
    acceptAll,
    dismiss,
  };
}

export type PlanSuggestions = ReturnType<typeof createPlanSuggestions>;
