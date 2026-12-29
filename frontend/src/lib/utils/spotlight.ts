/**
 * Spotlight utility — highlights a target element with a pointer-blocking
 * overlay whose only hole is a cutout around that element (#2222).
 *
 * Four absolutely-positioned dim rectangles surround the target's bounding
 * box: pointer events pass through the cutout to the real element, while
 * every other click lands on a dim block and is swallowed — the tour stays
 * strictly guided (driver.js-style). The scrim is kept light (0.32) so the
 * app remains discernible behind it; a step whose target is missing renders
 * a full-screen dim instead, degrading to a centered card rather than a
 * dead-end.
 */

import { browser } from '$app/env';

const SPOTLIGHT_ID = 'joidy-spotlight-overlay';
/** Padding around the target bounds — also the hit-test margin for the
 *  click-to-advance gate in OnboardingTour. */
export const SPOTLIGHT_PADDING = 8;

interface SpotlightRect {
  top: number;
  right: number;
  bottom: number;
  left: number;
}

let resizeHandler: (() => void) | null = null;
let currentSelector: string | null = null;
let rafId: number | null = null;

/**
 * Compute the cutout rectangle around the target element's bounding box
 * (with padding, clamped to the viewport).
 */
function computeRects(target: DOMRect): SpotlightRect {
  const pad = SPOTLIGHT_PADDING;
  const top = Math.max(0, target.top - pad);
  const left = Math.max(0, target.left - pad);
  const right = Math.min(window.innerWidth, target.right + pad);
  const bottom = Math.min(window.innerHeight, target.bottom + pad);
  return { top, right, bottom, left };
}

/**
 * Build (or rebuild) the overlay DOM: four dim rectangles that leave a
 * transparent hole around the target, plus a highlight ring. The container
 * is pointer-transparent; each dim block re-enables pointer events so
 * clicks outside the cutout are absorbed.
 */
function renderOverlay(selector: string): void {
  if (!browser) return;

  const target = selector === '__none__' ? null : document.querySelector(selector) as HTMLElement | null;
  let overlay = document.getElementById(SPOTLIGHT_ID) as HTMLDivElement | null;

  if (!target) {
    // No visible target — render a full-screen dim (still light) so the
    // rest of the UI stays blocked while the step degrades to a centered
    // card with its Next fallback (#2222).
    if (!overlay) {
      overlay = document.createElement('div');
      overlay.id = SPOTLIGHT_ID;
      overlay.setAttribute('aria-hidden', 'true');
      document.body.appendChild(overlay);
    }
    overlay.innerHTML = `<div class="joidy-spotlight-full"></div>`;
    return;
  }

  const rects = computeRects(target.getBoundingClientRect());

  if (!overlay) {
    overlay = document.createElement('div');
    overlay.id = SPOTLIGHT_ID;
    overlay.setAttribute('aria-hidden', 'true');
    document.body.appendChild(overlay);
  }

  // Four rectangles leave a transparent hole around the target.
  overlay.innerHTML = `
    <div class="joidy-spotlight-dim" style="left:0; top:0; right:0; height:${rects.top}px;"></div>
    <div class="joidy-spotlight-dim" style="left:0; top:${rects.top}px; width:${rects.left}px; height:${rects.bottom - rects.top}px;"></div>
    <div class="joidy-spotlight-dim" style="left:${rects.right}px; top:${rects.top}px; right:0; height:${rects.bottom - rects.top}px;"></div>
    <div class="joidy-spotlight-dim" style="left:0; top:${rects.bottom}px; right:0; bottom:0;"></div>
    <div class="joidy-spotlight-ring" style="left:${rects.left}px; top:${rects.top}px; width:${rects.right - rects.left}px; height:${rects.bottom - rects.top}px;"></div>
  `;
}

function scheduleRender(selector: string): void {
  if (typeof requestAnimationFrame !== 'function') {
    renderOverlay(selector);
    return;
  }
  if (rafId !== null) cancelAnimationFrame(rafId);
  rafId = requestAnimationFrame(() => {
    rafId = null;
    renderOverlay(selector);
  });
}

/**
 * Highlights the element matching `selector` with a spotlight cutout.
 * Re-positions on window resize/scroll. Safe to call repeatedly.
 * Pass `null` (or a selector that matches nothing) for a step with no
 * visible target — the whole viewport stays dimmed and click-blocked.
 */
export function highlightElement(selector: string | null): void {
  if (!browser) return;

  // Clean up previous listeners if selector changed.
  if (currentSelector && currentSelector !== selector) {
    clearHighlight();
  }

  currentSelector = selector;

  if (!selector) {
    scheduleRender('__none__');
  } else {
    scheduleRender(selector);
  }

  if (!resizeHandler) {
    resizeHandler = () => {
      if (currentSelector) scheduleRender(currentSelector === '__none__' ? '__none__' : currentSelector);
    };
    window.addEventListener('resize', resizeHandler);
    window.addEventListener('scroll', resizeHandler, true);
  }
}

/**
 * Hit-test used by the tour's capture-phase click gate (#2222): true when
 * (x, y) falls inside the element's padded cutout bounds. Using the same
 * padding as the visual cutout keeps "what looks clickable" and "what
 * actually responds" aligned.
 */
export function isInsideTarget(selector: string, x: number, y: number): boolean {
  if (!browser) return false;
  const el = document.querySelector<HTMLElement>(selector);
  if (!el) return false;
  const r = el.getBoundingClientRect();
  const pad = SPOTLIGHT_PADDING;
  return x >= r.left - pad && x <= r.right + pad && y >= r.top - pad && y <= r.bottom + pad;
}

/**
 * Removes the spotlight overlay and event listeners.
 */
export function clearHighlight(): void {
  if (!browser) return;

  const overlay = document.getElementById(SPOTLIGHT_ID);
  if (overlay) overlay.remove();

  if (resizeHandler) {
    window.removeEventListener('resize', resizeHandler);
    window.removeEventListener('scroll', resizeHandler, true);
    resizeHandler = null;
  }

  if (rafId !== null) {
    cancelAnimationFrame(rafId);
    rafId = null;
  }

  currentSelector = null;
}
