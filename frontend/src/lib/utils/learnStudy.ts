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

// ── Study timer duration presets (#2757) — the same pick-list the goal
// editor's pomodoro launcher offers (15/25/45/60). Selecting one writes the
// shared `workMins` pref, which the pomodoro store persists into the
// user-settings blob — no parallel study-specific knob. ────────────────────
export const STUDY_DURATION_PRESETS: readonly number[] = [15, 25, 45, 60];

// ── Managed-note deep link (#2757) — `joidy_generated` notes never become
// notes rows and `/vault/files` streams .md with Content-Disposition:
// attachment, so neither an in-app editor nor a web route can open them for
// editing. The vault's editing surface is Obsidian by contract
// (docs/vault-format.md) → the direct-access affordance deep-links into it.
// ─────────────────────────────────────────────────────────────────────────

/** Best-effort Obsidian vault name: the basename of the configured
 * `vault_path` (what the user points their Obsidian at). `null` when no path
 * is configured — the caller then falls back to copy-path. */
export function vaultNameFromPath(vaultPath: string | null | undefined): string | null {
  const clean = (vaultPath ?? '').trim().replace(/[\\/]+$/, '');
  if (!clean) return null;
  const leaf = clean.split(/[\\/]/).pop() ?? '';
  return leaf || null;
}

/** `obsidian://open?vault=<name>&file=<path>` deep link — both params are
 * percent-encoded whole (Obsidian decodes them once). */
export function obsidianOpenUri(vaultName: string, notePath: string): string {
  return `obsidian://open?vault=${encodeURIComponent(vaultName)}&file=${encodeURIComponent(notePath)}`;
}
