<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import { browser } from '$app/env';
  import { goto } from '$app/navigation';
  import { resolve } from '$app/paths';
  import { graphData, selectedTag } from '$lib/stores/graph';
  import type { GraphNode, GraphEdge } from '$lib/api';
  // forceCollide is the only d3 export used here — importing it from the
  // 'd3' meta-package pulled all ~30 d3 modules into the graph chunk (#1544).
  import { forceCollide } from 'd3-force';
  import type { NodeObject } from 'force-graph';
  import GraphSettingsPanel from './GraphSettingsPanel.svelte';
  import GraphQuickActions from './GraphQuickActions.svelte';
  import { getNodeType, COLOR_PRESETS, type ColorGroup } from '$lib/utils/graphUtils';
  import { applyGraphStyling } from '$lib/utils/graphStyling';
  import { filterGraphData } from '$lib/utils/graphFilters';
  import { logger } from '$lib/utils/logger';
  import { t } from 'svelte-i18n';

  // ForceGraph constructor is dynamically imported; typed loosely since
  // force-graph uses a Kapsule factory pattern with complex generics not
  // fully captured by its .d.ts (callbacks expect NodeObject, we use GraphNode).
  // eslint-disable-next-line @typescript-eslint/no-explicit-any -- force-graph's Kapsule factory generics aren't fully captured by its .d.ts
  let ForceGraph: any = null;

  // GraphNode extended with force-graph runtime properties (x, y added by the simulation)
  type ForceGraphNode = GraphNode & NodeObject;

  interface Props {
    width?: number;
    height?: number;
    focusId?: number | string | null;
    /** Optional override data — when provided, uses this instead of the store
        (used by the timeline/search filter in graph/+page.svelte, #373). */
    data?: { nodes: GraphNode[]; edges: GraphEdge[] } | null;
  }

  const {
    width = 800,
    height = 600,
    focusId = null,
    data = null,
  }: Props = $props();

  let containerEl: HTMLDivElement;
  // $state.raw: the force-graph instance mutates its own internals every
  // simulation tick — deep-proxying it makes every $effect that touches it
  // re-fire per tick and deadlocks hydration (#1271).
  // eslint-disable-next-line @typescript-eslint/no-explicit-any -- force-graph instance type isn't exported cleanly; instance mutates internals per tick
  let graph: any = $state.raw(null);
  let lastFocusId: number | string | null = $state(null);
  let searchQuery = $state('');

  // Toggles and Filter settings (Obsidian styles)
  let showNotes = $state(true);
  let showTags = $state(true);
  let showUnresolved = $state(true);
  let showAttachments = $state(true); // attachments toggle
  let showOrphans = $state(true);
  let showCooccurrences = $state(false); // default off to avoid clutter

  // Color Query Groups
  let colorGroups: ColorGroup[] = $state([]);

  // Display Settings
  let showLabels = $state(true);
  let showArrows = $state(false);
  let nodeSizeScale = $state(1.0); // node size scale slider
  let linkThicknessScale = $state(1.0); // link thickness scale slider
  let textScale = $state(1.0);
  let labelThreshold = $state(0.8); // zoom level above which labels are shown by default
  let enableCollision = $state(true);

  // Physics Force Settings
  let centerForce = $state(0.5);
  let repelForce = $state(150);
  let linkForce = $state(1.0);
  let linkDistance = $state(30);

  // Interaction State
  // Same as graph: the simulation mutates node.x/y every tick — keep the
  // reference reactive but not the node's internals.
  let hoveredNode: GraphNode | null = $state.raw(null);
  let loaded = $state(false);
  // #1459 — a failed `import('force-graph')` used to leave the component on
  // "Cargando grafo…" forever. `loadError` drives the retry affordance.
  let loadError = $state(false);
  let visibilityListenerAttached = false;

  // Use the `data` prop if provided (for timeline/search filtering, #373),
  // otherwise fall back to the global graph store.
  const effectiveData = $derived(data || $graphData);

  // ── Accessibility (#1309) ──────────────────────────────────────────────
  // Non-visual equivalent: a labelled summary plus a keyboard-navigable
  // node list built from the SAME filtered data the canvas renders
  // (WCAG 1.1.1 / 2.1.1).
  let announcement = $state('');

  const a11yData = $derived(filterGraphData(effectiveData, {
    showNotes,
    showTags,
    showUnresolved,
    showAttachments,
    showOrphans,
    showCooccurrences,
  }));

  const graphSummary = $derived($t('a11y.graphSummary', {
    values: {
      notes: a11yData.nodes.filter((n) => n.type === 'note').length,
      tags: a11yData.nodes.filter((n) => n.type !== 'note').length,
      links: a11yData.edges.length,
    },
  }));

  function nodeLabel(node: GraphNode): string {
    return node.type === 'note' ? (node.title || '') : (node.name || node.title || '');
  }

  function selectNodeFromList(node: GraphNode) {
    selectedTag.set(node.id);
    announcement = nodeLabel(node);
    focusOnNode(node.id);
  }

  // reads) AND .set()/.clear() (invalidations) on it — a reactive map makes
  // the effect invalidate itself and deadlock hydration (#1271). It's only
  // read imperatively inside canvas paint callbacks anyway.
  // eslint-disable-next-line svelte/prefer-svelte-reactivity -- intentionally non-reactive: reads+writes happen in one effect and a reactive map would deadlock it (#1271)
  const neighbors = new Map<number | string, Set<number | string>>();
  $effect(() => {
    neighbors.clear();
    const edges = effectiveData.edges;
    edges.forEach((edge) => {
      const s = typeof edge.source === 'object' ? (edge.source as GraphNode).id : edge.source;
      const t = typeof edge.target === 'object' ? (edge.target as GraphNode).id : edge.target;

      if (!neighbors.has(s)) neighbors.set(s, new Set());
      if (!neighbors.has(t)) neighbors.set(t, new Set());

      neighbors.get(s)!.add(t);
      neighbors.get(t)!.add(s);
    });
  });

  function addColorGroup() {
    colorGroups = [
      ...colorGroups,
      { query: '', color: COLOR_PRESETS[colorGroups.length % COLOR_PRESETS.length] },
    ];
    saveGroups();
  }

  function removeColorGroup(idx: number) {
    colorGroups = colorGroups.filter((_, i) => i !== idx);
    saveGroups();
  }

  function saveGroups() {
    if (browser) {
      localStorage.setItem('joidy-graph-color-groups', JSON.stringify(colorGroups));
      applyStyling();
    }
  }

  function resetForces() {
    centerForce = 0.5;
    repelForce = 150;
    linkForce = 1.0;
    linkDistance = 30;
    enableCollision = true;
    nodeSizeScale = 1.0;
    linkThicknessScale = 1.0;
  }

  function rebuildGraph() {
    if (!graph) return;
    const src = data || $graphData;
    const { nodes, edges } = filterGraphData(src, {
      showNotes,
      showTags,
      showUnresolved,
      showAttachments,
      showOrphans,
      showCooccurrences,
    });
    graph.graphData({ nodes, links: edges });
    graph.d3ReheatSimulation();
  }

  // The variadic `_deps` parameter is unused — callers pass the
  // styling-relevant state so the reactive statement below re-runs (and
  // re-signals `needsRedraw`) whenever any of it changes (#1311).
  function applyStyling(..._deps: unknown[]) {
    if (!graph) return;
    applyGraphStyling(graph, {
      getHoveredNode: () => hoveredNode,
      getSelectedTag: () => $selectedTag,
      getSearchQuery: () => searchQuery,
      getFocusId: () => focusId,
      neighbors,
      getNodeSizeScale: () => nodeSizeScale,
      getLinkThicknessScale: () => linkThicknessScale,
      getShowLabels: () => showLabels,
      getTextScale: () => textScale,
      getLabelThreshold: () => labelThreshold,
      getColorGroups: () => colorGroups,
    });
  }

  function focusOnNode(id: number | string) {
    if (!graph) return;
    const node = graph.graphData().nodes.find((n: ForceGraphNode) => n.id === id) as
      ForceGraphNode | undefined;
    if (!node) return;
    graph.centerAt(node.x ?? 0, node.y ?? 0, 400);
    graph.zoom(1.2, 400);
  }

  function resetView() {
    if (!graph) return;
    graph.centerAt(0, 0, 300);
    graph.zoom(0.8, 300);
  }

  function zoomToFit() {
    if (!graph) return;
    graph.zoomToFit(500, 50);
  }

  function zoomIn() {
    if (!graph) return;
    const cur = graph.zoom();
    graph.zoom(Math.min(cur * 1.3, 8), 300);
  }

  function zoomOut() {
    if (!graph) return;
    const cur = graph.zoom();
    graph.zoom(Math.max(cur / 1.3, 0.1), 300);
  }

  function clearHighlights() {
    hoveredNode = null;
    selectedTag.set(null);
    searchQuery = '';
    rebuildGraph();
  }

  // Manual double-click emulation: the 300 ms window only counts when both
  // clicks land on the SAME node — two quick clicks on different nodes are
  // two selections, not an open action (#1306).
  let lastClickTime = 0;
  let lastClickedNodeId: number | string | null = null;
  function handleNodeClick(node: GraphNode) {
    const currentTime = Date.now();
    const isDoubleClick = currentTime - lastClickTime < 300 && lastClickedNodeId === node.id;
    lastClickTime = currentTime;
    lastClickedNodeId = node.id;

    selectedTag.set(node.id);
    if (!isDoubleClick) return;

    const nodeType = getNodeType(node);
    // goto() (client-side) instead of window.location.href (full reload).
    if (nodeType === 'note') {
      goto(resolve(`/notes?id=${node.id}`));
    } else if (nodeType === 'tag') {
      goto(resolve(`/notes?search=${encodeURIComponent('tag:' + node.name)}`));
    } else if (nodeType === 'unresolved') {
      goto(resolve(`/notes?new=1&title=${encodeURIComponent(node.title || '')}`));
    }
  }

  // Retryable init (#1459): a failed `import('force-graph')` lands in
  // `loadError` so the template can offer a retry instead of loading forever.
  async function initGraph() {
    if (!browser || graph) return;
    loadError = false;
    try {
      // Load saved color query groups
      const saved = localStorage.getItem('joidy-graph-color-groups');
      if (saved) {
        try {
          colorGroups = JSON.parse(saved);
        } catch {
          /* malformed stored groups — keep defaults */
        }
      } else {
        // Default presets
        colorGroups = [
          { query: 'tag:importante', color: '#f59e0b' },
          { query: 'tag:idea', color: '#10b981' },
        ];
      }

      const module = await import('force-graph');
      if (!containerEl) return; // Prevent crash if unmounted during import

      // force-graph uses a Kapsule factory pattern: ForceGraph() returns a
      // constructor, then calling it with the element creates a chainable instance.
      ForceGraph = module.default;
      graph = ForceGraph()(containerEl)
        .width(width)
        .height(height)
        .backgroundColor('transparent')
        .enableNodeDrag(true)
        .onNodeClick(handleNodeClick)
        .onNodeHover((node: ForceGraphNode | null) => {
          hoveredNode = node as GraphNode | null;
        });

      // The force-graph render loop runs a rAF + pointer hit-test every frame
      // even when the simulation is idle — pause it while the tab is hidden
      // and tear it down entirely on destroy (#1311). Guarded so a retry
      // after a mid-init failure can't register it twice.
      if (!visibilityListenerAttached) {
        document.addEventListener('visibilitychange', handleVisibilityChange);
        visibilityListenerAttached = true;
      }

      // NOTE: a `.minimap('#graph-minimap', ...)` chain used to be appended here,
      // but `force-graph` (>=1.48) does not expose a `minimap()` method, so the
      // call threw `TypeError: ...minimap is not a function` and left the graph
      // stuck on "Cargando grafo de conocimiento..." (#201). The minimap can be
      // re-implemented as a separate <canvas> overlay in a follow-up.

      applyStyling();
      rebuildGraph();
      loaded = true;
    } catch (err) {
      logger.error('[KnowledgeGraphForce] init failed:', err);
      loadError = true;
    }
  }

  onMount(() => {
    void initGraph();
  });

  $effect(() => {
    if (graph) {
      graph.width(width).height(height);
    }
  });

  // Re-apply styling whenever styling-relevant state changes: re-registering
  // the paint callbacks signals force-graph's internal `needsRedraw`, and the
  // callbacks read live state via getters — before the getters, hover and
  // selection highlights captured stale values and never repainted (#1311).
  $effect(() => {
    if (graph) {
      applyStyling(
        hoveredNode,
        $selectedTag,
        searchQuery,
        focusId,
        nodeSizeScale,
        linkThicknessScale,
        showLabels,
        textScale,
        labelThreshold,
        colorGroups
      );
    }
  });

  // `data`/`$graphData` updates (page-level search + timeline filter produce
  // a fresh object per keystroke) restart the force simulation. Debounce so
  // a whole typed query costs ONE layout reheat instead of one per character
  // (#1311). Discrete toggles still call rebuildGraph() directly for instant
  // feedback.
  let rebuildTimer: ReturnType<typeof setTimeout> | null = null;
  function scheduleRebuild() {
    if (rebuildTimer) clearTimeout(rebuildTimer);
    rebuildTimer = setTimeout(() => {
      rebuildTimer = null;
      rebuildGraph();
    }, 300);
  }

  $effect(() => {
    if (graph && loaded) {
      void effectiveData;
      scheduleRebuild();
    }
  });

  // Reactive simulation force properties
  $effect(() => {
    if (graph && loaded) {
      const charge = graph.d3Force('charge');
      if (charge) {
        charge.strength(-repelForce);
      }

      const link = graph.d3Force('link');
      if (link) {
        link.distance(linkDistance).strength(linkForce * 0.15);
      }

      if (enableCollision) {
        graph.d3Force(
          'collide',
          forceCollide((node: ForceGraphNode) => {
            const isTag = node.type === 'tag';
            const r = isTag ? 4.8 : 3.4;
            return r + 8; // radius + padding for collision physics
          })
        );
      } else {
        graph.d3Force('collide', null);
      }

      graph.d3ReheatSimulation();
    }
  });

  $effect(() => {
    if (focusId !== null && focusId !== lastFocusId) {
      lastFocusId = focusId;
      focusOnNode(focusId);
    }
  });

  function handleVisibilityChange() {
    if (!graph) return;
    if (document.hidden) {
      graph.pauseAnimation();
    } else {
      graph.resumeAnimation();
    }
  }

  onDestroy(() => {
    document.removeEventListener('visibilitychange', handleVisibilityChange);
    if (rebuildTimer) {
      clearTimeout(rebuildTimer);
      rebuildTimer = null;
    }
    // Kapsule destructor: stops the rAF loop and drops the graph data — the
    // old `graph = null` leaked the simulation/animation cycle forever.
    graph?._destructor?.();
    graph = null;
  });
