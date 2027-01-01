<script lang="ts">
  import {
    Building2,
    Check,
    CircleCheckBig,
    Globe,
    Link,
    LoaderCircle,
    Lock,
    Plus,
    RefreshCw,
    Search,
    Star,
    TriangleAlert,
    UserRound,
  } from '$lib/icons';
  import ModalDialog from './ModalDialog.svelte';
  import CreateRepoModal from './CreateRepoModal.svelte';
  import { api } from '$lib/api';
  import { linkVaultRepo, refreshVaultGitStatus, vaultGit } from '$lib/stores/vaultGit';
  import { showNotification } from '$lib/stores/notifications';
  import { logger } from '$lib/utils/logger';
  import { t } from 'svelte-i18n';

  export interface PickerRepo {
    id: number;
    name: string;
    full_name: string;
    description?: string | null;
    private?: boolean;
    url?: string;
    default_branch?: string;
    stargazers_count?: number;
    updated_at?: string;
    color: string;
  }

  interface PickerOrg {
    login: string;
    id: number;
    avatar_url: string | null;
    avatarUrl: string | null;
    name: string | null;
  }

  interface Props {
    open?: boolean;
    onClose?: () => void;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onLinked?: (repo: PickerRepo) => void;
  }

  const { open = false, onClose, onLinked }: Props = $props();

  // Tab value: 'all' | 'personal' | `org:${login}`
  let activeTab = $state<string>('all');
  let searchQuery = $state('');
  let loading = $state(false);
  let loadError = $state('');
  let orgReauthNotice = $state(false);

  let personalRepos = $state<PickerRepo[]>([]);
  let orgs = $state<PickerOrg[]>([]);
  let orgReposMap = $state<Record<string, PickerRepo[]>>({});

  let linkingRepoId = $state<number | null>(null);
  let linkedConfirmation = $state<string | null>(null);
  let linkError = $state<{ repo: PickerRepo; message: string } | null>(null);

  // Create-from-zero (#2505): the picker also offers CreateRepoModal — the
  // backend init-repo endpoint creates + inits + links atomically, so a
  // success only needs a status refresh and a picker close.
  let createOpen = $state(false);
  let createDone = $state(false);
  let githubUsername = $state('');

  let fetchedForOpen = false;

  $effect(() => {
    if (open && !fetchedForOpen) {
      fetchedForOpen = true;
      void fetchRepositories();
    } else if (!open && fetchedForOpen) {
      fetchedForOpen = false;
      searchQuery = '';
      linkError = null;
      linkedConfirmation = null;
    }
  });

  function isReauthError(err: unknown): boolean {
    if (!err || typeof err !== 'object') return false;
    const status = (err as { status?: number }).status;
    if (status === 428) return true;
    const msg = err instanceof Error ? err.message : String(err);
    return msg.includes('reauth_required') || msg.includes('read:org');
  }

  const PAGE_SIZE = 100;
  const MAX_PAGES = 5;

  async function fetchAllPages(
    fetchPage: (_page: number, _perPage: number) => Promise<{ repos: PickerRepo[] }>
  ): Promise<PickerRepo[]> {
    const all: PickerRepo[] = [];
    for (let page = 1; page <= MAX_PAGES; page++) {
      const res = await fetchPage(page, PAGE_SIZE);
      const batch = res.repos || [];
      all.push(...batch);
      if (batch.length < PAGE_SIZE) break;
    }
    return all;
  }

  async function fetchRepositories() {
    loading = true;
    loadError = '';
    orgReauthNotice = false;
    linkError = null;

    try {
      const [reposResult, orgsResult] = await Promise.allSettled([
        fetchAllPages((page, perPage) => api.github.repos(page, perPage, { silent: true })),
        api.github.orgs({ silent: true }),
      ]);

      if (reposResult.status === 'fulfilled') {
        personalRepos = reposResult.value;
      } else {
        personalRepos = [];
        const reason = reposResult.reason;
        loadError =
          reason instanceof Error ? reason.message : $t('vaultGit.picker.loadError');
        logger.error('[RepoPicker] Failed to fetch personal repos:', reason);
      }

      if (orgsResult.status === 'fulfilled') {
        orgs = orgsResult.value.orgs || [];
        if (orgs.length > 0) {
          const perOrg = await Promise.allSettled(
            orgs.map(async (org) => {
              const repos = await fetchAllPages((page, perPage) =>
                api.github.orgRepos(org.login, page, perPage, { silent: true })
              );
              return { login: org.login, repos };
            })
          );
          const nextMap: Record<string, PickerRepo[]> = {};
          for (const entry of perOrg) {
            if (entry.status === 'fulfilled') {
              nextMap[entry.value.login] = entry.value.repos;
            } else {
              logger.error('[RepoPicker] Failed to fetch org repos:', entry.reason);
            }
          }
          orgReposMap = nextMap;
        } else {
          orgReposMap = {};
        }
      } else {
        orgs = [];
        orgReposMap = {};
        if (isReauthError(orgsResult.reason)) {
          orgReauthNotice = true;
          logger.info('[RepoPicker] GitHub token missing read:org scope; showing personal repos');
        } else {
          logger.error('[RepoPicker] Failed to fetch orgs:', orgsResult.reason);
        }
      }

      logger.info(
        `[RepoPicker] Loaded ${personalRepos.length} personal repos and ${orgs.length} orgs`
      );
    } finally {
      loading = false;
    }
  }

  const activeRepos = $derived.by((): PickerRepo[] => {
    if (activeTab === 'personal') {
      return personalRepos;
    }
    if (activeTab.startsWith('org:')) {
      const login = activeTab.slice(4);
      return orgReposMap[login] || [];
    }
    // 'all': personal + all org repos, deduplicated by id (fallback full_name)
    const seen: Record<string, true> = {};
    const combined: PickerRepo[] = [];
    const addUnique = (list: PickerRepo[]) => {
      for (const r of list) {
        const key = r.id ? String(r.id) : r.full_name;
        if (!seen[key]) {
          seen[key] = true;
          combined.push(r);
        }
      }
    };
    addUnique(personalRepos);
    for (const org of orgs) {
      addUnique(orgReposMap[org.login] || []);
    }
    return combined;
  });

  const filteredRepos = $derived.by((): PickerRepo[] => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return activeRepos;
    return activeRepos.filter((r) => {
      const nameMatch =
        r.full_name.toLowerCase().includes(q) || r.name.toLowerCase().includes(q);
      const descMatch = (r.description || '').toLowerCase().includes(q);
      return nameMatch || descMatch;
    });
  });

  function repoUrlFor(repo: PickerRepo): string {
    return repo.url || `https://github.com/${repo.full_name}`;
  }

  function isCurrentlyLinked(repo: PickerRepo): boolean {
    const current = $vaultGit.repoUrl;
    if (!current) return false;
    const norm = (u: string) => u.replace(/\.git$/, '').replace(/\/+$/, '').toLowerCase();
    return norm(current) === norm(repoUrlFor(repo));
  }

  function formatUpdated(iso?: string): string {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    const diffMs = Date.now() - d.getTime();
    const diffDays = Math.floor(diffMs / 86_400_000);
    if (diffDays <= 0) return $t('vaultGit.picker.updatedToday');
    if (diffDays === 1) return $t('vaultGit.picker.updatedYesterday');
    if (diffDays < 30) return $t('vaultGit.picker.updatedDaysAgo', { values: { days: diffDays } });
    return d.toLocaleDateString();
  }

  async function handleLink(repo: PickerRepo) {
    linkingRepoId = repo.id;
    linkError = null;
    linkedConfirmation = null;

    const url = repoUrlFor(repo);
    const res = await linkVaultRepo(url, repo.default_branch || null);
    linkingRepoId = null;

    if (res.ok) {
      linkedConfirmation = repo.full_name;
      logger.info('[RepoPicker] Linked repo:', repo.full_name);
      showNotification(
        $t('vaultGit.picker.linkedToast', { values: { repo: repo.full_name } }),
        'success'
      );
      onLinked?.(repo);
    } else {
      linkError = {
        repo,
        message: res.error || $t('vaultGit.picker.linkError'),
      };
      logger.error('[RepoPicker] Link failed for', repo.full_name, res.error);
    }
  }

  interface CreateResult {
    ok: boolean;
    pushed: boolean;
    repoUrl: string;
    fullName: string;
    branch: string;
  }

  async function openCreateRepo() {
    // Username only labels the personal-account option in the modal's owner
    // select — a failed status probe must not block repo creation.
    try {
      const status = await api.github.status({ silent: true });
      githubUsername = status.username || '';
    } catch {
      githubUsername = '';
    }
    createOpen = true;
  }

  async function handleCreateSuccess(result: CreateResult) {
    createDone = true;
    logger.info('[RepoPicker] Vault repo created and linked:', result.fullName);
    showNotification(
      result.pushed ? $t('createRepo.successPushed') : $t('createRepo.successCommitted'),
      'success'
    );
    await refreshVaultGitStatus(true);
  }

  function handleCreateClose() {
    createOpen = false;
    if (createDone) {
      // The repo is already linked server-side — leave the picker too.
      createDone = false;
      onClose?.();
    }
  }
