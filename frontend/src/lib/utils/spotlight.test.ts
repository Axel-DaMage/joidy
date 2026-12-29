import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { highlightElement, clearHighlight, isInsideTarget, SPOTLIGHT_PADDING } from './spotlight';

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
  it('renders a 4-rect cutout plus ring for a matched target (#2222)', () => {
    document.body.innerHTML = '<a class="nav-item" href="/notes">Notes</a>';

    highlightElement('a.nav-item[href="/notes"]');

    const overlay = document.getElementById(OVERLAY_ID);
    expect(overlay).not.toBeNull();
    // Four dim rectangles + the highlight ring — clicks pass only through
    // the cutout; everything else is blocked.
    expect(overlay!.querySelectorAll('.joidy-spotlight-dim')).toHaveLength(4);
    expect(overlay!.querySelector('.joidy-spotlight-ring')).not.toBeNull();
    expect(overlay!.querySelector('.joidy-spotlight-full')).toBeNull();
  });

  it('renders a blocking full dim for a floating step (null selector)', () => {
    highlightElement(null);

    const overlay = document.getElementById(OVERLAY_ID);
    expect(overlay).not.toBeNull();
    expect(overlay!.querySelector('.joidy-spotlight-full')).not.toBeNull();
  });

  it('renders a blocking full dim when the target selector matches nothing', () => {
    highlightElement('a.nav-item[href="/nope"]');

    const overlay = document.getElementById(OVERLAY_ID);
    expect(overlay).not.toBeNull();
    expect(overlay!.querySelector('.joidy-spotlight-full')).not.toBeNull();
    expect(overlay!.querySelector('.joidy-spotlight-dim')).toBeNull();
  });

  it('swaps a cutout for a full dim when the next step has no target', () => {
    document.body.innerHTML = '<button id="t">x</button>';
    highlightElement('#t');
    expect(document.querySelectorAll(`#${OVERLAY_ID} .joidy-spotlight-dim`)).toHaveLength(4);

    highlightElement(null);
    const overlay = document.getElementById(OVERLAY_ID);
    expect(overlay!.querySelector('.joidy-spotlight-full')).not.toBeNull();
    expect(overlay!.querySelector('.joidy-spotlight-dim')).toBeNull();
  });

  it('clearHighlight removes the overlay and is safe to call twice', () => {
    document.body.innerHTML = '<button id="t">x</button>';
    highlightElement('#t');
    clearHighlight();
    expect(document.getElementById(OVERLAY_ID)).toBeNull();
    expect(() => clearHighlight()).not.toThrow();
  });
});

describe('isInsideTarget (click-gate hit test)', () => {
  it('returns true inside the padded bounds and false outside them', () => {
    const el = document.createElement('button');
    el.id = 'gate-target';
    document.body.appendChild(el);
    el.getBoundingClientRect = () =>
      ({ top: 100, left: 100, right: 200, bottom: 140, width: 100, height: 40, x: 100, y: 100, toJSON: () => ({}) }) as DOMRect;

    // Center and padded edge both count as inside.
    expect(isInsideTarget('#gate-target', 150, 120)).toBe(true);
    expect(isInsideTarget('#gate-target', 100 - SPOTLIGHT_PADDING, 100 - SPOTLIGHT_PADDING)).toBe(true);
    // Outside the padded cutout.
    expect(isInsideTarget('#gate-target', 50, 50)).toBe(false);
    expect(isInsideTarget('#gate-target', 300, 120)).toBe(false);
  });

  it('returns false when the selector matches nothing', () => {
    expect(isInsideTarget('#missing', 0, 0)).toBe(false);
  });
});
