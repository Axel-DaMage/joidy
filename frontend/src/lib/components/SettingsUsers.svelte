<script lang="ts">
  import { onMount } from 'svelte';
  import { SvelteSet } from 'svelte/reactivity';
  import {
    Ban,
    CircleCheck,
    LoaderCircle,
    Plus,
    Shield,
    Trash2,
    TriangleAlert,
    UserRound,
  } from '$lib/icons';
  import { api, type ApiRequestError, type UserProfileDto, type UserRole } from '$lib/api';
  import { session } from '$lib/stores/session';
  import { showNotification } from '$lib/stores/notifications';
  import ConfirmDialog from './ConfirmDialog.svelte';
  import { logger } from '$lib/utils/logger';
  import { t } from 'svelte-i18n';

  // Admin gate (#2589): SettingsPanel already hides the nav entry, this is the
  // second line of defense — and the API enforces require_admin regardless.
  const isAdmin = $derived($session?.role === 'admin');

  const ROLES: UserRole[] = ['admin', 'editor', 'viewer'];

  interface UserRow {
    id: number;
    username: string;
    role: string;
    isActive: boolean;
    mustSetPassword: boolean;
    isSelf: boolean;
  }

  let users = $state<UserRow[]>([]);
  let loading = $state(true);
  let apiDown = $state(false);
  const busyIds = new SvelteSet<number>();
  let newUsername = $state('');
  let newRole = $state<UserRole>('viewer');
  let creating = $state(false);
  let pendingDelete = $state<UserRow | null>(null);

  function toRow(u: UserProfileDto): UserRow {
    return {
      id: u.id,
      username: u.username,
      role: u.role ?? 'viewer',
      // `active` tolerated while the flag name settles on the API side.
      isActive: u.is_active ?? u.active ?? true,
      mustSetPassword: u.must_set_password ?? false,
      isSelf: u.id === Number($session?.id) || u.username === $session?.username,
    };
  }

  function setBusy(id: number, on: boolean) {
    if (on) busyIds.add(id);
    else busyIds.delete(id);
  }

  async function loadUsers() {
    loading = true;
    try {
      // silent: a 404 just means the users API hasn't landed yet (#2587).
      const res = await api.users.list({ silent: true });
      const list = Array.isArray(res) ? res : (res?.users ?? []);
      users = list.map(toRow);
    } catch (e) {
      const status = (e as ApiRequestError)?.status;
      if (status === 404) {
        apiDown = true;
      } else {
        logger.warn('Failed to load /users:', e);
      }
    } finally {
      loading = false;
    }
  }

  async function createUser() {
    const username = newUsername.trim();
    if (!username || creating) return;
    creating = true;
    try {
      const created = await api.users.create({ username, role: newRole });
      users = [...users, toRow(created)];
      newUsername = '';
      showNotification($t('settings.users.created', { values: { name: created.username } }), 'success');
    } catch {
      /* api already toasted the server detail */
    } finally {
      creating = false;
    }
  }

  async function setRole(row: UserRow, role: string) {
    if (busyIds.has(row.id)) return;
    setBusy(row.id, true);
    try {
      const updated = await api.users.update(row.id, { role });
      users = users.map((u) => (u.id === row.id ? toRow(updated) : u));
    } catch {
      await loadUsers(); // resync — the server rejected or partially applied
    } finally {
      setBusy(row.id, false);
    }
  }

  async function toggleActive(row: UserRow) {
    if (busyIds.has(row.id)) return;
    setBusy(row.id, true);
    try {
      const updated = await api.users.update(row.id, { is_active: !row.isActive });
      users = users.map((u) => (u.id === row.id ? toRow(updated) : u));
    } catch {
      await loadUsers();
    } finally {
      setBusy(row.id, false);
    }
  }

  async function revokeSessions(row: UserRow) {
    if (busyIds.has(row.id)) return;
    setBusy(row.id, true);
    try {
      await api.users.revokeSessions(row.id);
      showNotification(
        $t('settings.users.sessionsRevoked', { values: { name: row.username } }),
        'success'
      );
    } catch {
      /* api already toasted the server detail */
    } finally {
      setBusy(row.id, false);
    }
  }

  async function deleteUser() {
    const row = pendingDelete;
    pendingDelete = null;
    if (!row || busyIds.has(row.id)) return;
    setBusy(row.id, true);
    try {
      await api.users.remove(row.id);
      users = users.filter((u) => u.id !== row.id);
      showNotification(
        $t('settings.users.deleted', { values: { name: row.username } }),
        'success'
      );
    } catch {
      /* api already toasted the server detail */
    } finally {
      setBusy(row.id, false);
    }
  }

  function roleLabel(role: string): string {
    return ROLES.includes(role as UserRole) || role === 'commenter'
      ? $t(`settings.roles.${role}`)
      : role;
  }

  onMount(() => {
    if (isAdmin) void loadUsers();
    else loading = false;
  });
