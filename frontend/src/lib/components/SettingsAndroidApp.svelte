<script lang="ts">
  // Settings → Mobile app: Android download card (#2785). The APK ships as an
  // asset on the GitHub release — the releases API is polled client-side (no
  // api/ changes) and the card resolves to one of three honest states:
  //   • release with a *.apk asset → direct download button
  //   • release without an APK (or fetch failure) → "coming soon" hint + link
  //     to the releases page, never a dead button
  // The first APK release published by CI makes the button work automatically.
  import { onMount } from 'svelte';
  import { t } from 'svelte-i18n';
  import { Download, ExternalLink, Smartphone } from '$lib/icons';
  import { logger } from '$lib/utils/logger';

  interface ReleaseAsset {
    name: string;
    browser_download_url: string;
  }
  interface ReleaseInfo {
    tag_name: string;
    name: string;
    html_url: string;
    assets?: ReleaseAsset[];
  }

  const RELEASES_API = 'https://api.github.com/repos/Axel-DaMage/joidy/releases/latest';
  const RELEASES_PAGE = 'https://github.com/Axel-DaMage/joidy/releases';
  const CACHE_TTL_MS = 5 * 60 * 1000;

  // Module-level cache: the section remounts on every visit — refetch at most
  // every few minutes so GitHub's unauthenticated rate limit holds.
  let releaseCache: { at: number; release: ReleaseInfo | null } | null = null;

  type LoadState = 'loading' | 'ready' | 'error';
  let loadState = $state<LoadState>('loading');
  let release = $state<ReleaseInfo | null>(null);

  const apkAsset = $derived(
    release?.assets?.find((a) => a.name.toLowerCase().endsWith('.apk')) ?? null
  );
  const releasesUrl = $derived(release?.html_url ?? RELEASES_PAGE);

  onMount(async () => {
    if (releaseCache && Date.now() - releaseCache.at < CACHE_TTL_MS) {
      release = releaseCache.release;
      loadState = release ? 'ready' : 'error';
      return;
    }
    try {
      const res = await fetch(RELEASES_API, {
        headers: { Accept: 'application/vnd.github+json' },
      });
      if (!res.ok) throw new Error(`GitHub releases API answered ${res.status}`);
      release = (await res.json()) as ReleaseInfo;
      loadState = 'ready';
    } catch (e) {
      release = null;
      loadState = 'error';
      logger.warn('Failed to fetch latest release:', e);
    }
    releaseCache = { at: Date.now(), release };
  });
</script>

<div class="dl-block">
  <div class="dl-card">
    <div class="dl-info">
      <Smartphone size={18} />
      <div class="dl-meta">
        <span class="dl-name">{$t('settings.mobile.androidTitle')}</span>
        {#if release?.tag_name}
          <span class="dl-version mono">{release.tag_name}</span>
        {/if}
      </div>
    </div>
    {#if loadState === 'ready' && apkAsset}
      <!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- external GitHub URL -->
      <a class="intg-btn" href={apkAsset.browser_download_url}>
        <Download size={11} /> {$t('settings.mobile.downloadApk')}
      </a>
    {:else if loadState === 'loading'}
      <span class="dl-status">{$t('settings.mobile.checkingRelease')}</span>
    {:else}
      <!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- external GitHub URL -->
      <a class="intg-btn ghost" href={releasesUrl} target="_blank" rel="noopener noreferrer">
        <ExternalLink size={11} /> {$t('settings.mobile.viewReleases')}
      </a>
    {/if}
  </div>
  {#if loadState === 'ready' && !apkAsset}
    <p class="hint">{$t('settings.mobile.apkComingSoon')}</p>
  {:else if loadState === 'error'}
    <p class="hint">{$t('settings.mobile.releaseUnavailable')}</p>
  {/if}
</div>

<style>
  .dl-block {
    display: flex;
    flex-direction: column;
    gap: var(--s2);
  }

  .dl-card {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--s3);
    padding: var(--s3);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r);
    flex-wrap: wrap;
  }

  .dl-info {
    display: flex;
    align-items: center;
    gap: var(--s3);
    color: var(--xp, var(--accent));
  }

  .dl-meta {
    display: flex;
    flex-direction: column;
    gap: 2px;
  }

  .dl-name {
    font-size: 12px;
    font-weight: 600;
    color: var(--text-primary);
  }

  .dl-version {
    font-size: 10px;
    color: var(--text-muted);
    letter-spacing: 0.06em;
  }

  .dl-status {
    font-size: 11px;
    font-family: var(--font-mono);
    color: var(--text-muted);
  }

  .hint {
    font-size: 11px;
    color: var(--text-muted);
    line-height: 1.6;
    margin: 0;
  }
</style>
