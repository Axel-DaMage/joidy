import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, cleanup, fireEvent } from '@testing-library/svelte';
import { tick } from 'svelte';
import type { Contact } from '$lib/api';
import ContactList from './ContactList.svelte';

class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}

function makeContact(index: number, overrides: Partial<Contact> = {}): Contact {
  return {
    resource_name: `people/c${index}`,
    etag: `etag-${index}`,
    display_name: `Contact ${index}`,
    given_name: null,
    family_name: null,
    middle_name: null,
    honorific_prefix: null,
    honorific_suffix: null,
    emails: [{ value: `contact${index}@example.com`, type: null, primary: true }],
    phones: [],
    organizations: [],
    addresses: [],
    birthdays: [],
    urls: [],
    photo_url: null,
    note: null,
    memberships: [],
    ...overrides,
  };
}

function makeContacts(count: number, offset = 0): Contact[] {
  return Array.from({ length: count }, (_, i) => makeContact(offset + i));
}

function baseProps(contacts: Contact[], overrides: Record<string, unknown> = {}) {
  return {
    contacts,
    activeResourceName: '',
    nextPageToken: null,
    loadingMore: false,
    onSelect: vi.fn(),
    onLoadMore: vi.fn(),
    ...overrides,
  };
}

describe('ContactList', () => {
  beforeEach(() => {
    (globalThis as Record<string, unknown>).ResizeObserver = ROStub;
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('renders directly without virtualization for 50 or fewer contacts', () => {
    const { container } = render(ContactList, baseProps(makeContacts(30)));
    expect(container.querySelector('.virtual-container')).toBeNull();
    expect(container.querySelectorAll('.contact-row').length).toBe(30);
  });

  it('keeps DOM size bounded when rendering 600 contacts and appending more pages', async () => {
    const { container, rerender } = render(ContactList, baseProps(makeContacts(600)));
    expect(container.querySelector('.virtual-container')).not.toBeNull();

    const rowsAt600 = container.querySelectorAll('.contact-row').length;
    expect(rowsAt600).toBeGreaterThan(0);
    expect(rowsAt600).toBeLessThan(40);

    // Appending another 400 contacts (1000 total) must not grow the DOM row count.
    await rerender(baseProps(makeContacts(1000)));
    await tick();

    const rowsAt1000 = container.querySelectorAll('.contact-row').length;
    expect(rowsAt1000).toBeGreaterThan(0);
    expect(rowsAt1000).toBeLessThan(40);
  });

  it('invokes onSelect with the resourceName inside the virtualized list', async () => {
    const contacts = makeContacts(550);
    const onSelect = vi.fn();

    const { getByText, container } = render(ContactList, baseProps(contacts, { onSelect }));

    expect(getByText('Contact 0')).toBeTruthy();
    const firstRow = container.querySelector('.contact-row') as HTMLElement;
    await fireEvent.click(firstRow);
    expect(onSelect).toHaveBeenCalledWith('people/c0');
  });

  it('preserves scroll position near newly appended contacts when crossing into VirtualList', async () => {
    const page1 = makeContacts(50);
    const { container, rerender } = render(ContactList, baseProps(page1));
    expect(container.querySelector('.virtual-container')).toBeNull();

    // Simulate clicking "Load more" to append page 2 (same first contact).
    const twoPages = makeContacts(100);
    await rerender(baseProps(twoPages, { nextPageToken: 'tok-2' }));
    await tick();

    const scroller = container.querySelector('.virtual-container') as HTMLElement;
    expect(scroller).not.toBeNull();
    expect(scroller.scrollTop).toBeGreaterThan(0);

    // A replaced result set (new search/group → different first contact)
    // resets scroll back to top.
    await rerender(baseProps(makeContacts(100, 500)));
    await tick();
    expect(scroller.scrollTop).toBe(0);
  });

  it('keeps the load-more footer rendered and clickable in virtualized mode', async () => {
    const onLoadMore = vi.fn();
    const { container } = render(
      ContactList,
      baseProps(makeContacts(600), { nextPageToken: 'tok-next', onLoadMore })
    );

    const loadMore = container.querySelector('.load-more') as HTMLButtonElement;
    expect(loadMore).not.toBeNull();
    await fireEvent.click(loadMore);
    expect(onLoadMore).toHaveBeenCalledTimes(1);
  });
});
