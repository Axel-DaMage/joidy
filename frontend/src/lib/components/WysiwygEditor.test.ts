import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, cleanup } from '@testing-library/svelte';
import { tick } from 'svelte';
import TurndownService from 'turndown';
import { EditorView } from '@tiptap/pm/view';
import WysiwygEditor from './WysiwygEditor.svelte';
import { session, type UserSession } from '$lib/stores/session';
import { notes as notesStore } from '$lib/stores/notes';
import type { Note } from '$lib/api';

// Mocked y-websocket provider: records instances so tests can drive the
// connection lifecycle (status / sync / connection-close / closed) by hand.
// The awareness is real — CollaborationCaret and the caret plugin bind to it.
const mockProviders = vi.hoisted(() => ({ list: [] as MockProvider[] }));

interface MockProvider {
  handlers: Map<string, Array<(..._args: never[]) => void>>;
  awareness: unknown;
  params: Record<string, string>;
  protocols: string[];
  shouldReconnect: (_event: { code?: number }) => boolean;
  wsconnected: boolean;
  connectCalls: number;
  disconnected: boolean;
  destroyed: boolean;
  connect: () => void;
  disconnect: () => void;
  destroy: () => void;
  emit: (_name: string, ..._args: unknown[]) => void;
}

vi.mock('y-websocket', async () => {
  const { Awareness } = await import('y-protocols/awareness');
  type YDoc = import('yjs').Doc;
  class MockWebsocketProvider implements MockProvider {
    handlers = new Map<string, Array<(..._args: never[]) => void>>();
    awareness: InstanceType<typeof Awareness>;
    params: Record<string, string>;
    protocols: string[];
    shouldReconnect: (_event: { code?: number }) => boolean = () => true;
    wsconnected = false;
    connectCalls = 0;
    disconnected = false;
    destroyed = false;

    constructor(
      _serverUrl: string,
      _roomname: string,
      doc: YDoc,
      opts: {
        params?: Record<string, string>;
        protocols?: string[];
        shouldReconnect?: (_event: { code?: number }) => boolean;
        connect?: boolean;
      } = {}
    ) {
      this.awareness = new Awareness(doc);
      this.params = opts.params ?? {};
      this.protocols = opts.protocols ?? [];
      if (opts.shouldReconnect) this.shouldReconnect = opts.shouldReconnect;
      if (opts.connect !== false) this.connect();
      mockProviders.list.push(this);
    }

    on(name: string, fn: (..._args: never[]) => void) {
      const list = this.handlers.get(name) ?? [];
      list.push(fn);
      this.handlers.set(name, list);
      return this;
    }

    emit(name: string, ...args: unknown[]) {
      for (const fn of this.handlers.get(name) ?? []) {
        (fn as (..._a: unknown[]) => void)(...args);
      }
    }

    connect() {
      this.connectCalls += 1;
    }

    disconnect() {
      this.disconnected = true;
    }

    destroy() {
      this.destroyed = true;
    }
  }
  return { WebsocketProvider: MockWebsocketProvider };
});

