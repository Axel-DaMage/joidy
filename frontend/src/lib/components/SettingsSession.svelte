<script lang="ts">
  import { onMount } from 'svelte';
  import {
    AtSign,
    Ban,
    CircleCheck,
    Globe,
    LoaderCircle,
    Lock,
    LogOut,
    Monitor,
    Save,
    TriangleAlert,
    UserRound,
  } from '$lib/icons';
  import { api, type ApiRequestError, type AuthSessionDto } from '$lib/api';
  import { session } from '$lib/stores/session';
  import { showNotification } from '$lib/stores/notifications';
  import { formatRelativeDate } from '$lib/utils/date';
  import { logger } from '$lib/utils/logger';
  import { t } from 'svelte-i18n';

  // ── Identity (JWT-bound since #2589) ──────────────────────────────────────
  // Unknown roles (backend ahead of the catalog) fall back to the raw value.
  const KNOWN_ROLES = new Set(['admin', 'editor', 'commenter', 'viewer']);
  const roleLabel = $derived(
    !$session?.role
      ? ''
      : KNOWN_ROLES.has($session.role)
        ? $t(`settings.roles.${$session.role}`)
        : $session.role
  );

  // The JWT is stateless, so signing out is purely client-side: drop the stored
  // session and reload so +layout.svelte falls back to the login screen.
  function logout() {
    session.logout();
    showNotification($t('settings.session.loggedOut'), 'success');
    setTimeout(() => window.location.reload(), 400);
  }

  // ── Profile (#2587 — GET/PATCH /users/me) ─────────────────────────────────
  // ProfileUpdateRequest accepts `username` only — the users table has no
  // display-name/email/avatar columns, so this form edits the login name.
  let profileUsername = $state($session?.username ?? '');
  let profileSaving = $state(false);
  // The users API is in flight — when it 404s the blocks hide behind a hint
  // instead of dead-ending the whole settings section.
  let profileApiDown = $state(false);
  const profileDirty = $derived(
    profileUsername.trim().length > 0 && profileUsername.trim() !== ($session?.username ?? '')
  );

  async function loadProfile() {
    try {
      // silent: a 404 just means the users API hasn't landed yet (#2587).
      const me = await api.users.me({ silent: true });
      profileUsername = me.username;
      session.updateProfile({
        username: me.username,
        role: me.role,
        mustSetPassword: me.must_set_password ?? false,
      });
    } catch (e) {
      const status = (e as ApiRequestError)?.status;
      if (status === 404) {
        profileApiDown = true;
      } else {
        logger.warn('Failed to load /users/me:', e);
      }
    }
  }

  async function saveProfile() {
    if (profileSaving || !profileDirty) return;
    profileSaving = true;
    try {
      const me = await api.users.updateMe({ username: profileUsername.trim() });
      session.updateProfile({ username: me.username });
      showNotification($t('settings.session.profileSaved'), 'success');
    } catch {
      /* api already toasted the server detail */
    } finally {
      profileSaving = false;
    }
  }

  // ── Change password (#2587 — POST /users/me/password) ─────────────────────
  let pwCurrent = $state('');
  let pwNew = $state('');
  let pwConfirm = $state('');
  let pwSaving = $state(false);
  let pwError = $state('');

  async function changePassword() {
    pwError = '';
    if (pwNew !== pwConfirm) {
      pwError = $t('settings.session.passwordMismatch');
      return;
    }
    if (!pwNew) {
      pwError = $t('settings.session.passwordEmpty');
      return;
    }
    if (pwSaving) return;
    pwSaving = true;
    try {
      await api.users.changeMyPassword({
        current_password: pwCurrent,
        new_password: pwNew,
      });
      pwCurrent = pwNew = pwConfirm = '';
      session.updateProfile({ mustSetPassword: false });
      showNotification($t('settings.session.passwordChanged'), 'success');
    } catch {
      /* api already toasted the server detail */
    } finally {
      pwSaving = false;
    }
  }

  // ── Active sessions (#2588 — /auth/sessions) ──────────────────────────────
  interface SessionRow {
    familyId: string;
    firstSeen: string | null;
    lastActive: string | null;
    expiresAt: string | null;
    isCurrent: boolean;
  }

  let sessionRows = $state<SessionRow[]>([]);
  let sessionsLoading = $state(true);
  let sessionsApiDown = $state(false);
  let revokingFamily = $state<string | null>(null);
  let revokingOthers = $state(false);
  const hasOtherSessions = $derived(sessionRows.some((s) => !s.isCurrent));

  function toRow(s: AuthSessionDto): SessionRow {
    return {
      familyId: s.family_id,
      firstSeen: s.first_seen_at ?? null,
      lastActive: s.last_active_at ?? null,
      expiresAt: s.expires_at ?? null,
      isCurrent: s.current ?? false,
    };
  }

  async function loadSessions() {
    sessionsLoading = true;
    try {
      // silent: a 404 just means the sessions API hasn't landed yet (#2588).
      const res = await api.auth.sessions({ silent: true });
      // Current session first; the API's last-activity order is preserved
      // within each group (Array.sort is stable).
      sessionRows = (res?.sessions ?? [])
        .map(toRow)
        .sort((a, b) => Number(b.isCurrent) - Number(a.isCurrent));
    } catch (e) {
      const status = (e as ApiRequestError)?.status;
      if (status === 404) {
        sessionsApiDown = true;
      } else {
        logger.warn('Failed to load /auth/sessions:', e);
      }
    } finally {
      sessionsLoading = false;
    }
  }

  async function revokeSession(row: SessionRow) {
    if (revokingFamily || row.isCurrent) return;
    revokingFamily = row.familyId;
    try {
      await api.auth.revokeSession(row.familyId);
      sessionRows = sessionRows.filter((s) => s.familyId !== row.familyId);
      showNotification($t('settings.session.sessionRevoked'), 'success');
    } catch {
      /* api already toasted the server detail */
    } finally {
      revokingFamily = null;
    }
  }

  async function revokeOthers() {
    if (revokingOthers) return;
    revokingOthers = true;
    try {
      await api.auth.revokeOtherSessions();
      sessionRows = sessionRows.filter((s) => s.isCurrent);
      showNotification($t('settings.session.sessionRevoked'), 'success');
    } catch {
      /* api already toasted the server detail */
    } finally {
      revokingOthers = false;
    }
  }

  onMount(() => {
    void loadProfile();
    void loadSessions();
  });
