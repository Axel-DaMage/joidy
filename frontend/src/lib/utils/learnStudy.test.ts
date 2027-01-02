import { describe, expect, it } from 'vitest';
import type { GamificationResult, LearnConceptDetail } from '$lib/api';
import {
  focusLinkFor,
  masteryAward,
  noteSyncKey,
  obsidianOpenUri,
  studyPanelModel,
  STUDY_DURATION_PRESETS,
  vaultNameFromPath,
} from './learnStudy';

function makeDetail(overrides: Partial<LearnConceptDetail> = {}): LearnConceptDetail {
  return {
    id: 42,
    slug: 'arrays',
    title: 'Arrays',
    summary: 'Contiguous memory.',
    state: 'available',
    progress_pct: 33,
    done_items: [0],
    total_items: 3,
    is_custom: false,
    path_id: 1,
    sort_order: 0,
    study_items: ['Read intro', 'Do exercises', 'Summarize'],
    prerequisite_ids: [7],
    note_path: 'Aprendizaje/dsa/arrays.md',
    mastered_at: null,
    reset_count: 0,
    ...overrides,
  };
}

describe('studyPanelModel', () => {
  it('returns null without a detail', () => {
    expect(studyPanelModel(null)).toBeNull();
  });

  it('an available concept enables checklist, mastery and study', () => {
    const m = studyPanelModel(makeDetail())!;
    expect(m.state).toBe('available');
    expect(m.checklistEnabled).toBe(true);
    expect(m.canMaster).toBe(true);
    expect(m.canReset).toBe(false);
    expect(m.canStudy).toBe(true);
  });

  it('a locked concept disables every action', () => {
    const m = studyPanelModel(makeDetail({ state: 'locked' }))!;
    expect(m.checklistEnabled).toBe(false);
    expect(m.canMaster).toBe(false);
    expect(m.canReset).toBe(false);
    expect(m.canStudy).toBe(false);
  });

  it('a mastered concept swaps the master CTA for reset', () => {
    const m = studyPanelModel(
      makeDetail({ state: 'mastered', mastered_at: '2026-01-02T00:00:00', reset_count: 2 })
    )!;
    expect(m.checklistEnabled).toBe(true);
    expect(m.canMaster).toBe(false);
    expect(m.canReset).toBe(true);
    expect(m.masteredAt).toBe('2026-01-02T00:00:00');
    expect(m.resetCount).toBe(2);
  });

  it('counts checklist progress from study_items/done_items', () => {
    const m = studyPanelModel(makeDetail({ done_items: [0, 2] }))!;
    expect(m.checklistDone).toBe(2);
    expect(m.checklistTotal).toBe(3);
    expect(m.checklistComplete).toBe(false);
    expect(studyPanelModel(makeDetail({ done_items: [0, 1, 2] }))!.checklistComplete).toBe(true);
  });

  it('treats an empty checklist as absent (never complete)', () => {
    const m = studyPanelModel(
      makeDetail({ study_items: [], done_items: [], total_items: 0 })
    )!;
    expect(m.hasItems).toBe(false);
    expect(m.checklistComplete).toBe(false);
  });

  it('hasNote requires a non-empty note_path', () => {
    expect(studyPanelModel(makeDetail({ note_path: 'a/b.md' }))!.hasNote).toBe(true);
    expect(studyPanelModel(makeDetail({ note_path: null }))!.hasNote).toBe(false);
    expect(studyPanelModel(makeDetail({ note_path: '' }))!.hasNote).toBe(false);
  });
});

describe('noteSyncKey', () => {
  it('is empty without a managed note', () => {
    expect(noteSyncKey(null)).toBe('');
    expect(noteSyncKey(makeDetail({ note_path: null }))).toBe('');
  });

  it('changes when any generated section input changes', () => {
    const base = noteSyncKey(makeDetail());
    expect(noteSyncKey(makeDetail())).toBe(base);
    // Checklist completion drives progress_pct in the note's header.
    expect(noteSyncKey(makeDetail({ progress_pct: 66 }))).not.toBe(base);
    expect(noteSyncKey(makeDetail({ state: 'mastered' }))).not.toBe(base);
    expect(noteSyncKey(makeDetail({ mastered_at: '2026-01-02' }))).not.toBe(base);
    expect(noteSyncKey(makeDetail({ reset_count: 1 }))).not.toBe(base);
    expect(noteSyncKey(makeDetail({ note_path: 'other.md' }))).not.toBe(base);
  });
});

describe('masteryAward', () => {
  const award: GamificationResult = {
    xp_awarded: 40,
    total_xp: 100,
    current_streak: 1,
    plant_stage: 1,
    plant_stage_name: 'Sprout',
    plant_stage_changed: false,
    streak_changed: false,
    milestone_reached: null,
    message: 'concept mastered',
  };

  it('is null on a re-master no-op and on non-master responses', () => {
    expect(masteryAward(null)).toBeNull();
    expect(masteryAward(makeDetail())).toBeNull();
    expect(masteryAward(makeDetail({ gamification: null }))).toBeNull();
  });

  it('returns the award the master response carries', () => {
    expect(masteryAward(makeDetail({ gamification: award }))).toBe(award);
  });
});

describe('focusLinkFor', () => {
  it('is none when no focus session is active', () => {
    expect(focusLinkFor(42, false, 42)).toBe('none');
    expect(focusLinkFor(42, false, null)).toBe('none');
  });

  it('is unlinked when the active session has no concept', () => {
    expect(focusLinkFor(42, true, null)).toBe('unlinked');
    expect(focusLinkFor(42, true, undefined)).toBe('unlinked');
  });

  it('distinguishes this concept from another one', () => {
    expect(focusLinkFor(42, true, 42)).toBe('linked');
    expect(focusLinkFor(42, true, 7)).toBe('other');
  });
});

describe('STUDY_DURATION_PRESETS (#2757)', () => {
  it('offers the same pick-list as the pomodoro launcher', () => {
    expect(STUDY_DURATION_PRESETS).toEqual([15, 25, 45, 60]);
  });
});

describe('vaultNameFromPath (#2757)', () => {
  it('derives the vault name from the configured path basename', () => {
    expect(vaultNameFromPath('/home/u/vaults/Brain')).toBe('Brain');
    expect(vaultNameFromPath('/vault/')).toBe('vault');
    expect(vaultNameFromPath('C:\\Users\\u\\Brain\\')).toBe('Brain');
    expect(vaultNameFromPath('Brain')).toBe('Brain');
  });

  it('returns null for empty or missing paths', () => {
    expect(vaultNameFromPath(null)).toBeNull();
    expect(vaultNameFromPath(undefined)).toBeNull();
    expect(vaultNameFromPath('')).toBeNull();
    expect(vaultNameFromPath('   ')).toBeNull();
    expect(vaultNameFromPath('///')).toBeNull();
  });
});

describe('obsidianOpenUri (#2757)', () => {
  it('percent-encodes vault and file params whole', () => {
    expect(obsidianOpenUri('Brain', 'Aprendizaje/dsa/arrays.md')).toBe(
      'obsidian://open?vault=Brain&file=Aprendizaje%2Fdsa%2Farrays.md'
    );
    expect(obsidianOpenUri('Mi Bóveda', 'nota con espacios.md')).toBe(
      'obsidian://open?vault=Mi%20B%C3%B3veda&file=nota%20con%20espacios.md'
    );
  });
});
