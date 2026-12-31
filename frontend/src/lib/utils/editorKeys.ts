// Editor keyboard dispatch (#2558 — registry-driven).
//
// The shortcuts are no longer hardcoded: the key event is normalized to a
// canonical chord (utils/keybindings) and resolved against the effective
// bindings — registry defaults merged with the user's synced overrides.
// `opts.vimMode` makes per-vim-mode bindings (`vim-normal` / `vim-insert`
// scopes) take precedence over the plain `editor` scope.
//
// Commands without a dedicated ctx slot are delegated to `ctx.runCommand` —
// the same dispatcher NoteEditor registers into stores/editorActions.ts, so
// a user-bound chord for a formatting/export command fires exactly like a
// palette click. Defaults (no overrides) reproduce the pre-#2558 hardcoded
// behavior byte-for-byte.

import {
  eventToChord,
  commandForChord,
  DEFAULT_BINDINGS,
  type KeyScope,
  type ResolvedBindings,
} from './keybindings';
import type { VimMode } from './vimEngine';

export interface EditorKeyContext {
  save: () => void;
  undo: () => void;
  redo: () => void;
  togglePreview: () => void;
  toggleWysiwyg: () => void;
  exitZen: () => void;
  zenMode: boolean;
  hasPrev: boolean;
  hasNext: boolean;
  prev: () => void;
  next: () => void;
  /** Generic command dispatch for registry commands without a dedicated
   *  slot (formatting, export, delete, toggles). Optional: without it those
   *  chords resolve but no-op. */
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  runCommand?: (commandId: string) => void;
}

export interface EditorKeyOptions {
  /** Effective bindings — pass `get(resolvedBindings)` for user overrides.
   *  Defaults reproduce the historical hardcoded map. */
  bindings?: ResolvedBindings;
  /** Live vim engine mode — enables the `vim-*` scopes. */
  vimMode?: VimMode | null;
}

export function handleEditorKeydown(
  e: KeyboardEvent,
  ctx: EditorKeyContext,
  opts: EditorKeyOptions = {}
) {
  const chord = eventToChord(e);
  if (!chord) return;
  const resolved = opts.bindings ?? DEFAULT_BINDINGS;
  // Most-specific scope first: a vim-scoped binding shadows the plain editor
  // binding while the engine is in that mode.
  const scopes: KeyScope[] = opts.vimMode ? [`vim-${opts.vimMode}`, 'editor'] : ['editor'];
  const commandId = commandForChord(resolved, scopes, chord);
  if (!commandId) return;

  switch (commandId) {
    case 'editor.save':
      e.preventDefault();
      ctx.save();
      return;
    case 'editor.togglePreview':
      e.preventDefault();
      ctx.togglePreview();
      return;
    case 'editor.toggleWysiwyg':
      e.preventDefault();
      ctx.toggleWysiwyg();
      return;
    case 'editor.undo':
      e.preventDefault();
      ctx.undo();
      return;
    case 'editor.redo':
      e.preventDefault();
      ctx.redo();
      return;
    case 'editor.exitZen':
      // Zen Esc is contextual — unbound or off, the key falls through to the
      // vim engine / blur handling exactly as before.
      if (ctx.zenMode) {
        e.preventDefault();
        e.stopPropagation();
        ctx.exitZen();
      }
      return;
    case 'editor.prevNote':
      if (ctx.hasPrev) {
        e.preventDefault();
        ctx.prev();
      }
      return;
    case 'editor.nextNote':
      if (ctx.hasNext) {
        e.preventDefault();
        ctx.next();
      }
      return;
    default:
      // Formatting/export/delete/toggles — the registered dispatcher decides
      // availability (same path a palette click takes).
      if (ctx.runCommand) {
        e.preventDefault();
        ctx.runCommand(commandId);
      }
  }
}
