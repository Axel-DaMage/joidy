<script lang="ts">
  import { onMount } from 'svelte';
  import { SvelteDate } from 'svelte/reactivity';
  import TopicClusters from '$lib/components/TopicClusters.svelte';
  import { graphData, graphLoading, loadGraph, selectedTag } from '$lib/stores/graph';
  import BetaBanner from '$lib/components/BetaBanner.svelte';
  import type { GraphNode, GraphEdge } from '$lib/api';
  import { logger } from '$lib/utils/logger';
  import { localDayKey } from '$lib/utils/date';
  import { t } from 'svelte-i18n';

  // Lazy-load the heavy graph component (d3 + force-graph, 1300+ lines) so it
  // is split into a separate chunk and only downloaded when the user actually
  // opens the graph page (#347). A failed chunk must surface an error + retry
  // instead of an infinite "Cargando grafo…" (#1459).
  let KnowledgeGraphForce = $state<typeof import('$lib/components/KnowledgeGraphForce.svelte').default | null>(null);
  let graphChunkError = $state(false);
  let graphChunkLoading = $state(false);
  function loadGraphComponent() {
    if (KnowledgeGraphForce || graphChunkLoading) return;
    graphChunkLoading = true;
    graphChunkError = false;
    import('$lib/components/KnowledgeGraphForce.svelte')
      .then((m) => (KnowledgeGraphForce = m.default))
      .catch((err) => {
        logger.error('[graph] KnowledgeGraphForce chunk failed:', err);
        graphChunkError = true;
      })
      .finally(() => (graphChunkLoading = false));
  }
  $effect(() => {
    if (!KnowledgeGraphForce && !graphChunkError) loadGraphComponent();
  });

  let containerEl = $state<HTMLDivElement>();
  let w = $state(800), h = $state(600);

  // Timeline filter (#373) — filter notes by date range
  let dateFilterEnabled = $state(false);
  let dateRange = $state(365); // days back from today
  let graphSearch = $state('');
  // Debounced mirror — filtering the full node/edge set on every keystroke
  // restarts the force simulation per character (#1311).
  let graphSearchDebounced = $state('');
  $effect(() => {
    const q = graphSearch;
    const timer = setTimeout(() => {
      graphSearchDebounced = q;
    }, 300);
    return () => clearTimeout(timer);
  });

  const noteCount = $derived($graphData.nodes.filter((n: GraphNode) => n.type === 'note').length);
  const tagCount = $derived($graphData.nodes.filter((n: GraphNode) => n.type === 'tag').length);
  const linkCount = $derived($graphData.edges.filter((e: GraphEdge) => e.type === 'linked').length);
  const taggedCount = $derived($graphData.edges.filter((e: GraphEdge) => e.type === 'tagged').length);

  // Filtered graph data based on timeline and search (#373)
  const filteredGraphData = $derived.by(() => {
    if (!dateFilterEnabled && !graphSearchDebounced) return $graphData;

    const cutoff = new SvelteDate();
    cutoff.setDate(cutoff.getDate() - dateRange);
    const cutoffStr = localDayKey(cutoff);
    const searchLower = graphSearchDebounced.toLowerCase();

    let nodes = $graphData.nodes.filter((n: GraphNode) => {
      if (n.type !== 'note') return true; // always keep tags/unresolved stubs
      // Compare against the note's updated_at — the old `n.path < cutoffStr`
      // check compared a vault path to an ISO date lexicographically, so the
      // timeline slider never actually filtered anything (#1305).
      if (dateFilterEnabled && (!n.updated_at || n.updated_at < cutoffStr)) return false;
      if (graphSearchDebounced) {
        const name = (n.title || n.name || '').toLowerCase();
        if (!name.includes(searchLower)) return false;
      }
      return true;
    });

    const visibleIds = new Set(nodes.map(n => n.id));
    const edges = $graphData.edges.filter(
      (e: GraphEdge) => visibleIds.has(e.source) && visibleIds.has(e.target)
    );

    // Remove tags with no connections after filtering
    const connectedTagIds = new Set(edges.filter(e => e.type === 'tagged').map(e => e.target));
    nodes = nodes.filter(n => n.type !== 'tag' || connectedTagIds.has(n.id));

    return { nodes, edges };
  });

  onMount(() => {
    void loadGraph();
    if (!containerEl) return;

    const ro = new ResizeObserver(entries => {
      for (const e of entries) {
        w = e.contentRect.width;
        h = e.contentRect.height;
      }
    });

    ro.observe(containerEl);
    return () => ro.disconnect();
  });
