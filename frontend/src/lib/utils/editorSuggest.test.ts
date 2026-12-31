import { describe, it, expect } from 'vitest';
import {
  detectWikilinkTrigger,
  detectSlashTrigger,
  detectEditorTrigger,
  scoreNoteMatch,
  filterNoteSuggestions,
  noteFolderHint,
  buildWikilink,
} from './editorSuggest';

describe('detectWikilinkTrigger', () => {
  it('detects an open [[ at the caret', () => {
    const t = detectWikilinkTrigger('hello [[');
    expect(t).toMatchObject({ kind: 'wikilink', query: '', target: '' });
    // "hello " is 6 chars — `[[` starts at 6.
    expect(t?.from).toBe(6);
  });

  it('carries the typed query', () => {
    const t = detectWikilinkTrigger('see [[meet');
    expect(t).toMatchObject({ kind: 'wikilink', from: 4, query: 'meet', target: 'meet' });
    expect(t?.alias).toBeUndefined();
  });

  it('splits target and alias on the first pipe', () => {
    const t = detectWikilinkTrigger('[[meet|sync');
    expect(t).toMatchObject({ target: 'meet', alias: 'sync', query: 'meet|sync' });
  });

  it('keeps a second pipe inside the alias', () => {
    const t = detectWikilinkTrigger('[[a|b|c');
    expect(t).toMatchObject({ target: 'a', alias: 'b|c' });
  });

  it('does not trigger once the link is closed', () => {
    expect(detectWikilinkTrigger('see [[meet]] ')).toBeNull();
    expect(detectWikilinkTrigger('see [[meet]')).toBeNull();
  });

  it('does not trigger across a newline', () => {
    expect(detectWikilinkTrigger('[[foo\nbar')).toBeNull();
  });

  it('uses the last open [[ when several appear', () => {
    //           0123456789012345 6
    const t = detectWikilinkTrigger('[[done]] and [[wi');
    expect(t).toMatchObject({ query: 'wi' });
    expect(t?.from).toBe(13);
  });

  it('triggers inside an ![[embed]] opener too', () => {
    const t = detectWikilinkTrigger('![[img');
    expect(t).toMatchObject({ kind: 'wikilink', from: 1, query: 'img' });
  });

  it('caps very long queries', () => {
    const q = 'x'.repeat(200);
    expect(detectWikilinkTrigger(`[[${q}`)).toBeNull();
  });
});

describe('detectSlashTrigger', () => {
  it('triggers on / at the start of the buffer', () => {
    expect(detectSlashTrigger('/')).toMatchObject({ kind: 'slash', from: 0, query: '' });
  });

  it('triggers on / at the start of a line', () => {
    const t = detectSlashTrigger('first\n/h');
    expect(t).toMatchObject({ kind: 'slash', from: 6, query: 'h' });
  });

  it('does not trigger mid-line', () => {
    expect(detectSlashTrigger('text /h')).toBeNull();
    expect(detectSlashTrigger('a/b')).toBeNull();
  });

  it('does not trigger when the query contains a space', () => {
    expect(detectSlashTrigger('/he llo')).toBeNull();
  });

  it('does not trigger on //', () => {
    expect(detectSlashTrigger('//x')).toBeNull();
  });
});

describe('detectEditorTrigger', () => {
  it('prefers wikilink over slash', () => {
    expect(detectEditorTrigger('[[a /h')?.kind).toBe('wikilink');
  });
  it('falls back to slash', () => {
    expect(detectEditorTrigger('x\n/tab')?.kind).toBe('slash');
  });
  it('returns null with no trigger', () => {
    expect(detectEditorTrigger('plain text')).toBeNull();
  });
});

describe('scoreNoteMatch', () => {
  it('empty query matches everything at baseline', () => {
    expect(scoreNoteMatch('Anything', '')).toBeGreaterThan(0);
  });
  it('exact beats prefix beats substring beats fuzzy', () => {
    const exact = scoreNoteMatch('meeting', 'meeting');
    const prefix = scoreNoteMatch('meeting notes', 'meet');
    const sub = scoreNoteMatch('weekly meeting', 'meet');
    const fuzzy = scoreNoteMatch('mxexetx', 'meet');
    expect(exact).toBeGreaterThan(prefix);
    expect(prefix).toBeGreaterThan(sub);
    expect(sub).toBeGreaterThan(fuzzy);
    expect(fuzzy).toBeGreaterThanOrEqual(0);
  });
  it('returns negative for no match', () => {
    expect(scoreNoteMatch('shopping', 'zzzz')).toBeLessThan(0);
  });
});

describe('filterNoteSuggestions', () => {
  const notes = [
    { id: 1, title: 'Shopping list', source_path: '/vault/Inbox/shopping.md' },
    { id: 2, title: 'Meeting notes', source_path: '/vault/Diario/meeting.md' },
    { id: 3, title: 'Meditation log', source_path: null },
    { id: 4, title: 'Recipes', source_path: '/vault/recipes.md' },
  ];

  it('ranks best matches first and caps the list', () => {
    const res = filterNoteSuggestions(notes, 'meet');
    expect(res[0].title).toBe('Meeting notes');
    expect(res.every((r) => r.exists)).toBe(true);
    expect(filterNoteSuggestions(notes, 'e', 2)).toHaveLength(2);
  });

  it('empty query returns notes in input order', () => {
    const res = filterNoteSuggestions(notes, '');
    expect(res.map((r) => r.title)).toEqual(notes.map((n) => n.title));
  });

  it('exposes the vault folder hint', () => {
    const res = filterNoteSuggestions(notes, 'meet');
    expect(res[0].hint).toBe('Diario');
  });

  it('filters out non-matching titles', () => {
    const res = filterNoteSuggestions(notes, 'xyz');
    expect(res).toHaveLength(0);
  });
});

describe('noteFolderHint', () => {
  it('returns the parent folder of source_path', () => {
    expect(noteFolderHint({ id: 1, title: 't', source_path: '/vault/Diario/2024.md' })).toBe(
      'Diario'
    );
    expect(noteFolderHint({ id: 1, title: 't', source_path: 'note.md' })).toBe('');
    expect(noteFolderHint({ id: 1, title: 't', source_path: null })).toBe('');
  });
});

describe('buildWikilink', () => {
  it('builds a plain link', () => {
    expect(buildWikilink('Meeting notes')).toBe('[[Meeting notes]]');
  });
  it('builds an aliased link', () => {
    expect(buildWikilink('Meeting notes', 'notes')).toBe('[[Meeting notes|notes]]');
  });
  it('strips syntax-breaking characters', () => {
    expect(buildWikilink('a]b[c', 'x|y')).toBe('[[abc|xy]]');
    expect(buildWikilink('a\nb')).toBe('[[ab]]');
  });
});
