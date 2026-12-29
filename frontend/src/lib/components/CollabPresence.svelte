<!-- SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->

<script lang="ts">
  import { t } from 'svelte-i18n';
  import { getUserInitials, type CollabStatus, type CollabUser } from '$lib/utils/collab';

  interface Props {
    collaborators: CollabUser[];
    status: CollabStatus;
  }

  const { collaborators = [], status = 'disabled' }: Props = $props();

  const visibleCollaborators = $derived(collaborators.slice(0, 4));
  const overflowCount = $derived(Math.max(0, collaborators.length - visibleCollaborators.length));

  const editingLabel = $derived.by(() => {
    if (collaborators.length === 0) return '';
    if (collaborators.length === 1) {
      return $t('collabPresence.editingOne', { values: { name: collaborators[0].name } });
    }
    if (collaborators.length === 2) {
      return $t('collabPresence.editingTwo', {
        values: { name1: collaborators[0].name, name2: collaborators[1].name },
      });
    }
    return $t('collabPresence.editingMany', {
      values: { name: collaborators[0].name, count: collaborators.length - 1 },
    });
  });

  const statusTitle = $derived(
    status === 'live'
      ? $t('collabPresence.statusLive')
      : status === 'connecting'
        ? $t('collabPresence.statusConnecting')
        : status === 'offline'
          ? $t('collabPresence.statusOffline')
          : ''
  );
</script>

{#if status !== 'disabled'}
  <div class="collab-presence" data-testid="collab-presence" data-status={status}>
    <span
      class={[
        'status-dot',
        {
          live: status === 'live',
          connecting: status === 'connecting',
          offline: status === 'offline',
        },
      ]}
      data-testid="collab-status"
      data-status={status}
      title={statusTitle}
      aria-label={statusTitle}
    ></span>

    {#if collaborators.length > 0}
      <div
        class="avatar-stack"
        data-testid="collab-avatars"
        aria-label={$t('collabPresence.onlineCollaborators')}
      >
        {#each visibleCollaborators as user (user.clientId ?? user.id)}
          <span
            class="avatar"
            style:background-color={user.color}
            title={user.role
              ? $t('collabPresence.roleTitle', { values: { name: user.name, role: user.role } })
              : user.name}
          >
            {getUserInitials(user.name)}
          </span>
        {/each}
        {#if overflowCount > 0}
          <span
            class="avatar overflow"
            title={$t('collabPresence.moreOnline', { values: { count: overflowCount } })}
          >
            +{overflowCount}
          </span>
        {/if}
      </div>
      <span class="editing-indicator" data-testid="collab-editing-indicator">{editingLabel}</span>
    {/if}
  </div>
{/if}

<style>
  .collab-presence {
    display: inline-flex;
    align-items: center;
    gap: var(--s2);
    padding: var(--s1) var(--s2);
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r-full);
    flex-shrink: 0;
  }

  .status-dot {
    width: var(--s2);
    height: var(--s2);
    border-radius: var(--r-full);
    background: var(--text-muted);
    flex-shrink: 0;
    transition:
      background-color var(--t-normal),
      opacity var(--t-normal);
  }

  .status-dot.live {
    background: var(--success);
  }

  .status-dot.connecting {
    background: var(--warning);
  }

  .status-dot.offline {
    background: var(--text-muted);
    opacity: 0.6;
  }

  .avatar-stack {
    display: inline-flex;
    align-items: center;
  }

  .avatar {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: var(--s5);
    height: var(--s5);
    border-radius: var(--r-full);
    border: 2px solid var(--elevated);
    color: var(--xp-contrast-text, var(--bg));
    font-size: 10px;
    font-weight: 600;
    line-height: 1;
    margin-left: calc(-1 * var(--s1_5));
    user-select: none;
  }

  .avatar:first-child {
    margin-left: 0;
  }

  .avatar.overflow {
    background: var(--surface);
    color: var(--text-secondary);
  }

  .editing-indicator {
    font-size: 12px;
    color: var(--text-muted);
    white-space: nowrap;
  }
</style>
