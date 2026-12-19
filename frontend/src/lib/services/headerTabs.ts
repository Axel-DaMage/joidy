// Header tab-strip keyboard support (#1271 — extracted from +layout.svelte).
// WAI-ARIA tabs pattern: arrows/Home/End move selection and focus together,
// regardless of which page owns the tabs.
export function onHeaderTabKeydown(e: KeyboardEvent): void {
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return;
  const list = (e.currentTarget as HTMLElement).querySelectorAll<HTMLButtonElement>(
    'button[role="tab"]'
  );
  if (!list.length) return;
  e.preventDefault();
  e.stopPropagation();
  const idx = Array.from(list).findIndex((b) => b === document.activeElement);
  const cur = idx >= 0 ? idx : list.length - 1;
  let next = cur;
  if (e.key === 'ArrowRight') next = (cur + 1) % list.length;
  else if (e.key === 'ArrowLeft') next = (cur - 1 + list.length) % list.length;
  else if (e.key === 'Home') next = 0;
  else if (e.key === 'End') next = list.length - 1;
  list[next]?.click();
  list[next]?.focus();
}
