<script lang="ts">
  /**
   * GitHub device-flow connect dialog (#2504).
   *
   * Wraps the shared `startGithubDeviceAuth` flow in a dedicated modal: the
   * user code renders large with one-click copy, the verification URI is a
   * primary "Open GitHub" button (the auto-open during `device/start` can be
   * popup-blocked — the button/link is the graceful fallback), and the poll
   * status is reported live. On `authorized` the dialog shows a success
   * state, auto-closes after ~1s and reports through `onResult` so the
   * caller can flip the Connected badge immediately.
   *
   * Presentation only — token persistence, polling back-off and the shared
   * status-cache refresh live in `lib/utils/githubDeviceAuth.ts` /
   * `lib/stores/github.ts`.
   */
  import { onDestroy } from 'svelte';
  import { t } from 'svelte-i18n';
  import { Check, CircleCheck, Copy, ExternalLink } from '$lib/icons';
  import ModalDialog from './ModalDialog.svelte';
  import { openExternal } from '$lib/utils/openExternal';
  import { copyToClipboard } from '$lib/utils/clipboard';
  import {
    startGithubDeviceAuth,
    type GithubDeviceAuthHandle,
    type GithubDeviceAuthResult,
  } from '$lib/utils/githubDeviceAuth';

  interface Props {
    open: boolean;
    onClose: () => void;
    /** Mirrors the flow's onCode so the caller can keep its inline code
     * display in sync as the degraded fallback for popup-blocked browsers. */
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onCode?: (userCode: string, verificationUri: string) => void;
    /** Terminal result — 'authorized' fires the moment polling succeeds so
     * the Connected badge flips while the success state still shows. */
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onResult?: (result: GithubDeviceAuthResult) => void;
  }

  const { open, onClose, onCode, onResult }: Props = $props();

  type Phase = 'starting' | 'waiting' | 'authorized' | 'denied' | 'expired' | 'error';

  const AUTOCLOSE_MS = 1000;
  const COPIED_MS = 1600;

  let phase = $state<Phase>('starting');
  let userCode = $state('');
  let verificationUri = $state('');
  let copied = $state(false);

  let handle: GithubDeviceAuthHandle | null = null;
  let closeTimer: ReturnType<typeof setTimeout> | null = null;
  let copyTimer: ReturnType<typeof setTimeout> | null = null;
  let wasOpen = false;

  // `open` is the only reactive read — state writes inside start() can't
  // retrigger the effect, and async .then callbacks aren't tracked.
  $effect(() => {
    if (open === wasOpen) return;
    wasOpen = open;
    if (open) start();
    else teardown();
  });

  onDestroy(teardown);

  function start() {
    teardown();
    phase = 'starting';
    userCode = '';
    verificationUri = '';
    copied = false;
    const h = startGithubDeviceAuth({
      onCode: (code, uri) => {
        userCode = code;
        verificationUri = uri;
        phase = 'waiting';
        onCode?.(code, uri);
      },
    });
    handle = h;
    void h.done.then((result) => {
      // A cancelled/superseded flow (retry() or teardown() replaced `handle`)
      // must not clobber the current one.
      if (handle !== h) return;
      handle = null;
      if (result === 'authorized') {
        phase = 'authorized';
        onResult?.(result);
        closeTimer = setTimeout(finishClose, AUTOCLOSE_MS);
      } else if (result !== 'cancelled') {
        // denied / expired / error stay open — the user picks Close or Retry.
        phase = result;
        onResult?.(result);
      }
      // 'cancelled' only ever comes from teardown(), which already drove the
      // close — nothing left to report.
    });
  }

  function teardown() {
    if (closeTimer) {
      clearTimeout(closeTimer);
      closeTimer = null;
    }
    if (copyTimer) {
      clearTimeout(copyTimer);
      copyTimer = null;
    }
    handle?.cancel();
    handle = null;
  }

  function finishClose() {
    teardown();
    onClose();
  }

  function retry() {
    start();
  }

  async function copyCode() {
    if (!userCode) return;
    const ok = await copyToClipboard(userCode);
    copied = ok;
    if (ok) {
      copyTimer = setTimeout(() => {
        copied = false;
        copyTimer = null;
      }, COPIED_MS);
    }
  }
</script>

