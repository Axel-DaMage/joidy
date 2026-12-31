// Editor action registry (#2558) — the contract between the command palette
// (and any future surface, e.g. #2557's editor internals) and the mounted
// note editor.
//
// A mounted NoteEditor registers a handle: `dispatch` runs a registry
// command id (utils/keybindings.COMMANDS), `isAvailable` lets surfaces hide
// commands that make no sense right now (export/delete without a note,
// prev/next without history). The palette lists editor commands only while
// a handle is registered — editor actions without an editor are dead ends.
//
// Registering is idempotent-safe: the unregister closure only clears the
// store when it still owns it, so a remount race can never orphan the new
// handle.

import { writable, derived, get } from 'svelte/store';

export interface EditorActionHandle {
  /** Run a registry command id against the mounted editor. */
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  dispatch: (commandId: string) => void;
  /** Whether the command can run right now (default: true). */
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  isAvailable?: (commandId: string) => boolean;
}

const activeHandle = writable<EditorActionHandle | null>(null);

/** Window event that triggers the toolbar's hidden upload inputs — the
 *  dispatcher owns no DOM, so `editor.insertImage`/`editor.insertFile`
 *  dispatch `CustomEvent(EDITOR_UPLOAD_EVENT, { detail })` like
 *  INSERT_TEMPLATE_EVENT does for the template picker. */
export const EDITOR_UPLOAD_EVENT = 'joidy:editor-upload';
export type EditorUploadKind = 'image' | 'file';

/** True while a note editor has actions registered — gates the palette's
 *  editor command group. */
export const editorActionsActive = derived(activeHandle, (h) => h !== null);

/** Register the mounted editor's action surface. Returns the unregister
 *  callback — call it from onDestroy. */
export function registerEditorActions(handle: EditorActionHandle): () => void {
  activeHandle.set(handle);
  return () => {
    if (get(activeHandle) === handle) activeHandle.set(null);
  };
}

/** Run a command if an editor is mounted and reports it available. */
export function dispatchEditorCommand(commandId: string): void {
  const h = get(activeHandle);
  if (h && (h.isAvailable?.(commandId) ?? true)) h.dispatch(commandId);
}

export function isEditorCommandAvailable(commandId: string): boolean {
  const h = get(activeHandle);
  return h !== null && (h.isAvailable?.(commandId) ?? true);
}