</script>

<svelte:head>
  <title>{$t('graph.pageTitle')}</title>
</svelte:head>

<div class="graph-page">
  <BetaBanner />
  <div class="graph-header">
    <div>
      <h3>{$t('graph.title')}</h3>
      <span class="stats">
        <span class="stat"><span class="dot note"></span>{noteCount} {$t('home.notes')}</span>
        <span class="stat"><span class="dot tag"></span>{$t('graph.tagCount', { values: { count: tagCount } })}</span>
        <span class="stat">{$t('graph.linkCount', { values: { count: linkCount } })}</span>
        <span class="stat">{taggedCount} {$t('analytics.tags')}</span>
      </span>
    </div>
    {#if $selectedTag !== null}
      <button class="btn btn-ghost" onclick={() => selectedTag.set(null)}>
        {$t('graph.clearSelection')}
      </button>
    {/if}
  </div>

  <!-- Timeline filter + search (#373) -->
  <div class="graph-controls">
    <div class="control-group">
      <label class="control-toggle">
        <input type="checkbox" bind:checked={dateFilterEnabled} />
        <span class="caption">{$t('graph.timeline')}</span>
      </label>
      {#if dateFilterEnabled}
        <input
          type="range"
          min="7"
          max="365"
          step="7"
          bind:value={dateRange}
          class="timeline-slider"
          aria-label={$t('graph.timelineDays')}
        />
        <span class="caption mono">{dateRange}d</span>
      {/if}
    </div>
    <input
      type="text"
      class="graph-search-input"
      placeholder={$t('graph.searchPlaceholder')}
      aria-label={$t('graph.searchPlaceholder')}
      bind:value={graphSearch}
    />
  </div>

  <div class="graph-container" bind:this={containerEl}>
    {#if $graphLoading}
      <div class="loading-state caption">{$t('graph.loading')}</div>
    {:else if filteredGraphData.nodes.length === 0}
      <div class="loading-state caption">
        {#if $graphData.nodes.length === 0}
          {$t('graph.noData')}
        {:else}
          {$t('graph.noResults')}
        {/if}
      </div>
    {:else if KnowledgeGraphForce}
      <KnowledgeGraphForce width={w} height={h} focusId={$selectedTag} data={filteredGraphData} />
    {:else if graphChunkError}
      <div class="loading-state caption chunk-error">
        <span>{$t('common.loadFailed')}</span>
        <button class="btn btn-ghost" onclick={loadGraphComponent}>{$t('common.retry')}</button>
      </div>
    {:else}
      <div class="loading-state caption">{$t('graph.loading')}</div>
    {/if}
  </div>

  <div class="graph-legend caption">
    <span class="legend-item"><span class="line solid"></span>{$t('graph.legendHierarchy')}</span>
    <span class="legend-item"><span class="line dashed"></span>{$t('graph.legendCooccurrence')}</span>
    <span class="legend-item"><span class="line linked"></span>{$t('graph.legendLinked')}</span>
    <span class="legend-item"><span class="dot note"></span>{$t('graph.legendNote')}</span>
    <span class="legend-item"><span class="dot tag"></span>{$t('graph.legendTag')}</span>
    <span class="legend-hint">{$t('graph.legendHint')}</span>
  </div>

  <TopicClusters />
</div>

<style>
  .graph-page {
    display: flex;
    flex-direction: column;
    height: 100%;
    overflow: hidden;
  }

  .graph-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: var(--s4) var(--s5);
    border-bottom: 1px solid var(--border);
    flex-shrink: 0;
  }

  .graph-header h3 {
    font-size: 14px;
    font-weight: 400;
    color: var(--text-secondary);
    margin-bottom: 4px;
  }

  .stats {
    display: flex;
    gap: var(--s4);
    font-size: 11px;
    font-family: var(--font-mono);
    color: var(--text-muted);
  }

  .stat {
    display: flex;
    align-items: center;
    gap: 4px;
  }

  .dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
  }

  .dot.note { background: var(--text-secondary); }
  .dot.tag {
    background: var(--text-muted);
    /* Non-color cue: tags shown as squares, notes as circles (#1309, WCAG 1.4.1) */
    border-radius: 0;
  }

  .graph-container {
    flex: 1;
    overflow: hidden;
    position: relative;
    min-height: 0;
    background: var(--bg);
    z-index: var(--z-sticky); /* Ensure graph content (incl. settings panel) is above the nav sidebar (#274) */
  }

  .loading-state {
    position: absolute;
    top: 50%;
    left: 50%;
    transform: translate(-50%, -50%);
    color: var(--text-muted);
  }

  .chunk-error {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 10px;
  }

  .graph-legend {
    display: flex;
    gap: var(--s5);
    padding: var(--s3) var(--s5);
    border-top: 1px solid var(--border);
    color: var(--text-muted);
    flex-shrink: 0;
    font-family: var(--font-mono);
    font-size: 10px;
    flex-wrap: wrap;
    align-items: center;
  }

  .graph-controls {
    display: flex;
    align-items: center;
    gap: 16px;
    padding: 8px 16px;
    border-bottom: 1px solid var(--border);
    flex-shrink: 0;
  }

  .control-group {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .control-toggle {
    display: flex;
    align-items: center;
    gap: 4px;
    cursor: pointer;
  }

  .control-toggle input {
    cursor: pointer;
  }

  .timeline-slider {
    width: 120px;
    accent-color: var(--xp);
  }

  .graph-search-input {
    flex: 1;
    max-width: 200px;
    padding: 4px 8px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--elevated);
    color: var(--text-primary);
    font-size: 12px;
    outline: none;
  }

  .graph-search-input:focus {
    border-color: var(--accent);
  }
  .graph-search-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }

  .graph-search-input::placeholder {
    color: var(--text-muted);
  }

  .legend-item {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .line {
    width: 16px;
    height: 1px;
    display: inline-block;
  }

  .line.solid { background: var(--border); }
  .line.dashed {
    background: transparent;
    border-top: 1px dashed var(--text-muted);
  }
  .line.linked { background: var(--accent); }

  .legend-hint {
    margin-left: auto;
    color: var(--text-muted);
    opacity: 0.7;
  }

  /* ── Responsive ── */
  @media (max-width: 768px) {
    .graph-header {
      flex-direction: column;
      align-items: flex-start;
      gap: var(--s2);
      padding: var(--s3) var(--s3);
    }

    .graph-header h3 {
      font-size: 13px;
    }

    .stats {
      flex-wrap: wrap;
      gap: var(--s2);
      font-size: 10px;
    }

    .graph-legend {
      gap: var(--s3);
      padding: var(--s2) var(--s3);
      font-size: 9px;
    }

    .legend-hint {
      width: 100%;
      margin-left: 0;
      margin-top: var(--s1);
    }
  }

  @media (max-width: 480px) {
    .graph-header {
      padding: var(--s2) var(--s2);
    }

    .stats {
      gap: var(--s1);
    }

    .graph-legend {
      gap: var(--s2);
      padding: var(--s1) var(--s2);
    }
  }
</style>
