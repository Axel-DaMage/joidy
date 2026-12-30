// Shared state for the Goal Editor (#935). The module-level runes store is the
// single source of truth for the editor container and its content pane
// (GoalEditorContent), so nothing is prop-drilled deeper than one level.
// The responsive properties pane was removed in #2522 — every field it edited
// lives in the Settings modal now.
import type { Goal } from '$lib/api';

export interface GoalEditorState {
  /** The goal being edited — synced from the page prop and updated in place
   *  when editor-side actions persist field changes. */
  goal: Goal | null;
  title: string;
  content: string;
  saving: boolean;
  saved: boolean;
  hasUnsavedChanges: boolean;
  zenMode: boolean;
  deleteConfirm: boolean;
  contextSaving: boolean;
}

const initialState = (): GoalEditorState => ({
  goal: null,
  title: '',
  content: '',
  saving: false,
  saved: false,
  hasUnsavedChanges: false,
  zenMode: false,
  deleteConfirm: false,
  contextSaving: false,
});

export const goalEditor: GoalEditorState = $state(initialState());
