// SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * Lightweight bidirectional conversion between TipTap's Yjs XmlFragment
 * (`default`) and Markdown (#771).
 *
 * Used by the Yjs server for:
 * 1. Deriving Markdown from the Yjs document on debounced persistence so
 *    `notes.content` stays in sync with collaborative edits.
 * 2. Applying non-collaborative updates (vault watcher / REST API) into an
 *    active Yjs room so connected TipTap clients receive the change live.
 */

import * as Y from 'yjs';

// CommonMark: a backslash escapes any ASCII punctuation character.
const ESCAPABLE_RE = /[!"#$%&'()*+,\-./:;<=>?@[\\\]^_`{|}~]/;

// Metacharacters that must be escaped when serializing plain inline text so
// the emitted Markdown cannot be corrupted (and round-trips losslessly).
const INLINE_ESCAPE_RE = /[\\`*_[\]~()]/g;

// Only these URL schemes are allowed in link hrefs (XSS sink guard, #2314).
const ALLOWED_LINK_SCHEME_RE = /^(https?:\/\/|mailto:)/i;

function escapeMarkdownText(text) {
  return text.replace(INLINE_ESCAPE_RE, '\\$&');
}

/**
 * Validate a link href against the scheme allowlist and neutralize characters
 * that would break out of the `[text](href)` syntax. Returns the safe href,
 * or null when the href must be dropped entirely (e.g. `javascript:` URIs).
 */
function sanitizeLinkHref(href) {
  const trimmed = String(href || '').trim();
  if (!ALLOWED_LINK_SCHEME_RE.test(trimmed)) return null;
  // encodeURIComponent leaves ()<>\ intact — percent-encode them explicitly so
  // the href cannot break out of the `[text](href)` syntax.
  return trimmed.replace(/[\s()<>\\]/g, (c) => `%${c.charCodeAt(0).toString(16).toUpperCase()}`);
}

function renderInlineDelta(yText) {
  const deltas = yText.toDelta();
  let out = '';
  for (const op of deltas) {
    if (typeof op.insert !== 'string') continue;
    const attrs = op.attributes || {};
    // Content inside inline code is literal — never backslash-escape it.
    let chunk = attrs.code ? op.insert : escapeMarkdownText(op.insert);
    if (attrs.code) {
      const runs = chunk.match(/`+/g);
      const longest = runs ? Math.max(...runs.map((r) => r.length)) : 0;
      const fence = '`'.repeat(longest + 1);
      const pad = /^`|`$/.test(chunk) ? ' ' : '';
      chunk = `${fence}${pad}${chunk}${pad}${fence}`;
    }
    if (attrs.bold) {
      chunk = `**${chunk}**`;
    }
    if (attrs.italic) {
      chunk = `*${chunk}*`;
    }
    if (attrs.strike) {
      chunk = `~~${chunk}~~`;
    }
    if (attrs.link && attrs.link.href) {
      const safeHref = sanitizeLinkHref(attrs.link.href);
      if (safeHref) {
        chunk = `[${chunk}](${safeHref})`;
      }
    }
    out += chunk;
  }
  return out;
}

function renderInlineChildren(el) {
  let out = '';
  for (const child of el.toArray()) {
    if (child instanceof Y.XmlText) {
      out += renderInlineDelta(child);
    } else if (child instanceof Y.XmlElement) {
      if (child.nodeName === 'hardBreak') {
        out += '  \n';
      } else {
        out += renderInlineChildren(child);
      }
    }
  }
  return out;
}

function renderBlock(node, listContext = null) {
  if (node instanceof Y.XmlText) {
    return renderInlineDelta(node);
  }
  if (!(node instanceof Y.XmlElement)) {
    return '';
  }

  const name = node.nodeName;
  switch (name) {
    case 'paragraph':
      return renderInlineChildren(node);

    case 'heading': {
      const level = Math.min(6, Math.max(1, Number(node.getAttribute('level')) || 1));
      return `${'#'.repeat(level)} ${renderInlineChildren(node)}`;
    }

    case 'blockquote': {
      const inner = node
        .toArray()
        .map((c) => renderBlock(c))
        .filter((s) => s.length > 0)
        .join('\n\n');
      return inner
        .split('\n')
        .map((line) => `> ${line}`)
        .join('\n');
    }

    case 'codeBlock': {
      const lang = node.getAttribute('language') || '';
      const code = node
        .toArray()
        .map((c) => (c instanceof Y.XmlText ? c.toString() : renderInlineChildren(c)))
        .join('');
      return `\`\`\`${lang}\n${code}\n\`\`\``;
    }

    case 'horizontalRule':
      return '---';

    case 'bulletList': {
      return node
        .toArray()
        .map((item) => renderBlock(item, { ordered: false }))
        .filter((s) => s.length > 0)
        .join('\n');
    }

    case 'orderedList': {
      return node
        .toArray()
        .map((item, idx) => renderBlock(item, { ordered: true, index: idx + 1 }))
        .filter((s) => s.length > 0)
        .join('\n');
    }

    case 'taskList': {
      return node
        .toArray()
        .map((item) => renderBlock(item, { task: true }))
        .filter((s) => s.length > 0)
        .join('\n');
    }

    case 'listItem':
    case 'taskItem': {
      const body = node
        .toArray()
        .map((c) => renderBlock(c))
        .filter((s) => s.length > 0)
        .join('\n  ');
      if (listContext?.task || name === 'taskItem') {
        const checked = Boolean(node.getAttribute('checked'));
        return `- [${checked ? 'x' : ' '}] ${body}`;
      }
      if (listContext?.ordered) {
        return `${listContext.index || 1}. ${body}`;
      }
      return `- ${body}`;
    }

    default:
      return node
        .toArray()
        .map((c) => renderBlock(c))
        .filter((s) => s.length > 0)
        .join('\n\n');
  }
}

