<script lang="ts">
  // /paths/[slug] — per-path DAG canvas (#2718, epic #2713): the full
  // prerequisite DAG with pan/zoom/drag physics, progressive disclosure of
  // mastered subtrees (session-only collapse set), a keyboard-reachable
  // node list (a11y fallback) and the study-session overlay panel (#2719)
  // — managed note, checklist, focus timer and mastery actions.
  import { onMount } from 'svelte';
  import { SvelteMap, SvelteSet } from 'svelte/reactivity';
  import { page } from '$app/state';
  import { resolve } from '$app/paths';
  import { afterNavigate, replaceState } from '$app/navigation';
  import { t } from 'svelte-i18n';
  import {
    api,
    type LearnConceptDetail,
    type LearnNode,
    type LearnPathGraph,
  } from '$lib/api';
  import { devMode } from '$lib/stores/settings';
  import { applyGamificationResult } from '$lib/stores/gamification';
  import DynamicIcon from '$lib/components/DynamicIcon.svelte';
  import LearnStudyPanel from '$lib/components/LearnStudyPanel.svelte';
  import { ArrowLeft, Check, Route, Search, X, RefreshCw } from '$lib/icons';
  import { logger } from '$lib/utils/logger';
  import {
    applyCollapse,
    defaultCollapsed,
    revealNode,
  } from '$lib/utils/learnGraph';

  // Lazy-load the heavy DAG canvas (d3-force) — split chunk like SkillTree
  // (#347); a failed chunk surfaces an error + retry, never an infinite
  // loader (#1459).
  let LearningGraph = $state<typeof import('$lib/components/LearningGraph.svelte').default | null>(null);
  let graphChunkError = $state(false);
  let graphChunkLoading = $state(false);
  function loadGraphComponent() {
    if (LearningGraph || graphChunkLoading) return;
    graphChunkLoading = true;
    graphChunkError = false;
    import('$lib/components/LearningGraph.svelte')
      .then((m) => (LearningGraph = m.default))
      .catch((err) => {
        logger.error('[paths] LearningGraph chunk failed:', err);
        graphChunkError = true;
      })
      .finally(() => (graphChunkLoading = false));
  }
  $effect(() => {
    if ($devMode && !LearningGraph && !graphChunkError) loadGraphComponent();
  });

  let slug = $state('');
  let graph = $state<LearnPathGraph | null>(null);
  let loading = $state(true);
  let loadError = $state(false);
  let notFound = $state(false);

  // Session-only collapse state (#2718: collapse is manual, per-session):
  // defaults from defaultCollapsed() unless the user toggled a node.
  let userOverrides = new SvelteMap<number, boolean>();
  let collapsed = $state<Set<number>>(new Set());

  let selectedId = $state<number | null>(null);
  let detail = $state<LearnConceptDetail | null>(null);
  let detailLoading = $state(false);
  let mutating = $state(false);
  let mutationError = $state('');

  let searchQuery = $state('');
  let stateFilter = $state<string | null>(null);
  let focusSeq = $state(0);
  let focusId = $state<number | null>(null);
  let pendingFocus = $state<number | null>(null);

  const STATE_ORDER = ['available', 'mastered', 'locked'] as const;

  const visibleNodes = $derived(graph ? applyCollapse(graph.nodes, graph.edges, collapsed).nodes : []);
  const hiddenIds = $derived(new Set(graph?.nodes.map((n) => n.id).filter((id) => !visibleNodes.some((v) => v.id === id)) ?? []));

  const filteredNodes = $derived.by(() => {
    if (!graph) return [] as LearnNode[];
    const q = searchQuery.trim().toLowerCase();
    return [...graph.nodes]
      .filter((n) => !q || n.title.toLowerCase().includes(q) || n.slug.toLowerCase().includes(q))
      .filter((n) => !stateFilter || n.state === stateFilter)
      .sort((a, b) => {
        const sa = STATE_ORDER.indexOf(a.state as (typeof STATE_ORDER)[number]);
        const sb = STATE_ORDER.indexOf(b.state as (typeof STATE_ORDER)[number]);
        return (sa === -1 ? 99 : sa) - (sb === -1 ? 99 : sb) || a.title.localeCompare(b.title);
      });
  });

  function recomputeCollapsed() {
    if (!graph) return;
    const next = defaultCollapsed(graph.nodes, graph.edges);
    for (const [id, v] of userOverrides) {
      if (v) next.add(id);
      else next.delete(id);
    }
    collapsed = next;
  }

  /** Commit a user-initiated collapsed set: recompute `userOverrides` as the
   * diff against the defaults so refresh/re-derivation reproduces it. */
  function applyCollapsed(next: Set<number>) {
    if (!graph) return;
    const defaults = defaultCollapsed(graph.nodes, graph.edges);
    const overrides = new SvelteMap<number, boolean>();
    for (const n of graph.nodes) {
      const inNext = next.has(n.id);
      if (inNext !== defaults.has(n.id)) overrides.set(n.id, inNext);
    }
    userOverrides = overrides;
    collapsed = next;
  }

  async function load() {
    if (!slug) return;
    loading = true;
    loadError = false;
    notFound = false;
    try {
      graph = await api.learn.pathGraph(slug);
      recomputeCollapsed();
      if (pendingFocus !== null) {
        const target = pendingFocus;
        pendingFocus = null;
        if (graph.nodes.some((n) => n.id === target)) jumpTo(target, true);
      }
    } catch (e) {
      logger.error('[paths] graph load failed:', e);
      const status = (e as { status?: number }).status;
      if (status === 404) notFound = true;
      else loadError = true;
    } finally {
      loading = false;
    }
  }

  /** Refetch after mastery mutations — the API propagates availability, so
   * node states must come back from the server, not be guessed locally. */
  async function reloadGraph() {
    try {
      graph = await api.learn.pathGraph(slug);
      recomputeCollapsed();
      if (selectedId !== null) {
        detail = await api.learn.openConcept(selectedId).catch(() => detail);
      }
    } catch (e) {
      logger.error('[paths] graph reload failed:', e);
    }
  }

  function toggleCollapse(id: number) {
    const next = new SvelteSet(collapsed);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    applyCollapsed(next);
  }

  /** Focus a node: expand collapsed ancestors covering it (the jump is an
   * explicit ask to see the node — the reveal wins over user collapses),
   * then pan. */
  function jumpTo(id: number, openDetail = false) {
    if (!graph) return;
    applyCollapsed(revealNode(graph.nodes, graph.edges, collapsed, id));
    focusId = id;
    focusSeq += 1;
    if (openDetail) selectNode(id);
  }

  /** Keep the deep-linkable `?concept=` param in sync with the selection —
   * a copied URL re-opens the same study panel (#2719). Shallow
   * `replaceState` only: it must not re-fire navigation callbacks (the
   * calendar page documents the same Kit 3 contract). */
  function syncConceptParam(id: number | null) {
    if (typeof window === 'undefined') return;
    const url = new URL(window.location.href);
    url.searchParams.delete('focus');
    if (id === null) url.searchParams.delete('concept');
    else url.searchParams.set('concept', String(id));
    // eslint-disable-next-line svelte/no-navigation-without-resolve -- url.pathname already includes the base path; resolve() would prepend it twice
    void replaceState(`${url.pathname}${url.search}${url.hash}`, page.state).catch((e) =>
      logger.error(e)
    );
  }

  async function selectNode(id: number) {
    selectedId = id;
    syncConceptParam(id);
    detailLoading = true;
    mutationError = '';
    try {
      detail = await api.learn.openConcept(id);
    } catch (e) {
      logger.error('[paths] openConcept failed:', e);
      detail = null;
    } finally {
      detailLoading = false;
    }
  }

  function closeDetail() {
    selectedId = null;
    detail = null;
    syncConceptParam(null);
  }

  async function mutate(action: 'master' | 'reset') {
    if (selectedId === null || mutating) return;
    mutating = true;
    mutationError = '';
    try {
      detail = await (action === 'master'
        ? api.learn.masterConcept(selectedId)
        : api.learn.resetConcept(selectedId));
      // The master response carries the evidence-scaled award (#2720) — XP
      // toast, level-up and milestone celebrations route through the shared
      // gamification pipeline. `null` on a re-master no-op: nothing to show.
      if (action === 'master' && detail.gamification) {
        applyGamificationResult(detail.gamification);
      }
      await reloadGraph();
    } catch (e) {
      logger.error('[paths] mutation failed:', e);
      mutationError = (e as { userMessage?: string }).userMessage ?? $t('learn.detail.mutationError');
    } finally {
      mutating = false;
    }
  }

  const markMastered = () => mutate('master');
  const resetMastery = () => mutate('reset');

  /** Drop the user's progress row entirely (#2719: delete progress only,
   * never the catalog concept). The panel closes afterwards — a re-open
   * would re-materialize the row the user just removed. */
  async function deleteProgress() {
    if (selectedId === null || mutating) return;
    const id = selectedId;
    mutating = true;
    mutationError = '';
    try {
      await api.learn.deleteProgress(id);
      closeDetail();
      await reloadGraph();
    } catch (e) {
      logger.error('[paths] deleteProgress failed:', e);
      mutationError = (e as { userMessage?: string }).userMessage ?? $t('learn.detail.mutationError');
    } finally {
      mutating = false;
    }
  }

  async function toggleItem(index: number, checked: boolean) {
    if (!detail || mutating) return;
    const done = new SvelteSet(detail.done_items);
    if (checked) done.add(index);
    else done.delete(index);
    mutating = true;
    mutationError = '';
    try {
      detail = await api.learn.setItems(detail.id, [...done].sort((a, b) => a - b));
      // Checklist progress lives inside the graph nodes — patch it in place
      // (no state propagation, so a full refetch is unnecessary).
      if (graph) {
        graph = {
          ...graph,
          nodes: graph.nodes.map((n) =>
            n.id === detail!.id ? { ...n, done_items: detail!.done_items, progress_pct: detail!.progress_pct } : n
          ),
        };
      }
    } catch (e) {
      logger.error('[paths] setItems failed:', e);
      mutationError = (e as { userMessage?: string }).userMessage ?? $t('learn.detail.mutationError');
    } finally {
      mutating = false;
    }
  }

  function syncSlug(next: string | undefined) {
    if (!next || next === slug) return;
    slug = next;
    userOverrides = new SvelteMap();
    collapsed = new SvelteSet();
    selectedId = null;
    detail = null;
    void load();
  }

  /** `?concept=<id>` is the shareable study-target deep link (#2719); the
   * older `?focus=` behaves identically — both pan to the node and open its
   * panel. */
  // Structural: `page.url` exposes a ReadonlyURLSearchParams (get-only),
  // `nav.to.url` a plain URL — both satisfy this shape.
  function deepLinkTarget(
    url: { searchParams: { get(_name: string): string | null } } | undefined
  ): number | null {
    if (!url) return null;
    return (
      Number(url.searchParams.get('concept')) ||
      Number(url.searchParams.get('focus')) ||
      null
    );
  }

  onMount(() => {
    pendingFocus = deepLinkTarget(page.url);
    syncSlug(page.params.slug);
  });
  afterNavigate((nav) => {
    const nextSlug = nav.to?.params?.slug as string | undefined;
    const slugChanged = nextSlug !== undefined && nextSlug !== slug;
    syncSlug(nextSlug);
    const target = deepLinkTarget(nav.to?.url);
    if (target !== null) {
      // A slug change means the non-null `graph` still describes the old
      // path — park the target until the fresh graph arrives.
      if (!slugChanged && graph) jumpTo(target, true);
      else pendingFocus = target;
    }
  });
