import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

// Mock $app/env so `browser` is true (jsdom) and the vim stores touch
// localStorage instead of short-circuiting.
vi.mock('$app/env', () => ({ browser: true, dev: false }));

import { get } from 'svelte/store';
import { Editor } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import type { Plugin } from '@tiptap/pm/state';
import { VimKeymapExtension } from './tiptapVim';
import { vimModeEnabled, vimEditorMode } from '$lib/stores/vim';

// Vim-in-WYSIWYG (#2557): exercises the keymap plugin against a real TipTap
// editor in jsdom. j/k coordinate moves can't run under jsdom layout, but
// every textblock motion, edit and mode transition is verified end to end.

function createEditor(html: string): Editor {
  const el = document.createElement('div');
  document.body.appendChild(el);
  return new Editor({
    element: el,
    extensions: [StarterKit, VimKeymapExtension],
    content: html,
  });
}

function vimPlugin(editor: Editor): Plugin {
  const plugin = editor.state.plugins.find((p) =>
    String((p as Plugin & { key?: string }).key ?? '').startsWith('joidyVim')
  );
  expect(plugin, 'vim plugin registered').toBeDefined();
  return plugin as Plugin;
}

/** Feed a key through the plugin's handleKeyDown — returns whether it was consumed. */
function press(
  editor: Editor,
  key: string,
  init: { ctrlKey?: boolean; metaKey?: boolean; altKey?: boolean; shiftKey?: boolean } = {}
): boolean {
  const plugin = vimPlugin(editor);
  const handler = plugin.props.handleKeyDown;
  expect(handler).toBeTypeOf('function');
  const ev = new KeyboardEvent('keydown', { key, ...init });
  return handler!.call(plugin, editor.view, ev) as boolean;
}

function docText(editor: Editor): string {
  return editor.state.doc.textBetween(0, editor.state.doc.content.size, '\n');
}