describe('WysiwygEditor cached markdown mirror (#2024)', () => {
  let turndownSpy: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    cleanup();
    turndownSpy = vi.spyOn(TurndownService.prototype, 'turndown');
  });

  afterEach(() => {
    cleanup();
    turndownSpy.mockRestore();
  });

  it('skips Turndown on mount and unchanged external rerenders', async () => {
    const { container, rerender } = render(WysiwygEditor, {
      content: '# Note A\n\nFirst body',
    });
    await tick();

    expect(container.textContent).toContain('Note A');
    expect(turndownSpy).not.toHaveBeenCalled();

    // Rerendering with the same content hits the cached mirror without
    // running Turndown.
    await rerender({ content: '# Note A\n\nFirst body' });
    await tick();

    expect(turndownSpy).not.toHaveBeenCalled();
  });

  it('converts and syncs on external content switches without resetting DOM when equivalent', async () => {
    const { container, rerender } = render(WysiwygEditor, {
      content: '\n\nHello world',
    });
    await tick();
    expect(turndownSpy).not.toHaveBeenCalled();

    const paragraphBefore = container.querySelector('.tiptap-prose p');
    expect(paragraphBefore?.textContent).toBe('Hello world');

    // Adding frontmatter (e.g. note icon) strips leading blank lines while
    // leaving the rendered body identical — Turndown confirms equality and
    // skips setContent so cursor/selection and DOM nodes are preserved.
    await rerender({ content: 'Hello world' });
    await tick();

    expect(turndownSpy).toHaveBeenCalledTimes(1);
    expect(container.querySelector('.tiptap-prose p')).toBe(paragraphBefore);

    // Genuine note switch replaces the document.
    await rerender({ content: '# Note B\n\nSecond body' });
    await tick();

    expect(turndownSpy).toHaveBeenCalledTimes(2);
    expect(container.textContent).toContain('Note B');
    expect(container.textContent).not.toContain('Hello world');
  });

  it('falls back to Turndown if an external change arrives while a local mirror is pending', async () => {
    const { container, component, rerender } = render(WysiwygEditor, {
      content: 'Initial text',
    });
    await tick();
    expect(turndownSpy).not.toHaveBeenCalled();

    // Trigger a local edit via exported toolbar helper (fires TipTap onUpdate
    // and schedules a debounced mirror without flushing yet).
    component.insertContent(' extra');
    await tick();

    // External content change arrives before the 150ms debounce fires.
    await rerender({ content: 'External replacement' });
    await tick();

    expect(turndownSpy).toHaveBeenCalledTimes(1);
    expect(container.textContent).toContain('External replacement');
  });
});

describe('WysiwygEditor callouts (#2528)', () => {
  beforeEach(() => {
    cleanup();
  });

  afterEach(() => {
    cleanup();
  });

  it('keeps data-callout on seeded blockquotes so they style as callouts', async () => {
    const { container } = render(WysiwygEditor, {
      content: '> [!warning] Watch out\n> body text',
    });
    await tick();

    const quote = container.querySelector('blockquote[data-callout]');
    expect(quote).not.toBeNull();
    expect(quote?.getAttribute('data-callout')).toBe('warning');
    // The [!type] marker stays in the document — the turndown mirror
    // serializes it back so the saved markdown keeps Obsidian syntax.
    expect(quote?.textContent).toContain('[!warning]');
    expect(quote?.textContent).toContain('body text');
  });

  it('leaves plain blockquotes untagged', async () => {
    const { container } = render(WysiwygEditor, {
      content: '> an ordinary quote',
    });
    await tick();

    const quote = container.querySelector('blockquote');
    expect(quote).not.toBeNull();
    expect(quote?.hasAttribute('data-callout')).toBe(false);
  });
});