/**
 * Serialize a TipTap/ProseMirror Yjs XmlFragment to Markdown.
 */
export function xmlFragmentToMarkdown(fragment) {
  const blocks = [];
  for (const child of fragment.toArray()) {
    blocks.push(renderBlock(child));
  }
  return blocks.join('\n\n').trimEnd();
}

/**
 * Parse inline markdown spans into delta segments `{ insert, attributes? }`.
 * Supports `` `code` ``, `**bold**`, `*italic*`, `~~strike~~`, `[text](href)`
 * and backslash escapes; marks may nest (e.g. bold inside a link).
 */
function parseInline(text, marks = {}) {
  const deltas = [];
  let buf = '';
  const flush = () => {
    if (buf.length === 0) return;
    const delta = { insert: buf };
    if (Object.keys(marks).length > 0) {
      delta.attributes = { ...marks };
    }
    deltas.push(delta);
    buf = '';
  };

  let i = 0;
  while (i < text.length) {
    const ch = text[i];

    // Backslash escape: `\x` with ASCII punctuation emits the literal char.
    if (ch === '\\' && i + 1 < text.length && ESCAPABLE_RE.test(text[i + 1])) {
      buf += text[i + 1];
      i += 2;
      continue;
    }

    const rest = text.slice(i);
    let m;

    // Inline code (backtick fence may be longer than one char).
    if (ch === '`' && (m = rest.match(/^(`+)([\s\S]+?)\1/))) {
      flush();
      deltas.push({ insert: m[2], attributes: { ...marks, code: true } });
      i += m[0].length;
      continue;
    }

    // Bold (must be tried before italic so `**` is not read as `*`).
    if ((m = rest.match(/^\*\*([\s\S]+?)\*\*/))) {
      flush();
      deltas.push(...parseInline(m[1], { ...marks, bold: true }));
      i += m[0].length;
      continue;
    }

    // Strikethrough.
    if ((m = rest.match(/^~~([\s\S]+?)~~/))) {
      flush();
      deltas.push(...parseInline(m[1], { ...marks, strike: true }));
      i += m[0].length;
      continue;
    }

    // Italic.
    if ((m = rest.match(/^\*([^*]+)\*/))) {
      flush();
      deltas.push(...parseInline(m[1], { ...marks, italic: true }));
      i += m[0].length;
      continue;
    }

    // Link — href is sanitized; non-allowlisted schemes keep the label only.
    // Scanned manually: the equivalent regex `(?:\\.|[^\]])*` is ambiguous
    // (backslash matches both branches) and trips CodeQL js/redos.
    if (ch === '[') {
      const linkMatch = matchInlineLink(rest);
      if (linkMatch) {
        flush();
        const href = sanitizeLinkHref(linkMatch.href);
        const linkMarks = href ? { ...marks, link: { href } } : marks;
        deltas.push(...parseInline(linkMatch.label, linkMarks));
        i += linkMatch.length;
        continue;
      }
    }

    buf += ch;
    i += 1;
  }
  flush();
  return deltas;
}

/**
 * Match `[label](href)` at the start of `rest` (which begins with `[`) without
 * a regex — strictly linear, no backtracking. Mirrors the original pattern:
 * label chars are `\x` escapes or anything but an unescaped `]`; href is
 * `[^)\s]*` terminated by `)`. Returns `{ label, href, length }` or null.
 */
function matchInlineLink(rest) {
  let j = 1;
  while (j < rest.length) {
    const c = rest[j];
    if (c === '\\') {
      j += 2;
      continue;
    }
    if (c === ']') break;
    j += 1;
  }
  if (j >= rest.length || rest[j + 1] !== '(') return null;
  const label = rest.slice(1, j);
  let k = j + 2;
  while (k < rest.length && rest[k] !== ')') {
    if (/\s/.test(rest[k])) return null;
    k += 1;
  }
  if (k >= rest.length) return null;
  return { label, href: rest.slice(j + 2, k), length: k + 1 };
}

function makeInlineXmlText(text) {
  const deltas = parseInline(text);
  const t = new Y.XmlText();
  // Insert the plain text first, then apply each mark as a format range —
  // inserting formatted chunks directly lets attributes bleed onto adjacent
  // plain text at item boundaries.
  t.insert(0, deltas.map((d) => d.insert).join(''));
  let pos = 0;
  for (const delta of deltas) {
    if (delta.attributes) {
      t.format(pos, delta.insert.length, delta.attributes);
    }
    pos += delta.insert.length;
  }
  return t;
}

function makeParagraph(text) {
  const p = new Y.XmlElement('paragraph');
  if (text) {
    p.insert(0, [makeInlineXmlText(text)]);
  }
  return p;
}

/**
 * Replace the contents of `doc.getXmlFragment('default')` with blocks parsed
 * from `markdown` inside a single Yjs transaction tagged with `origin`.
 */
export function applyMarkdownToXmlFragment(doc, markdown, origin = 'external-update') {
  const fragment = doc.getXmlFragment('default');
  const lines = String(markdown || '').replace(/\r\n/g, '\n').split('\n');
  const nodes = [];

  let i = 0;
  while (i < lines.length) {
    const line = lines[i];

    // Fenced code block (allow multi-word info strings such as ```ts title="demo")
    const fenceMatch = line.match(/^```(\S*).*$/);
    if (fenceMatch) {
      const lang = fenceMatch[1] || '';
      const codeLines = [];
      i += 1;
      while (i < lines.length && !lines[i].startsWith('```')) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1; // skip closing fence
      const codeEl = new Y.XmlElement('codeBlock');
      if (lang) codeEl.setAttribute('language', lang);
      const t = new Y.XmlText();
      t.insert(0, codeLines.join('\n'));
      codeEl.insert(0, [t]);
      nodes.push(codeEl);
      continue;
    }

    // Blank line separator
    if (line.trim() === '') {
      i += 1;
      continue;
    }

    // Horizontal rule
    if (/^(-{3,}|\*{3,}|_{3,})\s*$/.test(line.trim())) {
      nodes.push(new Y.XmlElement('horizontalRule'));
      i += 1;
      continue;
    }

    // ATX heading
    const headingMatch = line.match(/^(#{1,6})\s+(.*)$/);
    if (headingMatch) {
      const h = new Y.XmlElement('heading');
      h.setAttribute('level', headingMatch[1].length);
      h.insert(0, [makeInlineXmlText(headingMatch[2])]);
      nodes.push(h);
      i += 1;
      continue;
    }

    // Blockquote
    if (line.startsWith('> ')) {
      const quoteLines = [];
      while (i < lines.length && lines[i].startsWith('> ')) {
        quoteLines.push(lines[i].slice(2));
        i += 1;
      }
      const bq = new Y.XmlElement('blockquote');
      bq.insert(0, [makeParagraph(quoteLines.join('\n'))]);
      nodes.push(bq);
      continue;
    }

    // Unordered list (`- [ ]`/`- [x]` items become task lists). Consecutive
    // items of the same kind are grouped so mixed lists keep their order.
    if (/^[-*+]\s+/.test(line)) {
      const runs = [];
      while (i < lines.length && /^[-*+]\s+/.test(lines[i])) {
        const body = lines[i].replace(/^[-*+]\s+/, '');
        const task = body.match(/^\[([ xX])\]\s+(.*)$/);
        const kind = task ? 'taskList' : 'bulletList';
        const li = new Y.XmlElement(task ? 'taskItem' : 'listItem');
        if (task) {
          li.setAttribute('checked', task[1].toLowerCase() === 'x');
          li.insert(0, [makeParagraph(task[2])]);
        } else {
          li.insert(0, [makeParagraph(body)]);
        }
        if (runs.length === 0 || runs[runs.length - 1].kind !== kind) {
          runs.push({ kind, items: [] });
        }
        runs[runs.length - 1].items.push(li);
        i += 1;
      }
      for (const run of runs) {
        const list = new Y.XmlElement(run.kind);
        list.insert(0, run.items);
        nodes.push(list);
      }
      continue;
    }

    // Ordered list
    if (/^\d+\.\s+/.test(line)) {
      const ol = new Y.XmlElement('orderedList');
      const items = [];
      while (i < lines.length && /^\d+\.\s+/.test(lines[i])) {
        const li = new Y.XmlElement('listItem');
        li.insert(0, [makeParagraph(lines[i].replace(/^\d+\.\s+/, ''))]);
        items.push(li);
        i += 1;
      }
      ol.insert(0, items);
      nodes.push(ol);
      continue;
    }

    // Paragraph (coalesce contiguous non-empty lines)
    const paraLines = [];
    while (
      i < lines.length &&
      lines[i].trim() !== '' &&
      !/^(#{1,6}\s|```|> |[-*+]\s|\d+\.\s)/.test(lines[i])
    ) {
      paraLines.push(lines[i]);
      i += 1;
    }
    if (paraLines.length === 0) {
      paraLines.push(lines[i]);
      i += 1;
    }
    nodes.push(makeParagraph(paraLines.join('\n')));
  }

  doc.transact(() => {
    if (fragment.length > 0) {
      fragment.delete(0, fragment.length);
    }
    if (nodes.length > 0) {
      fragment.insert(0, nodes);
    }
  }, origin);
}
