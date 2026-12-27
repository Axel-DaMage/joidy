<script lang="ts">
  import { goto } from '$app/navigation';
  import { t } from 'svelte-i18n';
  import { Bell, BellRing, CheckCheck, Trash2, X } from '$lib/icons';
  import ConfirmDialog from './ConfirmDialog.svelte';
  import DynamicIcon from './DynamicIcon.svelte';
  import {
    notificationHistory,
    unreadNotificationCount,
    markNotificationRead,
    markAllNotificationsRead,
    clearNotificationHistory,
    type NotificationHistoryEntry,
  } from '$lib/stores/notifications';
  import { dialogIn, backdropIn } from '$lib/utils/motion';
  import { locale } from '$lib/stores/locale';
  import { openExternal } from '$lib/utils/openExternal';

  // Same type → icon/color map as Toast so an entry reads identically in the
  // toast and in the history panel.
  const TYPE_CONFIG: Record<string, { icon: string; color: string }> = {
    success: { icon: 'CircleCheckBig', color: 'var(--success, #10b981)' },
    level: { icon: 'TrendingUp', color: 'var(--xp, #c8a96e)' },
    error: { icon: 'TriangleAlert', color: 'var(--error, #ef4444)' },
    info: { icon: 'Info', color: 'var(--accent, #e0e0e0)' },
  };

  let open = $state(false);
  let confirmClearOpen = $state(false);
  let bellBtn = $state<HTMLButtonElement | null>(null);

  const unreadLabel = $derived(
    $unreadNotificationCount > 99 ? '99+' : String($unreadNotificationCount)
  );
  const bellAriaLabel = $derived(
    $unreadNotificationCount > 0
      ? `${$t('notifications.title')} — ${$t('notifications.unread', {
          values: { count: $unreadNotificationCount },
        })}`
      : $t('notifications.title')
  );

  function toggle() {
    open = !open;
  }

  // Non-modal popover (StatusBarGitHub precedent, #1307): Escape closes and
  // returns focus to the bell toggle. Defer to ConfirmDialog when it is open.
  function handleKeydown(e: KeyboardEvent) {
    if (e.key !== 'Escape' || !open || confirmClearOpen) return;
    e.preventDefault();
    open = false;
    bellBtn?.focus();
  }

  function fmtWhen(ts: number): string {
    const diffMs = Date.now() - ts;
    const mins = Math.floor(diffMs / 60000);
    if (mins < 1) return $t('notifications.justNow');
    if (mins < 60) return $t('notifications.minutesAgo', { values: { count: mins } });
    const hours = Math.floor(mins / 60);
    if (hours < 24) return $t('notifications.hoursAgo', { values: { count: hours } });
    const days = Math.floor(hours / 24);
    if (days < 7) return $t('notifications.daysAgo', { values: { count: days } });
    return new Date(ts).toLocaleDateString($locale, { day: 'numeric', month: 'short' });
  }

  // Click marks read; entries with an href then navigate — internal paths go
  // through SvelteKit, absolute http(s) URLs open in a new tab (#1900).
  function openEntry(entry: NotificationHistoryEntry) {
    markNotificationRead(entry.id);
    if (!entry.href) return;
    if (/^https?:\/\//.test(entry.href)) {
      void openExternal(entry.href, 'noopener');
      return;
    }
    open = false;
    // eslint-disable-next-line svelte/no-navigation-without-resolve -- entry.href is a dynamic route string persisted in the history store; resolve() only accepts route literals
    void goto(entry.href);
  }
</script>

<svelte:window onkeydown={handleKeydown} />

