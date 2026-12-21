import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const { isTauriMock, openExternalMock } = vi.hoisted(() => ({
  isTauriMock: vi.fn(() => true),
  openExternalMock: vi.fn(async () => undefined),
}));

vi.mock('$lib/utils/tauri', () => ({ isTauriRuntime: isTauriMock }));
vi.mock('$lib/utils/openExternal', () => ({ openExternal: openExternalMock }));
vi.mock('$lib/utils/logger', () => ({
  logger: { warn: vi.fn(), info: vi.fn(), error: vi.fn(), debug: vi.fn(), log: vi.fn() },
}));

import { initExternalLinkHandler } from './externalLinks';

let cleanup: (() => void) | null = null;

function clickAnchor(
  attrs: Record<string, string>,
  init: { button?: number; ctrlKey?: boolean } = {}
): MouseEvent {
  const anchor = document.createElement('a');
  anchor.textContent = 'link';
  for (const [key, value] of Object.entries(attrs)) anchor.setAttribute(key, value);
  document.body.appendChild(anchor);
  const event = new MouseEvent('click', { bubbles: true, cancelable: true, ...init });
  anchor.dispatchEvent(event);
  anchor.remove();
  return event;
}

beforeEach(() => {
  isTauriMock.mockReturnValue(true);
  cleanup = initExternalLinkHandler();
});

afterEach(() => {
  cleanup?.();
  cleanup = null;
  vi.clearAllMocks();
});

describe('initExternalLinkHandler', () => {
  it('opens an external target=_blank anchor through the system browser', () => {
    const event = clickAnchor({ href: 'https://github.com/Axel-DaMage/joidy', target: '_blank' });
    expect(event.defaultPrevented).toBe(true);
    expect(openExternalMock).toHaveBeenCalledWith('https://github.com/Axel-DaMage/joidy');
  });

  it('opens an external link even without target=_blank', () => {
    const event = clickAnchor({ href: 'https://console.cloud.google.com/' });
    expect(event.defaultPrevented).toBe(true);
    expect(openExternalMock).toHaveBeenCalledWith('https://console.cloud.google.com/');
  });

  it('opens mailto: and tel: links through the system handler', () => {
    clickAnchor({ href: 'mailto:user@example.com' });
    clickAnchor({ href: 'tel:+34600111222' });
    expect(openExternalMock).toHaveBeenCalledWith('mailto:user@example.com');
    expect(openExternalMock).toHaveBeenCalledWith('tel:+34600111222');
  });

  it('leaves same-origin navigation and hash links to the app', () => {
    const internal = clickAnchor({ href: '/notes' });
    const hash = clickAnchor({ href: '#section' });
    expect(internal.defaultPrevented).toBe(false);
    expect(hash.defaultPrevented).toBe(false);
    expect(openExternalMock).not.toHaveBeenCalled();
  });

  it('ignores modified clicks, non-primary buttons and downloads', () => {
    const ctrl = clickAnchor({ href: 'https://example.com', target: '_blank' }, { ctrlKey: true });
    const middle = clickAnchor({ href: 'https://example.com', target: '_blank' }, { button: 1 });
    const download = clickAnchor({ href: 'https://example.com/file', download: '' });
    expect(ctrl.defaultPrevented).toBe(false);
    expect(middle.defaultPrevented).toBe(false);
    expect(download.defaultPrevented).toBe(false);
    expect(openExternalMock).not.toHaveBeenCalled();
  });

  it('does not intercept in a plain browser', () => {
    cleanup?.();
    cleanup = null;
    isTauriMock.mockReturnValue(false);
    cleanup = initExternalLinkHandler();
    const event = clickAnchor({ href: 'https://example.com', target: '_blank' });
    expect(event.defaultPrevented).toBe(false);
    expect(openExternalMock).not.toHaveBeenCalled();
  });

  it('stops intercepting after cleanup', () => {
    cleanup?.();
    cleanup = null;
    const event = clickAnchor({ href: 'https://example.com', target: '_blank' });
    expect(event.defaultPrevented).toBe(false);
    expect(openExternalMock).not.toHaveBeenCalled();
  });
});