</script>

<svelte:head>
  <title>{graph?.path.title ? `${graph.path.title} — ${$t('learn.pageTitle')}` : $t('learn.pageTitle')}</title>
</svelte:head>

<div class="path-page">
  {#if !$devMode}
    <div class="path-empty card">
      <Route size={28} color="var(--border)" />
      <p>{$t('learn.construction')}</p>
      <p class="caption">{$t('learn.constructionHint')}</p>
    </div>
  {:else if loading}
    <div class="path-loading caption">{$t('learn.loadingGraph')}</div>
  {:else if notFound}
    <div class="path-empty card">
      <p>{$t('learn.pathNotFound')}</p>
      <a class="btn btn-ghost" href={resolve('/paths')}>
        <ArrowLeft size={13} />
        {$t('learn.backToPaths')}
      </a>
    </div>
  {:else if loadError || !graph}
    <div class="path-empty card">
      <p>{$t('learn.loadError')}</p>
      <button class="btn" onclick={load}>
        <RefreshCw size={13} />
        {$t('common.retry')}
      </button>
    </div>
  {:else}
    <header class="path-header">
      <a class="back-link" href={resolve('/paths')} title={$t('learn.backToPaths')}>
        <ArrowLeft size={14} />
      </a>
      <div class="path-icon"><DynamicIcon name={graph.path.icon ?? 'route'} size={16} /></div>
      <div class="path-heading">
        <h3>{graph.path.title}</h3>
        <span class="caption">
          {$t('learn.masteredProgress', { values: { mastered: graph.path.mastered_count, total: graph.path.total_concepts } })}
          {#if graph.path.available_count > 0}
            · {$t('learn.availableNow', { values: { count: graph.path.available_count } })}
          {/if}
        </span>
      </div>
    </header>

    <div class="path-body">
      <div class="canvas-panel">
        {#if graph.nodes.length === 0}
          <div class="loading-state caption">{$t('learn.graph.empty')}</div>
        {:else if LearningGraph}
          <LearningGraph
            nodes={graph.nodes}
            edges={graph.edges}
            {collapsed}
            {selectedId}
            {focusId}
            {focusSeq}
            onNodeClick={(n) => selectNode(n.id)}
            onToggleCollapse={toggleCollapse}
          />
        {:else if graphChunkError}
          <div class="loading-state caption chunk-error">
            <span>{$t('common.loadFailed')}</span>
            <button class="btn btn-ghost" onclick={loadGraphComponent}>{$t('common.retry')}</button>
          </div>
        {:else}
          <div class="loading-state caption">{$t('learn.loadingGraph')}</div>
        {/if}

        {#if selectedId !== null}
          <LearnStudyPanel
            {detail}
            loading={detailLoading}
            {mutating}
            {mutationError}
            onClose={closeDetail}
            onToggleItem={toggleItem}
            onMaster={markMastered}
            onReset={resetMastery}
            onDeleteProgress={deleteProgress}
          />
        {/if}
      </div>

      <aside class="path-sidebar">
        <div class="sidebar-search">
          <div class="search-wrap">
            <span class="search-icon"><Search size={12} /></span>
            <input
              class="search-input"
              type="text"
              placeholder={$t('learn.searchConcepts')}
              aria-label={$t('learn.searchConcepts')}
              bind:value={searchQuery}
            />
            {#if searchQuery}
              <button class="search-clear" onclick={() => (searchQuery = '')} aria-label={$t('learn.clearSearch')}>
                <X size={12} />
              </button>
            {/if}
          </div>
        </div>

        <div class="state-filters">
          <button
            class={['state-filter-btn', { active: stateFilter === null }]}
            onclick={() => (stateFilter = null)}
          >{$t('learn.allStates')}</button>
          {#each ['available', 'mastered', 'locked'] as s (s)}
            <button
              class={['state-filter-btn', { active: stateFilter === s }]}
              data-state={s}
              onclick={() => (stateFilter = stateFilter === s ? null : s)}
            >{$t(`learn.states.${s}`)}</button>
          {/each}
        </div>

        <div class="nodes-scroll">
          {#each filteredNodes as n (n.id)}
            <button
              class={['node-row', { selected: selectedId === n.id, hidden: hiddenIds.has(n.id) }]}
              onclick={() => jumpTo(n.id, true)}
            >
              <span class="state-dot" data-state={n.state}></span>
              <span class="node-title">{n.title}</span>
              {#if n.state === 'mastered'}<Check size={11} />{/if}
            </button>
          {:else}
            <div class="caption empty-list">{$t('learn.noResults')}</div>
          {/each}
        </div>
      </aside>
    </div>

    <footer class="path-legend caption">
      {#each ['locked', 'available', 'mastered'] as s (s)}
        <span class="legend-item"><span class="legend-dot" data-state={s}></span>{$t(`learn.states.${s}`)}</span>
      {/each}
      <span class="legend-hint">{$t('learn.legendHint')}</span>
    </footer>
  {/if}
</div>

<style>
  .path-page {
    display: flex;
    flex-direction: column;
    height: 100%;
    overflow: hidden;
  }

  .path-loading {
    margin: auto;
    color: var(--text-muted);
  }

  .path-empty {
    margin: auto;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: var(--s2);
    padding: var(--s6);
    color: var(--text-secondary);
    text-align: center;
  }

  .path-empty .btn,
  .path-empty .btn-ghost {
    display: inline-flex;
    align-items: center;
    gap: var(--s1_5);
    text-decoration: none;
  }

  .path-header {
    display: flex;
    align-items: center;
    gap: var(--s3);
    padding: var(--s3) var(--s5);
    border-bottom: 1px solid var(--border);
    flex-shrink: 0;
  }

  .back-link {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 28px;
    height: 28px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-secondary);
    transition: border-color var(--t-fast), color var(--t-fast);
  }
  .back-link:hover {
    border-color: var(--accent);
    color: var(--text-primary);
  }

  .path-icon {
    width: 32px;
    height: 32px;
    display: flex;
    align-items: center;
    justify-content: center;
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--accent);
    background: var(--elevated);
  }

  .path-heading h3 {
    font-size: 14px;
    font-weight: 400;
    color: var(--text-primary);
    margin: 0 0 2px;
  }

  .path-body {
    display: grid;
    grid-template-columns: 1fr 280px;
    flex: 1;
    overflow: hidden;
    min-height: 0;
  }

  .canvas-panel {
    position: relative;
    overflow: hidden;
    padding: var(--s3);
    min-width: 0;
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

  .path-sidebar {
    border-left: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    overflow: hidden;
    min-height: 0;
  }

  .sidebar-search {
    padding: var(--s2) var(--s4);
    border-bottom: 1px solid var(--border-light);
    flex-shrink: 0;
  }

  .search-wrap {
    position: relative;
    display: flex;
    align-items: center;
  }

  .search-icon {
    position: absolute;
    left: 8px;
    color: var(--text-muted);
    pointer-events: none;
  }

  .search-input {
    width: 100%;
    padding: 5px 28px 5px 26px;
    border: 1px solid var(--border);
    border-radius: var(--r);
    background: var(--surface);
    color: var(--text-primary);
    font-size: 12px;
    font-family: var(--font-sans);
    outline: none;
  }
  .search-input:focus {
    border-color: var(--accent);
  }
  .search-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }

  .search-clear {
    position: absolute;
    right: 4px;
    display: flex;
    align-items: center;
    justify-content: center;
    width: 20px;
    height: 20px;
    border: none;
    background: transparent;
    color: var(--text-muted);
    cursor: pointer;
    border-radius: var(--r-sm);
  }
  .search-clear:hover {
    color: var(--text-primary);
    background: var(--elevated);
  }

  /* Single-line chip strip (#2757): never wraps to two rows — overflow
     scrolls horizontally instead. */
  .state-filters {
    display: flex;
    flex-wrap: nowrap;
    gap: 3px;
    padding: var(--s2) var(--s4);
    border-bottom: 1px solid var(--border-light);
    flex-shrink: 0;
    overflow-x: auto;
    scrollbar-width: none;
  }
  .state-filters::-webkit-scrollbar {
    display: none;
  }

  .state-filter-btn {
    font-size: 9px;
    font-family: var(--font-mono);
    letter-spacing: 0.04em;
    text-transform: uppercase;
    padding: 2px 6px;
    border: 1px solid var(--border);
    border-radius: var(--r-sm);
    background: transparent;
    color: var(--text-muted);
    cursor: pointer;
    transition: all var(--t-fast);
    white-space: nowrap;
    flex-shrink: 0;
  }
  .state-filter-btn:hover {
    border-color: var(--text-muted);
    color: var(--text-primary);
  }
  .state-filter-btn.active {
    border-color: var(--accent);
    color: var(--accent);
    background: color-mix(in srgb, var(--accent) 10%, transparent);
  }

  .nodes-scroll {
    overflow-y: auto;
    flex: 1;
    min-height: 0;
  }

  .node-row {
    display: flex;
    align-items: center;
    gap: var(--s2);
    width: 100%;
    padding: var(--s2) var(--s4);
    border: none;
    border-bottom: 1px solid var(--border-light);
    background: transparent;
    color: var(--text-secondary);
    font-size: 12px;
    text-align: left;
    cursor: pointer;
    transition: background var(--t-fast), color var(--t-fast);
  }
  .node-row:hover {
    background: var(--elevated);
    color: var(--text-primary);
  }
  .node-row.selected {
    background: color-mix(in srgb, var(--accent) 8%, transparent);
    color: var(--text-primary);
  }
  .node-row.hidden {
    opacity: 0.5;
  }

  .state-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    border: 1px solid var(--border);
    flex-shrink: 0;
  }
  .state-dot[data-state='locked'] {
    border-style: dashed;
    border-color: var(--text-muted);
  }
  .state-dot[data-state='available'] {
    border-color: var(--accent);
  }
  .state-dot[data-state='mastered'] {
    background: var(--success);
    border-color: var(--success);
  }

  .node-title {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .empty-list {
    padding: 24px 16px;
    color: var(--text-muted);
  }

  .path-legend {
    display: flex;
    gap: var(--s5);
    padding: var(--s2) var(--s5);
    border-top: 1px solid var(--border);
    color: var(--text-muted);
    font-family: var(--font-mono);
    font-size: 10px;
    flex-wrap: wrap;
    align-items: center;
    flex-shrink: 0;
  }

  .legend-item {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .legend-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    border: 1px solid var(--border);
  }
  .legend-dot[data-state='locked'] {
    border-style: dashed;
    border-color: var(--text-muted);
  }
  .legend-dot[data-state='available'] {
    border-color: var(--accent);
  }
  .legend-dot[data-state='mastered'] {
    background: var(--success);
    border-color: var(--success);
  }

  .legend-hint {
    margin-left: auto;
    opacity: 0.7;
  }

  /* ── Responsive ── */
  @media (max-width: 768px) {
    .path-body {
      grid-template-columns: 1fr;
      grid-template-rows: 1fr auto;
    }
    .path-sidebar {
      border-left: none;
      border-top: 1px solid var(--border);
      max-height: 45vh;
    }
    .canvas-panel {
      padding: var(--s2);
    }
    .path-header {
      padding: var(--s2) var(--s3);
    }
    .path-legend {
      gap: var(--s3);
      padding: var(--s1) var(--s3);
    }
    .legend-hint {
      width: 100%;
      margin-left: 0;
    }
  }

  @media (max-width: 480px) {
    .node-row {
      padding: var(--s1) var(--s3);
    }
  }
</style>
