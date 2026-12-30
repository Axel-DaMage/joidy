<script lang="ts">
  import { onMount } from 'svelte';
  import { resolve } from '$app/paths';
  import { t } from 'svelte-i18n';
  import { slide } from 'svelte/transition';
  import { MOTION_DURATION } from '$lib/utils/motion';
  import { api } from '$lib/api';
  import {
    getGithubStatus,
    githubReauthNeeded,
    dismissGithubReauth,
    reportGithubReauth,
    isGithubReauthError,
  } from '$lib/stores/github';
  import { degradedIntegrations } from '$lib/stores/integrationHealth';
  import {
    startGithubDeviceAuth,
    type GithubDeviceAuthHandle,
  } from '$lib/utils/githubDeviceAuth';
  import { loadUserSettings, patchUserSettings } from '$lib/utils/userSettings';
  import { locale } from '$lib/stores/locale';
  import { CircleDot, GitPullRequest, GitMerge, History, TriangleAlert } from '$lib/icons';
  import { showNotification } from '$lib/stores/notifications';
  import { localDayKey } from '$lib/utils/date';

  type Issue = {
    id: number;
    number: number;
    title: string;
    repo: string;
    url: string;
    state: string;
    closed_at?: string | null;
    updated_at: string;
    author?: string;
  };
  type PR = {
    id: number;
    number: number;
    title: string;
    repo: string;
    url: string;
    state: string;
    draft: boolean;
    merged_at?: string | null;
    closed_at?: string | null;
    updated_at: string;
    author?: string;
  };

  let connected = $state(false);
  // #2489 — true when the status probe saw the 428 re-auth state (token
  // predates read:org): the bar swaps the pills for a reconnect prompt.
  let reauthRequired = $state(false);
  let issues = $state<Issue[]>([]);
  let prs = $state<PR[]>([]);
  // Backend totals (stats.open) — authoritative counts for the pills; the
  // popover lists only ever hold the first page of items (#1764).
  let openIssueCount = $state<number | null>(null);
  let openPRCount = $state<number | null>(null);
  let loading = $state(false);
  let error = $state('');

  const persisted = loadUserSettings();
  let showIssues = $state(persisted.statusBarUi?.showAssignedIssues ?? false);
  let showPRs = $state(persisted.statusBarUi?.showAssignedPRs ?? false);

  $effect(() => {
    patchUserSettings({
      statusBarUi: { showAssignedIssues: showIssues, showAssignedPRs: showPRs },
    });
  });

  // #1764 — the pills must reflect assigned open counts without waiting for
  // a popover open, so the issues/pulls fan-out is eager once connected.
  // Refreshes on GitHub connect/disconnect, window focus/visibility return,
  // and a conservative periodic cadence; concurrent triggers share one
  // in-flight run and focus-driven ones respect a 30s floor.
  const REFRESH_INTERVAL_MS = 5 * 60 * 1000;
  const MIN_REFETCH_MS = 30 * 1000;
  let lastFetchAt = 0;
  let inflight: Promise<void> | null = null;

  function loadAll(force = false): Promise<void> {
    if (typeof document !== 'undefined' && document.visibilityState !== 'visible') {
      return Promise.resolve();
    }
    const now = Date.now();
    if (!force && now - lastFetchAt < MIN_REFETCH_MS) return Promise.resolve();
    if (inflight) return inflight;
    lastFetchAt = now;
    inflight = (async () => {
      loading = true;
      error = '';
      try {
        const status = await getGithubStatus();
        connected = status.connected;
        reauthRequired = status.reauthRequired === true;
        if (!connected) {
          issues = [];
          prs = [];
          openIssueCount = null;
          openPRCount = null;
          digestPrs = [];
          digestIssues = [];
          return;
        }
        const [issuesRes, prsRes] = await Promise.all([
          api.github.issues('assigned', 30, 'all', { silent: true }),
          api.github.pulls('assigned', 30, 'all', { silent: true }),
        ]);
        issues = issuesRes.issues ?? [];
        prs = prsRes.pulls ?? [];
        openIssueCount =
          issuesRes.stats?.open ?? issues.filter((i) => i.state === 'open').length;
        openPRCount = prsRes.stats?.open ?? prs.filter((p) => p.state === 'open').length;

        // Digest: dedicated activity feed — `involves:` + `closed:>=` covers
        // the user's own merged PRs and older items that the assigned,
        // created-sorted lists never surface. Runs independently so a failure
        // here cannot blank the assigned pills, and the watermark only
        // advances on success so a missed window is retried next refresh.
        try {
          const sinceMs = digestWindowStart();
          const act = await api.github.activity(new Date(sinceMs).toISOString(), {
            silent: true,
          });
          const cutoff = sinceMs;
          const changedAt = (p: { merged_at?: string | null; closed_at?: string | null; updated_at: string }) =>
            new Date(p.merged_at ?? p.closed_at ?? p.updated_at).getTime();
          digestPrs = (act.prs ?? []).filter((p) => {
            const t = changedAt(p);
            return t >= cutoff && t <= Date.now() + 60_000;
          });
          digestIssues = (act.issues ?? []).filter((i) => {
            const t = new Date(i.closed_at ?? i.updated_at).getTime();
            return t >= cutoff && t <= Date.now() + 60_000;
          });
          localStorage.setItem(DIGEST_SINCE_KEY, String(Date.now()));
        } catch {
          // Keep the previous digest and watermark — next refresh retries.
        }
      } catch (e) {
        // #2489 — a fan-out call (issues/pulls/activity) can hit the 428
        // even when the status probe resolved: surface the reconnect
        // prompt instead of a raw error string in the popovers.
        if (isGithubReauthError(e)) {
          connected = false;
          reauthRequired = true;
          reportGithubReauth();
        } else {
          error = e instanceof Error ? e.message : 'Failed to load GitHub data';
        }
      } finally {
        loading = false;
      }
    })().finally(() => {
      inflight = null;
    });
    return inflight;
  }

  function toggleIssues() {
    showIssues = !showIssues;
  }

  function togglePRs() {
    showPRs = !showPRs;
  }

  // ── Re-auth prompt (#2489) ────────────────────────────────────────────────
  // The pill swaps in while `githubReauthNeeded` is raised; its popover runs
  // the same device-code OAuth flow as Settings → GitHub.
  let showReauth = $state(false);
  let reconnectBusy = $state(false);
  let reconnectCode = $state('');
  let reconnectError = $state('');
  let reconnectHandle: GithubDeviceAuthHandle | null = null;

  async function startReconnect() {
    if (reconnectBusy) return;
    reconnectBusy = true;
    reconnectError = '';
    reconnectCode = '';
    reconnectHandle = startGithubDeviceAuth({
      onCode: (code) => {
        reconnectCode = code;
      },
    });
    const result = await reconnectHandle.done;
    reconnectBusy = false;
    reconnectHandle = null;
    if (result === 'authorized') {
      reconnectCode = '';
      showReauth = false;
      showNotification($t('settings.github.connected'), 'success');
      // The device flow already force-refreshed the shared status cache —
      // wake the dashboard widget and this pill (#1545 contract).
      window.dispatchEvent(new CustomEvent('joidy:github-connected'));
    } else if (result === 'denied') {
      reconnectError = $t('settings.github.accessDenied');
    } else if (result === 'expired') {
      reconnectError = $t('settings.github.codeExpired');
    } else if (result === 'error') {
      reconnectError = $t('settings.github.authStartError');
    }
    // 'cancelled' leaves the prompt up — the grant is still missing a scope.
  }

  function dismissReauth() {
    reconnectHandle?.cancel();
    showReauth = false;
    dismissGithubReauth();
  }

  onMount(() => {
    void loadAll(true);

    // The Settings dispatcher force-refreshes the shared status cache before
    // emitting joidy:github-*, so this reads the fresh state (#1545).
    const onGithubChanged = () => void loadAll(true);
    const onFocus = () => void loadAll();
    const onVisibility = () => {
      if (document.visibilityState === 'visible') void loadAll();
    };
    window.addEventListener('joidy:github-connected', onGithubChanged);
    window.addEventListener('joidy:github-disconnected', onGithubChanged);
    window.addEventListener('focus', onFocus);
    document.addEventListener('visibilitychange', onVisibility);
    const interval = setInterval(() => void loadAll(), REFRESH_INTERVAL_MS);

    return () => {
      window.removeEventListener('joidy:github-connected', onGithubChanged);
      window.removeEventListener('joidy:github-disconnected', onGithubChanged);
      window.removeEventListener('focus', onFocus);
      document.removeEventListener('visibilitychange', onVisibility);
      clearInterval(interval);
      reconnectHandle?.cancel();
    };
  });

  const openIssues = $derived(issues.filter((i) => i.state === 'open'));
  const openPRs = $derived(prs.filter((p) => p.state === 'open'));

  // ── Digest: state changes in the trailing 24h, extended backwards to the
  // last successful check when the app was closed longer than that. The
  // watermark catches updates made on GitHub while Joidy was off instead of
  // letting them fall off the first page of a created-sorted list; while the
  // app stays open the window remains the familiar last-24h. First run (no
  // watermark) is just the trailing 24h.
  const DAY_MS = 24 * 3600 * 1000;
  const DIGEST_SINCE_KEY = 'joidy-gh-activity-since';

  let digestPrs = $state<PR[]>([]);
  let digestIssues = $state<Issue[]>([]);

  function digestWindowStart(): number {
    const stored = Number(localStorage.getItem(DIGEST_SINCE_KEY));
    const dayAgo = Date.now() - DAY_MS;
    return Number.isFinite(stored) && stored > 0 ? Math.min(stored, dayAgo) : dayAgo;
  }

  const recentMergedPRs = $derived(digestPrs.filter((p) => p.merged_at));
  const recentClosedPRs = $derived(
    digestPrs.filter((p) => p.state === 'closed' && !p.merged_at)
  );
  const recentClosedIssues = $derived(
    digestIssues.filter((i) => i.state === 'closed')
  );
  const digestCount = $derived(
    recentMergedPRs.length + recentClosedPRs.length + recentClosedIssues.length
  );

  let showDigest = $state(false);
  let digestBtn = $state<HTMLButtonElement | null>(null);

  // Once-a-day toast: first successful load with changes fires the summary.
  // localStorage key carries the date so it re-arms tomorrow.
  let digestToastDone = false;
  $effect(() => {
    if (digestToastDone || digestCount === 0 || loading) return;
    digestToastDone = true;
    const day = localDayKey(new Date());
    const KEY = 'joidy-gh-digest';
    if (localStorage.getItem(KEY) === day) return;
    localStorage.setItem(KEY, day);
    showNotification(
      $t('widgets.ghDigestMsg', {
        values: {
          merged: recentMergedPRs.length,
          closedPrs: recentClosedPRs.length,
          closedIssues: recentClosedIssues.length,
        },
      }),
      'info',
      `${resolve('/')}?activity=github`
    );
  });

  let issuesBtn = $state<HTMLButtonElement | null>(null);
  let prsBtn = $state<HTMLButtonElement | null>(null);

  // Non-modal popovers: Escape closes the open one and returns focus to its
  // pill toggle (#1307).
  function handleKeydown(e: KeyboardEvent) {
    if (e.key !== 'Escape') return;
    if (showReauth) {
      e.preventDefault();
      dismissReauth();
    } else if (showIssues) {
      e.preventDefault();
      showIssues = false;
      issuesBtn?.focus();
    } else if (showPRs) {
      e.preventDefault();
      showPRs = false;
      prsBtn?.focus();
    } else if (showDigest) {
      e.preventDefault();
      showDigest = false;
      digestBtn?.focus();
    }
  }

  function fmtWhen(iso: string | null | undefined): string {
    if (!iso) return '';
    return new Date(iso).toLocaleDateString($locale, { day: 'numeric', month: 'short' });
  }
