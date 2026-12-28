/** `$app/paths` double: `vi.mock('$app/paths', () => import('$lib/testing/kitPaths'))`. */
export const base = '';
export const assets = '';

export function resolve(path: string, params: Record<string, string> = {}): string {
  return path.replace(/\[(\w+)\]/g, (_match, name: string) => params[name] ?? '');
}

export const asset = (path: string): string => path;
