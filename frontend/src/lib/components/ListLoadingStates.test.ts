import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup } from '@testing-library/svelte';
import { get } from 'svelte/store';
import { t } from 'svelte-i18n';
import type { Goal, PersonalStreak } from '$lib/api';

vi.mock('./StreakIcon.svelte', () => ({
  default: () => null,
}));

vi.mock('./GoalRow.svelte', () => ({
  default: () => null,
}));

import GoalList from './GoalList.svelte';
import GoalInbox from './GoalInbox.svelte';
import StreakListPanel from './StreakListPanel.svelte';
import NotesListBody from './NotesListBody.svelte';
import { notes, notesLoading, loadingMore } from '$lib/stores/notes';
import { search, viewMode } from '$lib/stores/notesUi';

function makeGoal(overrides: Partial<Goal> = {}): Goal {
  return {
    id: 1,
    title: 'Read 20 pages',
    description: '',
    source_path: null,
    state: 'ACTIVE',
    is_completed: false,
    temporality: 'DAILY',
    context: 'ANY',
    measurement_type: 'COUNT',
    current_value: 0,
    target_value: 20,
    progress_pct: 0,
    priority: 1,
    fail_config: 'STATIC',
    fail_emoji: '',
    color: '',
    theme: '',
    tag_id: null,
    note_id: null,
    parent_id: null,
    max_assignment_days: null,
    pending_removal: false,
    completed_at: null,
    created_at: '2026-01-01T00:00:00',
    updated_at: '2026-01-01T00:00:00',
    ...overrides,
  };
}

function renderGoalList(props: Partial<Parameters<typeof render<typeof GoalList>>[1]> = {}) {
  return render(GoalList, {
    goals: [],
    loading: false,
    query: '',
    filter: null,
    contextFilter: null,
    pinned: new Set<number>(),
    tags: [],
    notes: [],
    getGoalColor: () => '#c8a96e',
    TEMPORALITY_LABELS: { DAILY: 'Diario' },
    STATE_LABELS: { ACTIVE: 'Activo' },
    formatFailConfig: (c: string) => c,
    onTogglePin: vi.fn(),
    onClick: vi.fn(),
    onNew: vi.fn(),
    ...props,
  });
}

describe('GoalList loading and empty states (#2054)', () => {
  beforeEach(() => cleanup());

  it('renders a role="status" .m-skeleton while loading and hides EmptyState + create CTA', () => {
    const { container } = renderGoalList({ goals: [], loading: true });

    const status = container.querySelector('[role="status"]');
    expect(status).not.toBeNull();
    expect(status?.getAttribute('aria-busy')).toBeNull();
    expect(container.querySelector('.goal-list')?.getAttribute('aria-busy')).toBe('true');
    expect(status?.querySelectorAll('.m-skeleton').length).toBeGreaterThan(0);
    expect(container.querySelector('.empty-state')).toBeNull();
  });

  it('renders EmptyState with create CTA only after loading finishes with zero goals', () => {
    const { container } = renderGoalList({ goals: [], loading: false });

    expect(container.querySelector('[role="status"]')).toBeNull();
    const empty = container.querySelector('.empty-state');
    expect(empty).not.toBeNull();
    expect(empty?.textContent).toContain(get(t)('goalsPage.newGoal'));
  });

  it('renders rows instead of skeleton when cached goals exist while loading is true', () => {
    const { container } = renderGoalList({ goals: [makeGoal()], loading: true });

    expect(container.querySelector('[role="status"]')).toBeNull();
    expect(container.querySelector('.empty-state')).toBeNull();
    expect(container.querySelectorAll('.goal-item').length).toBe(1);
  });
});

describe('GoalInbox loading and empty states (#2054)', () => {
  beforeEach(() => cleanup());

  it('renders a role="status" .m-skeleton while loading and hides EmptyState', () => {
    const { container } = render(GoalInbox, { goals: [], loading: true });

    const status = container.querySelector('[role="status"]');
    expect(status).not.toBeNull();
    expect(status?.getAttribute('aria-busy')).toBeNull();
    expect(container.querySelector('.inbox-section')?.getAttribute('aria-busy')).toBe('true');
    expect(status?.querySelectorAll('.m-skeleton').length).toBeGreaterThan(0);
    expect(container.querySelector('.onboarding')).toBeNull();
  });

  it('renders the capture explainer when loading is false and inbox is empty', () => {
    const { container } = render(GoalInbox, { goals: [], loading: false });

    expect(container.querySelector('[role="status"]')).toBeNull();
    expect(container.querySelector('.onboarding')).not.toBeNull();
  });
});

describe('StreakListPanel loading and empty states (#2054)', () => {
  beforeEach(() => cleanup());

  function renderStreakPanel(loading: boolean, filteredStreaks: PersonalStreak[] = []) {
    return render(StreakListPanel, {
      streaks: filteredStreaks,
      filteredStreaks,
      loading,
      error: '',
      selectedId: null,
      searchQuery: '',
      showArchived: false,
      doneCount: 0,
      streakLabel: (n: number) => `${n}d`,
      freqLabel: () => 'Diario',
      isStreakCompleted: () => false,
      getDaysForCompletion: () => '',
      onToggleArchive: vi.fn(),
      onCreate: vi.fn(),
      onSelect: vi.fn(),
      onEdit: vi.fn(),
      onDelete: vi.fn(),
    });
  }

  it('exposes loading via role="status" and .m-skeleton without flashing EmptyState', () => {
    const { container } = renderStreakPanel(true);

    const status = container.querySelector('[role="status"]');
    expect(status).not.toBeNull();
    expect(status?.getAttribute('aria-busy')).toBeNull();
    expect(container.querySelector('.list-body')?.getAttribute('aria-busy')).toBe('true');
    expect(status?.querySelectorAll('.m-skeleton').length).toBeGreaterThan(0);
    expect(container.querySelector('.empty-state')).toBeNull();
  });

  it('shows EmptyState after loading finishes with zero streaks', () => {
    const { container } = renderStreakPanel(false);

    expect(container.querySelector('[role="status"]')).toBeNull();
    expect(container.querySelector('.empty-state')).not.toBeNull();
  });
});

describe('NotesListBody loading and empty states (#2054)', () => {
  beforeEach(() => {
    cleanup();
    notes.set([]);
    search.set('');
    viewMode.set('list');
    notesLoading.set(false);
    loadingMore.set(false);
  });

  it('exposes loading via role="status" and .m-skeleton without flashing empty message', () => {
    notesLoading.set(true);
    const { container } = render(NotesListBody);

    const status = container.querySelector('[role="status"]');
    expect(status).not.toBeNull();
    expect(status?.getAttribute('aria-busy')).toBeNull();
    expect(container.querySelector('.list-scroll')?.getAttribute('aria-busy')).toBe('true');
    expect(status?.querySelectorAll('.m-skeleton').length).toBeGreaterThan(0);
    expect(container.querySelector('.empty-msg')).toBeNull();
  });

  it('renders empty message once loading finishes with zero notes', () => {
    notesLoading.set(false);
    const { container } = render(NotesListBody);

    expect(container.querySelector('[role="status"]')).toBeNull();
    expect(container.querySelector('.empty-msg')).not.toBeNull();
  });
});
