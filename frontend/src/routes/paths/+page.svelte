<script lang="ts">
  // /paths — Learning Paths global view (#2718, epic #2713): every visible
  // path as a card with live per-user progress, plus the cross-path study
  // frontier ("next up"). Dev-mode gated like /ai, /skills (#1492).
  import { resolve } from '$app/paths';
  import { t } from 'svelte-i18n';
  import { api, type LearnFrontierItem, type LearnGlobalGraph } from '$lib/api';
  import { devMode } from '$lib/stores/settings';
  import DynamicIcon from '$lib/components/DynamicIcon.svelte';
  import EmptyState from '$lib/components/EmptyState.svelte';
  import { Route, RefreshCw, ArrowRight } from '$lib/icons';
  import { logger } from '$lib/utils/logger';
  import { staggerStyle } from '$lib/utils/motion';

  let data = $state<LearnGlobalGraph | null>(null);
  let frontier = $state<LearnFrontierItem[]>([]);
  let loading = $state(true);
  let loadError = $state(false);

  async function load() {
    loading = true;
    loadError = false;
    try {
      [data, frontier] = await Promise.all([api.learn.graph(), api.learn.next(8)]);
    } catch (e) {
      logger.error('[paths] load failed:', e);
      loadError = true;
    } finally {
      loading = false;
    }
  }

  $effect(() => {
    if (!$devMode) return;
    void load();
  });
</script>

<svelte:head>
  <title>{$t('learn.pageTitle')}</title>
</svelte:head>

