/**
 * `$app/navigation` double:
 * `vi.mock('$app/navigation', () => import('$lib/testing/kitNavigation'))`.
 * Navigations are recorded, never performed. As in Kit 3, the initial load
 * does not reach `afterNavigate`.
 */
import { onDestroy } from 'svelte';
import { vi } from 'vitest';

type NavigateCallback = Parameters<typeof import('$app/navigation').afterNavigate>[0];

const callbacks = new Set<NavigateCallback>();

export const goto = vi.fn(async () => {});
export const replaceState = vi.fn(async () => {});
export const pushState = vi.fn(async () => {});
export const invalidateAll = vi.fn(async () => {});
export const beforeNavigate = vi.fn();
export const onNavigate = vi.fn();

export function afterNavigate(callback: NavigateCallback): void {
  callbacks.add(callback);
  onDestroy(() => callbacks.delete(callback));
}

/** Deliver a completed client-side navigation to the mounted components. */
export function completeNavigation(path: string, params: Record<string, string> = {}): void {
  const to = { url: new URL(path, 'http://localhost'), params };
  for (const callback of callbacks) {
    callback({ to } as unknown as Parameters<NavigateCallback>[0]);
  }
}
