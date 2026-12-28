import type { CalendarTask, Goal, Note, PersonalStreak } from '$lib/api';

const CREATED_AT = '2026-01-01T00:00:00';

export function makeNote(id: number, title: string, overrides: Partial<Note> = {}): Note {
  return {
    id,
    title,
    content: `# ${title}\n`,
    source: 'manual',
    source_path: null,
    tags: [],
    created_at: CREATED_AT,
    updated_at: CREATED_AT,
    ...overrides,
  };
}

export function makeGoal(id: number, title: string, overrides: Partial<Goal> = {}): Goal {
  return {
    id,
    title,
    description: '',
    source_path: null,
    temporality: 'DAILY',
    context: 'ANY',
    measurement_type: 'COUNT',
    target_value: 10,
    current_value: 0,
    state: 'ACTIVE',
    fail_config: 'STATIC',
    fail_emoji: '',
    color: '',
    theme: '',
    note_id: null,
    tag_id: null,
    parent_id: null,
    max_assignment_days: null,
    priority: 1,
    progress_pct: 0,
    pending_removal: false,
    is_completed: false,
    completed_at: null,
    created_at: CREATED_AT,
    updated_at: CREATED_AT,
    ...overrides,
  };
}

export function makeStreak(
  id: number,
  name: string,
  overrides: Partial<PersonalStreak> = {}
): PersonalStreak {
  return {
    id,
    name,
    emoji: '🔥',
    icon: '',
    description: '',
    color: '#c8a96e',
    theme: 'solid',
    category: 'general',
    start_date: '2024-01-01',
    target_date: null,
    offset: 0,
    frequency: 'daily',
    frequency_days: 1,
    snowball_mode: false,
    is_system: false,
    system_key: null,
    is_archived: false,
    current_streak: 3,
    longest_streak: 5,
    best_streak: 5,
    total_checkins: 10,
    freeze_count: 0,
    freeze_used: 0,
    days_remaining: null,
    completion_pct: null,
    today_checked: false,
    history: [],
    created_at: CREATED_AT,
    ...overrides,
  };
}

export function makeCalendarTask(
  id: number,
  title: string,
  overrides: Partial<CalendarTask> = {}
): CalendarTask {
  return {
    id,
    title,
    date: null,
    start_time: null,
    end_time: null,
    priority: 'MEDIUM',
    done: false,
    done_at: null,
    goal_id: null,
    goal_title: null,
    source: 'JOIDY',
    google_event_id: null,
    google_sync_pending: false,
    color: null,
    recurrence: 'NONE',
    reminder_minutes: null,
    description: null,
    location: null,
    attendees: null,
    note_id: null,
    created_at: CREATED_AT,
    updated_at: CREATED_AT,
    ...overrides,
  };
}
