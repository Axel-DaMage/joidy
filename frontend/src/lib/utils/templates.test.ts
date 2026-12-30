import { describe, expect, it } from 'vitest';
import { applyTemplateVars, INSERT_TEMPLATE_EVENT } from './templates';

// Fixed local instant: 2026-03-04 09:07 local time.
const NOW = new Date(2026, 2, 4, 9, 7, 30);

describe('applyTemplateVars', () => {
  it('substitutes {{date}} with the local YYYY-MM-DD key', () => {
    expect(applyTemplateVars('# {{date}}', { now: NOW })).toBe('# 2026-03-04');
  });

  it('substitutes {{time}} with local HH:mm', () => {
    expect(applyTemplateVars('at {{time}}', { now: NOW })).toBe('at 09:07');
  });

  it('substitutes {{title}} with the provided title', () => {
    expect(applyTemplateVars('Note: {{title}}', { now: NOW, title: 'Week plan' })).toBe(
      'Note: Week plan'
    );
  });

  it('leaves {{title}} empty when no title is given', () => {
    expect(applyTemplateVars('Note: {{title}}', { now: NOW })).toBe('Note: ');
  });

  it('replaces every occurrence, tolerating inner whitespace', () => {
    expect(applyTemplateVars('{{ date }} / {{  date  }}', { now: NOW })).toBe(
      '2026-03-04 / 2026-03-04'
    );
  });

  it('leaves unknown variables untouched', () => {
    expect(applyTemplateVars('{{mood}} {{date}}', { now: NOW })).toBe('{{mood}} 2026-03-04');
  });

  it('defaults to the current date when no instant is injected', () => {
    const out = applyTemplateVars('{{date}}');
    expect(out).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });
});

describe('INSERT_TEMPLATE_EVENT', () => {
  it('is the joidy:* window event consumed by the note editor', () => {
    expect(INSERT_TEMPLATE_EVENT).toBe('joidy:insert-template');
  });
});
