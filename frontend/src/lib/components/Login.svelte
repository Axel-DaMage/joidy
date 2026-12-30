<script lang="ts">
  import { api, type UserProfileDto } from '$lib/api';
  import { session, decodeJwtClaims } from '$lib/stores/session';
  import { showNotification } from '$lib/stores/notifications';
  import { getLocale } from '$lib/stores/locale';
  import { t } from 'svelte-i18n';
  import { logger } from '$lib/utils/logger';

  let password = $state('');
  let username = $state($session?.username || 'user');
  let loading = $state(false);
  let loginError = $state('');

  // First-entry flow (#2587): admin-created accounts answer the login with
  // `must_set_password` — the card swaps to a set-password form and only then
  // lets the user in (#2589).
  let needsPasswordSet = $state(false);
  let pwNew = $state('');
  let pwConfirm = $state('');
  let pwError = $state('');

  function enterApp() {
    // intentional: the reload tears down the whole document anyway (#1003)
    setTimeout(() => {
      window.location.reload();
    }, 500);
  }

  async function handleLogin() {
    loading = true;
    loginError = '';
    try {
      const res = await api.auth.login(password, username);
      session.setTokens(res.access_token, res.refresh_token);

      // Bind the session to the *verified* identity: the JWT claims (and the
      // response fields once #2587 lands) — never the free-text username input.
      const claims = decodeJwtClaims(res.access_token);
      const userId = String(res.user_id ?? claims?.sub ?? '1');
      const verifiedUsername = String(res.username ?? claims?.username ?? username);
      let role = String(res.role ?? claims?.role ?? '');
      let mustSetPassword = res.must_set_password ?? false;

      // The profile API (#2587) enriches the identity — display name, email,
      // avatar — and reports the authoritative must_set_password flag. Still
      // in flight on some backends: a failure here is non-fatal.
      let profile: UserProfileDto | null = null;
      try {
        profile = await api.users.me({ silent: true });
      } catch {
        logger.info('GET /users/me unavailable, using JWT claims only');
      }
      if (profile?.role) role = profile.role;
      if (profile?.must_set_password !== undefined) {
        mustSetPassword = profile.must_set_password;
      }

      session.login({
        id: userId,
        username: profile?.username ?? verifiedUsername,
        displayName: profile?.display_name ?? undefined,
        email: profile?.email ?? undefined,
        avatar: profile?.avatar ?? undefined,
        role: role || undefined,
        mustSetPassword,
        token: res.access_token,
        refreshToken: res.refresh_token,
        preferences: { theme: 'dark', timezone: 'UTC', language: getLocale() },
        createdAt: new Date().toISOString()
      });

      if (mustSetPassword) {
        needsPasswordSet = true;
        return;
      }

      try {
        const status = await api.auth.status();
        logger.info('Auth status confirmed:', status);
      } catch {
        logger.warn('Auth status check failed, using fallback session data');
      }

      showNotification($t('login.success'), 'success');
      enterApp();
    } catch {
      // API handler already shows error notification; mirror it inline so
      // the failure is announced at the field level (aria-invalid + role=alert).
      loginError = $t('login.error');
    } finally {
      loading = false;
    }
  }

  async function handleSetPassword() {
    pwError = '';
    if (!pwNew) {
      pwError = $t('login.passwordEmpty');
      return;
    }
    if (pwNew !== pwConfirm) {
      pwError = $t('login.passwordMismatch');
      return;
    }
    loading = true;
    try {
      await api.users.changeMyPassword({
        current_password: password,
        new_password: pwNew,
      });
      session.updateProfile({ mustSetPassword: false });
      showNotification($t('login.passwordSet'), 'success');
      enterApp();
    } catch {
      pwError = $t('login.error');
    } finally {
      loading = false;
    }
  }
</script>