</script>

<div class="graph-wrapper" style="width:100%; height:100%; position:relative; min-height: 450px;">
  {#if loadError}
    <div class="graph-loading chunk-error">
      <span>{$t('common.loadFailed')}</span>
      <button class="btn btn-ghost" onclick={() => void initGraph()}>{$t('common.retry')}</button>
    </div>
  {:else if !loaded}
    <div class="graph-loading">{$t('knowledgeGraphForce.loading')}</div>
  {/if}

  <!-- force-graph injects a <canvas> here; role=img makes the whole surface
       presentational and exposes the summary as its name (#1309). -->
  <div
    bind:this={containerEl}
    class="graph-canvas"
    role="img"
    aria-label={graphSummary}
  ></div>

  <!-- Keyboard-operable equivalent of the pointer-only canvas: visually
       collapsed until it receives keyboard focus (#1309). -->
  <nav class="node-list-nav" aria-label={$t('a11y.graphNodesList')}>
    <ul class="node-list">
      {#each a11yData.nodes as node (node.id)}
        <li>
          <button type="button" class="node-list-btn" onclick={() => selectNodeFromList(node)}>
            {nodeLabel(node)}
          </button>
        </li>
      {/each}
    </ul>
  </nav>

  <!-- Announces node selections made through the list -->
  <div class="visually-hidden" aria-live="polite">{announcement}</div>

  {#if loaded}
    <GraphSettingsPanel
      bind:searchQuery
      bind:showNotes
      bind:showTags
      bind:showUnresolved
      bind:showAttachments
      bind:showOrphans
      bind:showCooccurrences
      bind:colorGroups
      bind:showLabels
      bind:showArrows
      bind:nodeSizeScale
      bind:linkThicknessScale
      bind:textScale
      bind:labelThreshold
      bind:enableCollision
      bind:centerForce
      bind:repelForce
      bind:linkForce
      bind:linkDistance
      {applyStyling}
      {rebuildGraph}
      {saveGroups}
      {addColorGroup}
      {removeColorGroup}
      {resetForces}
    />

    <GraphQuickActions {zoomIn} {zoomOut} {zoomToFit} {resetView} {clearHighlights} />
  {/if}
</div>

<style>
  .graph-wrapper {
    width: 100%;
    height: 100%;
    position: relative;
    overflow: hidden;
  }

  .graph-canvas {
    width: 100%;
    height: 100%;
    cursor: grab;
  }

  .graph-canvas:active {
    cursor: grabbing;
  }

  .graph-loading {
    position: absolute;
    top: 50%;
    left: 50%;
    transform: translate(-50%, -50%);
    color: var(--text-muted);
    font-size: 13px;
    z-index: var(--z-sticky);
  }

  .graph-loading.chunk-error {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 10px;
  }

  /* Keyboard node list — invisible until it receives focus (#1309) */
  .node-list-nav {
    position: absolute;
    top: 8px;
    left: 8px;
    z-index: calc(var(--z-modal) + 1);
    opacity: 0;
    pointer-events: none;
  }

  /* opacity (not visibility/display) keeps the buttons in the tab order;
     :focus-within reveals the panel as soon as Tab lands inside */
  .node-list-nav:focus-within {
    opacity: 1;
    pointer-events: auto;
  }

  .node-list {
    list-style: none;
    margin: 0;
    padding: 8px;
    max-height: 50vh;
    overflow-y: auto;
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r);
    box-shadow: 0 10px 20px rgba(0,0,0,0.25);
  }

  .node-list-btn {
    display: block;
    width: 100%;
    padding: 4px 8px;
    background: none;
    border: none;
    border-radius: 4px;
    color: var(--text-primary);
    font-family: var(--font-mono);
    font-size: 11px;
    text-align: left;
    cursor: pointer;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    max-width: 240px;
  }

  .node-list-btn:hover,
  .node-list-btn:focus-visible {
    background: var(--accent);
    color: var(--bg);
    outline: none;
  }
</style>
