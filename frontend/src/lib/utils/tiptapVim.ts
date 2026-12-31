// Vim NORMAL/INSERT modal editing for the TipTap WYSIWYG surface (#2557).
//
// Bounded port of the raw-textarea VimEngine (lib/utils/vimEngine.ts) onto
// ProseMirror positions: "lines" are textblocks, so h/l clamp to the block,
// j/k move by rendered coordinates (posAtCoords), and edits go through real
// transactions so Undo/Redo, collaboration (Yjs) and the markdown mirror all
// keep working. The block-caret overlay is visual-only in the raw editor —
// here the caret is a regular I-beam; the NORMAL/INSERT badge still applies.
//
// Deliberately a subset (same spirit as the raw engine): no counts (`3dd`),
// no VISUAL mode, no named registers, no macros, no text objects, `.` repeat.
// `p`/`P` paste the plugin's own register, not the OS clipboard. In collab
// mode `u`/`Ctrl+r` are no-ops when the shared undo manager is active — Yjs
// owns history then.

import { Extension } from '@tiptap/core';
import { Plugin, PluginKey, TextSelection } from '@tiptap/pm/state';
import type { EditorView } from '@tiptap/pm/view';
import { undo, redo } from '@tiptap/pm/history';
import { sinkListItem, liftListItem } from '@tiptap/pm/schema-list';
import { get } from 'svelte/store';
import { vimModeEnabled, vimEditorMode, isTouchDevice } from '$lib/stores/vim';
import {
  firstNonBlank,
  wordForward,
  wordBackward,
  wordEnd,
  type VimMode,
} from './vimEngine';
import { logger } from './logger';

const vimPluginKey = new PluginKey('joidyVim');

interface VimPluginState {
  mode: VimMode;
  /** Pending operator/prefix sequence: 'd' | 'y' | 'g' | '>' | '<' | 'dg' | 'yg'. */
  pending: string;
  /** Desired x coordinate for consecutive j/k (vim's goal column). */
  goalColumn: number | null;
  register: string;
  registerLinewise: boolean;
}

function vimEnabledFor(view: EditorView): boolean {
  return get(vimModeEnabled) && !isTouchDevice() && view.editable;
}

function setMode(st: VimPluginState, mode: VimMode): void {
  if (st.mode === mode) return;
  st.mode = mode;
  vimEditorMode.set(mode);
}

/** Move the caret to a document position; invalid targets are ignored. */
function moveCaret(view: EditorView, pos: number, bias: 1 | -1 = 1): void {
  const { state } = view;
  const clamped = Math.max(0, Math.min(pos, state.doc.content.size));
  try {
    const sel = TextSelection.near(state.doc.resolve(clamped), bias);
    view.dispatch(state.tr.setSelection(sel).scrollIntoView());
  } catch (e) {
    logger.debug('[vim] moveCaret skipped:', e);
  }
}

function lineHeightPx(view: EditorView): number {
  const cs = getComputedStyle(view.dom);
  const lh = parseFloat(cs.lineHeight);
  if (Number.isFinite(lh)) return lh;
  const fs = parseFloat(cs.fontSize);
  return Number.isFinite(fs) ? fs * 1.5 : 24;
}

/**
 * j/k: resolve the caret's rendered position, step one line vertically at the
 * remembered goal column, and map the hit point back to a document position.
 */
function moveVertical(view: EditorView, dir: 1 | -1, st: VimPluginState): void {
  const { from } = view.state.selection;
  try {
    const rect = view.coordsAtPos(from);
    const x = st.goalColumn ?? rect.left;
    st.goalColumn = x;
    const lh = lineHeightPx(view);
    const y = dir === 1 ? rect.bottom + lh * 0.5 : rect.top - lh * 0.5;
    const hit = view.posAtCoords({ left: x, top: y });
    if (hit) moveCaret(view, hit.pos, dir);
  } catch (e) {
    logger.debug('[vim] vertical move skipped:', e);
  }
}

/** Move into the adjacent textblock when a word motion hits the block edge. */
function crossBlock(view: EditorView, dir: 1 | -1): void {
  const sel = view.state.selection;
  if (!(sel instanceof TextSelection)) return;
  const { $from } = sel;
  try {
    const boundary = dir === 1 ? $from.after($from.depth) : $from.before($from.depth);
    moveCaret(view, boundary, dir);
  } catch (e) {
    logger.debug('[vim] crossBlock skipped:', e);
  }
}

