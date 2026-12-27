import { fireEvent } from '@testing-library/svelte';

/** First element matching `selector` (and containing `text`), or null. */
export function find<T extends HTMLElement = HTMLElement>(
  selector: string,
  text?: string | RegExp
): T | null {
  const matches = [...document.querySelectorAll<T>(selector)];
  if (text === undefined) return matches[0] ?? null;
  return (
    matches.find((el) => {
      const content = el.textContent ?? '';
      return typeof text === 'string' ? content.includes(text) : text.test(content);
    }) ?? null
  );
}

/** Like {@link find}, but throws when nothing matches. */
export function need<T extends HTMLElement = HTMLElement>(
  selector: string,
  text?: string | RegExp
): T {
  const el = find<T>(selector, text);
  if (!el) throw new Error(`No element matches ${selector}${text ? ` containing ${text}` : ''}`);
  return el;
}

export function click(selector: string, text?: string | RegExp): Promise<boolean> {
  return fireEvent.click(need(selector, text));
}

export function fill(selector: string, value: string): Promise<boolean> {
  return fireEvent.input(need(selector), { target: { value } });
}
