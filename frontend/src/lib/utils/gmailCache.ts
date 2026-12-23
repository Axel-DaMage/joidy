import { SvelteMap } from 'svelte/reactivity';
import type { GmailMessage, GmailMessageSummary, GmailStatus } from '$lib/api';

/**
 * Stale-while-revalidate cache for the Gmail page (#1948).
 *
 * Every call to the Gmail proxy hits gmail.googleapis.com server-side (no
 * backend cache), so leaving and re-entering /gmail used to repaint an empty
 * inbox for seconds — or the "connect" state when the status probe failed
 * transiently. The last known message list and connection status are persisted
 * in localStorage and painted immediately on mount while loadStatus/refreshList
 * revalidate in the background. Hydrated sender/subject details are module-
 * scoped so they survive page remounts within the SPA session.
 *
 * Only list summaries are persisted (no bodies): a page of stubs is a few KB,
 * while full GmailMessage payloads would blow the storage quota.
 */

const LIST_CACHE_KEY = 'joidy_gmail_list_cache_v1';
const STATUS_CACHE_KEY = 'joidy_gmail_status_cache_v1';
const MAX_CACHE_ENTRIES = 8;
// One page of summaries (PAGE_SIZE on the route) — enough to repaint the
// first screen instantly; deeper pages revalidate on demand.
const MAX_CACHED_MESSAGES = 50;

export interface GmailListCacheEntry {
  accountId: number | null;
  labelFilter: string;
  messages: GmailMessageSummary[];
  nextPageToken: string | null;
  totalEstimate: number | null;
  ts: number;
}

interface StatusCacheEntry {
  status: GmailStatus;
  ts: number;
}

function cacheKey(accountId: number | null, labelFilter?: string): string {
  return labelFilter === undefined
    ? String(accountId ?? 'legacy')
    : `${accountId ?? 'legacy'}:${labelFilter}`;
}

function readMap<T>(key: string): Record<string, T> {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, T>) : {};
  } catch {
    /* malformed JSON or storage unavailable — treat as empty cache */
  }
  return {};
}

function writeMap<T>(key: string, map: Record<string, T>): void {
  try {
    localStorage.setItem(key, JSON.stringify(map));
  } catch {
    /* storage unavailable/full — cache is best-effort */
  }
}

function evict<T>(map: Record<string, T>, tsOf: (_value: T) => number): void {
  const keys = Object.keys(map);
  if (keys.length <= MAX_CACHE_ENTRIES) return;
  keys
    .sort((a, b) => tsOf(map[a]) - tsOf(map[b]))
    .slice(0, keys.length - MAX_CACHE_ENTRIES)
    .forEach((k) => delete map[k]);
}

export function loadGmailListCache(
  accountId: number | null,
  labelFilter: string
): GmailListCacheEntry | null {
  const entry = readMap<GmailListCacheEntry>(LIST_CACHE_KEY)[cacheKey(accountId, labelFilter)];
  if (!entry || !Array.isArray(entry.messages)) return null;
  return entry;
}

export function saveGmailListCache(entry: GmailListCacheEntry, now = Date.now()): void {
  const map = readMap<GmailListCacheEntry>(LIST_CACHE_KEY);
  map[cacheKey(entry.accountId, entry.labelFilter)] = {
    ...entry,
    messages: entry.messages.slice(0, MAX_CACHED_MESSAGES),
    ts: now,
  };
  evict(map, (e) => e.ts);
  writeMap(LIST_CACHE_KEY, map);
}

export function loadGmailStatusCache(accountId: number | null): GmailStatus | null {
  const entry = readMap<StatusCacheEntry>(STATUS_CACHE_KEY)[cacheKey(accountId)];
  if (!entry || typeof entry.status?.connected !== 'boolean') return null;
  return entry.status;
}

export function saveGmailStatusCache(
  accountId: number | null,
  status: GmailStatus,
  now = Date.now()
): void {
  const map = readMap<StatusCacheEntry>(STATUS_CACHE_KEY);
  map[cacheKey(accountId)] = { status, ts: now };
  evict(map, (e) => e.ts);
  writeMap(STATUS_CACHE_KEY, map);
}

// ── Session-scoped hydration state ───────────────────────────────────────────
// Shared across page mounts within the SPA session: re-entering the inbox
// paints sender/subject for already-hydrated rows instead of showing "…" and
// re-fetching details through the slow Gmail proxy (#1948). Not persisted —
// full messages carry body_html and would blow the storage quota.

export const sessionDetails = new SvelteMap<string, GmailMessage>();

export const sessionHydration = {
  inflight: new Set<string>(),
  queue: [] as string[],
  active: 0,
};