/**
 * Tracks whether a node is intersecting the viewport via IntersectionObserver
 * and reports changes through a callback. Used by the home progress modules
 * to pause decorative animations while the widget is scrolled off-screen
 * (#1822). Falls back to "visible" when the API is unavailable (SSR, jsdom).
 */
// eslint-disable-next-line no-unused-vars -- type-position param name is documentation
export function inView(node: HTMLElement, onChange: (visible: boolean) => void) {
  if (typeof IntersectionObserver === 'undefined') {
    onChange(true);
    return;
  }
  const observer = new IntersectionObserver(
    (entries) => onChange(entries[0]?.isIntersecting ?? true),
    { threshold: 0 }
  );
  observer.observe(node);
  return {
    destroy() {
      observer.disconnect();
    },
  };
}
