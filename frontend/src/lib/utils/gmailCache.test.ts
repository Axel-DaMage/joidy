import { describe, it, expect, beforeEach } from 'vitest';
import type { GmailMessageSummary, GmailStatus } from '$lib/api';
import {
  loadGmailListCache,
  saveGmailListCache,
  loadGmailStatusCache,
  saveGmailStatusCache,
} from './gmailCache';

function summary(id: string): GmailMessageSummary {
  return {
    id,
    thread_id: `t-${id}`,
    label_ids: ['INBOX'],
    snippet: `snippet ${id}`,
    internal_date: '2026-01-01T00:00:00Z',
    size_estimate: 1024,
    history_id: `h-${id}`,
  };
}

const status: GmailStatus = {
  connected: true,
  gmail_read: true,
  gmail_modify: true,
  gmail_send: true,
  watch: { configured: false, state: null },
  accounts: [],
};

describe('gmailCache list', () => {
  beforeEach(() => localStorage.clear());

  it('round-trips a saved page', () => {
    saveGmailListCache(
      {
        accountId: 7,
        labelFilter: 'INBOX',
        messages: [summary('a'), summary('b')],
        nextPageToken: 'tok',
        totalEstimate: 42,
        ts: 1,
      },
      1000
    );
    const loaded = loadGmailListCache(7, 'INBOX');
    expect(loaded?.messages.map((m) => m.id)).toEqual(['a', 'b']);
    expect(loaded?.nextPageToken).toBe('tok');
    expect(loaded?.totalEstimate).toBe(42);
    expect(loaded?.ts).toBe(1000);
  });

  it('caps cached messages at one page', () => {
    const many = Array.from({ length: 60 }, (_, i) => summary(`m${i}`));
    saveGmailListCache({
      accountId: null,
      labelFilter: 'INBOX',
      messages: many,
      nextPageToken: null,
      totalEstimate: null,
      ts: 1,
    });
    expect(loadGmailListCache(null, 'INBOX')?.messages).toHaveLength(50);
  });

  it('isolates entries by account and label', () => {
    saveGmailListCache({
      accountId: 1,
      labelFilter: 'INBOX',
      messages: [summary('a')],
      nextPageToken: null,
      totalEstimate: null,
      ts: 1,
    });
    expect(loadGmailListCache(2, 'INBOX')).toBeNull();
    expect(loadGmailListCache(1, 'SENT')).toBeNull();
  });

  it('evicts the oldest entries beyond the cap', () => {
    for (let i = 0; i < 10; i++) {
      saveGmailListCache(
        {
          accountId: i,
          labelFilter: 'INBOX',
          messages: [summary(`n${i}`)],
          nextPageToken: null,
          totalEstimate: null,
          ts: i,
        },
        100 + i
      );
    }
    expect(loadGmailListCache(0, 'INBOX')).toBeNull();
    expect(loadGmailListCache(1, 'INBOX')).toBeNull();
    expect(loadGmailListCache(9, 'INBOX')?.messages[0].id).toBe('n9');
  });

  it('tolerates corrupted storage', () => {
    localStorage.setItem('joidy_gmail_list_cache_v1', '{not json');
    expect(loadGmailListCache(1, 'INBOX')).toBeNull();
  });
});

describe('gmailCache status', () => {
  beforeEach(() => localStorage.clear());

  it('round-trips and isolates by account', () => {
    expect(loadGmailStatusCache(3)).toBeNull();
    saveGmailStatusCache(3, status, 5);
    expect(loadGmailStatusCache(3)?.connected).toBe(true);
    expect(loadGmailStatusCache(4)).toBeNull();
  });

  it('rejects entries without a boolean connected flag', () => {
    localStorage.setItem(
      'joidy_gmail_status_cache_v1',
      JSON.stringify({ '3': { status: { connected: 'yes' }, ts: 1 } })
    );
    expect(loadGmailStatusCache(3)).toBeNull();
  });

  it('tolerates corrupted storage', () => {
    localStorage.setItem('joidy_gmail_status_cache_v1', 'null');
    expect(loadGmailStatusCache(3)).toBeNull();
  });
});