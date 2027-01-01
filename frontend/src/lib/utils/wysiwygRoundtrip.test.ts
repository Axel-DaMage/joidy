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
import { describe, it, expect, vi } from 'vitest';

// Mock $app/env so `browser` is true (jsdom): markdown.ts's session/api
// imports resolve the same way they do in markdown.test.ts.
vi.mock('$app/env', () => ({ browser: true, dev: false }));

import { marked } from 'marked';
import TurndownService from 'turndown';
import { gfm as turndownGfm } from 'turndown-plugin-gfm';
import { restoreCalloutMarkers, restoreWikilinks, tagCalloutBlockquotes } from './markdown';

function makeTurndown(): TurndownService {
  const turndown = new TurndownService({
    headingStyle: 'atx',
    codeBlockStyle: 'fenced',
    bulletListMarker: '-',
  });
  turndown.use(turndownGfm);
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

describe('WYSIWYG callout round-trip (#2528)', () => {
  it('tagCalloutBlockquotes marks > [!type] quotes but keeps the marker text', () => {
    const html = String(marked.parse('> [!warning] Hey\n> body\n', { gfm: true, breaks: true }));
    const tagged = tagCalloutBlockquotes(html);
    expect(tagged).toContain('data-callout="warning"');
    // The marker stays in the document so the turndown mirror round-trips it.
    expect(tagged).toContain('[!warning]');
  });

  it('tagCalloutBlockquotes records fold state', () => {
    const html = String(marked.parse('> [!tip]- Title\n> body\n', { gfm: true, breaks: true }));
    const tagged = tagCalloutBlockquotes(html);
    expect(tagged).toContain('data-callout-fold="collapsed"');
    expect(tagged).toContain('[!tip]-');
  });

  it('leaves ordinary blockquotes untagged', () => {
    const html = String(marked.parse('> plain quote\n', { gfm: true }));
    expect(tagCalloutBlockquotes(html)).toBe(html);
  });

  it('turndown callout markers survive serialization (no \\[! escape)', () => {
    const md = '> [!note] Title\n> body **bold**\n';
    const html = String(marked.parse(md, { gfm: true, breaks: true }));
    const back = restoreCalloutMarkers(makeTurndown().turndown(html));
    expect(back).toContain('> [!note] Title');
    expect(back).not.toContain('\\[!');
    // The restored markdown is still a callout marker on re-parse — marked
    // emits the same [!note] blockquote again (stable loop).
    const reparsed = String(marked.parse(back, { gfm: true, breaks: true }));
    expect(tagCalloutBlockquotes(reparsed)).toContain('data-callout="note"');
  });

  it('restores fold markers and handles nested quotes', () => {
    const back = restoreCalloutMarkers('> \\[!tip\\]- T\n> > \\[!note\\] nested\n');
    expect(back).toContain('> [!tip]- T');
    expect(back).toContain('> > [!note] nested');
  });

  it('does not unescape brackets that are not callout markers', () => {
    const back = restoreCalloutMarkers('> \\[link\\] text\nplain \\[x\\]\n');
    expect(back).toBe('> \\[link\\] text\nplain \\[x\\]\n');
  });

  it('plain blockquotes still round-trip', () => {
    const md = '> just a quote\n';
    const html = String(marked.parse(md, { gfm: true }));
    const back = restoreCalloutMarkers(makeTurndown().turndown(html));
    expect(back).toContain('> just a quote');
  });
});

describe('WYSIWYG wikilink round-trip (#2687)', () => {
  // Mirrors WysiwygEditor.htmlToMarkdown: marked → (TipTap document text) →
  // turndown → restoreWikilinks. Turndown escapes literal [[…]] text into
  // \[\[…\]\] — the bug that corrupted wikilinks/embeds on save.
  const serialize = (md: string) =>
    restoreWikilinks(
      makeTurndown().turndown(String(marked.parse(md, { gfm: true, breaks: true })))
    );

  it('restores [[wikilinks]] and ![[embeds]] escaped by turndown', () => {
    const back = serialize('Link a [[Nota de prueba E2E]] y ![[img.png]] embed.');
    expect(back).toContain('[[Nota de prueba E2E]]');
    expect(back).toContain('![[img.png]]');
    expect(back).not.toContain('\\[');
  });

  it('restores [[title|alias]] links', () => {
    const back = serialize('See [[Note Title|pretty alias]] here.');
    expect(back).toContain('[[Note Title|pretty alias]]');
  });

  it('keeps wikilinks inside blockquotes and list items', () => {
    expect(serialize('> quote with [[Note]] inside')).toContain('[[Note]]');
    expect(serialize('- item [[Other Note]]')).toContain('[[Other Note]]');
  });

  it('undoes turndown escapes inside the target so titles stay verbatim', () => {
    // `*` and `_` inside titles serialize as \* / \_ — the restore must not
    // leave those backslashes inside the reconstructed link.
    expect(serialize('See [[a*b_c]]')).toContain('[[a*b_c]]');
  });

  it('is a stable loop — a second round-trip is identical', () => {
    const md = 'Link a [[Nota de prueba E2E]] y ![[img.png]] embed.';
    const once = serialize(md);
    expect(serialize(once)).toBe(once);
  });

  it('leaves escaped wikilinks inside fenced code untouched', () => {
    // Code documenting the literal escape syntax keeps its backslashes.
    const back = serialize('```\n\\[\\[x\\]\\]\n```');
    expect(back).toContain('\\[\\[x\\]\\]');
  });

  it('does not unescape brackets that are not wikilinks', () => {
    const input = 'plain \\[x\\] and \\[not a link\\] stay\n';
    expect(restoreWikilinks(input)).toBe(input);
  });

  it('requires a non-empty target', () => {
    const input = 'empty \\[\\[\\]\\] and blank \\[\\[ \\]\\] stay';
    expect(restoreWikilinks(input)).toBe(input);
  });
});