<div class="nc">
  <button
    type="button"
    class="btn btn-ghost btn-icon nc-bell"
    class:has-unread={$unreadNotificationCount > 0}
    bind:this={bellBtn}
    onclick={toggle}
    title={bellAriaLabel}
    aria-label={bellAriaLabel}
    aria-haspopup="dialog"
    aria-expanded={open}
    aria-controls="nc-panel"
    style="color: var(--text-muted);"
  >
    {#if $unreadNotificationCount > 0}
      <BellRing size={14} />
    {:else}
      <Bell size={14} />
    {/if}
    {#if $unreadNotificationCount > 0}
      <!-- Corner-float badge — same pattern as .streak-pending-badge. -->
      <span class="nc-badge" aria-hidden="true">{unreadLabel}</span>
    {/if}
  </button>

  {#if open}
    <!-- Transparent click-catcher: any outside pointerdown/click closes the
         panel without activating the control underneath. -->
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <!-- svelte-ignore a11y_click_events_have_key_events -->
    <div class="nc-backdrop" in:backdropIn onclick={() => (open = false)}></div>
    <div
      id="nc-panel"
      class="nc-panel"
      role="dialog"
      aria-label={$t('notifications.title')}
      in:dialogIn={{ duration: 160 }}
    >
      <div class="nc-header">
        <span class="nc-title">{$t('notifications.title')}</span>
        <div class="nc-actions">
          <button
            type="button"
            class="nc-action"
            title={$t('notifications.markAllRead')}
            aria-label={$t('notifications.markAllRead')}
            disabled={$unreadNotificationCount === 0}
            onclick={markAllNotificationsRead}
          >
            <CheckCheck size={13} />
          </button>
          <button
            type="button"
            class="nc-action"
            title={$t('notifications.clearHistory')}
            aria-label={$t('notifications.clearHistory')}
            disabled={$notificationHistory.length === 0}
            onclick={() => (confirmClearOpen = true)}
          >
            <Trash2 size={13} />
          </button>
          <button
            type="button"
            class="nc-action"
            title={$t('common.close')}
            aria-label={$t('common.close')}
            onclick={() => (open = false)}
          >
            <X size={13} />
          </button>
        </div>
      </div>

      {#if $notificationHistory.length === 0}
        <div class="nc-empty">{$t('notifications.empty')}</div>
      {:else}
        <ul class="nc-list">
          {#each $notificationHistory as entry (entry.id)}
            {@const cfg = TYPE_CONFIG[entry.type] ?? TYPE_CONFIG.info}
            <li>
              <button
                type="button"
                class="nc-item"
                class:unread={!entry.read}
                onclick={() => openEntry(entry)}
              >
                <DynamicIcon name={cfg.icon} size={14} color={cfg.color} />
                <span class="nc-item-body">
                  <span class="nc-item-msg">{entry.message}</span>
                  <span class="nc-item-time">{fmtWhen(entry.createdAt)}</span>
                </span>
                {#if !entry.read}
                  <span class="nc-unread-dot" aria-hidden="true"></span>
                {/if}
              </button>
            </li>
          {/each}
        </ul>
      {/if}
    </div>
  {/if}
</div>

<ConfirmDialog
  open={confirmClearOpen}
  title={$t('notifications.clearHistoryConfirmTitle')}
  message={$t('notifications.clearHistoryConfirmMessage', {
    values: { count: $notificationHistory.length },
  })}
  confirmLabel={$t('notifications.clearHistory')}
  danger
  portal
  onConfirm={clearNotificationHistory}
  onClose={() => (confirmClearOpen = false)}
/>

<style>
  .nc {
    position: relative;
    display: flex;
    align-items: center;
  }
  .nc-bell {
    position: relative;
  }
  .nc-bell.has-unread {
    color: var(--text-primary) !important;
  }
  .nc-badge {
    position: absolute;
    top: -6px;
    right: -6px;
    min-width: 13px;
    height: 13px;
    padding: 0 3px;
    box-sizing: border-box;
    border-radius: 999px;
    background: var(--accent-contrast, var(--warning, #f59e0b));
    color: var(--bg);
    border: 1px solid var(--bg);
    font-size: 8px;
    font-weight: 700;
    line-height: 11px;
    text-align: center;
    pointer-events: none;
  }

  .nc-backdrop {
    position: fixed;
    inset: 0;
    z-index: calc(var(--z-dropdown) - 1);
  }
  .nc-panel {
    position: absolute;
    top: calc(100% + 6px);
    right: 0;
    width: 340px;
    max-width: calc(100vw - 16px);
    max-height: 420px;
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
    z-index: var(--z-dropdown);
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }
  .nc-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 8px 12px;
    border-bottom: 1px solid var(--border);
    font-size: 11px;
    font-family: var(--font-mono);
    color: var(--text-secondary);
    flex-shrink: 0;
  }
  .nc-actions {
    display: flex;
    align-items: center;
    gap: 2px;
  }
  .nc-action {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    padding: 4px;
    background: transparent;
    border: none;
    border-radius: var(--r);
    color: var(--text-muted);
    cursor: pointer;
  }
  .nc-action:hover:not(:disabled) {
    color: var(--text-primary);
    background: var(--surface-hover);
  }
  .nc-action:disabled {
    opacity: 0.35;
    cursor: default;
  }
  .nc-list {
    list-style: none;
    margin: 0;
    padding: 4px;
    overflow-y: auto;
    flex: 1;
  }
  .nc-item {
    display: flex;
    align-items: flex-start;
    gap: 8px;
    width: 100%;
    padding: 6px 8px;
    border: none;
    border-radius: var(--r);
    background: transparent;
    color: var(--text-primary);
    text-align: left;
    cursor: pointer;
    transition: background var(--t-fast, 0.12s);
  }
  .nc-item:hover {
    background: var(--surface-hover);
  }
  .nc-item.unread {
    background: color-mix(in srgb, var(--accent, #e0e0e0) 8%, transparent);
  }
  .nc-item.unread:hover {
    background: color-mix(in srgb, var(--accent, #e0e0e0) 14%, transparent);
  }
  .nc-item :global(svg) {
    flex-shrink: 0;
    margin-top: 1px;
  }
  .nc-item-body {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .nc-item-msg {
    font-size: 11px;
    line-height: 1.4;
    overflow-wrap: anywhere;
  }
  .nc-item-time {
    font-size: 9px;
    font-family: var(--font-mono);
    color: var(--text-muted);
  }
  .nc-unread-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--accent-contrast, var(--xp));
    flex-shrink: 0;
    margin-top: 4px;
  }
  .nc-empty {
    padding: 16px 12px;
    text-align: center;
    font-size: 11px;
    color: var(--text-muted);
  }
</style>
