import { vi } from 'vitest';

type ApiTree = Record<string, unknown>;

export type ApiOverrides<T> = {
  // eslint-disable-next-line no-unused-vars, @typescript-eslint/no-explicit-any -- structural function match
  [K in keyof T]?: T[K] extends (...args: any[]) => unknown ? T[K] : ApiOverrides<T[K]>;
};

/**
 * Network-free clone of the `api` client for page tests: endpoints named in
 * `overrides` are used as given, every other one rejects so a page can only
 * see data its test declared.
 */
export function mockApi<T extends object>(real: T, overrides: ApiOverrides<T>, path = 'api'): T {
  const mocked: ApiTree = {};
  for (const [key, value] of Object.entries(real)) {
    const override = (overrides as ApiTree)[key];
    const name = `${path}.${key}`;
    if (typeof value === 'function') {
      mocked[key] =
        override ?? vi.fn(() => Promise.reject(new Error(`${name} is not mocked in this test`)));
    } else if (value && typeof value === 'object') {
      mocked[key] = mockApi(value, (override ?? {}) as ApiTree, name);
    } else {
      mocked[key] = value;
    }
  }
  return mocked as T;
}