</script>

<!-- Sesión — el marco (título/descripción/borde) lo aporta SettingsSection (#1671). -->
<div class="section-content">
  <!-- Identity + sign out -->
  <div class="row">
    <div class="row-label">
      <AtSign size={13} />
      <span>{$session?.username || $t('settings.session.noUser')}</span>
      {#if roleLabel}
        <span class="role-chip"><UserRound size={11} /> {roleLabel}</span>
      {/if}
    </div>
    <button class="power-btn logout" onclick={logout}>
      <LogOut size={12} />
      {$t('settings.session.logout')}
    </button>
  </div>
  <p class="hint">{$t('settings.session.hint')}</p>

  {#if profileApiDown}
    <p class="hint api-down"><TriangleAlert size={12} /> {$t('settings.session.apiDown')}</p>
  {:else}
    <!-- Profile — the backend only stores a username (#2587) -->
    <h3 class="sub-title">{$t('settings.session.profileTitle')}</h3>
    <div class="form-grid">
      <label class="field">
        <span class="field-label">{$t('settings.session.username')}</span>
        <input
          class="field-input"
          type="text"
          bind:value={profileUsername}
          placeholder={$t('settings.session.usernamePh')}
          autocomplete="username"
        />
      </label>
    </div>
    <div class="row actions">
      <button class="power-btn primary" onclick={saveProfile} disabled={profileSaving || !profileDirty}>
        {#if profileSaving}
          <LoaderCircle size={12} class="spin" />
        {:else}
          <Save size={12} />
        {/if}
        {$t('settings.session.saveProfile')}
      </button>
    </div>

    <!-- Change password -->
    <h3 class="sub-title">{$t('settings.session.passwordTitle')}</h3>
    <form
      class="form-grid"
      onsubmit={(e) => {
        e.preventDefault();
        void changePassword();
      }}
    >
      <label class="field">
        <span class="field-label">{$t('settings.session.currentPassword')}</span>
        <input
          class="field-input"
          type="password"
          bind:value={pwCurrent}
          autocomplete="current-password"
        />
      </label>
      <label class="field">
        <span class="field-label">{$t('settings.session.newPassword')}</span>
        <input
          class="field-input"
          type="password"
          bind:value={pwNew}
          autocomplete="new-password"
          aria-invalid={pwError ? 'true' : undefined}
        />
      </label>
      <label class="field">
        <span class="field-label">{$t('settings.session.confirmPassword')}</span>
        <input
          class="field-input"
          type="password"
          bind:value={pwConfirm}
          autocomplete="new-password"
          aria-invalid={pwError ? 'true' : undefined}
        />
      </label>
      {#if pwError}
        <p class="field-error" role="alert"><Lock size={11} /> {pwError}</p>
      {/if}
      <div class="row actions">
        <button class="power-btn primary" type="submit" disabled={pwSaving}>
          {#if pwSaving}
            <LoaderCircle size={12} class="spin" />
          {:else}
            <Lock size={12} />
          {/if}
          {$t('settings.session.changePassword')}
        </button>
      </div>
    </form>
  {/if}

  <!-- Active sessions -->
  <h3 class="sub-title">{$t('settings.session.sessionsTitle')}</h3>
  {#if sessionsLoading}
    <p class="hint"><LoaderCircle size={11} class="spin" /> {$t('settings.session.sessionsLoading')}</p>
  {:else if sessionsApiDown}
    <p class="hint api-down"><TriangleAlert size={12} /> {$t('settings.session.sessionsApiDown')}</p>
  {:else if sessionRows.length === 0}
    <p class="hint">{$t('settings.session.sessionsEmpty')}</p>
  {:else}
    <ul class="session-list">
      {#each sessionRows as row (row.familyId)}
        <li class="session-item">
          <div class="session-icon">
            {#if row.isCurrent}
              <Monitor size={14} />
            {:else}
              <Globe size={14} />
            {/if}
          </div>
          <div class="session-meta">
            <span class="session-name">
              {$t('settings.session.sessionEntry')}
              {#if row.isCurrent}
                <span class="current-badge"><CircleCheck size={11} /> {$t('settings.session.currentDevice')}</span>
              {/if}
            </span>
            <span class="session-times">
              {#if row.lastActive}
                {$t('settings.session.lastActive')}: {formatRelativeDate(row.lastActive)}
              {/if}
              {#if row.firstSeen}
                · {$t('settings.session.firstSeen')}: {formatRelativeDate(row.firstSeen)}
              {/if}
              {#if row.expiresAt}
                · {$t('settings.session.expires')}: {formatRelativeDate(row.expiresAt)}
              {/if}
            </span>
          </div>
          {#if !row.isCurrent}
            <button
              class="power-btn danger"
              onclick={() => revokeSession(row)}
              disabled={revokingFamily !== null}
              title={$t('settings.session.revoke')}
            >
              {#if revokingFamily === row.familyId}
                <LoaderCircle size={12} class="spin" />
              {:else}
                <Ban size={12} />
              {/if}
              {$t('settings.session.revoke')}
            </button>
          {/if}
        </li>
      {/each}
    </ul>
    {#if hasOtherSessions}
      <div class="row actions">
        <button class="power-btn danger" onclick={revokeOthers} disabled={revokingOthers || revokingFamily !== null}>
          {#if revokingOthers}
            <LoaderCircle size={12} class="spin" />
          {:else}
            <Ban size={12} />
          {/if}
          {$t('settings.session.revokeOthers')}
        </button>
      </div>
    {/if}
  {/if}
</div>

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

  .row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 6px 0;
  }

  .row-label {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: 12px;
    color: var(--text-secondary);
    min-width: 0;
  }

  .role-chip {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 1px 8px;
    font-size: 10px;
    font-family: var(--font-mono);
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--xp, var(--accent));
    border: 1px solid color-mix(in srgb, var(--xp, var(--accent)) 40%, var(--border));
    border-radius: 999px;
  }

  .sub-title {
    margin: 14px 0 8px;
    font-size: 10px;
    font-family: var(--font-mono);
    font-weight: 600;
    letter-spacing: 0.1em;
    text-transform: uppercase;
    color: var(--text-muted);
  }

  .form-grid {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .field {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .field-label {
    width: 110px;
    flex-shrink: 0;
    font-size: 11px;
    color: var(--text-secondary);
  }

  .field-input {
    flex: 1;
    min-width: 0;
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

  .field-input[aria-invalid='true'] {
    border-color: var(--error);
  }

  .field-error {
    display: flex;
    align-items: center;
    gap: 5px;
    margin: 0;
    font-size: 11px;
    color: var(--error);
  }

  .row.actions {
    justify-content: flex-end;
    padding: 8px 0 0;
  }

  .session-list {
    display: flex;
    flex-direction: column;
    gap: 6px;
    list-style: none;
    margin: 0;
    padding: 0;
  }

  /* Panel Border Standard — boxed interior item. */
  .session-item {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 7px 10px;
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: var(--r);
  }

  .session-icon {
    display: flex;
    color: var(--text-muted);
    flex-shrink: 0;
  }

  .session-meta {
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
    flex: 1;
  }

  .session-name {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: 12px;
    color: var(--text-primary);
    overflow-wrap: anywhere;
  }

  .current-badge {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 10px;
    color: var(--success, var(--xp));
    flex-shrink: 0;
  }

  .session-times {
    font-size: 10px;
    color: var(--text-muted);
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

  .power-btn.logout,
  .power-btn.danger {
    border-color: color-mix(in srgb, var(--error) 40%, var(--border));
    color: var(--error);
  }

  .power-btn.logout:hover:not(:disabled),
  .power-btn.danger:hover:not(:disabled) {
    background: color-mix(in srgb, var(--error) 10%, transparent);
    border-color: var(--error);
    color: var(--error);
  }

  /* class="spin" lands on the icon's root svg — scoped styles can't reach into
     the component, so match it as a global inside our own subtree. */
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