</script>

<!-- Usuarios (admin) — marco SettingsSection (#1671); la sección además está
     gated en SettingsPanel vía `adminOnly` (#2589). -->
{#if isAdmin}
  <div class="section-content">
    {#if loading}
      <p class="hint"><LoaderCircle size={11} class="spin" /> {$t('settings.users.loading')}</p>
    {:else if apiDown}
      <p class="hint api-down"><TriangleAlert size={12} /> {$t('settings.users.apiDown')}</p>
    {:else}
      <!-- Create user -->
      <form
        class="create-row"
        onsubmit={(e) => {
          e.preventDefault();
          void createUser();
        }}
      >
        <input
          class="field-input grow"
          type="text"
          bind:value={newUsername}
          placeholder={$t('settings.users.usernamePh')}
          autocomplete="off"
          required
        />
        <select class="field-input role-select" bind:value={newRole} aria-label={$t('settings.users.role')}>
          {#each ROLES as r (r)}
            <option value={r}>{roleLabel(r)}</option>
          {/each}
        </select>
        <button class="power-btn primary" type="submit" disabled={creating || !newUsername.trim()}>
          {#if creating}
            <LoaderCircle size={12} class="spin" />
          {:else}
            <Plus size={12} />
          {/if}
          {$t('settings.users.create')}
        </button>
      </form>
      <p class="hint">{$t('settings.users.createHint')}</p>

      <!-- User list -->
      {#if users.length === 0}
        <p class="hint">{$t('settings.users.empty')}</p>
      {:else}
        <ul class="user-list">
          {#each users as row (row.id)}
            <li class={['user-item', { inactive: !row.isActive }]}>
              <div class="user-meta">
                <span class="user-name">
                  <UserRound size={13} />
                  {row.username}
                  {#if row.isSelf}
                    <span class="self-chip">{$t('settings.users.you')}</span>
                  {/if}
                  {#if row.mustSetPassword}
                    <span class="pending-chip">
                      <Shield size={10} /> {$t('settings.users.passwordPending')}
                    </span>
                  {/if}
                </span>
                <span class="user-state">
                  {#if row.isActive}
                    <CircleCheck size={10} /> {$t('settings.users.active')}
                  {:else}
                    <Ban size={10} /> {$t('settings.users.inactive')}
                  {/if}
                </span>
              </div>

              <div class="user-actions">
                <select
                  class="field-input role-select"
                  value={row.role}
                  disabled={row.isSelf || busyIds.has(row.id)}
                  aria-label={$t('settings.users.role')}
                  onchange={(e) => setRole(row, e.currentTarget.value)}
                >
                  {#each ROLES as r (r)}
                    <option value={r}>{roleLabel(r)}</option>
                  {/each}
                  {#if !ROLES.includes(row.role as UserRole)}
                    <option value={row.role}>{roleLabel(row.role)}</option>
                  {/if}
                </select>

                <button
                  type="button"
                  role="switch"
                  aria-checked={row.isActive}
                  aria-label={$t('settings.users.active')}
                  class={['switch-btn', { on: row.isActive }]}
                  disabled={row.isSelf || busyIds.has(row.id)}
                  onclick={() => toggleActive(row)}
                >
                  <span class="switch-thumb"></span>
                </button>

                <button
                  class="power-btn"
                  title={$t('settings.users.revokeSessions')}
                  aria-label={$t('settings.users.revokeSessions')}
                  disabled={busyIds.has(row.id)}
                  onclick={() => revokeSessions(row)}
                >
                  {#if busyIds.has(row.id)}
                    <LoaderCircle size={12} class="spin" />
                  {:else}
                    <Ban size={12} />
                  {/if}
                </button>

                {#if !row.isSelf}
                  <button
                    class="power-btn danger"
                    title={$t('settings.users.delete')}
                    aria-label={$t('settings.users.delete')}
                    disabled={busyIds.has(row.id)}
                    onclick={() => (pendingDelete = row)}
                  >
                    <Trash2 size={12} />
                  </button>
                {/if}
              </div>
            </li>
          {/each}
        </ul>
      {/if}
    {/if}
  </div>

  <ConfirmDialog
    open={pendingDelete !== null}
    title={$t('settings.users.delete')}
    message={pendingDelete
      ? $t('settings.users.deleteConfirm', { values: { name: pendingDelete.username } })
      : ''}
    confirmLabel={$t('settings.users.delete')}
    danger
    portal
    onConfirm={() => void deleteUser()}
    onClose={() => (pendingDelete = null)}
  />
{/if}

<style>
  .hint {
    font-size: 11px;
    color: var(--text-muted);
    line-height: 1.6;
    margin-top: 8px;
  }

  .hint.api-down {
    display: flex;
    align-items: center;
    gap: 6px;
    color: var(--warning, var(--text-muted));
  }

  .create-row {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .field-input {
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-primary);
    padding: 6px 10px;
    font-size: 12px;
    font-family: var(--font-sans);
    outline: none;
    transition: border-color var(--t-fast);
  }

  .field-input:focus {
    border-color: var(--xp, var(--accent));
  }

  .field-input.grow {
    flex: 1;
    min-width: 0;
  }

  .role-select {
    flex-shrink: 0;
    cursor: pointer;
  }

  .role-select:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .user-list {
    display: flex;
    flex-direction: column;
    gap: 6px;
    list-style: none;
    margin: 10px 0 0;
    padding: 0;
  }

  /* Panel Border Standard — boxed interior item. */
  .user-item {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 7px 10px;
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: var(--r);
  }

  .user-item.inactive .user-name,
  .user-item.inactive .user-state {
    opacity: 0.55;
  }

  .user-meta {
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
  }

  .user-name {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: 12px;
    color: var(--text-primary);
  }

  .self-chip {
    font-size: 10px;
    color: var(--text-muted);
    font-family: var(--font-mono);
  }

  .pending-chip {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 1px 7px;
    font-size: 10px;
    color: var(--warning, var(--xp, var(--accent)));
    border: 1px solid var(--border);
    border-radius: 999px;
  }

  .user-state {
    display: flex;
    align-items: center;
    gap: 4px;
    font-size: 10px;
    color: var(--text-muted);
  }

  .user-actions {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-shrink: 0;
  }

  /* Switch idiom shared with SettingsVaultGit/SettingsDesktop (#2531). */
  .switch-btn {
    position: relative;
    width: 34px;
    height: 18px;
    padding: 2px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 999px;
    cursor: pointer;
    transition:
      background var(--t-fast),
      border-color var(--t-fast);
    flex-shrink: 0;
  }

  .switch-btn.on {
    background: var(--accent, var(--xp));
    border-color: var(--accent, var(--xp));
  }

  .switch-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .switch-thumb {
    display: block;
    width: 12px;
    height: 12px;
    border-radius: 50%;
    background: var(--text-secondary);
    transition: transform var(--t-fast);
  }

  .switch-btn.on .switch-thumb {
    background: var(--bg);
    transform: translateX(16px);
  }

  .power-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 6px 12px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    color: var(--text-secondary);
    font-size: 11px;
    font-family: var(--font-sans);
    cursor: pointer;
    white-space: nowrap;
    flex-shrink: 0;
    transition: all var(--t-fast);
  }

  .power-btn:hover:not(:disabled) {
    background: var(--elevated);
    border-color: var(--text-muted);
    color: var(--text-primary);
  }

  .power-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .power-btn.primary {
    border-color: color-mix(in srgb, var(--xp, var(--accent)) 40%, var(--border));
    color: var(--xp, var(--accent));
  }

  .power-btn.primary:hover:not(:disabled) {
    background: color-mix(in srgb, var(--xp, var(--accent)) 10%, transparent);
    border-color: var(--xp, var(--accent));
  }

  .power-btn.danger {
    border-color: color-mix(in srgb, var(--error) 40%, var(--border));
    color: var(--error);
  }

  .power-btn.danger:hover:not(:disabled) {
    background: color-mix(in srgb, var(--error) 10%, transparent);
    border-color: var(--error);
    color: var(--error);
  }

  .power-btn :global(.spin),
  .hint :global(.spin) {
    animation: spin 1s linear infinite;
  }

  @keyframes spin {
    to {
      transform: rotate(360deg);
    }
  }
</style>
