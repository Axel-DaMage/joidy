import { describe, it, expect, vi } from 'vitest';
import { isCreateIntent, createIntentConsumer } from './deepLinkIntent';

const u = (path: string) => new URL(`http://localhost/goals${path}`);

describe('isCreateIntent', () => {
  it('matches only ?new=1', () => {
    expect(isCreateIntent(u('?new=1'))).toBe(true);
    expect(isCreateIntent(u('?tab=inbox&new=1'))).toBe(true);
    expect(isCreateIntent(u('?new=0'))).toBe(false);
    expect(isCreateIntent(u('?new=yes'))).toBe(false);
    expect(isCreateIntent(u(''))).toBe(false);
    expect(isCreateIntent(u('?tab=inbox'))).toBe(false);
  });
});

describe('createIntentConsumer — retriggerable event intent (#1271)', () => {
  it('fires on every observation, including repeated identical hrefs', () => {
    const onCreate = vi.fn();
    const consume = createIntentConsumer(onCreate);
    const url = u('?new=1');
    // onMount + afterNavigate echo on SPA arrival, then a later re-trigger of
    // the same intent while staying on the page — every one must fire.
    expect(consume(url)).toBe(true);
    expect(consume(url)).toBe(true);
    expect(consume(url)).toBe(true);
    expect(onCreate).toHaveBeenCalledTimes(3);
  });

  it('ignores URLs that do not carry the intent', () => {
    const onCreate = vi.fn();
    const consume = createIntentConsumer(onCreate);
    expect(consume(u('?tab=inbox'))).toBe(false);
    expect(consume(u('?new=0'))).toBe(false);
    expect(consume(u(''))).toBe(false);
    expect(onCreate).not.toHaveBeenCalled();
  });
});
