<!-- SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->

<script lang="ts">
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
    if (collaborators.length === 1) return `${collaborators[0].name} is editing…`;
    if (collaborators.length === 2) {
      return `${collaborators[0].name} and ${collaborators[1].name} are editing…`;
    }
    return `${collaborators[0].name} +${collaborators.length - 1} editing…`;
  });

  const statusTitle = $derived(
    status === 'live'
      ? 'Real-time collaboration connected'
      : status === 'connecting'
        ? 'Connecting to collaboration server…'
        : status === 'offline'
          ? 'Collaboration offline — local editing active'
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
      <div class="avatar-stack" data-testid="collab-avatars" aria-label="Online collaborators">
        {#each visibleCollaborators as user (user.clientId ?? user.id)}
          <span
            class="avatar"
            style:background-color={user.color}
            title={user.role ? `${user.name} (${user.role})` : user.name}
          >
            {getUserInitials(user.name)}
          </span>
        {/each}
        {#if overflowCount > 0}
          <span class="avatar overflow" title={`${overflowCount} more online`}>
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
    gap: 8px;
    flex-shrink: 0;
  }

  .status-dot {
    width: 8px;
    height: 8px;
    border-radius: 999px;
    background: var(--text-muted);
    flex-shrink: 0;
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
    width: 24px;
    height: 24px;
    border-radius: 999px;
    border: 2px solid var(--surface);
    color: var(--xp-contrast-text, var(--bg));
    font-size: 10px;
    font-weight: 600;
    line-height: 1;
    margin-left: -6px;
    user-select: none;
  }

  .avatar:first-child {
    margin-left: 0;
  }

  .avatar.overflow {
    background: var(--elevated);
    color: var(--text-primary);
  }

  .editing-indicator {
    font-size: 12px;
    color: var(--text-muted);
    white-space: nowrap;
  }
</style>
