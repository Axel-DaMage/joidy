// Study-panel state machine (#2719, epic #2713) — pure helpers extracted from
// LearnStudyPanel.svelte so the locked → study → mastered action surface and
// the managed-note sync key stay unit-testable without a DOM.
import type { GamificationResult, LearnConceptDetail, LearnNodeState } from '$lib/api';

/** Everything the study panel needs to decide which actions to surface. */
export interface StudyPanelModel {
  state: LearnNodeState;
  /** Checklist may be toggled (available or mastered — never locked). */
  checklistEnabled: boolean;
  /** "Mark as mastered" CTA — only an `available` concept can advance. */
  canMaster: boolean;
  /** Reset/delete-progress actions — mastered concepts only. */
  canReset: boolean;
  /** Concept-linked focus session may be started (same gate as the API's
   * `ensure_concept_study_linkable`: reachable = not locked). */
  canStudy: boolean;
  hasItems: boolean;
  checklistDone: number;
  checklistTotal: number;
  checklistComplete: boolean;
  hasNote: boolean;
  masteredAt: string | null;
  resetCount: number;
}

/** Derive the panel model from the API's concept detail. */
export function studyPanelModel(detail: LearnConceptDetail | null): StudyPanelModel | null {
  if (!detail) return null;
  const total = detail.study_items.length;
  const done = detail.done_items.length;
  return {
    state: detail.state,
    checklistEnabled: detail.state !== 'locked',
    canMaster: detail.state === 'available',
    canReset: detail.state === 'mastered',
    canStudy: detail.state !== 'locked',
    hasItems: total > 0,
    checklistDone: done,
    checklistTotal: total,
    checklistComplete: total > 0 && done >= total,
    hasNote: detail.note_path != null && detail.note_path !== '',
    masteredAt: detail.mastered_at,
    resetCount: detail.reset_count,
  };
}

/** Fields the managed vault note mirrors server-side (#2717). When any of
 * them changes the note's generated sections change too — the panel uses
 * this key to refetch an open preview after every study mutation. */
export function noteSyncKey(detail: LearnConceptDetail | null): string {
  if (!detail?.note_path) return '';
  return JSON.stringify([
    detail.note_path,
    detail.state,
    detail.progress_pct,
    detail.mastered_at,
    detail.reset_count,
  ]);
}

/** The mastery award carried on the POST …/master response — `null` on a
 * no-op (already mastered) or a reset → re-master cycle, which the API
 * reports as `gamification: null` (one-shot per concept, #2720). */
export function masteryAward(detail: LearnConceptDetail | null): GamificationResult | null {
  const g = detail?.gamification;
  return g && typeof g === 'object' ? g : null;
}

/** Focus-session linkage shown in the panel's timer section. `linked` means
 * the live session minted its server row against this concept — its
 * completion counts as study evidence (#2720). */
export type FocusLink = 'none' | 'linked' | 'unlinked' | 'other';

export function focusLinkFor(
  conceptId: number,
  focusActive: boolean,
  sessionConceptId: number | null | undefined
): FocusLink {
  if (!focusActive) return 'none';
  if (sessionConceptId == null) return 'unlinked';
  return sessionConceptId === conceptId ? 'linked' : 'other';
}
