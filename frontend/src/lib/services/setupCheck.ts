// First-run setup-status probe (#1271 — extracted from +layout.svelte).
// A hung/failed setup-status request used to leave the app on an empty
// viewport forever (no spinner, no error — #1459). Each attempt has a hard
// timeout, and transient failures retry with exponential backoff before the
// failure state is shown — a brief API blip at page load self-heals instead
// of dead-ending the user (#1488). Once the failure screen is up, a slow
// background probe keeps retrying so recovery does not depend on the user
// clicking the retry button.
import { get, writable } from 'svelte/store';
import { api } from '$lib/api';
import { logger } from '$lib/utils/logger';

export const needsSetup = writable(false);
export const checkingSetup = writable(true);
export const setupCheckFailed = writable(false);

const SETUP_CHECK_TIMEOUT_MS = 10_000;
const SETUP_CHECK_MAX_ATTEMPTS = 5;
const SETUP_CHECK_RETRY_BASE_MS = 1_000;
// Once the failure screen is up, a slow background probe keeps retrying so
// recovery does not depend on the user clicking the retry button.
const SETUP_CHECK_BACKGROUND_RETRY_MS = 15_000;

let setupCheckTimer: ReturnType<typeof setTimeout> | null = null;
let setupCheckAborted = false;

function scheduleSetupCheckRetry(delayMs: number, nextAttempt: number) {
  if (setupCheckAborted) return;
  if (setupCheckTimer) clearTimeout(setupCheckTimer);
  setupCheckTimer = setTimeout(() => {
    setupCheckTimer = null;
    attemptSetupCheck(nextAttempt);
  }, delayMs);
}

function onSetupCheckFailure(attempt: number, err: unknown) {
  if (!get(setupCheckFailed)) {
    if (attempt < SETUP_CHECK_MAX_ATTEMPTS) {
      // Still inside the initial backoff sequence: keep the boot spinner up
      // and retry silently.
      const delay = SETUP_CHECK_RETRY_BASE_MS * 2 ** (attempt - 1);
      logger.warn(
        `[layout] setup-status attempt ${attempt} failed, retrying in ${delay}ms:`,
        err
      );
      scheduleSetupCheckRetry(delay, attempt + 1);
      return;
    }
    logger.error(
      `[layout] setup-status check failed after ${SETUP_CHECK_MAX_ATTEMPTS} attempts:`,
      err
    );
    checkingSetup.set(false);
    setupCheckFailed.set(true);
  } else {
    logger.warn('[layout] background setup-status probe failed:', err);
  }
  // Failure screen is showing — keep probing on a slow cadence so the app
  // recovers on its own when the API comes back.
  scheduleSetupCheckRetry(SETUP_CHECK_BACKGROUND_RETRY_MS, SETUP_CHECK_MAX_ATTEMPTS);
}

function attemptSetupCheck(attempt: number) {
  if (setupCheckAborted) return;
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    onSetupCheckFailure(attempt, new Error('setup-status request timed out'));
  }, SETUP_CHECK_TIMEOUT_MS);

  api.config
    .setupStatus()
    .then((res) => {
      if (timedOut) return;
      clearTimeout(timer);
      needsSetup.set(res.needs_setup);
      checkingSetup.set(false);
      setupCheckFailed.set(false);
    })
    .catch((err) => {
      if (timedOut) return;
      clearTimeout(timer);
      onSetupCheckFailure(attempt, err);
    });
}

/** Re-runs the full setup-status check (used by the failure screen's retry). */
export function checkSetupStatus() {
  if (setupCheckTimer) {
    clearTimeout(setupCheckTimer);
    setupCheckTimer = null;
  }
  setupCheckAborted = false;
  checkingSetup.set(true);
  setupCheckFailed.set(false);
  attemptSetupCheck(1);
}

/**
 * Kicks off the initial setup-status check and returns a cleanup that stops
 * the retry chain (scheduled timers + any retry a late in-flight response
 * would trigger, #1488).
 */
export function initSetupCheck(): () => void {
  checkSetupStatus();
  return () => {
    setupCheckAborted = true;
    if (setupCheckTimer) {
      clearTimeout(setupCheckTimer);
      setupCheckTimer = null;
    }
  };
}
