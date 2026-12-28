import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, cleanup, waitFor } from '@testing-library/svelte';
import type { GmailMessage } from '$lib/api';
import GmailMessageView from './GmailMessageView.svelte';

// downloadGmailAttachment pulls the api client — stub the module so the
// component test never touches the network.
vi.mock('$lib/utils/gmail', async (importOriginal) => {
  const actual = await importOriginal<typeof import('$lib/utils/gmail')>();
  return {
    ...actual,
    downloadGmailAttachment: vi.fn().mockResolvedValue(undefined),
  };
});

// jsdom lacks working object-URL plumbing (vitest's shim throws on jsdom
// Blobs) — stub it unconditionally so the frame pipeline can run.
const realCreateObjectURL = URL.createObjectURL;
const realRevokeObjectURL = URL.revokeObjectURL;

beforeEach(() => {
  URL.createObjectURL = vi.fn(() => 'blob:mock-frame');
  URL.revokeObjectURL = vi.fn();
});

afterEach(() => {
  URL.createObjectURL = realCreateObjectURL;
  URL.revokeObjectURL = realRevokeObjectURL;
});

function makeMessage(overrides: Partial<GmailMessage> = {}): GmailMessage {
  return {
    id: 'msg-1',
    thread_id: 'thread-1',
    label_ids: ['INBOX'],
    snippet: 'preview',
    internal_date: '2024-01-15T10:30:00Z',
    size_estimate: 1024,
    history_id: 'h1',
    headers: {
      from: '"Ana" <ana@example.com>',
      to: 'me@example.com',
      subject: 'Hola',
      date: 'Mon, 15 Jan 2024 10:30:00 +0000',
    },
    body_text: null,
    body_html: null,
    body_truncated: false,
    attachments: [],
    ...overrides,
  };
}

function renderView(message: GmailMessage) {
  return render(GmailMessageView, {
    message,
    canModify: true,
    canSend: true,
    loading: false,
    onBack: () => {},
    onArchive: () => {},
    onTrash: () => {},
    onUntrash: () => {},
    onToggleRead: () => {},
    onReply: () => {},
  });
}

describe('GmailMessageView', () => {
  beforeEach(() => cleanup());

  it('renders headers and a plain-text body', () => {
    const { getByText, container } = renderView(
      makeMessage({ body_text: 'Hola mundo', body_html: null }),
    );
    expect(getByText('Hola')).toBeTruthy();
    // from header '"Ana" <ana@example.com>' renders the display name.
    expect(getByText('Ana')).toBeTruthy();
    expect(getByText('me@example.com')).toBeTruthy();
    expect(container.querySelector('.gmail-text')?.textContent).toContain(
      'Hola mundo',
    );
  });

  it('renders body_html inside a sandboxed iframe, never as {@html}', async () => {
    const { container } = renderView(
      makeMessage({
        body_html:
          '<p>safe</p><script>window.__pwned = true</script>' +
          '<img src="x" onerror="window.__pwned = true">' +
          '<a href="javascript:window.__pwned=1">bad</a>',
      }),
    );
    const frame = await waitFor(() => {
      const el = container.querySelector('iframe.gmail-frame');
      expect(el).not.toBeNull();
      return el as HTMLIFrameElement;
    });
    expect(frame.getAttribute('sandbox')).not.toContain('allow-scripts');
    // Nothing sender-controlled lands in the app DOM itself.
    expect(container.querySelector('script')).toBeNull();
    expect(container.innerHTML).not.toContain('onerror');
    expect(container.innerHTML).not.toContain('javascript:');
    expect(container.innerHTML).not.toContain('>safe<');
  });

  it('lists attachments with download buttons', () => {
    const { getByText } = renderView(
      makeMessage({
        attachments: [
          {
            attachment_id: 'att-1',
            filename: 'factura.pdf',
            mime_type: 'application/pdf',
            size: 2048,
            part_id: '1',
            content_id: null,
          },
        ],
      }),
    );
    expect(getByText('factura.pdf')).toBeTruthy();
    expect(getByText('2.0 KB')).toBeTruthy();
  });

  it('hides the back button when showBack=false (desktop reading pane)', () => {
    const { container } = render(GmailMessageView, {
      message: makeMessage(),
      canModify: true,
      canSend: true,
      showBack: false,
      onBack: () => {},
      onArchive: () => {},
      onTrash: () => {},
      onUntrash: () => {},
      onToggleRead: () => {},
      onReply: () => {},
    });
    expect(container.querySelector('.back-btn')).toBeNull();
    cleanup();

    const withBack = renderView(makeMessage());
    expect(withBack.container.querySelector('.back-btn')).not.toBeNull();
  });

  it('renders an interactive star only when canStar and onToggleStar are set (#2090)', () => {
    const withStar = render(GmailMessageView, {
      message: makeMessage({ label_ids: ['INBOX', 'STARRED'] }),
      canModify: true,
      canSend: true,
      canStar: true,
      showBack: true,
      onBack: () => {},
      onArchive: () => {},
      onTrash: () => {},
      onUntrash: () => {},
      onToggleRead: () => {},
      onToggleStar: () => {},
      onReply: () => {},
    });
    expect(withStar.container.querySelector('.star-toggle')).not.toBeNull();
    cleanup();

    const withoutStar = renderView(makeMessage({ label_ids: ['INBOX', 'STARRED'] }));
    expect(withoutStar.container.querySelector('.star-toggle')).toBeNull();
  });

  it('offers a forward action only when onForward is provided', () => {
    const { container } = render(GmailMessageView, {
      message: makeMessage(),
      canModify: true,
      canSend: true,
      onBack: () => {},
      onArchive: () => {},
      onTrash: () => {},
      onUntrash: () => {},
      onToggleRead: () => {},
      onReply: () => {},
      onForward: () => {},
    });
    expect(container.querySelector('.fwd-btn')).not.toBeNull();
    cleanup();

    const without = renderView(makeMessage());
    expect(without.container.querySelector('.fwd-btn')).toBeNull();
  });
});
