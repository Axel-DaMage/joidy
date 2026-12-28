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

function renderInlineDelta(yText) {
  const deltas = yText.toDelta();
  let out = '';
  for (const op of deltas) {
    if (typeof op.insert !== 'string') continue;
    let chunk = op.insert;
    const attrs = op.attributes || {};
    if (attrs.code) {
      chunk = `\`${chunk}\``;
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
      chunk = `[${chunk}](${attrs.link.href})`;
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

function makeParagraph(text) {
  const p = new Y.XmlElement('paragraph');
  if (text) {
    const t = new Y.XmlText();
    t.insert(0, text);
    p.insert(0, [t]);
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
      const t = new Y.XmlText();
      t.insert(0, headingMatch[2]);
      h.insert(0, [t]);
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

    // Unordered list
    if (/^[-*+]\s+/.test(line)) {
      const ul = new Y.XmlElement('bulletList');
      const items = [];
      while (i < lines.length && /^[-*+]\s+/.test(lines[i])) {
        const li = new Y.XmlElement('listItem');
        li.insert(0, [makeParagraph(lines[i].replace(/^[-*+]\s+/, ''))]);
        items.push(li);
        i += 1;
      }
      ul.insert(0, items);
      nodes.push(ul);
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