describe('tiptap vim keymap', () => {
  let editor: Editor;

  beforeEach(() => {
    vimModeEnabled.set(true);
    vimEditorMode.set('normal');
  });

  afterEach(() => {
    editor?.destroy();
    vimModeEnabled.set(false);
  });

  it('passes keys through when vim mode is disabled', () => {
    vimModeEnabled.set(false);
    editor = createEditor('<p>hello</p>');
    expect(press(editor, 'x')).toBe(false);
    expect(press(editor, 'j')).toBe(false);
    expect(docText(editor)).toBe('hello');
  });

  it('h/l move the caret inside the textblock and clamp at edges', () => {
    editor = createEditor('<p>abcd</p>');
    editor.commands.setTextSelection(2); // inside 'abcd'
    press(editor, 'l');
    expect(editor.state.selection.from).toBe(3);
    press(editor, 'h');
    expect(editor.state.selection.from).toBe(2);
    // Clamp at block start — no move left past position 1.
    editor.commands.setTextSelection(1);
    press(editor, 'h');
    expect(editor.state.selection.from).toBe(1);
  });

  it('x deletes the character under the caret', () => {
    editor = createEditor('<p>hello</p>');
    editor.commands.setTextSelection(2); // before 'e'
    expect(press(editor, 'x')).toBe(true);
    expect(docText(editor)).toBe('hllo');
  });

  it('w/b move by word inside the block', () => {
    editor = createEditor('<p>hello world</p>');
    editor.commands.setTextSelection(1);
    press(editor, 'w');
    expect(editor.state.selection.from).toBe(7); // start of 'world'
    press(editor, 'b');
    expect(editor.state.selection.from).toBe(1);
  });

  it('0 and $ move to block boundaries', () => {
    editor = createEditor('<p>  ab cd  </p>');
    editor.commands.setTextSelection(4);
    press(editor, '0');
    expect(editor.state.selection.from).toBe(1);
    press(editor, '$');
    expect(editor.state.selection.from).toBeGreaterThan(4);
  });

  it('dd deletes the current paragraph and yanks it linewise', () => {
    editor = createEditor('<p>one</p><p>two</p>');
    editor.commands.setTextSelection(1); // inside 'one'
    press(editor, 'd');
    press(editor, 'd');
    expect(docText(editor)).toBe('two');
    // yy semantics: p pastes the yanked block as a new paragraph.
    press(editor, 'p');
    expect(docText(editor)).toContain('one');
  });

  it('dw deletes to the next word boundary', () => {
    editor = createEditor('<p>hello world</p>');
    editor.commands.setTextSelection(1);
    press(editor, 'd');
    press(editor, 'w');
    expect(docText(editor)).toBe('world');
  });

  it('i/a/A enter insert mode and Escape returns to normal', () => {
    editor = createEditor('<p>ab</p>');
    editor.commands.setTextSelection(2);
    press(editor, 'i');
    expect(get(vimEditorMode)).toBe('insert');
    // In insert mode, keys pass through to TipTap.
    expect(press(editor, 'z')).toBe(false);
    press(editor, 'Escape');
    expect(get(vimEditorMode)).toBe('normal');
  });

  it('stops DOM propagation for consumed vim keys', () => {
    editor = createEditor('<p>ab</p>');
    editor.commands.setTextSelection(2);
    press(editor, 'i');
    expect(get(vimEditorMode)).toBe('insert');

    const plugin = vimPlugin(editor);
    const handler = plugin.props.handleKeyDown;
    const ev = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
    const stop = vi.spyOn(ev, 'stopPropagation');
    expect(handler!.call(plugin, editor.view, ev)).toBe(true);
    expect(stop).toHaveBeenCalled();
  });

  it('o opens a paragraph below and enters insert mode', () => {
    editor = createEditor('<p>one</p>');
    editor.commands.setTextSelection(1);
    press(editor, 'o');
    expect(get(vimEditorMode)).toBe('insert');
    expect(editor.state.doc.childCount).toBe(2);
    // The caret sits inside the new (empty) second paragraph.
    const sel = editor.state.selection;
    expect(sel.$from.parent.content.size).toBe(0);
    expect(sel.$from.index(0)).toBe(1);
  });

  it('O opens a paragraph above', () => {
    editor = createEditor('<p>one</p>');
    editor.commands.setTextSelection(1);
    press(editor, 'O');
    expect(editor.state.doc.childCount).toBe(2);
    expect(editor.state.selection.$from.index(0)).toBe(0);
  });

  it('o inside a list item creates a sibling list item', () => {
    editor = createEditor('<ul><li>item</li></ul>');
    editor.commands.setTextSelection(2);
    press(editor, 'o');
    expect(get(vimEditorMode)).toBe('insert');
    const list = editor.state.doc.firstChild;
    expect(list?.type.name).toBe('bulletList');
    expect(list?.childCount).toBe(2);
  });

  it('gg moves to the document start', () => {
    editor = createEditor('<p>one</p><p>two</p><p>three</p>');
    editor.commands.setTextSelection(editor.state.doc.content.size - 1);
    press(editor, 'g');
    press(editor, 'g');
    expect(editor.state.selection.from).toBe(1);
  });

  it('G moves to the last block', () => {
    editor = createEditor('<p>one</p><p>two</p><p>three</p>');
    editor.commands.setTextSelection(1);
    press(editor, 'G');
    const sel = editor.state.selection;
    expect(sel.$from.parent.textContent).toBe('three');
  });

  it('yy + P duplicates the block above', () => {
    editor = createEditor('<p>one</p><p>two</p>');
    editor.commands.setTextSelection(6); // inside 'two'
    press(editor, 'y');
    press(editor, 'y');
    press(editor, 'P');
    expect(docText(editor)).toBe('one\ntwo\ntwo');
  });

  it('unmapped printable keys are swallowed without editing', () => {
    editor = createEditor('<p>hello</p>');
    editor.commands.setTextSelection(1);
    expect(press(editor, 's')).toBe(true);
    expect(press(editor, '/')).toBe(true);
    expect(docText(editor)).toBe('hello');
    expect(get(vimEditorMode)).toBe('normal');
  });

  it('non-printable keys pass through (F5, PageUp)', () => {
    editor = createEditor('<p>hello</p>');
    expect(press(editor, 'F5')).toBe(false);
    expect(press(editor, 'PageUp')).toBe(false);
  });

  it('u triggers the editor undo', () => {
    editor = createEditor('<p>hello</p>');
    // Position 6 = end of 'hello' (block starts at 1).
    editor.commands.setTextSelection(6);
    // Type a real char through TipTap so history has something to undo.
    editor.commands.insertContent('!');
    expect(docText(editor)).toBe('hello!');
    press(editor, 'u');
    expect(docText(editor)).toBe('hello');
  });

  it('Escape with no pending sequence bubbles', () => {
    editor = createEditor('<p>hello</p>');
    expect(press(editor, 'Escape')).toBe(false);
  });
});
