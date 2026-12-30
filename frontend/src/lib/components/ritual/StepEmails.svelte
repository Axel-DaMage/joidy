<script lang="ts">
  /**
   * `emails` step (#2513) — morning mail triage pointer on the admin route.
   * Shows the unread inbox count (when the Gmail labels endpoint reported
   * one) and deep-links to `/gmail`.
   *
   * The step only renders when the takeover's probe found a connected Gmail
   * account — `isApplicable` auto-skips it otherwise (pipeline.ts). A probe
   * that fails to produce a count degrades to the generic "check your
   * inbox" line; the deep-link always works. Orientation only —
   * `canContinue` is always true. Like the daily-note deep-link, "open"
   * finishes the route first (the takeover is a hard lock, #1809).
   */
  import { t } from 'svelte-i18n';
  import { Mail, MailOpen, ExternalLink } from '$lib/icons';

  const {
    unread,
    account,
    onOpen,
  }: {
    /** Unread inbox count, or null when the probe couldn't produce one. */
    unread: number | null;
    /** Connected mailbox address (first active account), when known. */
    account: string | null;
    /** "Abrir Gmail" — finishes the route, then lands on /gmail. */
    onOpen: () => void;
  } = $props();

  let opening = $state(false);

  async function open(): Promise<void> {
    if (opening) return;
    opening = true;
    try {
      await onOpen();
    } finally {
      opening = false;
    }
  }
</script>

<div class="step-card">
  <header class="step-card-head">
    <span class="label">{$t('ritual.steps.emails.label')}</span>
  </header>
  <h2 class="step-title">{$t('ritual.steps.emails.title')}</h2>
  <p class="step-hint">{$t('ritual.steps.emails.hint')}</p>

  <div class="mail-status" role="status">
    {#if unread !== null && unread > 0}
      <Mail size={14} color="var(--xp)" />
      <span class="mail-badge label">
        {$t('ritual.steps.emails.unread', { values: { count: unread } })}
      </span>
    {:else if unread === 0}
      <MailOpen size={14} color="var(--text-muted)" />
      <span class="mail-status-text">{$t('ritual.steps.emails.noUnread')}</span>
    {:else}
      <Mail size={14} color="var(--text-muted)" />
      <span class="mail-status-text">{$t('ritual.steps.emails.unknown')}</span>
    {/if}
  </div>

  {#if account}
    <span class="caption mail-account">{account}</span>
  {/if}

  <button
    type="button"
    class="btn mail-open-btn"
    disabled={opening}
    onclick={() => void open()}
  >
    <ExternalLink size={14} />
    {$t('ritual.steps.emails.open')}
  </button>
</div>

<style>
  /* Flat on the takeover stage — no inner boxed surface (#2086 round 2). */
  .step-card {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s3);
    width: min(560px, 100%);
    padding: var(--s2) 0;
    text-align: center;
  }

  .step-card-head {
    display: flex;
    align-items: center;
    gap: var(--s2);
  }

  .step-title {
    margin: 0;
    font-size: 22px;
    font-weight: 700;
  }

  .step-hint {
    margin: 0;
    font-size: 13px;
    color: var(--text-secondary);
    max-width: 60ch;
    line-height: 1.55;
  }

  .mail-status {
    display: flex;
    align-items: center;
    gap: var(--s1_5);
    font-size: 13px;
    color: var(--text-secondary);
  }

  .mail-status-text {
    min-width: 0;
  }

  .mail-badge {
    display: inline-flex;
    align-items: center;
    padding: var(--s0_5) var(--s2);
    border: 1px solid var(--border);
    border-radius: var(--r-full);
    color: var(--xp);
  }

  .mail-account {
    color: var(--text-muted);
  }

  .mail-open-btn {
    display: inline-flex;
    align-items: center;
    gap: var(--s1);
    min-height: 40px;
  }
</style>
