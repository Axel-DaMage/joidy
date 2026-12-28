/**
 * Spotlight utility — highlights a target element with a ring plus a light
 * scrim so the guided step reads clearly WITHOUT hiding the app (#2222).
 *
 * The overlay is fully pointer-transparent: the scrim is a huge box-shadow
 * cast by the ring element, so every click reaches the real UI underneath
 * and the app stays usable during the tour. A step whose target is missing
 * (dev-only nav item, hidden control) renders no overlay at all — it can
 * never degrade to a blocked screen.
 */

import { browser } from '$app/env';

const SPOTLIGHT_ID = 'joidy-spotlight-overlay';
const SPOTLIGHT_PADDING = 8;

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
 * Compute the ring rectangle around the target element's bounding box
 * (with padding).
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
 * Build (or rebuild) the overlay DOM: a single ring element positioned over
 * the target whose box-shadow paints the light scrim around it.
 */
function renderOverlay(selector: string): void {
  if (!browser) return;

  const target = selector === '__none__' ? null : document.querySelector(selector) as HTMLElement | null;
  let overlay = document.getElementById(SPOTLIGHT_ID) as HTMLDivElement | null;

  if (!target) {
    // No visible target — render nothing. A missing element must never
    // degrade to a full-screen dim that blocks the app (#2222).
    overlay?.remove();
    return;
  }

  const rects = computeRects(target.getBoundingClientRect());

  if (!overlay) {
    overlay = document.createElement('div');
    overlay.id = SPOTLIGHT_ID;
    overlay.setAttribute('aria-hidden', 'true');
    document.body.appendChild(overlay);
  }

  // The ring carries the scrim as a giant box-shadow; everything stays
  // pointer-events: none so the real UI below keeps receiving clicks.
  overlay.innerHTML = `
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
 * Highlights the element matching `selector` with a spotlight ring.
 * Re-positions on window resize/scroll. Safe to call repeatedly.
 * Pass `null` (or a selector that matches nothing) for a floating step
 * with no highlight — the app stays fully visible and interactive.
 */
export function highlightElement(selector: string | null): void {
  if (!browser) return;

  // Clean up previous listeners if selector changed.
  if (currentSelector && currentSelector !== selector) {
    clearHighlight();
  }

  currentSelector = selector;

  if (!selector) {
    // Floating step — no target, no overlay.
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
