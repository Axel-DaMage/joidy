// Editor inline-suggestion logic (#2557): `[[wikilink]]` note autocomplete
// and `/` slash-command trigger detection plus fuzzy note matching.
//
// The module is pure — it never touches the DOM, stores or the API — so both
// editing surfaces (the raw <textarea> and the TipTap WYSIWYG editor) share
// the exact same trigger semantics, and the logic is unit-testable in
// isolation. Callers hand it "the text before the caret" (the whole visible
// buffer prefix for the textarea, the current textblock prefix for TipTap)
// and get back a typed trigger descriptor they can map to their own
// coordinate space (textarea char index vs. ProseMirror position).

import type { Component } from 'svelte';

export type SuggestTriggerKind = 'wikilink' | 'slash';

export interface SuggestTrigger {
  kind: SuggestTriggerKind;
  /**
   * Offset where the trigger token starts (`[[` or `/`), in the same index
   * space as the string passed to the detector.
   */
  from: number;
  /** Raw text typed after the trigger, e.g. `meet|sync` for `[[meet|sync`. */
  query: string;
  /** Wikilink only: the note-target part before an optional `|`. */
  target?: string;
  /** Wikilink only: the alias after `|` — undefined while no pipe is typed. */
  alias?: string;
}

/**
 * Generic row rendered by `EditorSuggestMenu` — surfaces map their domain
 * objects (note suggestion / slash command) onto this and carry the domain
 * object in `payload`.
 */
export interface SuggestMenuItem {
  id: string;
  label: string;
  hint?: string;
  icon?: Component;
  /** Accent styling for action rows (e.g. "Create note"). */
  action?: boolean;
  payload?: unknown;
}

/**
 * A suggestion row for the `[[` menu. `exists === false` marks the
 * create-on-missing-target row the host may append for an unmatched query.
 */
export interface NoteSuggestion {
  /** Title inserted into the `[[…]]` link. */
  title: string;
  /** Existing note id — undefined for the create row. */
  noteId?: number;
  /** Secondary line (vault folder derived from source_path). */
  hint?: string;
  exists: boolean;
}

// Caps keep pathological inputs (a 200KB line of `[`) O(bounded).
const MAX_WIKILINK_QUERY = 120;
const MAX_SLASH_QUERY = 40;

// Last `[[` run before the caret with no closing bracket or newline inside —
// typing `]` after a completed `[[]]` or a `\n` cancels the trigger, which is
// also what makes `![[embed]]` work (embeds of notes are valid links).
const WIKILINK_RE = new RegExp(`\\[\\[([^\\[\\]\\n]{0,${MAX_WIKILINK_QUERY}})$`);

// `/` only at the very start of a line/block (Obsidian/Notion convention):
// `text /code` mid-sentence must not pop the menu. The query is non-space so
// `/my cmd` stops matching once a space is typed.
const SLASH_RE = new RegExp(`^\\/([^\\s/]{0,${MAX_SLASH_QUERY}})$`);

/**
 * Detect an open `[[` wikilink trigger at the end of `textBeforeCaret`.
 * `query` carries the raw post-`[[` text; `target`/`alias` split it on the
 * first `|` so a typed alias survives the suggestion insertion.
 */
export function detectWikilinkTrigger(textBeforeCaret: string): SuggestTrigger | null {
  const m = WIKILINK_RE.exec(textBeforeCaret);
  if (!m) return null;
  const raw = m[1];
  const pipe = raw.indexOf('|');
  const target = pipe === -1 ? raw : raw.slice(0, pipe);
  const alias = pipe === -1 ? undefined : raw.slice(pipe + 1);
  return {
    kind: 'wikilink',
    from: textBeforeCaret.length - m[0].length,
    query: raw,
    target,
    alias,
  };
}

/**
 * Detect a `/command` trigger: a `/` at the start of the current line,
 * followed by non-space chars only.
 */
export function detectSlashTrigger(textBeforeCaret: string): SuggestTrigger | null {
  const lineStart = textBeforeCaret.lastIndexOf('\n') + 1;
  const tail = textBeforeCaret.slice(lineStart);
  const m = SLASH_RE.exec(tail);
  if (!m) return null;
  return { kind: 'slash', from: lineStart, query: m[1] };
}

/** First active trigger (wikilink wins over slash on overlap). */
export function detectEditorTrigger(textBeforeCaret: string): SuggestTrigger | null {
  return detectWikilinkTrigger(textBeforeCaret) ?? detectSlashTrigger(textBeforeCaret);
}

/**
 * Subsequence match (fuzzy) — chars of `q` must appear in `s` in order.
 */
function isSubsequence(q: string, s: string): boolean {
  let i = 0;
  for (let j = 0; j < s.length && i < q.length; j++) {
    if (s[j] === q[i]) i++;
  }
  return i === q.length;
}

/**
 * Rank a note title against the wikilink query — higher is better, negative
 * means "no match". Exact > prefix > substring > subsequence; earlier match
 * positions win ties. An empty query matches everything at a baseline so the
 * menu can offer the most recent notes before anything is typed.
 */
export function scoreNoteMatch(title: string, query: string): number {
  const t = title.trim().toLowerCase();
  const q = query.trim().toLowerCase();
  if (!t) return -1;
  if (!q) return 1;
  if (t === q) return 1000;
  if (t.startsWith(q)) return 500 - Math.min(q.length, 50);
  const idx = t.indexOf(q);
  if (idx >= 0) return 250 - Math.min(idx, 100);
  if (isSubsequence(q, t)) return 50 - t.length;
  return -1;
}

interface SuggestibleNote {
  id: number;
  title: string;
  source_path?: string | null;
}

/**
 * Vault folder hint for the suggestion row — the directory part of
 * `source_path` (`vault/Diario/2024-01-01.md` → `Diario`), empty otherwise.
 */
export function noteFolderHint(note: SuggestibleNote): string {
  const p = (note.source_path || '').replace(/\\/g, '/');
  const slash = p.lastIndexOf('/');
  if (slash < 0) return '';
  const dir = p.slice(0, slash);
  const last = dir.lastIndexOf('/');
  return last < 0 ? dir : dir.slice(last + 1);
}

/**
 * Fuzzy-filter notes by `query` (target part of `[[target|alias`), best
 * first, capped at `limit`. Stable within equal scores (input order wins),
 * which preserves the list's natural recency ordering.
 */
export function filterNoteSuggestions(
  notes: SuggestibleNote[],
  query: string,
  limit = 8
): NoteSuggestion[] {
  return notes
    .map((n, i) => ({ n, i, score: scoreNoteMatch(n.title, query) }))
    .filter((r) => r.score >= 0)
    .sort((a, b) => b.score - a.score || a.i - b.i)
    .slice(0, limit)
    .map((r) => ({
      title: r.n.title,
      noteId: r.n.id,
      hint: noteFolderHint(r.n),
      exists: true,
    }));
}

/** Characters that would corrupt the `[[…]]` syntax itself. */
const WIKILINK_UNSAFE = /[[\]\n\r|]/g;

/**
 * Build the literal wikilink text to insert. Target and alias are sanitized
 * so a note title containing brackets can't break the syntax.
 */
export function buildWikilink(target: string, alias?: string): string {
  const t = target.replace(WIKILINK_UNSAFE, '').trim();
  const a = alias?.replace(WIKILINK_UNSAFE, '').trim();
  return a ? `[[${t}|${a}]]` : `[[${t}]]`;
}
