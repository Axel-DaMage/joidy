import { writable } from 'svelte/store';

export const isOnline = writable(true);
export const wasOffline = writable(false);

function updateOnlineStatus() {
  const online = navigator.onLine;
  isOnline.set(online);
  // wasOffline latches true on disconnect and is only cleared by the
  // consumer (+layout.svelte, on the back-online edge). Setting it from
  // the same tick as isOnline left it already false when the consumer's
  // guard evaluated, so the transition never fired (#1305).
  if (!online) wasOffline.set(true);
}

export function initConnectionStore() {
  updateOnlineStatus();
  window.addEventListener('online', updateOnlineStatus);
  window.addEventListener('offline', updateOnlineStatus);

  return () => {
    window.removeEventListener('online', updateOnlineStatus);
    window.removeEventListener('offline', updateOnlineStatus);
  };
}