/** Position just before/after the enclosing top-level block of the caret. */
function blockBoundary(view: EditorView, side: 'before' | 'after'): number {
  const sel = view.state.selection;
  if (!(sel instanceof TextSelection)) return 0;
  const { $from } = sel;
  try {
    return side === 'before' ? $from.before($from.depth) : $from.after($from.depth);
  } catch {
    return side === 'before' ? $from.start() : $from.end();
  }
}

function firstNonBlankOffset(view: EditorView): number {
  const sel = view.state.selection;
  if (!(sel instanceof TextSelection)) return 0;
  const { $from } = sel;
  const text = $from.parent.textContent;
  return $from.start() + firstNonBlank(text, 0, text.length);
}

/** gg/G: caret to the first non-blank char of the first/last block. */
function caretToDocEdge(view: EditorView, edge: 'start' | 'end'): void {
  const { state } = view;
  try {
    const sel = edge === 'start' ? TextSelection.atStart(state.doc) : TextSelection.atEnd(state.doc);
    const $pos = sel.$from;
    const text = $pos.parent.textContent;
    const fnb = firstNonBlank(text, 0, text.length);
    moveCaret(view, Math.min($pos.start() + fnb, $pos.end()), edge === 'start' ? 1 : -1);
  } catch (e) {
    logger.debug('[vim] edge move skipped:', e);
  }
}

/**
 * The enclosing list item (`listItem`/`taskItem`) depth, when the caret is
 * inside one — `o`/`dd` operate on the whole item instead of its paragraph.
 */
function enclosingListItemDepth(view: EditorView): { depth: number; name: string } | null {
  const sel = view.state.selection;
  if (!(sel instanceof TextSelection)) return null;
  const { $from } = sel;
  for (let d = $from.depth; d > 0; d--) {
    const name = $from.node(d).type.name;
    if (name === 'listItem' || name === 'taskItem') return { depth: d, name };
  }
  return null;
}

/** o/O: open a new line below/above — a sibling list item inside lists. */
function openLine(view: EditorView, after: boolean, st: VimPluginState): void {
  const { state } = view;
  const sel = state.selection;
  if (!(sel instanceof TextSelection)) return;
  const { $from } = sel;
  const para = state.schema.nodes.paragraph;
  try {
    const item = enclosingListItemDepth(view);
    let pos: number;
    let caretOffset: number;
    let node;
    if (item) {
      const itemType = $from.node(item.depth).type;
      pos = after ? $from.after(item.depth) : $from.before(item.depth);
      node = itemType.create(null, para.create());
      caretOffset = pos + 2; // inside the list item's paragraph
    } else {
      pos = after ? blockBoundary(view, 'after') : blockBoundary(view, 'before');
      node = para.create();
      caretOffset = pos + 1;
    }
    const tr = state.tr.insert(pos, node);
    tr.setSelection(TextSelection.near(tr.doc.resolve(caretOffset), 1)).scrollIntoView();
    view.dispatch(tr);
    setMode(st, 'insert');
  } catch (e) {
    logger.debug('[vim] openLine skipped:', e);
  }
}

/** x: delete the char/inline node under the caret. */
function deleteChar(view: EditorView, st: VimPluginState): void {
  const { state } = view;
  const sel = state.selection;
  if (!(sel instanceof TextSelection)) return;
  const { $from, from } = sel;
  if ($from.parentOffset >= $from.parent.content.size) return;
  st.register = $from.parent.textContent.slice($from.parentOffset, $from.parentOffset + 1);
  st.registerLinewise = false;
  try {
    view.dispatch(state.tr.delete(from, from + 1).scrollIntoView());
  } catch (e) {
    logger.debug('[vim] x skipped:', e);
  }
}

/** dd: delete the whole current block (or list item) and yank it linewise. */
function deleteBlock(view: EditorView, st: VimPluginState): void {
  const { state } = view;
  const sel = state.selection;
  if (!(sel instanceof TextSelection)) return;
  const { $from } = sel;
  const item = enclosingListItemDepth(view);
  st.register = item ? $from.node(item.depth).textContent : $from.parent.textContent;
  st.registerLinewise = true;
  const from = item ? $from.before(item.depth) : blockBoundary(view, 'before');
  const to = item ? $from.after(item.depth) : blockBoundary(view, 'after');
  try {
    const tr = state.tr.delete(from, to);
    const pos = Math.min(from, tr.doc.content.size);
    tr.setSelection(TextSelection.near(tr.doc.resolve(pos), 1)).scrollIntoView();
    view.dispatch(tr);
  } catch (e) {
    // Structural constraints (e.g. a list item's required first paragraph)
    // can reject the node deletion — fall back to emptying the block's text.
    logger.debug('[vim] dd node delete failed, clearing text:', e);
    try {
      const tr = state.tr.delete($from.start(), $from.end());
      tr.setSelection(
        TextSelection.near(tr.doc.resolve(Math.min($from.start(), tr.doc.content.size)), 1)
      ).scrollIntoView();
      view.dispatch(tr);
    } catch (e2) {
      logger.debug('[vim] dd skipped:', e2);
    }
  }
}

