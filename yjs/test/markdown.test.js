// SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
// SPDX-License-Identifier: AGPL-3.0-or-later

import test from 'node:test';
import assert from 'node:assert/strict';
import * as Y from 'yjs';
import { applyMarkdownToXmlFragment, xmlFragmentToMarkdown } from '../markdown.js';

function fragWithInlineText(text, attributes) {
  const doc = new Y.Doc();
  const frag = doc.getXmlFragment('default');
  const p = new Y.XmlElement('paragraph');
  const t = new Y.XmlText();
  t.insert(0, text, attributes);
  p.insert(0, [t]);
  frag.insert(0, [p]);
  return frag;
}

function firstParagraphText(doc) {
  const paragraph = doc.getXmlFragment('default').get(0);
  assert.equal(paragraph.nodeName, 'paragraph');
  const text = paragraph.get(0);
  assert.ok(text instanceof Y.XmlText);
  return text;
}

test('plain-text metacharacters are escaped when rendering markdown', () => {
  const frag = fragWithInlineText('a * b [c] (d) `e` ~f~ _g_ \\h');
  const md = xmlFragmentToMarkdown(frag);
  assert.equal(md, 'a \\* b \\[c\\] \\(d\\) \\`e\\` \\~f\\~ \\_g\\_ \\\\h');
});

test('escaped markdown round-trips losslessly through apply + render', () => {
  const original = '100% *real* [not](a) link';
  const md1 = xmlFragmentToMarkdown(fragWithInlineText(original));

  const doc = new Y.Doc();
  applyMarkdownToXmlFragment(doc, md1);
  const md2 = xmlFragmentToMarkdown(doc.getXmlFragment('default'));

  assert.equal(md2, md1);
  assert.equal(firstParagraphText(doc).toString(), original);
});

test('backslash escapes in input produce literal metacharacters', () => {
  const doc = new Y.Doc();
  applyMarkdownToXmlFragment(doc, '\\*not italic\\* and \\[not a link\\]');
  assert.equal(firstParagraphText(doc).toString(), '*not italic* and [not a link]');
  assert.equal(xmlFragmentToMarkdown(doc.getXmlFragment('default')), '\\*not italic\\* and \\[not a link\\]');
});

test('javascript: href is dropped on render, label text is kept', () => {
  const frag = fragWithInlineText('click me', { link: { href: 'javascript:alert(1)' } });
  const md = xmlFragmentToMarkdown(frag);
  assert.equal(md, 'click me');
  assert.ok(!md.includes('javascript:'));
});

test('javascript: href in external markdown is not restored as a link', () => {
  const doc = new Y.Doc();
  applyMarkdownToXmlFragment(doc, '[click](javascript:alert)');
  const delta = firstParagraphText(doc).toDelta();
  assert.equal(delta.length, 1);
  assert.equal(delta[0].insert, 'click');
  assert.ok(!delta[0].attributes || !delta[0].attributes.link);
});

test('http/https/mailto hrefs survive the allowlist', () => {
  for (const href of ['https://example.com/p?x=1', 'http://a.b', 'mailto:a@b.c']) {
    const doc = new Y.Doc();
    applyMarkdownToXmlFragment(doc, `[label](${href})`);
    const delta = firstParagraphText(doc).toDelta();
    assert.deepEqual(delta[0].attributes.link, { href });
    assert.equal(xmlFragmentToMarkdown(doc.getXmlFragment('default')), `[label](${href})`);
  }
});

test('external update preserves bold/italic/code/link/strike marks', () => {
  const md = 'a **bold** *it* `code` [l](https://x.y) ~~del~~ z';
  const doc = new Y.Doc();
  applyMarkdownToXmlFragment(doc, md);

  const byInsert = Object.fromEntries(
    firstParagraphText(doc)
      .toDelta()
      .map((d) => [d.insert, d.attributes || {}]),
  );
  assert.equal(byInsert['bold'].bold, true);
  assert.equal(byInsert['it'].italic, true);
  assert.equal(byInsert['code'].code, true);
  assert.deepEqual(byInsert['l'].link, { href: 'https://x.y' });
  assert.equal(byInsert['del'].strike, true);

  // Rendering the fragment again reproduces the same markdown.
  assert.equal(xmlFragmentToMarkdown(doc.getXmlFragment('default')), md);
});

test('nested marks (bold inside link) survive the round-trip', () => {
  const md = '[**bold**](https://x.y)';
  const doc = new Y.Doc();
  applyMarkdownToXmlFragment(doc, md);
  const delta = firstParagraphText(doc).toDelta();
  assert.equal(delta.length, 1);
  assert.equal(delta[0].insert, 'bold');
  assert.equal(delta[0].attributes.bold, true);
  assert.deepEqual(delta[0].attributes.link, { href: 'https://x.y' });
  assert.equal(xmlFragmentToMarkdown(doc.getXmlFragment('default')), md);
});

test('task checkboxes become taskItem nodes with checked state', () => {
  const doc = new Y.Doc();
  applyMarkdownToXmlFragment(doc, '- [x] done\n- [ ] todo');
  const frag = doc.getXmlFragment('default');

  const list = frag.get(0);
  assert.equal(list.nodeName, 'taskList');
  const items = list.toArray();
  assert.equal(items[0].nodeName, 'taskItem');
  assert.equal(items[0].getAttribute('checked'), true);
  assert.equal(items[1].getAttribute('checked'), false);

  assert.equal(xmlFragmentToMarkdown(frag), '- [x] done\n- [ ] todo');
});

test('mixed bullet/task items keep their order', () => {
  const doc = new Y.Doc();
  applyMarkdownToXmlFragment(doc, '- plain\n- [x] checked\n- another');
  const frag = doc.getXmlFragment('default');
  const names = frag.toArray().map((n) => n.nodeName);
  assert.deepEqual(names, ['bulletList', 'taskList', 'bulletList']);
});
