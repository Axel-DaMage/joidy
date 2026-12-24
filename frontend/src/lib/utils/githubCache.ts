/**
 * localStorage cache for the dashboard GitHub widget (#1949).
 *
 * Extracted from routes/+page.svelte so the stale-while-revalidate semantics
 * are unit-testable. Since #1949 a STALE entry is returned (flagged) instead
 * of being deleted: the widget paints the last known issues/PRs immediately
 * on mount while a background fetch revalidates, and a slow GitHub API or a
 * rate-limit failure no longer blanks the widget. Only an explicit disconnect
 * (clearGithubCache) drops it.
 */

const GH_CACHE_KEY = 'joidy_github_cache_v2';
const GH_CACHE_TTL_MS = 1000 * 60 * 10;

export type GithubCache = {
  connected: boolean;
  filter: string;
  type: string;
  issues: { id: number; number: number; title: string; repo: string; url: string; state?: string }[];
  prs: { id: number; number: number; title: string; repo: string; url: string; state?: string; merged_at?: string | null }[];
  issueStats: { open: number; total: number };
  prStats: { open: number; total: number };
  repoColors: Record<string, string>;
  ts: number;
};

export function readGithubCache(
  now = Date.now()
): { cache: GithubCache; fresh: boolean } | null {
  try {
    if (typeof localStorage === 'undefined') return null;
    const raw = localStorage.getItem(GH_CACHE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as GithubCache;
    if (!parsed || typeof parsed !== 'object') return null;
    return { cache: parsed, fresh: now - parsed.ts < GH_CACHE_TTL_MS };
  } catch {
    /* malformed JSON or storage unavailable — treat as no cache */
  }
  return null;
}

export function writeGithubCache(cache: GithubCache): void {
  try {
    if (typeof localStorage === 'undefined') return;
    localStorage.setItem(GH_CACHE_KEY, JSON.stringify(cache));
  } catch {
    // Ignore cache write failures (private mode, quota, etc.)
  }
}

export function clearGithubCache(): void {
  try {
    if (typeof localStorage === 'undefined') return;
    localStorage.removeItem(GH_CACHE_KEY);
  } catch {
    // Ignore clear failures
  }
}