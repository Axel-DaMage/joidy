/**
 * WYSIWYG markdown-mirror round-trip guard.
 *
 * Visual mode is now the DEFAULT editing surface (and the goal editor's only
 * one), so the markdown mirror must not destroy structured content: marked
 * renders markdown → TipTap parses the HTML → turndown serializes it back.
 * These tests pin the two legs that silently drop content when misconfigured:
 *  1. marked emits GFM tables / fenced code that TipTap's TableKit + the
 *     StarterKit CodeBlock can parse (asserted by the HTML shape), and
 *  2. turndown + the gfm plugin write tables and fenced code back out —
 *     without `turndown.use(gfm)` tables flatten to text and `[ ]` states
 *     disappear (the exact corruption the default mode would have caused).
 *
 * The turndown config mirrors WysiwygEditor.svelte — keep them in sync.
 */
import { describe, it, expect } from 'vitest';
import { marked } from 'marked';
import TurndownService from 'turndown';
import turndownPluginGfm from 'turndown-plugin-gfm';

function makeTurndown(): TurndownService {
  const turndown = new TurndownService({
    headingStyle: 'atx',
    codeBlockStyle: 'fenced',
    bulletListMarker: '-',
  });
  turndown.use(turndownPluginGfm.gfm);
  return turndown;
}

describe('WYSIWYG mirror round-trip', () => {
  it('marked renders GFM tables as real table HTML (TableKit-parseable)', () => {
    const html = String(marked.parse('| a | b |\n|---|---|\n| 1 | 2 |\n', { gfm: true }));
    expect(html).toContain('<table>');
    expect(html).toContain('<th');
    expect(html).toContain('<td');
  });

  it('turndown + gfm writes tables back as GFM markdown', () => {
    const md = '| a | b |\n| --- | --- |\n| 1 | 2 |\n';
    const html = String(marked.parse(md, { gfm: true }));
    const back = makeTurndown().turndown(html);
    expect(back).toContain('| a |');
    expect(back).toContain('| 1 |');
    // Re-parsing the serialized table must yield table HTML again (stable loop).
    const reparsed = String(marked.parse(back, { gfm: true }));
    expect(reparsed).toContain('<table>');
  });

  it('turndown + gfm preserves fenced code blocks', () => {
    const md = '```python\nprint("hola")\n```\n';
    const html = String(marked.parse(md, { gfm: true }));
    expect(html).toContain('<pre>');
    const back = makeTurndown().turndown(html);
    expect(back).toContain('```');
    expect(back).toContain('print("hola")');
  });

  it('turndown + gfm preserves task-list checkbox states', () => {
    const md = '- [x] done\n- [ ] todo\n';
    const html = String(marked.parse(md, { gfm: true }));
    const back = makeTurndown().turndown(html);
    expect(back).toContain('[x]');
    expect(back).toContain('[ ]');
  });

  it('plain markdown still round-trips (headings, bold, lists)', () => {
    const md = '# Title\n\nSome **bold** text.\n\n- one\n- two\n';
    const html = String(marked.parse(md, { gfm: true }));
    const back = makeTurndown().turndown(html);
    expect(back).toContain('# Title');
    expect(back).toContain('**bold**');
    // turndown pads list markers for alignment ("-   one") — match the item,
    // not the exact spacing.
    expect(back).toMatch(/-\s+one/);
    expect(back).toMatch(/-\s+two/);
  });
});