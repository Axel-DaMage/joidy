/**
 * Google connection watch (#2237).
 *
 * Google OAuth grants issued while the consent screen is in "Testing"
 * publishing status expire their refresh token after ~7 days, and users can
 * also revoke access at myaccount.google.com — in both cases
 * `GET /integrations/google/status` flips to `connected: false` with no
 * user action. This store detects the connected → disconnected transition
 * (a `joidy-google-was-connected` flag records that a live grant was seen)
 * and raises `googleReconnectNeeded` so the layout can offer a one-click
 * reconnect instead of letting Calendar/Gmail/Contacts fail silently.
 *
 * Never-connected installs stay quiet: the flag is only set after a
 * `connected: true` observation, and an intentional Disconnect clears it
 * (`markGoogleIntentionallyDisconnected`) so the banner never nags about a
 * deliberate disconnect. Dismissal is sticky until the next successful
 * connect — a fresh expiry is a new event and shows again.
 */
import { writable } from 'svelte/store';
import { browser } from '$app/env';
import { api } from '$lib/api';
import { isAuthenticated } from './session';
import { logger } from '$lib/utils/logger';

const WAS_CONNECTED_KEY = 'joidy-google-was-connected';
const DISMISSED_KEY = 'joidy-google-reconnect-dismissed';
// The grant can die at any moment; a 5-minute cadence bounds detection
// latency without polling the API meaningfully.
const POLL_MS = 5 * 60 * 1000;

export const googleReconnectNeeded = writable(false);

let timer: ReturnType<typeof setInterval> | null = null;
let unsubscribeAuth: (() => void) | null = null;
let inFlight = false;

function wasConnected(): boolean {
  return localStorage.getItem(WAS_CONNECTED_KEY) === '1';
}

function isDismissed(): boolean {
  return localStorage.getItem(DISMISSED_KEY) === '1';
}

/** Re-check the Google grant and update the reconnect flag. Safe to call
 * after a successful connect flow so the banner clears immediately. */
export async function refreshGoogleSession(): Promise<void> {
  if (!browser || inFlight) return;
  inFlight = true;
  try {
    // Silent: this runs on a 5-minute background poll — an API outage must
    // not re-toast apiErrors.network on every tick (#2285, same as #1545).
    const { connected, reauth_required } = await api.google.status({ silent: true });
    if (connected) {
      localStorage.setItem(WAS_CONNECTED_KEY, '1');
      localStorage.removeItem(DISMISSED_KEY);
      googleReconnectNeeded.set(false);
      // A server-confirmed dead grant (invalid_grant, #2483) means the user
      // WAS connected even if this browser never saw `connected: true` —
      // e.g. the flag lives on another device — so it bypasses wasConnected.
    } else if ((reauth_required || wasConnected()) && !isDismissed()) {
      googleReconnectNeeded.set(true);
    }
  } catch (e) {
    // API unreachable — keep the last known flag; the next tick retries.
    logger.warn('[googleSession] status check failed:', e);
  } finally {
    inFlight = false;
  }
}

/** User dismissed the banner — stays hidden until the next connect cycle. */
export function dismissGoogleReconnect(): void {
  localStorage.setItem(DISMISSED_KEY, '1');
  googleReconnectNeeded.set(false);
}

/** Call after an intentional Disconnect so the watch does not treat it as
 * an expiry and raise the reconnect banner. */
export function markGoogleIntentionallyDisconnected(): void {
  localStorage.removeItem(WAS_CONNECTED_KEY);
  googleReconnectNeeded.set(false);
}

function startWatch(): void {
  if (timer) return;
  void refreshGoogleSession();
  timer = setInterval(() => void refreshGoogleSession(), POLL_MS);
}

function stopWatch(): void {
  if (timer) {
    clearInterval(timer);
    timer = null;
  }
}

/** Mount-time watch: subscribes to the session and only polls while
 * authenticated — the status endpoint 401s for guests, so running this on
 * the login screen or a public /shared/* page just spams the console
 * (#2686). Login starts the immediate check + interval; logout tears them
 * down. A re-init replaces the previous subscription instead of leaking
 * the interval (#2296). Returns the cleanup. */
export function initGoogleSessionWatch(): () => void {
  if (!browser) return () => {};
  unsubscribeAuth?.();
  stopWatch();
  const sub = isAuthenticated.subscribe((authed) => {
    if (authed) startWatch();
    else stopWatch();
  });
  unsubscribeAuth = sub;
  return () => {
    sub();
    if (unsubscribeAuth === sub) unsubscribeAuth = null;
    stopWatch();
  };
}
