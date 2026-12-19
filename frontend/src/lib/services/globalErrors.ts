// Global error handlers (#1271 — extracted from +layout.svelte): unexpected
// window errors and unhandled promise rejections surface as a single toast.
// Failed dynamic imports are excluded — those belong to the stale-chunk
// recovery flow (#1459). initGlobalErrorHandlers() returns a cleanup that
// restores the previous window.onerror so HMR does not stack handlers.
import { get } from 'svelte/store';
import { t } from 'svelte-i18n';
import { showNotification } from '$lib/stores/gamification';
import { isChunkLoadError } from '$lib/utils/chunkError';
import { logger } from '$lib/utils/logger';

export function initGlobalErrorHandlers(): () => void {
  const handleOnerror = (
    _event: Event | string,
    _source?: string,
    _lineno?: number,
    _colno?: number,
    error?: Error
  ) => {
    const msg = error?.message || String(error) || get(t)('layout.globalError');
    logger.error('[Global onerror]', error);
    showNotification(get(t)('layout.unexpectedError', { values: { message: msg } }), 'error');
  };
  const previousOnerror = window.onerror;
  window.onerror = handleOnerror;

  const handleUnhandledRejection = (event: PromiseRejectionEvent) => {
    const reason = event.reason;
    // Failed dynamic imports are owned by the chunk-error recovery — a
    // "new version" reload, not a generic error toast (#1459).
    if (isChunkLoadError(reason)) return;
    const msg = reason?.message || String(reason) || get(t)('layout.rejectedPromise');
    logger.error('[Unhandled rejection]', reason);
    showNotification(get(t)('layout.unexpectedError', { values: { message: msg } }), 'error');
  };
  window.addEventListener('unhandledrejection', handleUnhandledRejection);

  return () => {
    window.onerror = previousOnerror;
    window.removeEventListener('unhandledrejection', handleUnhandledRejection);
  };
}
