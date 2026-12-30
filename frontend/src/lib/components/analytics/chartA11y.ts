// Shared keyboard/AT support for analytics chart marks (#2289).
// Every data mark is a focusable `role="button"` element: focusing it (or
// pressing Enter/Space) shows the same tooltip pointer users get on hover,
// and Arrow keys move across marks inside the chart. Charts with many marks
// use a roving tabindex — the focused mark is the chart's only Tab stop — so
// a 24×7 matrix or a year-long heatmap does not add hundreds of tab stops.

// Tooltip anchor: the cursor position for pointer events (unchanged hover UX),
// the mark's own bounding box for focus/keyboard interaction.
export function markPos(e: Event, wrap: HTMLElement): { x: number; y: number } {
  const r = wrap.getBoundingClientRect();
  if (e instanceof MouseEvent) return { x: e.clientX - r.left, y: e.clientY - r.top };
  const c = (e.currentTarget as Element).getBoundingClientRect();
  return { x: c.left - r.left + c.width / 2, y: c.top - r.top };
}

// Enter/Space on a focused mark toggles its tooltip — the honest activation
// for a role="button" mark.
export function isActivation(e: KeyboardEvent): boolean {
  return e.key === 'Enter' || e.key === ' ';
}

// Arrow keys as linear navigation (+1 / -1); 0 means the key is not an arrow.
export function arrowDelta(e: KeyboardEvent): number {
  if (e.key === 'ArrowRight' || e.key === 'ArrowDown') return 1;
  if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') return -1;
  return 0;
}

// Move keyboard focus to another mark inside the same chart.
export function focusMark(root: Element | null | undefined, selector: string): void {
  root?.querySelector<HTMLElement>(selector)?.focus();
}