<div class="login-wrapper">
  <div class="login-card">
    <div class="logo mono">JOIDY</div>
    <p class="subtitle">{$t('login.subtitle')}</p>

    {#if needsPasswordSet}
      <form onsubmit={(e) => { e.preventDefault(); handleSetPassword(); }}>
        <p class="set-pw-hint">{$t('login.setPasswordHint')}</p>
        <div class="field">
          <label for="new-password">{$t('login.newPassword')}</label>
          <input
            id="new-password"
            type="password"
            bind:value={pwNew}
            class="input"
            autocomplete="new-password"
            required
            aria-invalid={pwError ? 'true' : undefined}
            aria-describedby={pwError ? 'set-pw-error' : undefined}
          />
        </div>
        <div class="field">
          <label for="confirm-password">{$t('login.confirmPassword')}</label>
          <input
            id="confirm-password"
            type="password"
            bind:value={pwConfirm}
            class="input"
            autocomplete="new-password"
            required
            aria-invalid={pwError ? 'true' : undefined}
            aria-describedby={pwError ? 'set-pw-error' : undefined}
          />
        </div>

        {#if pwError}
          <p id="set-pw-error" class="field-error" role="alert">{pwError}</p>
        {/if}

        <button type="submit" class="btn btn-primary" disabled={loading}>
          {loading ? $t('login.entering') : $t('login.setPassword')}
        </button>
      </form>
    {:else}
    <form onsubmit={(e) => { e.preventDefault(); handleLogin(); }}>
      <div class="field">
        <label for="username">{$t('login.username')}</label>
        <input
          id="username"
          type="text"
          bind:value={username}
          class="input"
          autocomplete="username"
          required
        />
      </div>
      <div class="field">
        <label for="password">{$t('login.password')}</label>
        <input
          id="password"
          type="password"
          bind:value={password}
          class="input"
          placeholder={$t('login.passwordPlaceholder')}
          autocomplete="current-password"
          required
          aria-invalid={loginError ? 'true' : undefined}
          aria-describedby={loginError ? 'login-error' : undefined}
        />
      </div>

      {#if loginError}
        <p id="login-error" class="field-error" role="alert">{loginError}</p>
      {/if}

      <button type="submit" class="btn btn-primary" disabled={loading}>
        {loading ? $t('login.entering') : $t('login.enter')}
      </button>
    </form>
    {/if}
  </div>
</div>

<style>
  .login-wrapper {
    display: flex;
    align-items: center;
    justify-content: center;
    min-height: 100vh;
    background: var(--bg);
    color: var(--text-primary);
  }
  
  .login-card {
    background: var(--surface);
    border: 1px solid var(--border);
    padding: 32px;
    border-radius: var(--r);
    width: 100%;
    max-width: 400px;
    box-shadow: 0 8px 32px rgba(0, 0, 0, 0.2);
    text-align: center;
  }
  
  .logo {
    font-size: 24px;
    letter-spacing: 0.12em;
    font-weight: 700;
    background: var(--accent-gradient, var(--xp));
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
    background-clip: text;
    margin-bottom: 8px;
  }
  
  .subtitle {
    color: var(--text-muted);
    font-size: 14px;
    margin-bottom: 24px;
  }
  
  form {
    display: flex;
    flex-direction: column;
    gap: 16px;
    text-align: left;
  }
  
  .field {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  
  .field label {
    font-size: 13px;
    color: var(--text-secondary);
  }
  
  .input {
    background: var(--bg);
    border: 1px solid var(--border);
    color: var(--text-primary);
    padding: 10px 12px;
    border-radius: var(--r);
    font-size: 14px;
    outline: none;
    transition: border-color var(--t-normal);
  }
  
  .input:focus {
    border-color: var(--xp);
  }

  .input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }

  .input[aria-invalid='true'] {
    border-color: var(--error);
  }

  .field-error {
    margin: 0;
    font-size: 12px;
    color: var(--error);
  }

  .set-pw-hint {
    margin: 0;
    font-size: 12px;
    color: var(--text-muted);
    line-height: 1.5;
  }
  
  .btn-primary {
    background: var(--xp);
    color: var(--xp-contrast-text, var(--bg));
    border: none;
    padding: 12px;
    border-radius: var(--r);
    font-weight: 600;
    cursor: pointer;
    margin-top: 8px;
    transition: opacity var(--t-normal);
  }
  
  .btn-primary:hover {
    opacity: 0.9;
  }
  
  .btn-primary:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  @media (max-width: 480px) {
    .login-wrapper {
      padding: var(--s4);
    }
    .login-card {
      padding: var(--s5) var(--s4_5);
      border-radius: var(--r);
    }
    .logo {
      font-size: 20px;
    }
    .subtitle {
      font-size: 13px;
      margin-bottom: var(--s4_5);
    }
    .input {
      padding: var(--s3) var(--s3_5);
      font-size: 16px; /* prevents iOS zoom on focus */
    }
    .btn-primary {
      padding: var(--s3_5);
      font-size: 15px;
    }
  }

  @supports (padding: env(safe-area-inset-top)) {
    .login-wrapper {
      padding-top: env(safe-area-inset-top);
      padding-bottom: env(safe-area-inset-bottom);
    }
  }
</style>
