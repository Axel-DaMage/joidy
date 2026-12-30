/**
 * Shared GitHub connection status (#1545).
 *
 * `GET /integrations/github/status` is probed by the always-mounted status
 * bar pill and again by the dashboard widget on every load — not always
 * concurrently, so the api.ts in-flight GET dedup can't merge them. This
 * funnels all consumers through a single in-flight/short-TTL-cached request.
 * Requests run silent: each caller already maps failures to its own UI
 * state, and a degraded integration must not toast on every dashboard load.
 *
 * Re-auth (#766/#2489): a token minted before the read:org scope makes the
 * backend answer 428 + `reauth_required` on every GitHub call — including
 * this status probe. The 428 is mapped here into a resolved
 * `{ connected: false, reauthRequired: true }` state (consumers treat it as
 * "not connected") and raises `githubReauthNeeded` so the status-bar pill
 * and the dashboard banner can offer the OAuth reconnect flow instead of
 * each poll logging the same error.
 */
import { writable } from 'svelte/store';
import { browser } from '$app/env';
import { api } from '$lib/api';
import { SESSION_RESET_EVENT } from './session';

export interface GithubStatus {
  connected: boolean;
  username: string | null;
  /** The stored token predates the read:org scope — re-run GitHub OAuth. */
  reauthRequired?: boolean;
}

const STATUS_TTL_MS = 60_000;

let cached: { data: GithubStatus; ts: number } | null = null;
let inflight: Promise<GithubStatus> | null = null;
// Monotonic request generation: a response may only write `cached` / the
// reauth flag when no newer request was started after it. This is what lets
// `force` bypass a stale in-flight request without a late-resolving
// pre-change response overwriting the fresh state (#2504).
let requestSeq = 0;

// ── Re-auth prompt (#2489) ──────────────────────────────────────────────────
// Mirrors googleSession's reconnect flag: dismissal is sticky until the next
// successful connect — a fresh 428 is a new event and re-arms the prompt.
const REAUTH_DISMISSED_KEY = 'joidy-github-reauth-dismissed';

export const githubReauthNeeded = writable(false);

function reauthDismissed(): boolean {
  try {
    return localStorage.getItem(REAUTH_DISMISSED_KEY) === '1';
  } catch {
    return false;
  }
}

/** User dismissed the reconnect prompt — stays hidden until a successful
 * reconnect clears the dismissal (a later expiry prompts again). */
export function dismissGithubReauth(): void {
  try {
    localStorage.setItem(REAUTH_DISMISSED_KEY, '1');
  } catch {
    /* storage unavailable — hide for the session anyway */
  }
  githubReauthNeeded.set(false);
}

/** A 428 surfaced outside the status poll (issues/pulls/repos/orgs) — raise
 * the shared reconnect prompt the same way the status path does. */
export function reportGithubReauth(): void {
  githubReauthNeeded.set(!reauthDismissed());
}

/** api.ts flags 428 responses with `err.reauthRequired`; the raw body still
 * embeds `reauth_required`/`read:org` for callers that bypassed the flag. */
export function isGithubReauthError(err: unknown): boolean {
  if (!err || typeof err !== 'object') return false;
  if ((err as { reauthRequired?: boolean }).reauthRequired) return true;
  if ((err as { status?: number }).status === 428) return true;
  const msg = err instanceof Error ? err.message : String(err);
  return msg.includes('reauth_required') || msg.includes('read:org');
}

function updateReauthFlag(status: GithubStatus): void {
  if (status.connected) {
    // A live token ends the re-auth cycle — clear the dismissal so the next
    // expiry prompts again (googleSession semantics).
    try {
      localStorage.removeItem(REAUTH_DISMISSED_KEY);
    } catch {
      /* storage unavailable */
    }
    githubReauthNeeded.set(false);
  } else if (status.reauthRequired) {
    reportGithubReauth();
  } else {
    githubReauthNeeded.set(false);
  }
}

// The status is user-scoped — drop it on session reset like every other
// user-data cache (#1305 pattern), so a re-login can't inherit it stale.
// The dismissal is per-install though: a new session must not stay silenced.
if (browser) {
  window.addEventListener(SESSION_RESET_EVENT, () => {
    cached = null;
    try {
      localStorage.removeItem(REAUTH_DISMISSED_KEY);
    } catch {
      /* storage unavailable */
    }
    githubReauthNeeded.set(false);
  });
}

/** Fetch the GitHub connection status, sharing one in-flight request and a
 * 60s result cache across consumers. `force` bypasses the cache — required
 * for flows that must observe a just-changed state (connect/disconnect in
 * the Settings panel). `force` also refuses to join a request already in
 * flight: that request started before the change and can resolve with the
 * pre-change snapshot — e.g. the always-mounted status-bar poll firing just
 * before the OAuth exchange completes (#2504).
 *
 * A 428 re-auth response resolves to `{ connected:false, reauthRequired:
 * true }` rather than rejecting (#2489): it is a known state with dedicated
 * UI, not an error each poll should re-handle. Other failures still reject. */
export function getGithubStatus(force = false): Promise<GithubStatus> {
  if (!force && cached && Date.now() - cached.ts < STATUS_TTL_MS) {
    return Promise.resolve(cached.data);
  }
  if (!force && inflight) {
    return inflight;
  }
  const seq = ++requestSeq;
  const req = api.github
    .status({ silent: true })
    .then((status) => {
      if (seq === requestSeq) {
        cached = { data: status, ts: Date.now() };
        updateReauthFlag(status);
      }
      return status;
    })
    .catch((e) => {
      if (!isGithubReauthError(e)) throw e;
      const status: GithubStatus = {
        connected: false,
        username: null,
        reauthRequired: true,
      };
      if (seq === requestSeq) {
        cached = { data: status, ts: Date.now() };
        updateReauthFlag(status);
      }
      return status;
    })
    .finally(() => {
      if (inflight === req) inflight = null;
    });
  inflight = req;
  return req;
}
