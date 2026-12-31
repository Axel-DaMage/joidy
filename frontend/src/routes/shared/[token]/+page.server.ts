// SPDX-FileCopyrightText: 2026 Axel-DaMage
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// Share-tunnel surface minimization (#2572): the shared-note lookup runs
// SERVER-side so the only browser-reachable surfaces behind the public
// share-proxy are this page (plus static assets) and the /yjs collab
// WebSocket — no API route is exposed to the internet at all. SSR resolution
// also keeps LAN/direct installs working exactly as before.
import type { PageServerLoad } from './$types';
import type { SharedNoteResponse } from '$lib/api';

// Server-side API base — mirrors `serverApiBase` in $lib/api (#1487): the
// Docker-internal URL when deployed via compose, PUBLIC_API_URL /
// PUBLIC_API_PORT for reverse-proxy and desktop bundles.
const internalApiBase = (): string =>
  process.env.VITE_INTERNAL_API_URL ||
  process.env.INTERNAL_API_URL ||
  process.env.PUBLIC_API_URL ||
  (process.env.PUBLIC_API_PORT
    ? `http://127.0.0.1:${process.env.PUBLIC_API_PORT}`
    : 'http://api:8000');

/** i18n keys rendered by +page.svelte (sharedNote.*). */
type SharedLoadError = 'sharedNote.missingToken' | 'sharedNote.notFound' | 'sharedNote.loadError';

export const load: PageServerLoad = async ({ params, fetch }) => {
  const token = params.token ?? '';
  const fail = (error: SharedLoadError) => ({ shared: null, error });
  if (!token) return fail('sharedNote.missingToken');
  try {
    const res = await fetch(`${internalApiBase()}/notes/shared/${encodeURIComponent(token)}`);
    if (res.status === 404) return fail('sharedNote.notFound');
    if (!res.ok) return fail('sharedNote.loadError');
    return { shared: (await res.json()) as SharedNoteResponse, error: null };
  } catch {
    return fail('sharedNote.loadError');
  }
};