<ModalDialog {open} title={$t('settings.github.connectTitle')} size="sm" onClose={finishClose}>
  <div class="ghd-body">
    {#if phase === 'authorized'}
      <div class="ghd-success" role="status">
        <CircleCheck size={32} color="var(--success)" />
        <p class="ghd-success-text">{$t('settings.github.connected')}</p>
      </div>
    {:else}
      <p class="ghd-hint">{$t('settings.github.enterCode')}</p>
      <div class="ghd-code-row">
        {#if userCode}
          <code class="ghd-code mono">{userCode}</code>
          <button
            type="button"
            class={['ghd-copy', { done: copied }]}
            onclick={copyCode}
            aria-label={$t('settings.github.copyCode')}
          >
            {#if copied}
              <Check size={14} />
              <span>{$t('settings.github.copied')}</span>
            {:else}
              <Copy size={14} />
              <span>{$t('settings.github.copyCode')}</span>
            {/if}
          </button>
        {:else}
          <span class="ghd-code-loading">{$t('settings.github.connecting')}</span>
        {/if}
      </div>
      {#if verificationUri}
        <a
          class="ghd-uri mono"
          href={verificationUri}
          target="_blank"
          rel="noopener noreferrer external">{verificationUri}</a
        >
      {/if}
      <p class="ghd-status" role="status">
        {#if phase === 'waiting'}
          {$t('settings.github.waitingAuth')}
        {:else if phase === 'denied'}
          <span class="ghd-err">{$t('settings.github.accessDenied')}</span>
        {:else if phase === 'expired'}
          <span class="ghd-err">{$t('settings.github.codeExpired')}</span>
        {:else if phase === 'error'}
          <span class="ghd-err">{$t('settings.github.authVerifyError')}</span>
        {:else}
          {$t('settings.github.connecting')}
        {/if}
      </p>
    {/if}
  </div>
  {#snippet footer()}
    {#if phase === 'authorized'}
      <!-- success state auto-closes — no actions -->
    {:else if phase === 'denied' || phase === 'expired' || phase === 'error'}
      <button type="button" class="intg-btn ghost" onclick={finishClose}>
        {$t('common.close')}
      </button>
      <button type="button" class="intg-btn" onclick={retry}>
        {$t('common.retry')}
      </button>
    {:else}
      <button type="button" class="intg-btn ghost" onclick={finishClose}>
        {$t('common.cancel')}
      </button>
      <button
        type="button"
        class="intg-btn"
        onclick={() => void openExternal(verificationUri)}
        disabled={!verificationUri}
      >
        <ExternalLink size={13} />
        <span>{$t('settings.github.openGithub')}</span>
      </button>
    {/if}
  {/snippet}
</ModalDialog>

<style>
  .ghd-body {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 12px;
    text-align: center;
  }

  .ghd-hint {
    margin: 0;
    font-size: 12px;
    color: var(--text-muted);
    line-height: 1.6;
  }

  .ghd-code-row {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 10px;
    flex-wrap: wrap;
  }

  .ghd-code {
    font-size: 24px;
    font-weight: 700;
    letter-spacing: 0.12em;
    color: var(--accent);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 8px 16px;
    user-select: all;
  }

  .ghd-code-loading {
    font-size: 13px;
    color: var(--text-muted);
  }

  .ghd-copy {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 8px 12px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-secondary);
    font-size: 12px;
    font-family: var(--font-mono);
    cursor: pointer;
    transition:
      border-color var(--t-fast),
      color var(--t-fast);
  }

  .ghd-copy:hover {
    border-color: var(--text-muted);
    color: var(--text-primary);
  }

  .ghd-copy.done {
    color: var(--success);
    border-color: color-mix(in srgb, var(--success) 50%, var(--border));
  }

  .ghd-uri {
    font-size: 11px;
    color: var(--text-muted);
    word-break: break-all;
  }

  .ghd-uri:hover {
    color: var(--accent);
  }

  .ghd-status {
    margin: 0;
    min-height: 16px;
    font-size: 12px;
    color: var(--text-muted);
  }

  .ghd-err {
    color: var(--error);
  }

  .ghd-success {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 10px;
    padding: 12px 0;
  }

  .ghd-success-text {
    margin: 0;
    font-size: 14px;
    font-weight: 600;
    color: var(--success);
  }
</style>
