// Shared state for the Goal Editor (#935). The module-level runes store is the
// single source of truth for the editor container and its panes
// (GoalEditorContent / GoalEditorPreview / GoalPropertiesPanel), so nothing is
// prop-drilled deeper than one level.
import type { Goal } from '$lib/api';

export type GoalEditorPane = 'editor' | 'preview' | 'properties';

export interface GoalEditorState {
  /** The goal being edited — synced from the page prop and updated in place
   *  when the properties panel persists field changes. */
  goal: Goal | null;
  title: string;
  content: string;
  saving: boolean;
  saved: boolean;
  hasUnsavedChanges: boolean;
  /** Mid-width layouts (768–1199px): swap the editor pane for the preview. */
  previewMode: boolean;
  zenMode: boolean;
  deleteConfirm: boolean;
  contextSaving: boolean;
  /** Narrow layouts (<768px): which pane the tab bar shows. */
  mobilePane: GoalEditorPane;
}

const initialState = (): GoalEditorState => ({
  goal: null,
  title: '',
  content: '',
  saving: false,
  saved: false,
  hasUnsavedChanges: false,
  previewMode: false,
  zenMode: false,
  deleteConfirm: false,
  contextSaving: false,
  mobilePane: 'editor',
});

export const goalEditor: GoalEditorState = $state(initialState());