/** yy: yank the current block linewise. */
function yankBlock(view: EditorView, st: VimPluginState): void {
  const sel = view.state.selection;
  if (!(sel instanceof TextSelection)) return;
  const { $from } = sel;
  const item = enclosingListItemDepth(view);
  st.register = item ? $from.node(item.depth).textContent : $from.parent.textContent;
  st.registerLinewise = true;
}

/** p/P: paste the internal register — linewise as sibling blocks, charwise inline. */
function pasteRegister(view: EditorView, st: VimPluginState, before: boolean): void {
  if (!st.register) return;
  const { state } = view;
  const sel = state.selection;
  if (!(sel instanceof TextSelection)) return;
  const { $from, from } = sel;
  const para = state.schema.nodes.paragraph;
  try {
    if (st.registerLinewise) {
      const pos = before ? blockBoundary(view, 'before') : blockBoundary(view, 'after');
      const nodes = st.register
        .split('\n')
        .map((line) => para.create(null, line ? state.schema.text(line) : null));
      const tr = state.tr.insert(pos, nodes);
      tr.setSelection(
        TextSelection.near(tr.doc.resolve(Math.min(pos + 1, tr.doc.content.size)), 1)
      ).scrollIntoView();
      view.dispatch(tr);
    } else {
      const pos = before ? from : Math.min(from + 1, $from.end());
      const tr = state.tr.insertText(st.register, pos);
      tr.setSelection(
        TextSelection.near(
          tr.doc.resolve(Math.min(pos + st.register.length - 1, tr.doc.content.size)),
          -1
        )
      ).scrollIntoView();
      view.dispatch(tr);
    }
  } catch (e) {
    logger.debug('[vim] paste skipped:', e);
  }
}

/** >>/<<: sink/lift the enclosing list item — no-op outside lists. */
function indentList(view: EditorView, dir: 1 | -1): void {
  const { state } = view;
  const dispatch = (tr: Parameters<EditorView['dispatch']>[0]) => view.dispatch(tr);
  for (const name of ['listItem', 'taskItem']) {
    const type = state.schema.nodes[name];
    if (!type) continue;
    const fn = dir === 1 ? sinkListItem(type) : liftListItem(type);
    if (fn(state, dispatch)) return;
  }
}

interface VimRange {
  from: number;
  to: number;
  linewise: boolean;
}

/**
 * Resolve an operator motion (`dw`, `y$`, `dG`, ...) to a document range, or
 * null when the key is not a supported motion.
 */
function motionRange(view: EditorView, key: string): VimRange | null {
  const { state } = view;
  const sel = state.selection;
  if (!(sel instanceof TextSelection)) return null;
  const { $from, from } = sel;
  const text = $from.parent.textContent;
  const off = $from.parentOffset;
  const start = $from.start();

  switch (key) {
    case 'w': {
      const t = wordForward(text, off);
      return t > off ? { from, to: start + t, linewise: false } : null;
    }
    case 'b': {
      const t = wordBackward(text, off);
      return t < off ? { from: start + t, to: from, linewise: false } : null;
    }
    case 'e': {
      const t = wordEnd(text, off);
      return t > off ? { from, to: Math.min(start + t + 1, $from.end()), linewise: false } : null;
    }
    case '$':
      return from < $from.end() ? { from, to: $from.end(), linewise: false } : null;
    case '0':
      return from > start ? { from: start, to: from, linewise: false } : null;
    case '^': {
      const t = start + firstNonBlank(text, 0, text.length);
      return t < from ? { from: t, to: from, linewise: false } : null;
    }
    case 'h':
      return from > start ? { from: from - 1, to: from, linewise: false } : null;
    case 'l':
      return $from.parentOffset < $from.parent.content.size
        ? { from, to: from + 1, linewise: false }
        : null;
    case 'G':
      return { from: blockBoundary(view, 'before'), to: state.doc.content.size, linewise: true };
    default:
      return null;
  }
}

