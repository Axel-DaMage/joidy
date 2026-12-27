import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, cleanup } from '@testing-library/svelte';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

vi.mock('./DynamicIcon.svelte', () => ({ default: () => null }));

import NoteCard from './NoteCard.svelte';
import type { Note } from '$lib/api';

function makeNote(): Note {
  return {
    id: 1,
    title: 'Nota táctil',
    content: '',
    source: 'vault',
    source_path: 'nota.md',
    tags: [],
    created_at: '2026-01-01T10:00:00Z',
    updated_at: '2026-01-01T10:00:00Z',
  };
}

describe('NoteCard — touch visibility for settings button (#2056)', () => {
  beforeEach(() => {
    cleanup();
  });

  it('renders .note-settings-btn and exposes a touch media-query rule keeping it tappable', () => {
    const { container } = render(NoteCard, { note: makeNote() });
    const btn = container.querySelector('.note-settings-btn');
    expect(btn).not.toBeNull();

    const src = readFileSync(resolve(import.meta.dirname, 'NoteCard.svelte'), 'utf8');
    const touchRule = /@media\s*\(hover:\s*none\),\s*\(pointer:\s*coarse\)\s*\{[\s\S]*?\.note-settings-btn\s*\{[\s\S]*?opacity:\s*0\.6;[\s\S]*?pointer-events:\s*auto;/;
    expect(src).toMatch(touchRule);
  });
});
