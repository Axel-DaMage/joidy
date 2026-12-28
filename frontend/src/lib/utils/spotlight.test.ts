import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { highlightElement, clearHighlight } from './spotlight';

const OVERLAY_ID = 'joidy-spotlight-overlay';

// Run the spotlight's rAF scheduling synchronously so assertions can run
// right after highlightElement().
beforeEach(() => {
  vi.stubGlobal('requestAnimationFrame', (cb: (_time: number) => void) => {
    cb(0);
    return 1;
  });
  vi.stubGlobal('cancelAnimationFrame', () => {});
  document.body.innerHTML = '';
});

afterEach(() => {
  clearHighlight();
  document.body.innerHTML = '';
  vi.unstubAllGlobals();
});

describe('spotlight overlay', () => {
  it('renders only a ring for a matched target — no blocking dim (#2222)', () => {
    document.body.innerHTML = '<a class="nav-item" href="/notes">Notes</a>';

    highlightElement('a.nav-item[href="/notes"]');

    const overlay = document.getElementById(OVERLAY_ID);
    expect(overlay).not.toBeNull();
    expect(overlay!.querySelector('.joidy-spotlight-ring')).not.toBeNull();
    // No dim rectangles and no full-screen dim: nothing swallows clicks.
    expect(overlay!.querySelector('.joidy-spotlight-dim')).toBeNull();
    expect(overlay!.querySelector('.joidy-spotlight-full')).toBeNull();
  });

  it('renders no overlay at all for a floating step (null selector)', () => {
    highlightElement(null);
    expect(document.getElementById(OVERLAY_ID)).toBeNull();
  });

  it('renders no overlay when the target selector matches nothing', () => {
    highlightElement('a.nav-item[href="/nope"]');
    expect(document.getElementById(OVERLAY_ID)).toBeNull();
  });

  it('removes a stale overlay when the next step has no target', () => {
    document.body.innerHTML = '<button id="t">x</button>';
    highlightElement('#t');
    expect(document.getElementById(OVERLAY_ID)).not.toBeNull();

    highlightElement(null);
    expect(document.getElementById(OVERLAY_ID)).toBeNull();
  });

  it('clearHighlight removes the overlay and is safe to call twice', () => {
    document.body.innerHTML = '<button id="t">x</button>';
    highlightElement('#t');
    clearHighlight();
    expect(document.getElementById(OVERLAY_ID)).toBeNull();
    expect(() => clearHighlight()).not.toThrow();
  });
});
