// Real-time WebSocket client (#1271 — extracted from +layout.svelte).
// Owns the socket lifecycle: connect, exponential-backoff reconnect,
// offline/hidden-tab gating and the `vault_sync_*` burst collapse (#1500).
// The layout calls initWebSocketClient() on mount and invokes the returned
// cleanup on destroy so HMR/navigation cannot leak timers or a half-open
// socket.
import { get, writable } from 'svelte/store';
import { t } from 'svelte-i18n';
import { resolve } from '$app/paths';
import { apiWsUrl, refreshAccessToken } from '$lib/api';
import { getToken } from '$lib/stores/session';
import { loadNotes } from '$lib/stores/notes';
import { loadStats } from '$lib/stores/gamification';
import { queueNotificationIfActive } from '$lib/stores/focusMode';
import { recordNotification } from '$lib/stores/notifications';
import { createVaultSyncBurst } from '$lib/utils/vaultSyncBurst';
import { isLocalNoteEcho } from '$lib/utils/localNoteEcho';
import { applyVaultGitWsState } from '$lib/stores/vaultGit';
import { applyIntegrationHealthEvent } from '$lib/stores/integrationHealth';
import { logger } from '$lib/utils/logger';

// Vault sync indicator state (#73) — consumed by the layout's header pill.
export const vaultSyncActive = writable(false);
export const vaultSyncPulse = writable(false);

