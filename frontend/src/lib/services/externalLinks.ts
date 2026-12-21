// Tauri desktop shell: in-webview anchors (<a target="_blank"> or links to
// another origin) would otherwise be blocked or open inside the app. Catch
// them at the document level and hand them to the OS default browser through
// the opener plugin, using the same helper as the programmatic OAuth flows.
import { isTauriRuntime } from '$lib/utils/tauri';
import { openExternal } from '$lib/utils/openExternal';
import { logger } from '$lib/utils/logger';

const EXTERNAL_PROTOCOLS = new Set(['http:', 'https:', 'mailto:', 'tel:']);

function resolveExternalLink(event: MouseEvent): URL | null {
  if (event.defaultPrevented || event.button !== 0) return null;
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return null;
  const target = event.target;
  if (!(target instanceof Element)) return null;
  const anchor = target.closest('a[href]');
  if (!(anchor instanceof HTMLAnchorElement)) return null;
  if (anchor.hasAttribute('download')) return null;
  const href = anchor.getAttribute('href');
  if (!href || href.startsWith('#')) return null;

  let url: URL;
  try {
    url = new URL(anchor.href, window.location.href);
  } catch {
    return null;
  }
  if (!EXTERNAL_PROTOCOLS.has(url.protocol)) return null;

  const opensNewContext = anchor.target === '_blank';
  const isExternalOrigin = url.origin !== window.location.origin;
  if (!opensNewContext && !isExternalOrigin) return null;
  return url;
}

/**
 * Intercept external link clicks in Tauri so they open in the user's default
 * browser. No-op (and no listener) in plain browser tabs, where native anchor
 * navigation already works as expected.
 */
export function initExternalLinkHandler(): () => void {
  if (!isTauriRuntime()) return () => {};

  const handleClick = (event: MouseEvent) => {
    const url = resolveExternalLink(event);
    if (!url) return;
    event.preventDefault();
    void openExternal(url.href).catch((err: unknown) => {
      logger.warn('[external-links] failed to open URL in default browser:', err);
    });
  };

  document.addEventListener('click', handleClick);
  return () => document.removeEventListener('click', handleClick);
}
