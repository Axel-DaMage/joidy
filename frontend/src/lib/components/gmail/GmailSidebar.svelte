<script lang="ts" module>
  /** Pseudo-label for "All mail" — maps to no label_ids filter upstream. */
  export const ALL_MAIL_ID = 'ALL';
</script>

<script lang="ts">
  /**
   * Left mailbox rail (#2090) — replaces the old chip rows: connected
   * mailboxes (#1659) on top, then system labels + user labels (when the
   * backend /labels endpoint is available) with unread counters.
   */
  import type { EmailAccount, GmailLabel } from '$lib/api';
  import { t } from 'svelte-i18n';
  import {
    Inbox,
    Star,
    Send,
    FileText,
    TriangleAlert,
    Trash2,
    Mail,
    Tag,
  } from '$lib/icons';

  interface SystemLabel {
    id: string;
    key: string;
    icon: typeof Inbox;
  }

  const SYSTEM_LABELS: SystemLabel[] = [
    { id: 'INBOX', key: 'inbox', icon: Inbox },
    { id: 'STARRED', key: 'starred', icon: Star },
    { id: 'SENT', key: 'sent', icon: Send },
    { id: 'DRAFT', key: 'drafts', icon: FileText },
    { id: 'SPAM', key: 'spam', icon: TriangleAlert },
    { id: 'TRASH', key: 'trash', icon: Trash2 },
    { id: ALL_MAIL_ID, key: 'allMail', icon: Mail },
  ];

  interface Props {
    accounts: EmailAccount[];
    selectedAccountId: number | null;
    /** Unread counters keyed by label id (backend /labels; empty = unknown). */
    unreadByLabel: Record<string, number>;
    /** User-defined labels from the backend labels endpoint (may be empty). */
    userLabels: GmailLabel[];
    activeLabel: string;
    connecting: boolean;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onPickAccount: (accountId: number) => void;
    onAddAccount: () => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onPickLabel: (labelId: string) => void;
  }

  const {
    accounts,
    selectedAccountId,
    unreadByLabel,
    userLabels,
    activeLabel,
    connecting,
    onPickAccount,
    onAddAccount,
    onPickLabel,
  }: Props = $props();

  function accountLabel(account: EmailAccount): string {
    if (account.email_address && account.email_address !== '__pending__') {
      return account.display_name || account.email_address;
    }
    return account.display_name || $t('gmail.accounts.pending');
  }

  function unreadFor(id: string): number {
    return unreadByLabel[id] ?? 0;
  }
</script>

<nav class="gmail-rail" aria-label={$t('gmail.rail.mailboxes')}>
  {#if accounts.length > 0}
    <section class="rail-section" aria-label={$t('gmail.rail.mailboxes')}>
      <h3 class="rail-head">{$t('gmail.rail.mailboxes')}</h3>
      <ul>
        {#each accounts as account (account.id)}
          <li>
            <button
              class="rail-item account"
              class:active={selectedAccountId === account.id}
              onclick={() => onPickAccount(account.id)}
              title={accountLabel(account)}
            >
              <span class="account-name">{accountLabel(account)}</span>
              {#if account.is_active === false}
                <span class="account-flag caption">{$t('gmail.accounts.inactive')}</span>
              {/if}
            </button>
          </li>
        {/each}
        <li>
          <button class="rail-item add-account" onclick={onAddAccount} disabled={connecting}>
            + {$t('gmail.accounts.add')}
          </button>
        </li>
      </ul>
    </section>
  {/if}

  <section class="rail-section" aria-label={$t('gmail.rail.labels')}>
    <h3 class="rail-head">{$t('gmail.rail.labels')}</h3>
    <ul>
      {#each SYSTEM_LABELS as label (label.id)}
        <li>
          <button
            class="rail-item"
            class:active={activeLabel === label.id}
            onclick={() => onPickLabel(label.id)}
          >
            <label.icon size={15} />
            <span class="rail-name">{$t(`gmail.labels.${label.key}`)}</span>
            {#if unreadFor(label.id) > 0}
              <span class="rail-count">{unreadFor(label.id)}</span>
            {/if}
          </button>
        </li>
      {/each}

      {#if userLabels.length > 0}
        <li class="rail-sep" aria-hidden="true"></li>
        {#each userLabels as label (label.id)}
          <li>
            <button
              class="rail-item"
              class:active={activeLabel === label.id}
              onclick={() => onPickLabel(label.id ?? '')}
              title={label.name ?? ''}
            >
              <Tag size={15} />
              <span class="rail-name">{label.name || label.id}</span>
              {#if (label.messages_unread ?? 0) > 0}
                <span class="rail-count">{label.messages_unread}</span>
              {/if}
            </button>
          </li>
        {/each}
      {/if}
    </ul>
  </section>
</nav>

<style>
  .gmail-rail {
    display: flex;
    flex-direction: column;
    gap: var(--s4);
    height: 100%;
    min-height: 0;
    overflow-y: auto;
    overflow-x: hidden;
    padding-right: var(--s2);
  }

  .rail-section ul {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 1px;
  }

  .rail-head {
    margin: 0;
    padding: 0 var(--s2) var(--s1);
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--text-muted);
    font-family: var(--font-mono, monospace);
  }

  .rail-item {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    padding: 6px var(--s2);
    background: transparent;
    border: none;
    border-radius: var(--r);
    color: var(--text-secondary);
    font-size: 12.5px;
    cursor: pointer;
    text-align: left;
    transition:
      background var(--t-fast),
      color var(--t-fast);
  }

  .rail-item:hover:not(:disabled) {
    background: color-mix(in srgb, var(--text-primary) 6%, transparent);
    color: var(--text-primary);
  }

  .rail-item:disabled {
    opacity: 0.5;
    cursor: default;
  }

  .rail-item.active {
    background: color-mix(in srgb, var(--accent) 12%, transparent);
    color: var(--text-primary);
    font-weight: 600;
  }

  .rail-item :global(svg) {
    flex-shrink: 0;
  }

  .rail-name,
  .account-name {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .rail-count {
    flex-shrink: 0;
    font-size: 10.5px;
    font-weight: 700;
    color: var(--text-muted);
    font-variant-numeric: tabular-nums;
  }

  .rail-item.active .rail-count {
    color: var(--accent);
  }

  .rail-sep {
    height: 1px;
    background: var(--border);
    margin: var(--s1) var(--s2);
  }

  .account-flag {
    flex-shrink: 0;
    color: var(--text-muted);
    font-size: 10px;
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }

  .add-account {
    border: 1px dashed var(--border);
    margin-top: 2px;
    justify-content: center;
    color: var(--text-muted);
  }
</style>