</script>

<ModalDialog
  {open}
  title={$t('vaultGit.picker.title')}
  size="md"
  onClose={() => onClose?.()}
>
  <div class="rp-root">
    <!-- Scope tabs: All | Personal | Org tabs -->
    <div class="rp-tabs" role="tablist" aria-label={$t('vaultGit.picker.scopeTabs')}>
      <button
        type="button"
        role="tab"
        class={['rp-tab', { active: activeTab === 'all' }]}
        aria-selected={activeTab === 'all'}
        onclick={() => (activeTab = 'all')}
      >
        <span>{$t('vaultGit.picker.tabAll')}</span>
      </button>
      <button
        type="button"
        role="tab"
        class={['rp-tab', { active: activeTab === 'personal' }]}
        aria-selected={activeTab === 'personal'}
        onclick={() => (activeTab = 'personal')}
      >
        <UserRound size={12} />
        <span>{$t('vaultGit.picker.tabPersonal')}</span>
      </button>
      {#each orgs as org (org.login)}
        <button
          type="button"
          role="tab"
          class={['rp-tab', { active: activeTab === `org:${org.login}` }]}
          aria-selected={activeTab === `org:${org.login}`}
          onclick={() => (activeTab = `org:${org.login}`)}
        >
          {#if org.avatarUrl || org.avatar_url}
            <img
              class="rp-org-avatar"
              src={org.avatarUrl || org.avatar_url || ''}
              alt={org.login}
              loading="lazy"
              decoding="async"
            />
          {:else}
            <Building2 size={12} />
          {/if}
          <span>{org.login}</span>
        </button>
      {/each}
    </div>

    <!-- Search bar -->
    <div class="rp-search-wrap">
      <Search size={14} />
      <input
        type="search"
        class="rp-search"
        placeholder={$t('vaultGit.picker.searchPlaceholder')}
        aria-label={$t('vaultGit.picker.searchPlaceholder')}
        bind:value={searchQuery}
      />
    </div>

    {#if orgReauthNotice}
      <div class="rp-banner rp-banner-warn" role="status">
        <TriangleAlert size={13} />
        <span>{$t('vaultGit.picker.reauthOrgsHint')}</span>
      </div>
    {/if}

    {#if linkedConfirmation}
      <div class="rp-banner rp-banner-ok" role="status">
        <CircleCheckBig size={13} />
        <span>
          {$t('vaultGit.picker.linkedConfirmation', { values: { repo: linkedConfirmation } })}
        </span>
      </div>
    {/if}

    {#if linkError}
      <div class="rp-banner rp-banner-err" role="alert">
        <TriangleAlert size={13} />
        <span class="rp-banner-text">{linkError.message}</span>
        <button
          type="button"
          class="rp-retry-btn"
          onclick={() => linkError && handleLink(linkError.repo)}
          disabled={linkingRepoId !== null}
        >
          <RefreshCw size={11} />
          <span>{$t('vaultGit.picker.retry')}</span>
        </button>
      </div>
    {/if}

    <!-- Repository list -->
    <div class="rp-list" role="list">
      {#if loading}
        {#each [0, 1, 2, 3, 4] as idx (idx)}
          <div class="rp-skeleton-row" aria-hidden="true">
            <div class="rp-skeleton-main">
              <div class="m-skeleton rp-sk-title"></div>
              <div class="m-skeleton rp-sk-desc"></div>
            </div>
            <div class="m-skeleton rp-sk-btn"></div>
          </div>
        {/each}
      {:else if loadError && filteredRepos.length === 0}
        <div class="rp-empty">
          <TriangleAlert size={18} />
          <p>{loadError}</p>
          <button type="button" class="rp-retry-btn" onclick={fetchRepositories}>
            <RefreshCw size={12} />
            <span>{$t('vaultGit.picker.retry')}</span>
          </button>
        </div>
      {:else if filteredRepos.length === 0}
        <div class="rp-empty">
          <p>{$t('vaultGit.picker.empty')}</p>
        </div>
      {:else}
        {#each filteredRepos as repo (repo.id || repo.full_name)}
          <div class={['rp-row', { linked: isCurrentlyLinked(repo) }]} role="listitem">
            <div class="rp-row-info">
              <div class="rp-row-title">
                <span class="rp-vis-icon" title={repo.private ? 'Private' : 'Public'}>
                  {#if repo.private}
                    <Lock size={13} />
                  {:else}
                    <Globe size={13} />
                  {/if}
                </span>
                <span class="rp-full-name mono">{repo.full_name}</span>
              </div>
              {#if repo.description}
                <p class="rp-desc">{repo.description}</p>
              {/if}
              <div class="rp-meta mono">
                {#if typeof repo.stargazers_count === 'number'}
                  <span class="rp-meta-item">
                    <Star size={11} />
                    <span>{repo.stargazers_count}</span>
                  </span>
                {/if}
                {#if repo.default_branch}
                  <span class="rp-meta-item">{repo.default_branch}</span>
                {/if}
                {#if repo.updated_at}
                  <span class="rp-meta-item">{formatUpdated(repo.updated_at)}</span>
                {/if}
              </div>
            </div>

            <div class="rp-row-action">
              {#if isCurrentlyLinked(repo)}
                <span class="rp-linked-badge mono">
                  <Check size={12} />
                  <span>{$t('vaultGit.picker.linkedBadge')}</span>
                </span>
              {:else}
                <button
                  type="button"
                  class="rp-link-btn"
                  onclick={() => handleLink(repo)}
                  disabled={linkingRepoId !== null}
                >
                  {#if linkingRepoId === repo.id}
                    <LoaderCircle size={12} class="rp-spin" />
                    <span>{$t('vaultGit.picker.linking')}</span>
                  {:else}
                    <Link size={12} />
                    <span>{$t('vaultGit.picker.linkButton')}</span>
                  {/if}
                </button>
              {/if}
            </div>
          </div>
        {/each}
      {/if}
    </div>

    <!-- Create-from-zero entry point (#2505) -->
    <div class="rp-footer">
      <button type="button" class="rp-create-btn" onclick={openCreateRepo}>
        <Plus size={12} />
        <span>{$t('createRepo.button')}</span>
      </button>
    </div>
  </div>
</ModalDialog>

<CreateRepoModal
  open={createOpen}
  username={githubUsername}
  onClose={handleCreateClose}
  onSuccess={handleCreateSuccess}
/>

<style>
  .rp-root {
    display: flex;
    flex-direction: column;
    gap: var(--s3);
  }

  .rp-tabs {
    display: flex;
    align-items: center;
    gap: 4px;
    overflow-x: auto;
    padding-bottom: 2px;
  }

  .rp-tab {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 5px 10px;
    background: transparent;
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-secondary);
    font-size: 12px;
    font-family: var(--font-sans);
    cursor: pointer;
    white-space: nowrap;
    flex-shrink: 0;
    transition:
      background var(--t-fast),
      color var(--t-fast),
      border-color var(--t-fast);
  }
  .rp-tab:hover {
    background: var(--hover);
    color: var(--text-primary);
  }
  .rp-tab.active {
    background: var(--hover);
    border-color: var(--text-muted);
    color: var(--text-primary);
    font-weight: 500;
  }

  .rp-org-avatar {
    width: 14px;
    height: 14px;
    border-radius: 50%;
    object-fit: cover;
  }

  .rp-search-wrap {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 0 10px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-muted);
  }
  .rp-search-wrap:focus-within {
    border-color: var(--text-muted);
  }

  .rp-search {
    flex: 1;
    min-width: 0;
    border: none;
    background: transparent;
    padding: 8px 0;
    font-size: 12px;
    color: var(--text-primary);
    outline: none;
  }

  .rp-banner {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 10px;
    border-radius: var(--r);
    border: 1px solid var(--border);
    font-size: 11px;
    line-height: 1.4;
  }
  .rp-banner-text {
    flex: 1;
    min-width: 0;
  }
  .rp-banner-ok {
    background: color-mix(in srgb, var(--success, #22c55e) 12%, var(--surface));
    border-color: color-mix(in srgb, var(--success, #22c55e) 35%, transparent);
    color: var(--text-primary);
  }
  .rp-banner-warn {
    background: color-mix(in srgb, var(--warning, #f59e0b) 12%, var(--surface));
    border-color: color-mix(in srgb, var(--warning, #f59e0b) 35%, transparent);
    color: var(--text-secondary);
  }
  .rp-banner-err {
    background: color-mix(in srgb, var(--error, #ef4444) 12%, var(--surface));
    border-color: color-mix(in srgb, var(--error, #ef4444) 35%, transparent);
    color: var(--text-primary);
  }

  .rp-retry-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 4px 9px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-primary);
    font-size: 11px;
    font-family: var(--font-mono);
    cursor: pointer;
    white-space: nowrap;
  }
  .rp-retry-btn:hover:not(:disabled) {
    background: var(--hover);
  }
  .rp-retry-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .rp-list {
    display: flex;
    flex-direction: column;
    gap: 6px;
    max-height: 360px;
    overflow-y: auto;
    padding-right: 2px;
  }

  .rp-footer {
    display: flex;
    justify-content: flex-end;
  }

  .rp-create-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 5px 11px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-primary);
    font-size: 11px;
    font-family: var(--font-mono);
    cursor: pointer;
    white-space: nowrap;
    transition:
      background var(--t-fast),
      border-color var(--t-fast);
  }
  .rp-create-btn:hover {
    background: var(--hover);
    border-color: var(--text-muted);
  }

  .rp-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 10px 12px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    transition:
      border-color var(--t-fast),
      background var(--t-fast);
  }
  .rp-row:hover {
    background: var(--hover);
    border-color: var(--text-muted);
  }
  .rp-row.linked {
    border-color: color-mix(in srgb, var(--success, #22c55e) 45%, var(--border));
  }

  .rp-row-info {
    display: flex;
    flex-direction: column;
    gap: 4px;
    min-width: 0;
    flex: 1;
  }

  .rp-row-title {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
  }

  .rp-vis-icon {
    display: inline-flex;
    color: var(--text-muted);
    flex-shrink: 0;
  }

  .rp-full-name {
    font-size: 12px;
    font-weight: 500;
    color: var(--text-primary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .rp-desc {
    margin: 0;
    font-size: 11px;
    color: var(--text-secondary);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .rp-meta {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 10px;
    font-size: 10px;
    color: var(--text-muted);
  }

  .rp-meta-item {
    display: inline-flex;
    align-items: center;
    gap: 3px;
  }

  .rp-row-action {
    flex-shrink: 0;
  }

  .rp-link-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 5px 11px;
    background: var(--accent, var(--xp));
    border: none;
    border-radius: var(--r);
    color: var(--bg);
    font-size: 11px;
    font-family: var(--font-mono);
    font-weight: 500;
    cursor: pointer;
    white-space: nowrap;
    transition: opacity var(--t-fast);
  }
  .rp-link-btn:hover:not(:disabled) {
    opacity: 0.9;
  }
  .rp-link-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .rp-linked-badge {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 4px 8px;
    border-radius: var(--r);
    border: 1px solid color-mix(in srgb, var(--success, #22c55e) 40%, transparent);
    background: color-mix(in srgb, var(--success, #22c55e) 12%, transparent);
    color: var(--success, #22c55e);
    font-size: 11px;
  }

  .rp-empty {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 8px;
    padding: 36px 16px;
    color: var(--text-muted);
    font-size: 12px;
    text-align: center;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
  }
  .rp-empty p {
    margin: 0;
  }

  .rp-skeleton-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 12px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
  }
  .rp-skeleton-main {
    display: flex;
    flex-direction: column;
    gap: 6px;
    flex: 1;
  }
  .rp-sk-title {
    height: 13px;
    width: 48%;
    border-radius: 3px;
  }
  .rp-sk-desc {
    height: 10px;
    width: 72%;
    border-radius: 3px;
  }
  .rp-sk-btn {
    height: 26px;
    width: 64px;
    border-radius: var(--r);
  }

  .rp-root :global(.rp-spin) {
    animation: rp-spin 1s linear infinite;
  }

  @keyframes rp-spin {
    from {
      transform: rotate(0deg);
    }
    to {
      transform: rotate(360deg);
    }
  }

  @media (max-width: 520px) {
    .rp-row {
      flex-direction: column;
      align-items: stretch;
    }
    .rp-row-action {
      display: flex;
      justify-content: flex-end;
    }
  }
</style>