describe('WysiwygEditor collab resilience (#771)', () => {
  const fakeSession = (token: string): UserSession => ({
    id: '42',
    username: 'axel',
    token,
    preferences: { theme: 'dark', timezone: 'UTC', language: 'en' },
    createdAt: '2026-01-01T00:00:00Z',
  });

  const renderCollab = (onCollabStatusChange?: (_status: string) => void) =>
    render(WysiwygEditor, {
      content: '# Shared note\n\nBody',
      noteId: 7,
      collabEnabled: true,
      onCollabStatusChange,
    });

  beforeEach(() => {
    cleanup();
    mockProviders.list.length = 0;
    session.login(fakeSession('jwt-1'));
    vi.useFakeTimers();
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    session.login(null as unknown as UserSession);
  });

  it('survives a transient pre-sync failure instead of destroying the provider', async () => {
    const onCollabStatusChange = vi.fn();
    renderCollab(onCollabStatusChange);
    await tick();

    const provider = mockProviders.list[0];
    expect(provider).toBeTruthy();

    // The old behavior destroyed the provider on the first connection
    // failure, leaving the editor permanently offline.
    provider.emit('connection-error', new Event('error'), provider);
    provider.emit('connection-close', { code: 1006 }, provider);
    await tick();

    expect(provider.destroyed).toBe(false);
    expect(provider.disconnected).toBe(false);
    expect(onCollabStatusChange).toHaveBeenCalledWith('offline');

    // When the socket later connects and syncs, the editor goes live and the
    // grace timer is cancelled — no disconnect ever happens afterwards.
    provider.emit('status', { status: 'connected' });
    provider.emit('sync', true);
    await tick();
    expect(onCollabStatusChange).toHaveBeenCalledWith('live');

    vi.advanceTimersByTime(120_000);
    await tick();
    expect(provider.disconnected).toBe(false);
    expect(provider.destroyed).toBe(false);
  });

  it('refreshes auth material on each failed attempt so a rotated JWT is picked up', async () => {
    renderCollab();
    await tick();
    const provider = mockProviders.list[0];

    // The JWT rides as a `bearer` Sec-WebSocket-Protocol offer and must never
    // appear in the URL query params (#2488).
    expect(provider.protocols).toEqual(['bearer', 'jwt-1']);
    expect(provider.params.token).toBeUndefined();

    session.setToken('jwt-2');
    const paramsBefore = provider.params;
    const protocolsBefore = provider.protocols;
    provider.emit('connection-close', { code: 1006 }, provider);
    await tick();

    expect(provider.params).not.toBe(paramsBefore);
    expect(provider.protocols).not.toBe(protocolsBefore);
    expect(provider.protocols).toEqual(['bearer', 'jwt-2']);
    expect(provider.params.token).toBeUndefined();
  });

  it('seeds local markdown and goes offline only after the grace window expires', async () => {
    const onCollabStatusChange = vi.fn();
    const { container } = renderCollab(onCollabStatusChange);
    await tick();
    const provider = mockProviders.list[0];

    // Before the window: transient failures keep the provider retrying.
    provider.emit('connection-error', new Event('error'), provider);
    vi.advanceTimersByTime(9_000);
    await tick();
    expect(provider.disconnected).toBe(false);
    expect(container.textContent).not.toContain('Body');

    // After ~10s without a first sync: provider stops and local markdown is
    // seeded — seeding earlier would duplicate CRDT nodes on reconnect.
    vi.advanceTimersByTime(2_000);
    await tick();
    expect(provider.disconnected).toBe(true);
    expect(container.textContent).toContain('Body');
    expect(onCollabStatusChange).toHaveBeenCalledWith('offline');

    // Once seeded, a stray terminal close must not resurrect the provider —
    // reconnecting now would duplicate the document.
    provider.emit('closed', { code: 4003, reason: 'Share revoked' }, provider);
    vi.advanceTimersByTime(60_000);
    await tick();
    expect(provider.connectCalls).toBe(1);
  });

  it('retries terminal closes with fresh params a bounded number of times', async () => {
    const onCollabStatusChange = vi.fn();
    renderCollab(onCollabStatusChange);
    await tick();
    const provider = mockProviders.list[0];

    // Reach live state first so the grace timer is out of the way.
    provider.emit('status', { status: 'connected' });
    provider.emit('sync', true);
    await tick();
    expect(provider.connectCalls).toBe(1);

    // Share revoked mid-session → terminal close → bounded auth retries.
    provider.emit('closed', { code: 4003, reason: 'Share revoked' }, provider);
    await tick();
    expect(provider.shouldReconnect({ code: 1006 })).toBe(false);

    for (let i = 0; i < 3; i += 1) {
      vi.advanceTimersByTime(10_000);
      expect(provider.connectCalls).toBe(2 + i);
      provider.emit('closed', { code: 1006, reason: '' }, provider);
    }
    expect(provider.connectCalls).toBe(4);

    // Cap reached: stays offline, no further connect attempts.
    vi.advanceTimersByTime(60_000);
    expect(provider.connectCalls).toBe(4);
    expect(provider.disconnected).toBe(true);
    expect(onCollabStatusChange).toHaveBeenLastCalledWith('offline');
  });

  it('restores the default reconnect predicate after a successful resync', async () => {
    renderCollab();
    await tick();
    const provider = mockProviders.list[0];

    provider.emit('status', { status: 'connected' });
    provider.emit('sync', true);
    provider.emit('closed', { code: 4003, reason: 'Share revoked' }, provider);
    await tick();
    expect(provider.shouldReconnect({ code: 1006 })).toBe(false);

    // First auth retry succeeds — the predicate is restored for the next
    // transient drop, and the retry budget is reset.
    vi.advanceTimersByTime(10_000);
    provider.emit('status', { status: 'connected' });
    provider.emit('sync', true);
    await tick();
    expect(provider.shouldReconnect({ code: 1006 })).toBe(true);
    expect(provider.disconnected).toBe(false);
  });
});