</script>

{#if !connected && !loading}
  {#if reauthRequired && $githubReauthNeeded}
    <!-- #2489 — token predates read:org: swap the hidden pills for a
         reconnect prompt with the existing device-code OAuth flow. -->
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div class="sb-gh" onkeydown={handleKeydown}>
      <button
        class={['sb-gh-pill', 'sb-gh-reauth', { active: showReauth }]}
        onclick={() => (showReauth = !showReauth)}
        title={$t('settings.github.reauthTitle')}
        aria-label={$t('settings.github.reauthTitle')}
        aria-haspopup="dialog"
        aria-expanded={showReauth}
        aria-controls="sb-gh-reauth-popover"
      >
        <TriangleAlert size={12} color="var(--warning)" />
        <span class="sb-gh-label">{$t('settings.github.reconnect')}</span>
      </button>
      {#if showReauth}
        <div
          id="sb-gh-reauth-popover"
          class="sb-gh-popover"
          role="dialog"
          aria-label={$t('settings.github.reauthTitle')}
          transition:slide={{ duration: MOTION_DURATION.fade }}
        >
          <div class="sb-gh-popover-header">
            <span>{$t('settings.github.reauthTitle')}</span>
            <button
              class="sb-gh-close"
              onclick={dismissReauth}
              aria-label={$t('common.close')}>×</button
            >
          </div>
          <div class="sb-gh-reauth-body">
            <p class="sb-gh-reauth-hint">{$t('vaultGit.picker.reauthOrgsHint')}</p>
            {#if reconnectCode}
              <p class="sb-gh-reauth-hint">
                {$t('settings.github.reauthCodeHint')}
                <code class="mono sb-gh-reauth-code">{reconnectCode}</code>
              </p>
            {/if}
            {#if reconnectError}
              <p class="sb-gh-reauth-hint sb-gh-error">{reconnectError}</p>
            {/if}
            <button
              class="sb-gh-reconnect-btn"
              onclick={startReconnect}
              disabled={reconnectBusy}
            >
              {reconnectBusy
                ? $t('settings.github.reconnecting')
                : $t('settings.github.reconnect')}
            </button>
          </div>
        </div>
      {/if}
    </div>
  {:else if $degradedIntegrations.includes('github')}
    <!-- #2515 — the sweep saw GitHub degrade from a working connection:
         a configured-but-dead integration must not vanish silently. Muted
         pill deep-links to Settings → Integrations. A never-configured
         GitHub still renders nothing (health state `not_configured`). -->
    <a
      class="sb-gh-pill sb-gh-offline"
      href="{resolve('/settings')}#integrations"
      title={$t('integrations.health.offlineTitle', { values: { name: 'GitHub' } })}
      aria-label={$t('integrations.health.offlineTitle', { values: { name: 'GitHub' } })}
    >
      <TriangleAlert size={12} color="var(--text-muted)" />
      <span class="sb-gh-label">{$t('integrations.health.offline')}</span>
    </a>
  {:else}
    <!-- GitHub not connected: render nothing to keep the status bar clean -->
  {/if}
{:else}
  <!-- svelte-ignore a11y_no_static_element_interactions -->
  <div class="sb-gh" onkeydown={handleKeydown}>
    <!-- Assigned Issues -->
    <button
      class={['sb-gh-pill', { active: showIssues }]}
      bind:this={issuesBtn}
      onclick={toggleIssues}
      title={$t('widgets.ghAssigned') + ' — ' + $t('widgets.ghIssues')}
      aria-label={$t('widgets.ghAssigned') + ' — ' + $t('widgets.ghIssues')}
      aria-haspopup="dialog"
      aria-expanded={showIssues}
      aria-controls="sb-gh-issues-popover"
    >
      <CircleDot size={12} color="var(--accent)" />
      <span class="sb-gh-count">{openIssueCount ?? '–'}</span>
      <span class="sb-gh-label">{$t('widgets.ghIssues')}</span>
    </button>
    {#if showIssues}
      <div
        id="sb-gh-issues-popover"
        class="sb-gh-popover"
        role="dialog"
        aria-label="{$t('widgets.ghAssigned')} — {$t('widgets.ghIssues')}"
        transition:slide={{ duration: MOTION_DURATION.fade }}
      >
        <div class="sb-gh-popover-header">
          <span>{$t('widgets.ghAssigned')} — {$t('widgets.ghIssues')}</span>
          <button
            class="sb-gh-close"
            onclick={() => (showIssues = false)}
            aria-label={$t('common.close')}>×</button
          >
        </div>
        {#if loading}
          <div class="sb-gh-empty">{$t('widgets.ghUpdating')}</div>
        {:else if error}
          <div class="sb-gh-empty sb-gh-error">{error}</div>
        {:else if openIssues.length === 0}
          <div class="sb-gh-empty">{$t('widgets.ghNoPending')}</div>
        {:else}
          <ul class="sb-gh-list">
            {#each openIssues as issue (issue.id)}
              <li>
                <a href={issue.url} target="_blank" rel="noopener noreferrer external" class="sb-gh-item">
                  <span class="sb-gh-item-repo mono">{issue.repo}</span>
                  <span class="sb-gh-item-title">#{issue.number} — {issue.title}</span>
                </a>
              </li>
            {/each}
          </ul>
        {/if}
        <!-- #1662 — land on the in-app open-issues view (dashboard GitHub
             widget pre-filtered to assigned + open). -->
        <a
          class="sb-gh-viewall"
          href="{resolve('/')}?activity=github&ghType=issues&ghFilter=assigned&ghState=open"
          onclick={() => (showIssues = false)}>{$t('widgets.ghViewAll')}</a
        >
      </div>
    {/if}

    <!-- Assigned PRs -->
    <button
      class={['sb-gh-pill', { active: showPRs }]}
      bind:this={prsBtn}
      onclick={togglePRs}
      title={$t('widgets.ghAssigned') + ' — PRs'}
      aria-label={$t('widgets.ghAssigned') + ' — PRs'}
      aria-haspopup="dialog"
      aria-expanded={showPRs}
      aria-controls="sb-gh-prs-popover"
    >
      <GitPullRequest size={12} color="var(--success)" />
      <span class="sb-gh-count">{openPRCount ?? '–'}</span>
      <span class="sb-gh-label">PRs</span>
    </button>
    {#if showPRs}
      <div
        id="sb-gh-prs-popover"
        class="sb-gh-popover"
        role="dialog"
        aria-label="{$t('widgets.ghAssigned')} — PRs"
        transition:slide={{ duration: MOTION_DURATION.fade }}
      >
        <div class="sb-gh-popover-header">
          <span>{$t('widgets.ghAssigned')} — PRs</span>
          <button
            class="sb-gh-close"
            onclick={() => (showPRs = false)}
            aria-label={$t('common.close')}>×</button
          >
        </div>
        {#if loading}
          <div class="sb-gh-empty">{$t('widgets.ghUpdating')}</div>
        {:else if error}
          <div class="sb-gh-empty sb-gh-error">{error}</div>
        {:else if openPRs.length === 0}
          <div class="sb-gh-empty">{$t('widgets.ghNoPending')}</div>
        {:else}
          <ul class="sb-gh-list">
            {#each openPRs as pr (pr.id)}
              <li>
                <a href={pr.url} target="_blank" rel="noopener noreferrer external" class="sb-gh-item">
                  <span class="sb-gh-item-repo mono">{pr.repo}</span>
                  <span class="sb-gh-item-title"
                    >#{pr.number} — {pr.title}{#if pr.draft}
                      (draft){/if}</span
                  >
                </a>
              </li>
            {/each}
          </ul>
        {/if}
        <!-- #1662 — land on the in-app open-PRs view (dashboard GitHub
             widget pre-filtered to assigned + open). -->
        <a
          class="sb-gh-viewall"
          href="{resolve('/')}?activity=github&ghType=prs&ghFilter=assigned&ghState=open"
          onclick={() => (showPRs = false)}>{$t('widgets.ghViewAll')}</a
        >
      </div>
    {/if}

    <!-- Digest: PRs merged/closed + issues closed in the recent window. -->
    <button
      class={['sb-gh-pill', { active: showDigest, 'has-changes': digestCount > 0 }]}
      bind:this={digestBtn}
      onclick={() => (showDigest = !showDigest)}
      title={$t('widgets.ghDigestTitle')}
      aria-label={$t('widgets.ghDigestTitle')}
      aria-haspopup="dialog"
      aria-expanded={showDigest}
      aria-controls="sb-gh-digest-popover"
    >
      <History size={12} color={digestCount > 0 ? 'var(--xp)' : 'var(--text-muted)'} />
      <span class="sb-gh-count">{digestCount}</span>
      <span class="sb-gh-label">{$t('widgets.ghDigestBadge')}</span>
    </button>
    {#if showDigest}
      <div
        id="sb-gh-digest-popover"
        class="sb-gh-popover"
        role="dialog"
        aria-label={$t('widgets.ghDigestTitle')}
        transition:slide={{ duration: MOTION_DURATION.fade }}
      >
        <div class="sb-gh-popover-header">
          <span>{$t('widgets.ghDigestTitle')}</span>
          <button
            class="sb-gh-close"
            onclick={() => (showDigest = false)}
            aria-label={$t('common.close')}>×</button
          >
        </div>
        {#if loading}
          <div class="sb-gh-empty">{$t('widgets.ghUpdating')}</div>
        {:else if error}
          <div class="sb-gh-empty sb-gh-error">{error}</div>
        {:else if digestCount === 0}
          <div class="sb-gh-empty">{$t('widgets.ghNoChanges')}</div>
        {:else}
          <ul class="sb-gh-list">
            {#each recentMergedPRs as pr (pr.id)}
              <li>
                <a href={pr.url} target="_blank" rel="noopener noreferrer external" class="sb-gh-item">
                  <span class="sb-gh-item-repo mono">{pr.repo} · {fmtWhen(pr.merged_at)}</span>
                  <span class="sb-gh-item-title">
                    <GitMerge size={10} color="var(--xp)" />
                    #{pr.number} — {pr.title}
                    <em class="sb-gh-state merged">{$t('widgets.ghMerged')}</em>
                  </span>
                </a>
              </li>
            {/each}
            {#each recentClosedPRs as pr (pr.id)}
              <li>
                <a href={pr.url} target="_blank" rel="noopener noreferrer external" class="sb-gh-item">
                  <span class="sb-gh-item-repo mono">{pr.repo} · {fmtWhen(pr.closed_at ?? pr.updated_at)}</span>
                  <span class="sb-gh-item-title">
                    <GitPullRequest size={10} color="var(--text-muted)" />
                    #{pr.number} — {pr.title}
                    <em class="sb-gh-state closed">{$t('widgets.ghClosed')}</em>
                  </span>
                </a>
              </li>
            {/each}
            {#each recentClosedIssues as issue (issue.id)}
              <li>
                <a href={issue.url} target="_blank" rel="noopener noreferrer external" class="sb-gh-item">
                  <span class="sb-gh-item-repo mono">{issue.repo} · {fmtWhen(issue.closed_at ?? issue.updated_at)}</span>
                  <span class="sb-gh-item-title">
                    <CircleDot size={10} color="var(--text-muted)" />
                    #{issue.number} — {issue.title}
                    <em class="sb-gh-state closed">{$t('widgets.ghClosed')}</em>
                  </span>
                </a>
              </li>
            {/each}
          </ul>
        {/if}
      </div>
    {/if}
  </div>
{/if}

<style>
  .sb-gh {
    display: flex;
    align-items: center;
    gap: 6px;
    position: relative;
  }
  .sb-gh-pill {
    display: flex;
    align-items: center;
    gap: 4px;
    padding: 2px 8px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    color: var(--text-secondary);
    font-size: 10px;
    font-family: var(--font-mono);
    cursor: pointer;
    transition: all var(--t-fast);
  }
  .sb-gh-pill:hover {
    background: var(--surface-hover);
  }
  .sb-gh-pill.active {
    background: var(--surface-hover);
    border-color: var(--accent);
  }
  .sb-gh-count {
    font-weight: 700;
    color: var(--text-primary);
  }
  .sb-gh-label {
    color: var(--text-muted);
  }
  .sb-gh-popover {
    position: absolute;
    bottom: calc(100% + 6px);
    right: 0;
    width: 320px;
    max-height: 360px;
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
    z-index: var(--z-dropdown);
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }
  .sb-gh-popover-header {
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
  .sb-gh-close {
    background: transparent;
    border: none;
    color: var(--text-muted);
    cursor: pointer;
    font-size: 16px;
    line-height: 1;
    padding: 0 4px;
  }
  .sb-gh-close:hover {
    color: var(--text-primary);
  }
  .sb-gh-list {
    list-style: none;
    margin: 0;
    padding: 4px;
    overflow-y: auto;
    flex: 1;
  }
  .sb-gh-item {
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 6px 8px;
    border-radius: 4px;
    text-decoration: none;
    color: var(--text-primary);
    transition: background var(--t-fast);
  }
  .sb-gh-item:hover {
    background: var(--surface-hover);
  }
  .sb-gh-item-repo {
    font-size: 9px;
    color: var(--text-muted);
  }
  .sb-gh-item-title {
    font-size: 11px;
    line-height: 1.4;
    display: flex;
    align-items: center;
    gap: 4px;
    flex-wrap: wrap;
  }

  .sb-gh-pill.has-changes {
    border-color: color-mix(in srgb, var(--xp) 45%, var(--border));
  }

  .sb-gh-state {
    font-style: normal;
    font-size: 9px;
    padding: 0 5px;
    border-radius: 999px;
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }

  .sb-gh-state.merged {
    color: var(--xp);
    background: color-mix(in srgb, var(--xp) 15%, transparent);
  }

  .sb-gh-state.closed {
    color: var(--text-muted);
    background: color-mix(in srgb, var(--text-muted) 12%, transparent);
  }
  .sb-gh-viewall {
    display: block;
    padding: 8px 12px;
    border-top: 1px solid var(--border);
    font-size: 11px;
    font-family: var(--font-mono);
    color: var(--accent);
    text-decoration: none;
    text-align: center;
    flex-shrink: 0;
    transition: background var(--t-fast);
  }
  .sb-gh-viewall:hover {
    background: var(--surface-hover);
  }
  .sb-gh-viewall:focus-visible {
    outline: 1px solid var(--xp);
    outline-offset: -1px;
  }
  .sb-gh-empty {
    padding: 16px 12px;
    text-align: center;
    font-size: 11px;
    color: var(--text-muted);
  }
  .sb-gh-error {
    color: var(--error);
  }

  /* Muted offline pill (#2515): the sweep saw GitHub degrade — keep a
     quiet affordance instead of vanishing. */
  .sb-gh-offline {
    text-decoration: none;
    border-style: dashed;
    opacity: 0.75;
  }
  .sb-gh-offline:hover {
    opacity: 1;
  }

  /* Re-auth prompt (#2489) */
  .sb-gh-reauth {
    border-color: color-mix(in srgb, var(--warning, #f59e0b) 45%, var(--border));
  }
  .sb-gh-reauth .sb-gh-label {
    color: var(--warning, #f59e0b);
    font-weight: 600;
  }
  .sb-gh-reauth-body {
    padding: 10px 12px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .sb-gh-reauth-hint {
    margin: 0;
    font-size: 11px;
    line-height: 1.5;
    color: var(--text-muted);
  }
  .sb-gh-reauth-code {
    color: var(--accent);
    font-weight: 600;
    letter-spacing: 0.05em;
    margin-left: 4px;
  }
  .sb-gh-reconnect-btn {
    align-self: flex-start;
    background: var(--xp);
    color: var(--xp-contrast-text, var(--bg));
    border: none;
    border-radius: var(--r, 6px);
    padding: 5px 12px;
    font-size: 11px;
    font-weight: 600;
    cursor: pointer;
    transition: opacity var(--t-fast);
  }
  .sb-gh-reconnect-btn:hover:not(:disabled) {
    opacity: 0.88;
  }
  .sb-gh-reconnect-btn:disabled {
    opacity: 0.6;
    cursor: default;
  }
</style>
