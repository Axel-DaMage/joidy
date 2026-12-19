// Regression tests for the pack-reactive icon system (#icon-packs-global).
// Before this, only DynamicIcon reacted to the pack setting — and only for a
// 22-icon phosphor subset — so switching packs in Settings changed almost
// nothing. The wrappers in `$lib/icons` must swap every icon globally.
import { describe, it, expect, beforeEach } from 'vitest';
import { render, waitFor } from '@testing-library/svelte';
import { get } from 'svelte/store';
import { activeIconPack } from '$lib/stores/settings';
import { Search, X, TriangleAlert } from './index';
import { ensurePhosphorLoaded, phosphorIcons } from './packLoader';
import { getLucideIcon } from '$lib/utils/lucideIcons';

describe('$lib/icons reactive wrappers', () => {
  beforeEach(() => {
    localStorage.clear();
    activeIconPack.set('lucide');
  });

  it('renders the lucide icon by default', () => {
    const { container } = render(Search, { props: { size: 20 } });
    const svg = container.querySelector('svg');
    expect(svg).toBeTruthy();
    // lucide icons are stroke-based svg
    expect(svg?.getAttribute('stroke-width') ?? svg?.innerHTML.length).toBeTruthy();
  });

  it('every wrapper resolves synchronously in the lucide curated set', () => {
    for (const name of ['Search', 'X', 'TriangleAlert', 'House', 'Calendar']) {
      expect(getLucideIcon(name), name).toBeTruthy();
    }
  });

  it('legacy alias names resolve to their canonical icon', () => {
    expect(getLucideIcon('AlertTriangle')).toBe(getLucideIcon('TriangleAlert'));
  });

  it('phosphor chunk loads and covers the app universe', async () => {
    await ensurePhosphorLoaded();
    const set = get(phosphorIcons);
    expect(set).toBeTruthy();
    expect(set?.Search).toBeTruthy();
    expect(set?.TriangleAlert).toBeTruthy();
  }, 10000);

  it('switches the rendered component when the pack changes', async () => {
    // Preload the phosphor chunk so the waitFor only waits for the reactive
    // re-render — otherwise a cold first load can exceed the default timeout.
    await ensurePhosphorLoaded();
    const { container } = render(TriangleAlert, { props: { size: 20 } });
    const before = container.querySelector('svg')?.innerHTML;
    activeIconPack.set('phosphor');
    await waitFor(() => {
      const now = container.querySelector('svg')?.innerHTML;
      expect(now).not.toBe(before);
    });
  });

  it('icons without a phosphor mapping fall back to lucide, never blank', async () => {
    await ensurePhosphorLoaded();
    activeIconPack.set('phosphor');
    const { container } = render(X, { props: { size: 20 } });
    await waitFor(() => {
      expect(container.querySelector('svg')).toBeTruthy();
    });
  });
});
