import { describe, it, expect } from 'vitest';
import {
  getSlashCommands,
  registerSlashCommand,
  unregisterSlashCommand,
  filterSlashCommands,
  resolveSlashMarkdown,
  type SlashCommand,
} from './slashCommands';

describe('slash command registry', () => {
  it('exposes the default block set', () => {
    const ids = getSlashCommands().map((c) => c.id);
    for (const id of [
      'heading1',
      'heading2',
      'heading3',
      'bulletList',
      'orderedList',
      'taskList',
      'quote',
      'callout',
      'codeBlock',
      'table',
      'divider',
      'dailyNote',
    ]) {
      expect(ids).toContain(id);
    }
  });

  it('register adds and same-id replaces', () => {
    const custom: SlashCommand = {
      id: 'custom-x',
      labelKey: 'noteEditor.slash.heading1',
      keywords: ['x'],
      markdown: 'X',
    };
    registerSlashCommand(custom);
    expect(getSlashCommands().some((c) => c.id === 'custom-x')).toBe(true);
    registerSlashCommand({ ...custom, markdown: 'Y' });
    const found = getSlashCommands().find((c) => c.id === 'custom-x');
    expect(found?.markdown).toBe('Y');
    expect(getSlashCommands().filter((c) => c.id === 'custom-x')).toHaveLength(1);
    expect(unregisterSlashCommand('custom-x')).toBe(true);
    expect(unregisterSlashCommand('custom-x')).toBe(false);
  });
});

describe('filterSlashCommands', () => {
  const all = getSlashCommands();

  it('empty query returns all in order', () => {
    expect(filterSlashCommands(all, '').map((c) => c.id)).toEqual(all.map((c) => c.id));
  });

  it('matches by id prefix', () => {
    const res = filterSlashCommands(all, 'head');
    expect(res[0].id).toBe('heading1');
    expect(res.map((c) => c.id)).toContain('heading2');
  });

  it('matches by keyword', () => {
    const res = filterSlashCommands(all, 'checkbox');
    expect(res.map((c) => c.id)).toContain('taskList');
  });

  it('matches against the resolved label when provided', () => {
    const res = filterSlashCommands(all, 'encabez', (c) =>
      c.id === 'heading1' ? 'Encabezado 1' : c.id
    );
    expect(res.map((c) => c.id)).toContain('heading1');
  });

  it('returns empty for nonsense queries', () => {
    expect(filterSlashCommands(all, 'zzzzzz')).toHaveLength(0);
  });
});

describe('resolveSlashMarkdown', () => {
  it('resolves string markdown verbatim', async () => {
    await expect(resolveSlashMarkdown({ id: 'x', labelKey: 'k', keywords: [], markdown: '# ' })).resolves.toBe('# ');
  });

  it('resolves a function markdown', async () => {
    await expect(
      resolveSlashMarkdown({ id: 'x', labelKey: 'k', keywords: [], markdown: () => 'hi' })
    ).resolves.toBe('hi');
  });

  it('returns empty string when no markdown is defined', async () => {
    await expect(resolveSlashMarkdown({ id: 'x', labelKey: 'k', keywords: [] })).resolves.toBe('');
  });

  it('dailyNote produces a wikilink to a date-shaped title', async () => {
    const daily = getSlashCommands().find((c) => c.id === 'dailyNote');
    expect(daily).toBeDefined();
    const md = await resolveSlashMarkdown(daily!);
    // Default ISO format when the config endpoint is unavailable in tests.
    expect(md).toMatch(/^\[\[\d{4}-\d{2}-\d{2}\]\]$/);
  });
});
