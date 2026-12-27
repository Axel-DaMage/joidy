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

  it('skips Turndown on mount and unchanged external rerenders', async () => {
    const { container, rerender } = render(WysiwygEditor, {
      content: '# Note A\n\nFirst body',
    });
    await tick();

    expect(container.textContent).toContain('Note A');
    expect(turndownSpy).not.toHaveBeenCalled();

    // Rerendering with the same content hits the cached mirror without
    // running Turndown.
    await rerender({ content: '# Note A\n\nFirst body' });
    await tick();

    expect(turndownSpy).not.toHaveBeenCalled();
  });

  it('converts and syncs on external content switches without resetting DOM when equivalent', async () => {
    const { container, rerender } = render(WysiwygEditor, {
      content: '\n\nHello world',
    });
    await tick();
    expect(turndownSpy).not.toHaveBeenCalled();

    const paragraphBefore = container.querySelector('.tiptap-prose p');
    expect(paragraphBefore?.textContent).toBe('Hello world');

    // Adding frontmatter (e.g. note icon) strips leading blank lines while
    // leaving the rendered body identical — Turndown confirms equality and
    // skips setContent so cursor/selection and DOM nodes are preserved.
    await rerender({ content: 'Hello world' });
    await tick();

    expect(turndownSpy).toHaveBeenCalledTimes(1);
    expect(container.querySelector('.tiptap-prose p')).toBe(paragraphBefore);

    // Genuine note switch replaces the document.
    await rerender({ content: '# Note B\n\nSecond body' });
    await tick();

    expect(turndownSpy).toHaveBeenCalledTimes(2);
    expect(container.textContent).toContain('Note B');
    expect(container.textContent).not.toContain('Hello world');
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