/** Linewise range covering the current block to the document edge — `dgg`/`dG`. */
function edgeRange(view: EditorView, edge: 'start' | 'end'): VimRange {
  const { state } = view;
  const b = blockBoundary(view, edge === 'start' ? 'after' : 'before');
  return edge === 'start'
    ? { from: 0, to: b, linewise: true }
    : { from: b, to: state.doc.content.size, linewise: true };
}

function yankRange(view: EditorView, range: VimRange, st: VimPluginState): void {
  st.register = view.state.doc.textBetween(range.from, range.to, '\n');
  st.registerLinewise = range.linewise;
}

function deleteRangeVim(view: EditorView, range: VimRange, st: VimPluginState): void {
  const { state } = view;
  st.register = state.doc.textBetween(range.from, range.to, '\n');
  st.registerLinewise = range.linewise;
  try {
    const tr = state.tr.delete(range.from, range.to);
    const pos = Math.min(range.from, tr.doc.content.size);
    tr.setSelection(TextSelection.near(tr.doc.resolve(pos), 1)).scrollIntoView();
    view.dispatch(tr);
  } catch (e) {
    logger.debug('[vim] operator delete skipped:', e);
  }
}

function resolvePending(
  view: EditorView,
  e: KeyboardEvent,
  p: string,
  st: VimPluginState
): boolean {
  if (e.key === 'Escape') return true;

  // 'g' chains: bare `g` (gg) or after an operator (dgg/ygg).
  if (p === 'g' || p === 'dg' || p === 'yg') {
    if (e.key === 'g') {
      if (p === 'g') {
        caretToDocEdge(view, 'start');
      } else if (p === 'dg') {
        deleteRangeVim(view, edgeRange(view, 'start'), st);
      } else {
        yankRange(view, edgeRange(view, 'start'), st);
      }
    }
    return true;
  }

  // Doubled operator: dd, yy, >>, <<.
  if (e.key === p) {
    switch (p) {
      case 'd':
        deleteBlock(view, st);
        return true;
      case 'y':
        yankBlock(view, st);
        return true;
      case '>':
        indentList(view, 1);
        return true;
      case '<':
        indentList(view, -1);
        return true;
      default:
        return true;
    }
  }

  if (p === 'd' || p === 'y') {
    // dG/dg: `g` opens a second-level pending for gg; G resolves directly.
    if (e.key === 'g') {
      st.pending = `${p}g`;
      return true;
    }
    if (e.key === 'G') {
      const range = edgeRange(view, 'end');
      if (p === 'y') yankRange(view, range, st);
      else deleteRangeVim(view, range, st);
      return true;
    }
    const range = motionRange(view, e.key);
    if (!range) return true;
    if (p === 'y') yankRange(view, range, st);
    else deleteRangeVim(view, range, st);
    return true;
  }

  // Unknown sequence: cancel it (vim discards the second key too).
  return true;
}

