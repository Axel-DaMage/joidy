import { afterAll, afterEach, beforeAll, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import type { Goal, Note } from '$lib/api';
import { setLocale } from '$lib/stores/locale';
import { formatRelativeDate } from '$lib/utils/date';
import GoalEditor from './GoalEditor.svelte';
import NoteExportMenu from './NoteExportMenu.svelte';

const goal = {
  id: 1,
  title: 'Read',
  content: '',
  temporality: 'DAILY',
  state: 'ACTIVE',
  context: 'ANY',
  is_completed: false,
} as unknown as Goal;

describe('English locale (#2052)', () => {
  beforeAll(() => setLocale('en'));
  afterAll(() => setLocale('es-CL'));
  afterEach(cleanup);

  it('shows the goal delete confirmation in English', async () => {
    render(GoalEditor, { props: { goal } });

    await fireEvent.click(screen.getByRole('button', { name: 'Delete goal' }));

    expect(screen.getByRole('dialog').textContent).toContain('Delete goal "Read"?');
  });

  it('shows the note export menu in English', async () => {
    render(NoteExportMenu, { props: { note: { id: 1, title: 'n', content: '' } as Note } });

    await fireEvent.click(screen.getByTitle('Export note'));

    expect(screen.getByText('Download Markdown')).toBeTruthy();
    expect(screen.getByText('Copy Markdown')).toBeTruthy();
  });

  it('formats relative dates in English', () => {
    expect(formatRelativeDate(new Date(Date.now() - 5 * 60_000))).toBe('5m ago');
  });
});
