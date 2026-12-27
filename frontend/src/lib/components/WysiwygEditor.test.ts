import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, cleanup } from '@testing-library/svelte';
import { tick } from 'svelte';
import TurndownService from 'turndown';
import WysiwygEditor from './WysiwygEditor.svelte';

describe('WysiwygEditor cached markdown mirror (#2024)', () => {
  let turndownSpy: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    cleanup();
    turndownSpy = vi.spyOn(TurndownService.prototype, 'turndown');
  });

  afterEach(() => {
    cleanup();
    turndownSpy.mockRestore();
  });

  it('skips Turndown on mount and external content switches when no mirror is pending', async () => {
    const { container, rerender } = render(WysiwygEditor, {
      content: '# Note A\n\nFirst body',
    });
    await tick();

    expect(container.textContent).toContain('Note A');
    expect(turndownSpy).not.toHaveBeenCalled();

    // External switch to a different note should update the editor without
    // paying a full HTML->markdown conversion of the outgoing note.
    await rerender({ content: '# Note B\n\nSecond body' });
    await tick();

    expect(container.textContent).toContain('Note B');
    expect(container.textContent).not.toContain('Note A');
    expect(turndownSpy).not.toHaveBeenCalled();
  });

  it('falls back to Turndown if an external change arrives while a local mirror is pending', async () => {
    const { container, component, rerender } = render(WysiwygEditor, {
      content: 'Initial text',
    });
    await tick();
    expect(turndownSpy).not.toHaveBeenCalled();

    // Trigger a local edit via exported toolbar helper (fires TipTap onUpdate
    // and schedules a debounced mirror without flushing yet).
    component.insertContent(' extra');
    await tick();

    // External content change arrives before the 150ms debounce fires.
    await rerender({ content: 'External replacement' });
    await tick();

    expect(turndownSpy).toHaveBeenCalledTimes(1);
    expect(container.textContent).toContain('External replacement');
  });
});
