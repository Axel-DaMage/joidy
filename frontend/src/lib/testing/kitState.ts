/**
 * `$app/state` double: `vi.mock('$app/state', () => import('$lib/testing/kitState'))`.
 * Like Kit's own `page` in a non-runes reader, it is a plain (non-reactive) object.
 */
export const page = {
  url: new URL('http://localhost/'),
  params: {} as Record<string, string>,
  state: {} as Record<string, unknown>,
};

export function setPage(path: string, params: Record<string, string> = {}): void {
  page.url = new URL(path, 'http://localhost');
  page.params = params;
  page.state = {};
}
