// PWA install/update prompts (#1271 — extracted from +layout.svelte).
// Owns the `beforeinstallprompt`/`appinstalled` listeners that feed the
// install banner stores in lib/stores/pwa, plus the service-worker
// registration that drives the update banner.
//
// The SW is registered in production only: in dev, SvelteKit does not emit a
// usable /service-worker.js (the `$service-worker` virtual module references
// build-time assets that do not exist at dev time), so registration fails
// with "ServiceWorker script evaluation failed" on every page load. The SW
// fetch handler would also intercept API calls and return 503 Offline while
// the dev backend is restarting, breaking the dev workflow (#205). Kit 3
// emits service-worker.js as an ESM bundle, so registration must use
// { type: 'module' } — a classic registration fails with a SyntaxError and
// the SW never installs (#1310). The helper also wires the "update
// available" banner → skipWaiting → controllerchange reload flow.
import { get } from 'svelte/store';
import { t } from 'svelte-i18n';
import { showNotification } from '$lib/stores/gamification';
import {
  deferredPrompt,
  showInstallBanner,
  isAppInstalled,
  initServiceWorkerRegistration,
} from '$lib/stores/pwa';

export function initPwaPrompts(): () => void {
  if (import.meta.env.PROD && 'serviceWorker' in navigator) {
    initServiceWorkerRegistration();
  }

  const handleAppInstalled = () => {
    showNotification(get(t)('pwa.installed'), 'success');
  };
  window.addEventListener('appinstalled', handleAppInstalled);

  const handleBeforeInstallPrompt = (e: Event) => {
    e.preventDefault();
    deferredPrompt.set(e);

    if (!get(isAppInstalled)) {
      const visits = parseInt(localStorage.getItem('joidy-visits') || '0');
      localStorage.setItem('joidy-visits', (visits + 1).toString());

      if (visits >= 1 && localStorage.getItem('joidy-pwa-dismissed') !== 'true') {
        showInstallBanner.set(true);
      }
    }
  };
  window.addEventListener('beforeinstallprompt', handleBeforeInstallPrompt);

  return () => {
    window.removeEventListener('appinstalled', handleAppInstalled);
    window.removeEventListener('beforeinstallprompt', handleBeforeInstallPrompt);
  };
}
