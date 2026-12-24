import { describe, it, expect, beforeEach } from 'vitest';
import {
  readGithubCache,
  writeGithubCache,
  clearGithubCache,
  type GithubCache,
} from './githubCache';

function cache(ts: number): GithubCache {
  return {
    connected: true,
    filter: 'created',
    type: 'issues',
    issues: [{ id: 1, number: 10, title: 't', repo: 'r', url: 'u', state: 'open' }],
    prs: [],
    issueStats: { open: 1, total: 1 },
    prStats: { open: 0, total: 0 },
    repoColors: {},
    ts,
  };
}

describe('githubCache', () => {
  beforeEach(() => localStorage.clear());

  it('returns null when nothing was cached', () => {
    expect(readGithubCache()).toBeNull();
  });

  it('round-trips a fresh entry', () => {
    writeGithubCache(cache(1000));
    const read = readGithubCache(1000 + 60_000);
    expect(read?.fresh).toBe(true);
    expect(read?.cache.issues[0].number).toBe(10);
  });

  it('serves stale entries flagged instead of deleting them (#1949)', () => {
    writeGithubCache(cache(1000));
    const read = readGithubCache(1000 + 10 * 60_000 + 1);
    expect(read?.fresh).toBe(false);
    expect(read?.cache.issues[0].number).toBe(10);
    // the entry survives a stale read — the widget repaints from it
    expect(localStorage.getItem('joidy_github_cache_v2')).not.toBeNull();
    expect(readGithubCache(1000 + 10 * 60_000 + 2)?.fresh).toBe(false);
  });

  it('drops the entry only on explicit clear', () => {
    writeGithubCache(cache(1000));
    clearGithubCache();
    expect(readGithubCache()).toBeNull();
  });

  it('tolerates corrupted storage', () => {
    localStorage.setItem('joidy_github_cache_v2', '{not json');
    expect(readGithubCache()).toBeNull();
    localStorage.setItem('joidy_github_cache_v2', '"a string"');
    expect(readGithubCache()).toBeNull();
  });
});