describe('WysiwygEditor suggest popup DOM interception (#2557)', () => {
  // jsdom lacks Range.getClientRects and Element.scrollIntoView — stub both so
  // the popup can actually open under test.
  let coordsSpy: ReturnType<typeof vi.spyOn>;

  // Open the `[[` popup for real: insert the trigger, then move a focused DOM
  // selection past the token and let ProseMirror's own selectionchange →
  // onSelectionUpdate → refreshSuggest pipeline compute the caret position.
  const openSuggest = async (
    props: Record<string, unknown> = {},
    triggerText = ' [[Al'
  ) => {
    const { container, component } = render(WysiwygEditor, { content: 'body', ...props });
    await tick();
    const pm = container.querySelector('.tiptap-prose') as HTMLElement;
    component.insertContent(triggerText);
    await tick();
    pm.focus();
    const textNode = pm.querySelector('p')!.firstChild!;
    document
      .getSelection()!
      .setPosition(textNode, Math.min(4, textNode.textContent?.length ?? 0));
    document.dispatchEvent(new Event('selectionchange'));
    await tick();
    await tick();
    return { pm, component };
  };

  const pressKey = (pm: HTMLElement, key: string) => {
    const ev = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true });
    pm.dispatchEvent(ev);
    return ev;
  };

  beforeEach(() => {
    cleanup();
    coordsSpy = vi
      .spyOn(EditorView.prototype, 'coordsAtPos')
      .mockReturnValue({ left: 10, right: 10, top: 10, bottom: 20 } as DOMRect);
    Element.prototype.scrollIntoView = vi.fn();
    notesStore.set([
      { id: 1, title: 'Alpha', source_path: 'vault/alpha.md' },
      { id: 2, title: 'Beta', source_path: 'vault/beta.md' },
    ] as Note[]);
  });

  afterEach(() => {
    cleanup();
    coordsSpy.mockRestore();
    notesStore.set([]);
    document.getSelection()?.removeAllRanges();
  });

  it('Escape closes the menu without the keydown reaching window listeners', async () => {
    const { pm } = await openSuggest();
    expect(document.querySelector('.esm-menu')).not.toBeNull();

    const winSpy = vi.fn();
    window.addEventListener('keydown', winSpy);
    try {
      const ev = pressKey(pm, 'Escape');
      await tick();

      // Both halves of the bug are gone: the menu closed AND the window-level
      // handler (zen-mode Escape in NoteEditor) never observed the key.
      expect(document.querySelector('.esm-menu')).toBeNull();
      expect(ev.defaultPrevented).toBe(true);
      expect(winSpy).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener('keydown', winSpy);
    }
  });

  it('arrow navigation stays inside the editor and tracks activedescendant', async () => {
    const { pm } = await openSuggest();
    const winSpy = vi.fn();
    window.addEventListener('keydown', winSpy);
    try {
      const ev = pressKey(pm, 'ArrowDown');
      await tick();

      expect(winSpy).not.toHaveBeenCalled();
      expect(ev.defaultPrevented).toBe(true);
      expect(document.querySelector('.esm-menu')).not.toBeNull();

      const options = [...document.querySelectorAll<HTMLElement>('.esm-option')];
      expect(options.length).toBeGreaterThan(1);
      const activeIdx = options.findIndex((o) => o.classList.contains('active'));
      expect(activeIdx).toBe(1);
      expect(pm.getAttribute('aria-activedescendant')).toBe(options[1].id);
    } finally {
      window.removeEventListener('keydown', winSpy);
    }
  });

  it('lets unhandled keys keep propagating while the menu is open', async () => {
    const { pm } = await openSuggest();
    const winSpy = vi.fn();
    window.addEventListener('keydown', winSpy);
    try {
      const ev = pressKey(pm, 'j');
      expect(winSpy).toHaveBeenCalled();
      expect(ev.defaultPrevented).toBe(false);
      expect(document.querySelector('.esm-menu')).not.toBeNull();
    } finally {
      window.removeEventListener('keydown', winSpy);
    }
  });

  it('closes the popup on an ancestor scroll but not on its own list scroll', async () => {
    await openSuggest();
    const list = document.querySelector('.esm-list') as HTMLElement;
    expect(list).not.toBeNull();

    // Scrolling inside the menu's option list must not kill it.
    list.dispatchEvent(new Event('scroll'));
    await tick();
    expect(document.querySelector('.esm-menu')).not.toBeNull();

    // Any outside scroll leaves the fixed-position menu floating over stale
    // geometry — close it (same behavior as the raw textarea surface).
    window.dispatchEvent(new Event('scroll'));
    await tick();
    expect(document.querySelector('.esm-menu')).toBeNull();
  });

  it('wires combobox aria attributes on the editable', async () => {
    const { pm } = await openSuggest();
    const list = document.querySelector('.esm-list');
    const active = document.querySelector('.esm-option.active');
    expect(pm.getAttribute('aria-haspopup')).toBe('listbox');
    expect(pm.getAttribute('aria-expanded')).toBe('true');
    expect(pm.getAttribute('aria-controls')).toBe(list?.id);
    expect(pm.getAttribute('aria-activedescendant')).toBe(active?.id);

    pressKey(pm, 'Escape');
    await tick();
    expect(pm.getAttribute('aria-expanded')).toBe('false');
    expect(pm.getAttribute('aria-controls')).toBeNull();
    expect(pm.getAttribute('aria-activedescendant')).toBeNull();
  });

  it('omits aria-activedescendant while the menu shows its empty row (#2685)', async () => {
    // No notes + empty `[[` query → the menu renders only the empty-state
    // row, which has no option id to point at.
    notesStore.set([]);
    const { pm } = await openSuggest({}, ' [[');
    const menu = document.querySelector('.esm-menu');
    expect(menu).not.toBeNull();
    expect(document.querySelector('.esm-empty')).not.toBeNull();
    expect(document.querySelectorAll('.esm-option')).toHaveLength(0);

    expect(pm.getAttribute('aria-expanded')).toBe('true');
    expect(pm.getAttribute('aria-controls')).toBe(document.querySelector('.esm-list')?.id);
    expect(pm.getAttribute('aria-activedescendant')).toBeNull();
  });

  it('serializes an accepted [[ suggestion as a live wikilink (#2687)', async () => {
    const onContentChange = vi.fn();
    const { pm } = await openSuggest({ onContentChange });
    expect(document.querySelector('.esm-menu')).not.toBeNull();

    // Enter accepts the first row (Alpha) — inserts `[[Alpha]]` as text.
    pressKey(pm, 'Enter');
    await tick();

    // The markdown mirror debounces by 150ms — wait for the real timer.
    await new Promise((r) => setTimeout(r, 250));
    await tick();

    const mirrored = onContentChange.mock.calls.map((c) => c[0] as string).join('\n');
    // Pre-fix the mirror emitted \[\[Alpha\]\] — dead text extractWikilinks
    // could never match. Now the link must survive verbatim.
    expect(mirrored).toContain('[[Alpha]]');
    expect(mirrored).not.toContain('\\[');
  });
});
