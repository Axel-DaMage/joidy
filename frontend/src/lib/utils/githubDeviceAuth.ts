/**
 * Shared GitHub Device Flow (#2489).
 *
 * Same flow as SettingsGithub's inline connect: `device/start` issues a user
 * code, the verification URI opens externally, and `device/polling` is
 * polled until authorized/denied/expired (honouring GitHub's `slowdown`
 * back-off). Reconnect prompts (status-bar pill, dashboard banner) share it
 * so each only owns its presentation state.
 */
import { api } from '$lib/api';
import { openExternal } from '$lib/utils/openExternal';
import { getGithubStatus } from '$lib/stores/github';

export type GithubDeviceAuthResult =
  | 'authorized'
  | 'denied'
  | 'expired'
  | 'error'
  | 'cancelled';

export interface GithubDeviceAuthOptions {
  /** Fires once GitHub issues the code — surface it so the user can type it
   * on the verification page that was just opened. */
  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  onCode?: (userCode: string, verificationUri: string) => void;
}

export interface GithubDeviceAuthHandle {
  /** Resolves with the final outcome ('cancelled' when cancel() is called). */
  done: Promise<GithubDeviceAuthResult>;
  /** Stop polling and settle `done` (call on component destroy). */
  cancel: () => void;
}

export function startGithubDeviceAuth(
  opts: GithubDeviceAuthOptions = {}
): GithubDeviceAuthHandle {
  let pollTimer: ReturnType<typeof setTimeout> | null = null;
  let pollToken = '';
  let pollInterval = 5;
  let expiresAt = 0;
  let settled = false;

  // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
  let settle!: (result: GithubDeviceAuthResult) => void;
  const done = new Promise<GithubDeviceAuthResult>((resolve) => {
    settle = (result) => {
      if (settled) return;
      settled = true;
      if (pollTimer) {
        clearTimeout(pollTimer);
        pollTimer = null;
      }
      resolve(result);
    };
  });

  async function poll() {
    if (!pollToken) return settle('cancelled');
    if (Date.now() >= expiresAt) return settle('expired');
    try {
      const result = await api.github.pollDeviceCode(pollToken);
      if (result.status === 'authorized') {
        // Backend already persisted the token — re-seed the shared status
        // cache so callers can emit joidy:github-connected and every
        // consumer observes the fresh state (#1545 contract).
        await getGithubStatus(true).catch(() => undefined);
        return settle('authorized');
      }
      if (result.status === 'denied') return settle('denied');
      if (result.status === 'expired') return settle('expired');
      if (result.status === 'slowdown') pollInterval += 5;
      pollTimer = setTimeout(() => void poll(), pollInterval * 1000);
    } catch {
      settle('error');
    }
  }

  void (async () => {
    try {
      const data = await api.github.startDeviceAuth();
      // A cancel() that landed while device/start was in flight must not
      // still surface the code, open a tab, or keep polling (#2504).
      if (settled) return;
      pollToken = data.poll_token;
      pollInterval = data.interval || 5;
      expiresAt = Date.now() + (data.expires_in || 900) * 1000;
      // Surface the code first: a blocked/failed window.open must not keep
      // the caller from rendering it — the connect dialog's "Open GitHub"
      // button is the graceful fallback for popup-blocked browsers (#2504).
      opts.onCode?.(data.user_code, data.verification_uri);
      if (data.verification_uri) {
        try {
          await openExternal(data.verification_uri);
        } catch {
          /* popup blocked or opener failed — the caller's UI links the URI */
        }
      }
      void poll();
    } catch {
      settle('error');
    }
  })();

  return {
    done,
    cancel: () => settle('cancelled'),
  };
}