export function initWebSocketClient(): () => void {
  let disposed = false;

  // Connect to WebSocket for real-time notifications
  let ws: WebSocket | null = null;
  let wsReconnectTimeout: ReturnType<typeof setTimeout> | null = null;
  let wsRetryDelay = 1000;

  // Coalesce WS-triggered note refetches: a bulk vault sync emits one
  // `vault_synced` message per file, and each forced loadNotes pays a full
  // notes.set() subscriber propagation on the main thread (#1494).
  let notesRefreshTimeout: ReturnType<typeof setTimeout> | null = null;
  const scheduleNotesRefresh = () => {
    if (notesRefreshTimeout) clearTimeout(notesRefreshTimeout);
    notesRefreshTimeout = setTimeout(() => {
      notesRefreshTimeout = null;
      loadNotes(undefined, true).catch(() => {});
    }, 1500);
  };

  // Same coalescing for stats refetches: `xp_gained`/`streak_updated` arrive
  // per gamification event (per tag per file during a bulk import), and each
  // raw loadStats paid a fetch plus a full routeCache localStorage write
  // (#1500).
  let statsRefreshTimeout: ReturnType<typeof setTimeout> | null = null;
  const scheduleStatsRefresh = () => {
    if (statsRefreshTimeout) clearTimeout(statsRefreshTimeout);
    statsRefreshTimeout = setTimeout(() => {
      statsRefreshTimeout = null;
      loadStats().catch(() => {});
    }, 2000);
  };

  // A bulk vault sync emits one `vault_synced` per file plus note_created and
  // xp_gained per event — per-message toasts cost a notifications.update +
  // Toast re-render + aria-atomic announce on the main thread each, enough to
  // freeze the tab mid-sync (#1500). While a burst is active, count files and
  // accumulate XP, then emit a single summary when it ends.
  let vaultSyncTimeout: ReturnType<typeof setTimeout> | null = null;
  const syncBurst = createVaultSyncBurst();
  const flushSyncBurst = () => {
    vaultSyncActive.set(false);
    const { files, xp } = syncBurst.reset();
    if (files > 1) {
      queueNotificationIfActive(
        get(t)('sync.syncedManyFromVault', { values: { count: files } }),
        'info',
        resolve('/notes')
      );
    }
    if (xp > 0) {
      queueNotificationIfActive(
        get(t)('layout.xpGained', { values: { xp } }),
        'level',
        resolve('/')
      );
    }
  };

  const connectWS = () => {
    if (disposed || typeof window === 'undefined') return;

    // Never attempt the handshake without a session token (#1927): the
    // server rejects it with a 403 and the backoff loop would spam the
    // console for the entire time the login screen is open — and the
    // browser logs its own un-suppressible handshake error per attempt.
    if (!getToken()) {
      logger.info('[layout] No session token, skipping WebSocket connect');
      return;
    }

    if (!navigator.onLine) {
      logger.info('[layout] Offline, skipping WebSocket reconnect');
      return;
    }

    if (document.visibilityState === 'hidden') {
      logger.info('[layout] Tab hidden, skipping WebSocket reconnect');
      return;
    }

    // The WebSocket URL derives from the same resolved API base the REST
    // client uses (lib/api.ts → utils/apiBase.ts), so a port-fallback'd
    // API_PORT applies to the socket too (#1487).
    const wsUrl = apiWsUrl();

    // WS auth rides the Sec-WebSocket-Protocol handshake header instead of
    // a ?token= query param, which used to leak the JWT into proxy access
    // logs, browser history and console output (#1285, #1317). The server
    // answers the "bearer" marker to complete protocol negotiation.
    logger.info('[layout] Connecting to WebSocket:', wsUrl);
    const wsToken = getToken();
    ws = wsToken ? new WebSocket(wsUrl, ['bearer', wsToken]) : new WebSocket(wsUrl);

    ws.onopen = () => {
      logger.info('[layout] WebSocket connected');
      wsRetryDelay = 1000;
    };

    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        logger.info('[layout] WebSocket message received:', msg);

        if (msg.type === 'note_created') {
          // During a sync burst these fire per imported file — the summary
          // toast covers them; standalone creates keep their toast (#1500).
          if (!get(vaultSyncActive)) {
            queueNotificationIfActive(
              get(t)('layout.noteCreated', { values: { title: msg.title } }),
              'success',
              resolve('/notes')
            );
          }
          scheduleNotesRefresh();
        } else if (msg.type === 'note_updated') {
          // Echoes of our own saves (autosave round-trips) stay silent — the
          // editor's "Guardado" chip already confirms them locally (#1947).
          if (!get(vaultSyncActive) && !isLocalNoteEcho(msg.note_id)) {
            queueNotificationIfActive(
              get(t)('layout.noteUpdated', { values: { title: msg.title } }),
              'info',
              resolve('/notes')
            );
          }
          scheduleNotesRefresh();
        } else if (msg.type === 'xp_gained') {
          // Mid-burst XP pings accumulate into the summary; outside a sync
          // they keep their instant toast (#1500).
          if (get(vaultSyncActive)) {
            syncBurst.recordXp(Number(msg.xp) || 0);
          } else {
            queueNotificationIfActive(
              get(t)('layout.xpGained', { values: { xp: msg.xp } }),
              'level',
              resolve('/')
            );
          }
          scheduleStatsRefresh();
        } else if (msg.type === 'streak_updated') {
          queueNotificationIfActive(
            get(t)('layout.streakReached', { values: { days: msg.streak } }),
            'info',
            resolve('/streaks')
          );
          scheduleStatsRefresh();
        } else if (msg.type === 'vault_synced') {
          // A note was synced from the Obsidian vault (#73). The first file
          // of a standalone sync keeps its per-file toast; files 2..N of a
          // burst collapse into the flushSyncBurst summary (#1500).
          if (syncBurst.recordFile() === 1 && !get(vaultSyncActive)) {
            queueNotificationIfActive(
              get(t)('sync.syncedFromVault', { values: { title: msg.title } }),
              'info',
              resolve('/notes')
            );
          }
          scheduleNotesRefresh();
          vaultSyncActive.set(true);
          vaultSyncPulse.set(false);
          if (vaultSyncTimeout) clearTimeout(vaultSyncTimeout);
          vaultSyncTimeout = setTimeout(flushSyncBurst, 3000);
        } else if (msg.type === 'vault_sync_started') {
          // Flush any pending burst before starting a new one so its summary
          // isn't silently discarded.
          if (vaultSyncTimeout) clearTimeout(vaultSyncTimeout);
          vaultSyncTimeout = null;
          flushSyncBurst();
          vaultSyncActive.set(true);
          // Lifecycle markers never toast, but the notification center
          // history still records them (#1900).
          recordNotification(get(t)('sync.syncingVault'), 'info', resolve('/notes'));
        } else if (msg.type === 'vault_sync_complete') {
          scheduleNotesRefresh();
          recordNotification(
            get(t)('sync.totalSynced', { values: { count: Number(msg.total_synced) || 0 } }),
            'info',
            resolve('/notes')
          );
          if (vaultSyncTimeout) clearTimeout(vaultSyncTimeout);
          vaultSyncTimeout = null;
          flushSyncBurst();
          vaultSyncPulse.set(true);
          vaultSyncTimeout = setTimeout(() => {
            vaultSyncPulse.set(false);
          }, 2000);
        } else if (msg.type === 'vault.git.status') {
          applyVaultGitWsState(msg.state);
        } else if (msg.type === 'integration_health') {
          // Backend sweep transition (#2515): `degraded` toasts once per
          // episode with a Settings→Integrations deep link; `recovered`
          // clears the persistent indicators.
          applyIntegrationHealthEvent(msg);
        } else if (msg.type === 'pong') {
          // Keepalive reply — not a user-facing notification.
        } else if (typeof msg.type === 'string') {
          // Forward-compat (#1900): any broadcast type the handler does not
          // know yet (e.g. future gmail/push events) still lands in the
          // history instead of being silently dropped.
          recordNotification(
            typeof msg.message === 'string'
              ? msg.message
              : typeof msg.title === 'string'
                ? msg.title
                : get(t)('notifications.event', { values: { type: msg.type } }),
            'info'
          );
        }
      } catch (e) {
        logger.error('[layout] Error parsing WebSocket message:', e);
      }
    };

    ws.onclose = (event) => {
      if (wsReconnectTimeout) clearTimeout(wsReconnectTimeout);
      const delay = Math.min(wsRetryDelay, 60000);
      logger.warn(`[layout] WebSocket connection closed, reconnecting in ${delay}ms...`);
      // 4001 = auth rejected at handshake. The access token may have expired
      // while the page was open — renew it silently so the reconnect picks
      // up a fresh credential via getToken() (#1285).
      if (event.code === 4001) {
        refreshAccessToken().finally(() => {
          wsReconnectTimeout = setTimeout(connectWS, delay);
        });
      } else {
        wsReconnectTimeout = setTimeout(connectWS, delay);
      }
      wsRetryDelay = Math.min(wsRetryDelay * 2, 60000);
    };

    ws.onerror = (err) => {
      logger.error('[layout] WebSocket error:', err);
      ws?.close();
    };
  };

  connectWS();

  const handleVisibilityChange = () => {
    if (document.visibilityState === 'visible') {
      if (!ws || (ws.readyState !== WebSocket.OPEN && ws.readyState !== WebSocket.CONNECTING)) {
        if (wsReconnectTimeout) clearTimeout(wsReconnectTimeout);
        wsRetryDelay = 1000;
        connectWS();
      }
    }
  };

  const handleOnline = () => {
    // Same readyState guard as handleVisibilityChange: `online` can fire
    // while a socket is still alive (brief network flap, captive-portal
    // recovery) — connecting unconditionally leaked a second live socket
    // and doubled every toast/refetch (#2152).
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
      return;
    }
    logger.info('[layout] Back online, reconnecting WebSocket...');
    if (wsReconnectTimeout) clearTimeout(wsReconnectTimeout);
    wsRetryDelay = 1000;
    connectWS();
  };

  window.addEventListener('online', handleOnline);
  document.addEventListener('visibilitychange', handleVisibilityChange);

  return () => {
    disposed = true;
    window.removeEventListener('online', handleOnline);
    document.removeEventListener('visibilitychange', handleVisibilityChange);

    // Clean up WebSocket connection
    if (ws) {
      ws.onclose = null; // Prevent reconnect loop
      ws.close();
      ws = null;
    }
    if (wsReconnectTimeout) clearTimeout(wsReconnectTimeout);
    if (notesRefreshTimeout) clearTimeout(notesRefreshTimeout);
    if (statsRefreshTimeout) clearTimeout(statsRefreshTimeout);
    if (vaultSyncTimeout) clearTimeout(vaultSyncTimeout);
  };
}