function handleKey(view: EditorView, e: KeyboardEvent, st: VimPluginState): boolean {
  if (e.isComposing || e.keyCode === 229) return false;

  if (st.mode === 'insert') {
    if (e.key === 'Escape' || (e.ctrlKey && e.key === '[')) {
      setMode(st, 'normal');
      // Vim pulls the caret one char left when leaving insert mode.
      const sel = view.state.selection;
      if (sel instanceof TextSelection && sel.from > sel.$from.start()) {
        moveCaret(view, sel.from - 1, -1);
      }
      return true;
    }
    return false;
  }

  if (st.pending) {
    const p = st.pending;
    st.pending = '';
    return resolvePending(view, e, p, st);
  }

  if (e.ctrlKey || e.metaKey) {
    // Ctrl+R = redo; other combos (Ctrl+S, Ctrl+Shift+V, ...) stay global.
    if (e.ctrlKey && (e.key === 'r' || e.key === 'R')) {
      redo(view.state, (tr) => view.dispatch(tr));
      return true;
    }
    return false;
  }
  if (e.altKey) return false;

  const keepGoal =
    e.key === 'j' || e.key === 'k' || e.key === 'ArrowDown' || e.key === 'ArrowUp';
  if (!keepGoal) st.goalColumn = null;

  const sel = view.state.selection;
  if (!(sel instanceof TextSelection)) return false;
  const { $from, from } = sel;

  switch (e.key) {
    case 'h':
    case 'ArrowLeft':
    case 'Backspace':
      if (from > $from.start()) moveCaret(view, from - 1, -1);
      return true;
    case 'l':
    case 'ArrowRight':
    case ' ':
      if (from < $from.end()) moveCaret(view, from + 1);
      return true;
    case 'j':
    case 'ArrowDown':
      moveVertical(view, 1, st);
      return true;
    case 'k':
    case 'ArrowUp':
      moveVertical(view, -1, st);
      return true;
    case '0':
    case 'Home':
      moveCaret(view, $from.start());
      return true;
    case '^':
      moveCaret(view, firstNonBlankOffset(view));
      return true;
    case '$':
    case 'End':
      moveCaret(view, $from.end(), -1);
      return true;
    case 'w': {
      const t = wordForward($from.parent.textContent, $from.parentOffset);
      if (t > $from.parentOffset) moveCaret(view, $from.start() + t);
      else crossBlock(view, 1);
      return true;
    }
    case 'b': {
      const t = wordBackward($from.parent.textContent, $from.parentOffset);
      if (t < $from.parentOffset) moveCaret(view, $from.start() + t);
      else crossBlock(view, -1);
      return true;
    }
    case 'e': {
      const t = wordEnd($from.parent.textContent, $from.parentOffset);
      if (t > $from.parentOffset) moveCaret(view, $from.start() + t);
      else crossBlock(view, 1);
      return true;
    }
    case 'G':
      caretToDocEdge(view, 'end');
      return true;
    case 'g':
    case 'd':
    case 'y':
    case '>':
    case '<':
      st.pending = e.key;
      return true;
    case 'x':
    case 'Delete':
      deleteChar(view, st);
      return true;
    case 'p':
      pasteRegister(view, st, false);
      return true;
    case 'P':
      pasteRegister(view, st, true);
      return true;
    case 'u':
      undo(view.state, (tr) => view.dispatch(tr));
      return true;
    case 'i':
      setMode(st, 'insert');
      return true;
    case 'a':
      moveCaret(view, Math.min(from + 1, $from.end()));
      setMode(st, 'insert');
      return true;
    case 'A':
      moveCaret(view, $from.end());
      setMode(st, 'insert');
      return true;
    case 'I':
      moveCaret(view, firstNonBlankOffset(view));
      setMode(st, 'insert');
      return true;
    case 'o':
      openLine(view, true, st);
      return true;
    case 'O':
      openLine(view, false, st);
      return true;
    case 'Escape':
      // No pending sequence: let the event bubble (zen-mode Esc etc.).
      return false;
    default:
      // Swallow printable keys so NORMAL mode never inserts text; let
      // non-printable keys (F5, PageUp, ...) pass through untouched.
      if (e.key.length === 1 || e.key === 'Enter' || e.key === 'Tab') return true;
      return false;
  }
}

/**
 * The TipTap vim keymap extension. Self-gating: when `vimModeEnabled` is off,
 * on a touch-only device, or the view isn't editable (shared read-only
 * pages), every key passes straight through. Mode/pending/register live in
 * the plugin closure so each Editor instance gets a fresh NORMAL state.
 */
export const VimKeymapExtension = Extension.create({
  name: 'joidyVim',

  addProseMirrorPlugins() {
    const st: VimPluginState = {
      mode: 'normal',
      pending: '',
      goalColumn: null,
      register: '',
      registerLinewise: false,
    };

    return [
      new Plugin({
        key: vimPluginKey,
        view() {
          // Editor (re)created — publish the fresh mode so the toolbar badge
          // shows NORMAL as soon as vim is enabled on this surface.
          if (get(vimModeEnabled) && !isTouchDevice()) vimEditorMode.set('normal');
          return {};
        },
        props: {
          handleKeyDown(view, event) {
            if (!vimEnabledFor(view)) {
              if (st.mode !== 'normal' || st.pending) {
                st.mode = 'normal';
                st.pending = '';
                st.goalColumn = null;
                vimEditorMode.set('normal');
              }
              return false;
            }
            const handled = handleKey(view, event, st);
            if (handled) {
              // ProseMirror only preventDefaults consumed keys — it does not
              // stop DOM propagation. Match the raw textarea vim host exactly:
              // consumed vim keys must never reach window-level editor
              // shortcuts (Escape would otherwise both leave INSERT mode and
              // exit zen; user vim-scoped chords would double-fire, #2557/#2558).
              event.stopPropagation();
            }
            return handled;
          },
        },
      }),
    ];
  },
});