<div class="paths-page">
  {#if !$devMode}
    <div class="paths-empty card">
      <Route size={28} color="var(--border)" />
      <p>{$t('learn.construction')}</p>
      <p class="caption">{$t('learn.constructionHint')}</p>
    </div>
  {:else if loading}
    <div class="paths-loading caption">{$t('learn.loading')}</div>
  {:else if loadError || !data}
    <div class="paths-empty card">
      <p>{$t('learn.loadError')}</p>
      <button class="btn" onclick={load}>
        <RefreshCw size={13} />
        {$t('common.retry')}
      </button>
    </div>
  {:else}
    <header class="paths-header">
      <div>
        <h3>{$t('learn.pageTitle')}</h3>
        <span class="caption">
          {$t('learn.totals', {
            values: { concepts: data.totals.concepts, mastered: data.totals.mastered, available: data.totals.available },
          })}
        </span>
      </div>
    </header>

    <div class="paths-body">
      {#if data.paths.length === 0}
        <EmptyState title={$t('learn.empty')} message={$t('learn.emptyHint')}>
          {#snippet icon()}<Route size={28} />{/snippet}
        </EmptyState>
      {:else}
        {#if frontier.length > 0}
          <section class="frontier">
            <div class="frontier-head label">{$t('learn.nextUp')}</div>
            <div class="frontier-list">
              {#each frontier as item (item.id)}
                <a
                  class="frontier-chip"
                  href="{resolve('/paths/[slug]', { slug: item.path_slug })}?focus={item.id}"
                  title={item.title}
                >
                  <span class="frontier-path caption">{item.path_title}</span>
                  <span class="frontier-title">{item.title}</span>
                  <ArrowRight size={11} />
                </a>
              {/each}
            </div>
          </section>
        {/if}

        <section class="paths-grid">
          {#each data.paths as p, i (p.id)}
            <a
              class="path-card m-rise"
              href={resolve('/paths/[slug]', { slug: p.slug })}
              style={staggerStyle(i)}
            >
              <div class="path-icon"><DynamicIcon name={p.icon ?? 'route'} size={18} /></div>
              <div class="path-info">
                <span class="path-title">{p.title}</span>
                {#if p.domain}<span class="caption">{p.domain}</span>{/if}
                {#if p.description}<p class="path-desc caption">{p.description}</p>{/if}
              </div>
              <div class="path-progress">
                <div class="progress-bar">
                  <div class="progress-fill" style="width: {p.progress_pct}%"></div>
                </div>
                <div class="path-stats caption">
                  <span class="mono">
                    {$t('learn.masteredProgress', { values: { mastered: p.mastered_count, total: p.total_concepts } })}
                  </span>
                  {#if p.available_count > 0}
                    <span class="avail-count">{$t('learn.availableNow', { values: { count: p.available_count } })}</span>
                  {/if}
                </div>
              </div>
              <span class="path-cta">
                {$t('learn.continue')}
                <ArrowRight size={12} />
              </span>
            </a>
          {/each}
        </section>
      {/if}
    </div>
  {/if}
</div>

<style>
  .paths-page {
    display: flex;
    flex-direction: column;
    height: 100%;
    overflow: hidden;
  }

  .paths-loading {
    margin: auto;
    color: var(--text-muted);
  }

  .paths-empty {
    margin: auto;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s2);
    padding: var(--s6);
    color: var(--text-secondary);
    text-align: center;
  }

  .paths-empty .btn {
    display: inline-flex;
    align-items: center;
    gap: var(--s1_5);
  }

  .paths-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: var(--s4) var(--s5);
    border-bottom: 1px solid var(--border);
    flex-shrink: 0;
  }

  .paths-header h3 {
    font-size: 14px;
    font-weight: 400;
    color: var(--text-secondary);
    margin-bottom: 2px;
  }

  .paths-body {
    flex: 1;
    overflow-y: auto;
    padding: var(--s3);
  }

  .frontier {
    margin-bottom: var(--s4);
  }

  .frontier-head {
    color: var(--text-muted);
    margin-bottom: var(--s2);
  }

  .frontier-list {
    display: flex;
    flex-wrap: wrap;
    gap: var(--s2);
  }

  .frontier-chip {
    display: inline-flex;
    align-items: center;
    gap: var(--s2);
    padding: var(--s1_5) var(--s3);
    border: 1px solid var(--border);
    border-radius: var(--r-full);
    background: var(--surface);
    color: var(--text-primary);
    text-decoration: none;
    font-size: 12px;
    transition: border-color var(--t-fast), color var(--t-fast);
    max-width: 320px;
  }

  .frontier-chip:hover {
    border-color: var(--accent);
  }

  .frontier-chip .frontier-path {
    color: var(--accent);
    font-size: 10px;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    white-space: nowrap;
  }

  .frontier-chip .frontier-title {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .paths-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
    gap: var(--s3);
  }

  .path-card {
    display: grid;
    grid-template-columns: auto 1fr;
    grid-template-rows: 1fr auto;
    gap: var(--s2) var(--s3);
    padding: var(--s3);
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    text-decoration: none;
    transition: border-color var(--t-fast), transform var(--t-fast);
  }

  .path-card:hover {
    border-color: var(--accent-border, var(--accent));
  }

  .path-icon {
    width: 36px;
    height: 36px;
    display: flex;
    align-items: center;
    justify-content: center;
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--accent);
    background: var(--elevated);
  }

  .path-info {
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }

  .path-title {
    font-size: 14px;
    color: var(--text-primary);
    font-weight: 500;
  }

  .path-desc {
    overflow: hidden;
    display: -webkit-box;
    line-clamp: 2;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    margin: 0;
  }

  .path-progress {
    grid-column: 1 / -1;
    display: flex;
    flex-direction: column;
    gap: var(--s1);
  }

  .progress-bar {
    height: 4px;
    border-radius: var(--r-full);
    background: var(--elevated);
    overflow: hidden;
  }

  .progress-fill {
    height: 100%;
    border-radius: var(--r-full);
    background: var(--accent);
    transition: width var(--t-normal);
  }

  .path-stats {
    display: flex;
    justify-content: space-between;
    color: var(--text-muted);
  }

  .avail-count {
    color: var(--accent);
  }

  .path-cta {
    grid-column: 1 / -1;
    display: inline-flex;
    align-items: center;
    gap: var(--s1);
    font-size: 11px;
    font-family: var(--font-mono);
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--accent);
  }

  /* ── Responsive ── */
  @media (max-width: 768px) {
    .paths-header {
      padding: var(--s3);
    }
    .paths-grid {
      grid-template-columns: 1fr;
    }
    .frontier-chip {
      max-width: 100%;
    }
  }
</style>
