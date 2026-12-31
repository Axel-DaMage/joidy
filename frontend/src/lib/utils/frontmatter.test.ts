import { describe, it, expect } from 'vitest';
import { CORE_SCHEMA, load as yamlLoad, timestampTag } from 'js-yaml';

const TEST_YAML_SCHEMA = CORE_SCHEMA.withTags(timestampTag);

import {
  emitFrontmatterBody,
  frontmatterBody,
  isManagedFrontmatter,
  isReadonlyKey,
  parseFrontmatterRows,
  setFrontmatterInContent,
  type FrontmatterRow,
} from './frontmatter';

function roundTrip(body: string): string {
  return emitFrontmatterBody(parseFrontmatterRows(body));
}

describe('parseFrontmatterRows — typed detection (#2529)', () => {
  it('detects text, number, checkbox, date and list types', () => {
    const rows = parseFrontmatterRows(
      [
        'title: Hello world',
        'count: 42',
        'ratio: 0.5',
        'done: true',
        'draft: false',
        'date: 2026-01-15',
        'tags: [alpha, beta]',
      ].join('\n')
    );
    expect(rows.map((r) => r.type)).toEqual([
      'text',
      'number',
      'number',
      'checkbox',
      'checkbox',
      'date',
      'list',
    ]);
    expect(rows[3].value).toBe('true');
    expect(rows[4].value).toBe('false');
    expect(rows[5].value).toBe('2026-01-15');
    expect(rows[6].items).toEqual(['alpha', 'beta']);
  });

  it('detects block-sequence lists (`- item` lines)', () => {
    const rows = parseFrontmatterRows('items:\n  - one\n  - two\nnext: x');
    expect(rows).toHaveLength(2);
    expect(rows[0].type).toBe('list');
    expect(rows[0].items).toEqual(['one', 'two']);
    expect(rows[1]).toMatchObject({ key: 'next', type: 'text', value: 'x' });
  });

  it('keeps quoted scalars as text with the unquoted value', () => {
    const rows = parseFrontmatterRows('note: "a: b"');
    expect(rows[0]).toMatchObject({ type: 'text', value: 'a: b' });
  });

  it('treats block scalars and nested maps as complex (verbatim)', () => {
    const body = 'desc: |\n  long\n  text\nnested:\n  inner: 1';
    const rows = parseFrontmatterRows(body);
    expect(rows.map((r) => r.type)).toEqual(['complex', 'complex']);
    expect(roundTrip(body)).toBe(body);
  });

  it('drops comments and blank lines (documented limitation)', () => {
    const body = '# hi\na: 1\n\nb: 2';
    expect(roundTrip(body)).toBe('a: 1\nb: 2');
  });

  it('preserves key order on emit', () => {
    const body = 'zebra: z\napple: a\nmango: m';
    expect(roundTrip(body)).toBe(body);
  });
});

describe('emitFrontmatterBody (#2529)', () => {
  it('round-trips a mixed flat document', () => {
    const body = 'a: 1\nb: true\nc: hello\nd: 2026-01-15\ne:\n- x\n- y';
    // Semantic round-trip: emitScalar may quote YAML-1.1 booleans ('y') to
    // preserve string type — assert the parsed mapping is identical.
    expect(yamlLoad(roundTrip(body), { schema: TEST_YAML_SCHEMA })).toEqual(
      yamlLoad(body, { schema: TEST_YAML_SCHEMA })
    );
    expect(roundTrip(body).split('\n')[0]).toBe('a: 1');
  });

  it('emits edited scalar values with quoting when needed', () => {
    const rows = parseFrontmatterRows('a: 1');
    rows[0] = { ...rows[0], type: 'text', value: 'x: y' };
    expect(emitFrontmatterBody(rows)).toBe("a: 'x: y'");
  });

  it('emits edited lists as block sequences', () => {
    const rows = parseFrontmatterRows('tags: [a]');
    rows[0] = { ...rows[0], items: ['a', 'b'], value: 'a, b' };
    expect(emitFrontmatterBody(rows)).toBe('tags:\n- a\n- b');
  });

  it('preserves unknown/complex keys verbatim on emit', () => {
    const body = 'weird:\n  deep: [1, 2]\ntitle: old';
    const rows = parseFrontmatterRows(body);
    rows[1] = { ...rows[1], value: 'new' };
    expect(emitFrontmatterBody(rows)).toBe('weird:\n  deep: [1, 2]\ntitle: new');
  });

  it('quotes strings that would re-parse as another type', () => {
    const rows = parseFrontmatterRows('k: v');
    rows[0] = { ...rows[0], value: 'true' };
    expect(emitFrontmatterBody(rows)).toBe("k: 'true'");
  });
});

describe('setFrontmatterInContent (#2529)', () => {
  it('replaces an existing frontmatter block', () => {
    const content = '---\na: 1\n---\n\n# Body';
    const next = setFrontmatterInContent(content, 'a: 2');
    expect(next).toBe('---\na: 2\n---\n\n# Body');
  });

  it('prepends a frontmatter block when none exists', () => {
    const next = setFrontmatterInContent('# Body', 'a: 1');
    expect(next).toBe('---\na: 1\n---\n\n# Body');
  });
});

describe('managed-key protection (#2529)', () => {
  const managedRows: FrontmatterRow[] = parseFrontmatterRows(
    'joidy_managed: true\ngoal_id: 3\nstate: ACTIVE\ncustom: mine'
  );

  it('detects managed flags', () => {
    expect(isManagedFrontmatter(managedRows)).toBe(true);
    expect(isManagedFrontmatter(parseFrontmatterRows('a: 1'))).toBe(false);
    expect(isManagedFrontmatter(parseFrontmatterRows('joidy_managed: false'))).toBe(false);
  });

  it('locks every joidy_* key even on unmanaged notes', () => {
    expect(isReadonlyKey('joidy_managed', false)).toBe(true);
    expect(isReadonlyKey('joidy_custom', false)).toBe(true);
  });

  it('locks controlled keys only on managed notes', () => {
    expect(isReadonlyKey('goal_id', true)).toBe(true);
    expect(isReadonlyKey('state', true)).toBe(true);
    expect(isReadonlyKey('date', true)).toBe(true);
    expect(isReadonlyKey('goal_id', false)).toBe(false);
    expect(isReadonlyKey('custom', true)).toBe(false);
  });
});

describe('frontmatterBody', () => {
  it('strips the --- fences', () => {
    expect(frontmatterBody('---\na: 1\n---')).toBe('a: 1');
    expect(frontmatterBody('---\r\na: 1\r\n---\r\n')).toBe('a: 1');
    expect(frontmatterBody('')).toBe('');
  });
});
