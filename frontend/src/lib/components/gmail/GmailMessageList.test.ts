import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, cleanup, fireEvent } from '@testing-library/svelte';
import { SvelteMap } from 'svelte/reactivity';
import { tick } from 'svelte';
import type { GmailMessage, GmailMessageSummary } from '$lib/api';
import GmailMessageList from './GmailMessageList.svelte';

class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}

function makeSummary(index: number, overrides: Partial<GmailMessageSummary> = {}): GmailMessageSummary {
  return {
    id: `msg-${index}`,
    thread_id: `thread-${index}`,
    label_ids: index % 2 === 0 ? ['INBOX', 'UNREAD'] : ['INBOX'],
    snippet: `Preview snippet for message ${index}`,
    internal_date: '2025-01-15T10:30:00Z',
    size_estimate: 512,
    history_id: `h-${index}`,
    ...overrides,
  };
}

function makeSummaries(count: number): GmailMessageSummary[] {
  return Array.from({ length: count }, (_, i) => makeSummary(i));
}

function baseProps(
  messages: GmailMessageSummary[],
  overrides: Record<string, unknown> = {}
) {
  return {
    messages,
    details: new SvelteMap<string, GmailMessage>(),
    canModify: true,
    labelFilter: 'INBOX',
    onOpen: vi.fn(),
    onArchive: vi.fn(),
    onTrash: vi.fn(),
    onUntrash: vi.fn(),
    onToggleRead: vi.fn(),
    ...overrides,
  };
}

describe('GmailMessageList', () => {
  beforeEach(() => {
    (globalThis as Record<string, unknown>).ResizeObserver = ROStub;
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('renders directly without virtualization for 50 or fewer messages', () => {
    const { container } = render(GmailMessageList, baseProps(makeSummaries(30)));
    expect(container.querySelector('.virtual-container')).toBeNull();
    expect(container.querySelectorAll('.gmail-item').length).toBe(30);
  });

  it('keeps DOM size bounded when rendering 600 messages and appending more pages', async () => {
    const { container, rerender } = render(GmailMessageList, baseProps(makeSummaries(600)));
    expect(container.querySelector('.virtual-container')).not.toBeNull();

    const rowsAt600 = container.querySelectorAll('.gmail-item').length;
    expect(rowsAt600).toBeGreaterThan(0);
    expect(rowsAt600).toBeLessThan(40);

    // Appending another 400 messages (1000 total) must not grow the DOM row count.
    await rerender(baseProps(makeSummaries(1000)));
    await tick();

    const rowsAt1000 = container.querySelectorAll('.gmail-item').length;
    expect(rowsAt1000).toBeGreaterThan(0);
    expect(rowsAt1000).toBeLessThan(40);
  });

  it('resolves hydrated details and invokes callbacks inside the virtualized list', async () => {
    const messages = makeSummaries(550);
    const details = new SvelteMap<string, GmailMessage>([
      [
        'msg-0',
        {
          id: 'msg-0',
          thread_id: 'thread-0',
          label_ids: ['INBOX', 'UNREAD'],
          snippet: 'Preview snippet for message 0',
          internal_date: '2025-01-15T10:30:00Z',
          size_estimate: 512,
          history_id: 'h0',
          headers: {
            from: '"Ada" <ada@example.com>',
            to: 'me@example.com',
            subject: 'Hydrated Subject Zero',
            date: 'Wed, 15 Jan 2025 10:30:00 +0000',
          },
          body_text: null,
          body_html: null,
          body_truncated: false,
          attachments: [],
        },
      ],
    ]);
    const onOpen = vi.fn();

    const { getByText, container } = render(
      GmailMessageList,
      baseProps(messages, { details, onOpen })
    );

    expect(getByText('Hydrated Subject Zero')).toBeTruthy();
    expect(getByText('Ada')).toBeTruthy();

    const firstRow = container.querySelector('.gmail-item') as HTMLElement;
    await fireEvent.click(firstRow);
    expect(onOpen).toHaveBeenCalledWith(messages[0]);
  });

  it('preserves reading position near newly appended messages when crossing into VirtualList', async () => {
    const page1 = makeSummaries(50);
    const { container, rerender } = render(GmailMessageList, baseProps(page1));
    expect(container.querySelector('.virtual-container')).toBeNull();

    // Simulate clicking "Load more" to append page 2 (same first message id).
    const twoPages = makeSummaries(100);
    await rerender(baseProps(twoPages));
    await tick();

    const scroller = container.querySelector('.virtual-container') as HTMLElement;
    expect(scroller).not.toBeNull();
    expect(scroller.scrollTop).toBeGreaterThan(0);

    // Switching labels resets scroll back to top.
    await rerender(baseProps(makeSummaries(100), { labelFilter: 'SENT' }));
    await tick();
    expect(scroller.scrollTop).toBe(0);
  });
});
