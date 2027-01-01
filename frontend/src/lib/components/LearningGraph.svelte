<script lang="ts">
  // Learning Paths DAG canvas (#2718, epic #2713).
  //
  // Layout: deterministic layered DAG positions from layoutDag() (Sugiyama-
  // lite — longest-path depth + barycenter ordering) seed a d3-force sim
  // with weak x/y anchors: physics adds liveliness + drag without breaking
  // the bottom-up hierarchy, and a force-only layout proved unreadable on
  // layered curricula (documented decision for #2718).
  //
  // Progressive disclosure: `collapsed` (page-owned Set) is applied through
  // applyCollapse() — mastered ancestors compress into a "+N" badge on the
  // collapsed parent; the badge is a dedicated hit target so node click
  // stays reserved for the detail panel (#2719 study flow).
  import { onMount, onDestroy, untrack } from 'svelte';
  import { SvelteMap } from 'svelte/reactivity';
  import { drag as d3drag, type D3DragEvent } from 'd3-drag';
  import {
    forceCollide,
    forceLink,
    forceManyBody,
    forceSimulation,
    forceX,
    forceY,
    type Simulation,
    type SimulationLinkDatum,
  } from 'd3-force';
  import { select, type Selection } from 'd3-selection';
  import { zoom as d3zoom, zoomIdentity, type D3ZoomEvent, type ZoomBehavior } from 'd3-zoom';
  import type { LearnGraphEdge, LearnNode } from '$lib/api';
  import { applyCollapse, layoutDag, nodeVisual, type CollapseView } from '$lib/utils/learnGraph';
  import { prefersReducedMotion } from '$lib/utils/motion';
  import { t } from 'svelte-i18n';

  interface Props {
    nodes: LearnNode[];
    edges: LearnGraphEdge[];
    /** Page-owned collapse set (ids). Read-only input — toggles go through onToggleCollapse. */
    collapsed?: ReadonlySet<number>;
    selectedId?: number | null;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onNodeClick?: ((node: LearnNode) => void) | undefined;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onToggleCollapse?: ((id: number) => void) | undefined;
    /** Node id to pan/zoom to — bump `focusSeq` to retrigger on the same id. */
    focusId?: number | null;
    focusSeq?: number;
    width?: number;
    height?: number;
  }

  // width/height are bindable: the component overwrites them with the SVG's
  // measured client size on mount and on window resize.
  /* eslint-disable prefer-const -- destructure includes $bindable props rebound inside this component; must stay let */
  let {
    nodes = [],
    edges = [],
    collapsed = new Set<number>(),
    selectedId = null,
    onNodeClick = undefined,
    onToggleCollapse = undefined,
    focusId = null,
    focusSeq = 0,
    width = $bindable(800),
    height = $bindable(600),
  }: Props = $props();
  /* eslint-enable prefer-const */

  type SimNode = LearnNode &
    CollapseView & { x?: number; y?: number; fx?: number | null; fy?: number | null };
  interface SimLink extends SimulationLinkDatum<SimNode> {
    source: SimNode;
    target: SimNode;
  }

  let svgEl: SVGSVGElement;
  let simulation: Simulation<SimNode, undefined> | null = null;
  let svgSel: Selection<SVGSVGElement, unknown, null, undefined> | null = null;
  let zoomSel: ZoomBehavior<SVGSVGElement, unknown> | null = null;
  let tooltip = $state({ visible: false, x: 0, y: 0, node: null as SimNode | null });
  // Live node positions/drag pins carried across re-renders so collapse
  // toggles and data refreshes don't snap the canvas back to the layout.
  const prevPos = new SvelteMap<number, { x: number; y: number; fx: number | null; fy: number | null }>();
  let dragMoved = false;
  let focusedSeq = -1;

  const prereqCount = $derived.by(() => {
    const map: Record<number, number> = {};
    for (const e of edges) map[e.source] = (map[e.source] ?? 0) + 1;
    return map;
  });

  const masteredCount = $derived(nodes.filter((n) => n.state === 'mastered').length);
  const availableCount = $derived(nodes.filter((n) => n.state === 'available').length);
  // Non-visual summary for the SVG (WCAG 1.1.1, #1309) — the sidebar list
  // provides the full keyboard-reachable text equivalent.
  const graphSummary = $derived(
    $t('learn.graph.summary', {
      values: {
        total: nodes.length,
        mastered: masteredCount,
        available: availableCount,
        locked: nodes.length - masteredCount - availableCount,
      },
    })
  );

  const LABEL_MAX = 24;
  function label(title: string): string {
    return title.length > LABEL_MAX ? `${title.slice(0, LABEL_MAX - 1)}…` : title;
  }

  function render() {
    if (!svgEl) return;
    // Harvest live positions before rebuilding so physics survives collapse
    // toggles and data refreshes (nodes keep their spot, drag pins included).
    if (simulation) {
      for (const n of simulation.nodes()) {
        prevPos.set(n.id, { x: n.x ?? 0, y: n.y ?? 0, fx: n.fx ?? null, fy: n.fy ?? null });
      }
    }
    select(svgEl).selectAll('*').remove();
    simulation?.stop();
    if (nodes.length === 0) return;

    const view = applyCollapse(nodes, edges, collapsed);
    const svg = select(svgEl);
    svgSel = svg;
    const g = svg.append('g');

    const zoom = d3zoom<SVGSVGElement, unknown>()
      .scaleExtent([0.25, 3])
      .on('zoom', (ev: D3ZoomEvent<SVGSVGElement, unknown>) =>
        g.attr('transform', ev.transform.toString())
      );
    svg.call(zoom);
    zoomSel = zoom;

    const layout = layoutDag(
      view.nodes.map((n) => n.id),
      view.edges
    );

    const simNodes: SimNode[] = view.nodes.map((n) => {
      const prev = prevPos.get(n.id);
      const p = layout.get(n.id);
      return { ...n, x: prev?.x ?? p?.x ?? 0, y: prev?.y ?? p?.y ?? 0, fx: prev?.fx ?? null, fy: prev?.fy ?? null };
    });
    const byId = new Map(simNodes.map((n) => [n.id, n]));
    const links = view.edges
      .map((d): SimLink => ({ source: byId.get(d.source) as SimNode, target: byId.get(d.target) as SimNode }))
      .filter((l): l is SimLink => Boolean(l.source && l.target));

    // Arrowhead pointing into the prerequisite ("source requires target").
    const defs = svg.append('defs');
    defs
      .append('marker')
      .attr('id', 'lg-arrow')
      .attr('viewBox', '0 -5 10 10')
      .attr('refX', 20)
      .attr('refY', 0)
      .attr('markerWidth', 7)
      .attr('markerHeight', 7)
      .attr('orient', 'auto')
      .append('path')
      .attr('d', 'M0,-4L9,0L0,4')
      .attr('fill', 'var(--border)');

    const link = g
      .append('g')
      .selectAll('line')
      .data(links)
      .join('line')
      .attr('stroke', 'var(--border)')
      .attr('stroke-width', 1.5)
      .attr('stroke-opacity', 0.5)
      .attr('marker-end', 'url(#lg-arrow)');

    simulation = forceSimulation<SimNode>(simNodes)
      .force('link', forceLink<SimNode, SimLink>(links).id((d) => d.id).distance(150).strength(0.12))
      .force('charge', forceManyBody().strength(-140))
      .force('collision', forceCollide<SimNode>().radius((d) => nodeVisual(d.state).radius + 26))
      .force('x', forceX<SimNode>((d) => layout.get(d.id)?.x ?? 0).strength(0.4))
      .force('y', forceY<SimNode>((d) => layout.get(d.id)?.y ?? 0).strength(0.75))
      .alphaDecay(0.05);

    const node = g
      .append('g')
      .selectAll<SVGGElement, SimNode>('g')
      .data(simNodes, (d) => d.id)
      .join('g')
      .attr('class', 'lg-node')
      .style('cursor', 'pointer')
      .on('mouseover', (ev: MouseEvent, d: SimNode) => {
        // position:fixed needs viewport coords — pageX/Y drift on scroll.
        tooltip = { visible: true, x: ev.clientX, y: ev.clientY, node: d };
      })
      .on('mouseout', () => (tooltip.visible = false))
      .on('click', (ev: MouseEvent, d: SimNode) => {
        if (dragMoved) return;
        ev.stopPropagation();
        onNodeClick?.(d);
      })
      .call(
        d3drag<SVGGElement, SimNode>()
          // Dragging on the collapse badge toggles, it must not move the node.
          .filter((ev: Event) => !(ev.target as Element | null)?.closest?.('.lg-aff'))
          .on('start', dragstarted)
          .on('drag', dragged)
          .on('end', dragended)
      );

    // Selection ring (kept behind everything else in the node group).
    node
      .append('circle')
      .attr('r', (d) => nodeVisual(d.state).radius + 8)
      .attr('fill', 'none')
      .attr('stroke', 'var(--accent)')
      .attr('stroke-width', 2)
      .attr('opacity', (d) => (d.id === selectedId ? 0.9 : 0));

    // State ring — available nodes get a SMIL pulse (skipped under reduced
    // motion); locked nodes get a dashed ring as the non-color cue.
    const ring = node
      .append('circle')
      .attr('r', (d) => nodeVisual(d.state).radius + 4)
      .attr('fill', 'none')
      .attr('stroke', (d) => nodeVisual(d.state).color)
      .attr('stroke-width', 1.5)
      .attr('stroke-dasharray', (d) => (nodeVisual(d.state).dashed ? '4 3' : 'none'))
      .attr('opacity', (d) => (d.state === 'locked' ? 0.5 : 0.7));
    if (!prefersReducedMotion()) {
      ring
        .filter((d) => nodeVisual(d.state).pulse)
        .append('animate')
        .attr('attributeName', 'opacity')
        .attr('values', '0.85;0.3;0.85')
        .attr('dur', '2.4s')
        .attr('repeatCount', 'indefinite');
    }

    // Node body + checklist progress ring (pct of study_items done).
    node
      .append('circle')
      .attr('r', (d) => nodeVisual(d.state).radius)
      .attr('fill', 'var(--surface)')
      .attr('stroke', (d) => nodeVisual(d.state).color)
      .attr('stroke-width', 2)
      .attr('opacity', (d) => nodeVisual(d.state).opacity);

    node
      .append('circle')
      .attr('r', (d) => nodeVisual(d.state).radius)
      .attr('fill', 'none')
      .attr('stroke', (d) => nodeVisual(d.state).color)
      .attr('stroke-width', 3)
      .attr('stroke-linecap', 'round')
      .attr('stroke-dasharray', (d) => {
        const c = 2 * Math.PI * nodeVisual(d.state).radius;
        return `${(c * Math.min(d.progress_pct, 100)) / 100} ${c}`;
      })
      .attr('transform', 'rotate(-90)')
      .attr('opacity', (d) => (d.progress_pct > 0 && d.state !== 'locked' ? 0.9 : 0));

    // Glyphs: check for mastered, a small lock for locked (non-color cues).
    node
      .filter((d) => nodeVisual(d.state).glyph === 'check')
      .append('path')
      .attr('d', 'M-6,0.5 L-2,4.5 L7,-4.5')
      .attr('fill', 'none')
      .attr('stroke', (d) => nodeVisual(d.state).color)
      .attr('stroke-width', 2.5)
      .attr('stroke-linecap', 'round')
      .attr('stroke-linejoin', 'round');

    const lock = node.filter((d) => nodeVisual(d.state).glyph === 'lock');
    lock
      .append('path')
      .attr('d', 'M-2.2,-1 v-2 a2.2,2.2 0 0 1 4.4,0 v2')
      .attr('fill', 'none')
      .attr('stroke', 'var(--text-muted)')
      .attr('stroke-width', 1.6);
    lock
      .append('rect')
      .attr('x', -4)
      .attr('y', -1)
      .attr('width', 8)
      .attr('height', 6.5)
      .attr('rx', 1.2)
      .attr('fill', 'var(--text-muted)')
      .attr('opacity', 0.8);

    // Collapse/expand affordance — dedicated hit target, bottom-right of the
    // node body. Collapsed shows "+N" (hidden mastered subtree); expandable
    // shows "−".
    const aff = node
      .filter((d) => d.isCollapsed || d.collapsible)
      .append('g')
      .attr('class', 'lg-aff')
      .attr('transform', (d) => `translate(${nodeVisual(d.state).radius * 0.8},${nodeVisual(d.state).radius * 0.8})`)
      .style('cursor', 'pointer')
      .on('click', (ev: MouseEvent, d: SimNode) => {
        ev.stopPropagation();
        onToggleCollapse?.(d.id);
      })
      .on('mouseover', (ev: MouseEvent, d: SimNode) => {
        tooltip = { visible: true, x: ev.clientX, y: ev.clientY, node: d };
      })
      .on('mouseout', () => (tooltip.visible = false));
    // Invisible fat hit area (the badge itself is ~9px).
    aff.append('circle').attr('r', 14).attr('fill', 'transparent');
    aff
      .append('circle')
      .attr('r', 9)
      .attr('fill', (d) => (d.isCollapsed ? 'var(--accent)' : 'var(--elevated)'))
      .attr('stroke', 'var(--border)')
      .attr('stroke-width', 1);
    aff
      .append('text')
      .attr('text-anchor', 'middle')
      .attr('dy', '0.32em')
      .attr('font-size', '8px')
      .attr('font-family', 'var(--font-mono)')
      .attr('fill', (d) => (d.isCollapsed ? 'var(--bg)' : 'var(--text-muted)'))
      .text((d) => (d.isCollapsed ? `+${d.hiddenCount}` : '−'));

    node
      .append('text')
      .attr('dy', (d) => nodeVisual(d.state).radius + 16)
      .attr('text-anchor', 'middle')
      .attr('font-size', '10px')
      .attr('font-family', 'var(--font-mono)')
      .attr('fill', (d) => (d.state === 'locked' ? 'var(--text-muted)' : 'var(--text-primary)'))
      .text((d) => label(d.title));

    simulation.on('tick', () => {
      link
        .attr('x1', (d) => d.source.x ?? 0)
        .attr('y1', (d) => d.source.y ?? 0)
        .attr('x2', (d) => d.target.x ?? 0)
        .attr('y2', (d) => d.target.y ?? 0);
      node.attr('transform', (d) => `translate(${d.x ?? 0},${d.y ?? 0})`);
    });

    // Fit the whole layout in view on first render of this dataset.
    const xs = simNodes.map((n) => n.x ?? 0);
    const ys = simNodes.map((n) => n.y ?? 0);
    const minX = Math.min(...xs) - 80;
    const maxX = Math.max(...xs) + 80;
    const minY = Math.min(...ys) - 80;
    const maxY = Math.max(...ys) + 120; // labels hang below nodes
    const k = Math.min(1.4, Math.min(width / (maxX - minX || 1), height / (maxY - minY || 1)) * 0.95);
    const tx = width / 2 - ((minX + maxX) / 2) * k;
    const ty = height / 2 - ((minY + maxY) / 2) * k;
    svg.call(zoom.transform, zoomIdentity.translate(tx, ty).scale(k));

    function dragstarted(ev: D3DragEvent<SVGGElement, SimNode, SimNode>) {
      dragMoved = false;
      if (!ev.active) simulation?.alphaTarget(0.25).restart();
      ev.subject.fx = ev.subject.x;
      ev.subject.fy = ev.subject.y;
    }
    function dragged(ev: D3DragEvent<SVGGElement, SimNode, SimNode>) {
      dragMoved = true;
      ev.subject.fx = ev.x;
      ev.subject.fy = ev.y;
    }
    function dragended(ev: D3DragEvent<SVGGElement, SimNode, SimNode>) {
      if (!ev.active) simulation?.alphaTarget(0);
      // Release the pin: the weak x/y anchor forces pull the node back
      // toward its layer, so a released drag drifts home instead of
      // scattering the curriculum layout.
      ev.subject.fx = null;
      ev.subject.fy = null;
    }
  }

  /** Pan/zoom so `id` lands centered — used by sidebar jump-to-node and the
   * `?focus=` deep link. No animated transition: d3-transition is only a
   * transitive dep here, so the jump is instant. */
  function focusNode(id: number) {
    if (!svgSel || !zoomSel || !simulation) return;
    const d = simulation.nodes().find((n) => n.id === id);
    if (!d || d.x === undefined || d.y === undefined) return;
    const k = 1.4;
    svgSel.call(zoomSel.transform, zoomIdentity.translate(width / 2 - d.x * k, height / 2 - d.y * k).scale(k));
  }

  // Only the dataset + selection props are tracked — render() reads reactive
  // state (tooltip, width, height) internally, and tracking those would
  // re-run the whole D3 join on every hover (#1311).
  $effect(() => {
    if (svgEl && nodes && edges && collapsed && selectedId !== undefined) untrack(render);
  });

  $effect(() => {
    // focusSeq bumps retrigger even when focusId is unchanged.
    if (focusId != null && focusSeq !== focusedSeq) {
      focusedSeq = focusSeq;
      untrack(() => focusNode(focusId));
    }
  });

  onMount(() => {
    width = svgEl.clientWidth;
    height = svgEl.clientHeight;
    render();
    window.addEventListener('resize', handleResize);
  });

  onDestroy(() => {
    simulation?.stop();
    window.removeEventListener('resize', handleResize);
  });

  function handleResize() {
    width = svgEl.clientWidth;
    height = svgEl.clientHeight;
    render();
  }
</script>

<div class="learn-graph-container">
  <svg bind:this={svgEl} role="img" aria-label={graphSummary}></svg>

  {#if tooltip.visible && tooltip.node}
    <div class="learn-tooltip" style="left: {tooltip.x + 15}px; top: {tooltip.y - 15}px;">
      <div class="tooltip-header">
        <span class="state-tag" data-state={tooltip.node.state}>
          {$t(`learn.states.${tooltip.node.state}`)}
        </span>
        <h4>{tooltip.node.title}</h4>
      </div>
      <div class="tooltip-body">
        <div class="stat">
          {$t('learn.detail.progress', {
            values: { done: tooltip.node.done_items.length, total: tooltip.node.total_items },
          })}
          {#if tooltip.node.total_items > 0}· {tooltip.node.progress_pct}%{/if}
        </div>
        {#if (prereqCount[tooltip.node.id] ?? 0) > 0}
          <div class="stat">
            {$t('learn.detail.prereqCount', { values: { count: prereqCount[tooltip.node.id] ?? 0 } })}
          </div>
        {/if}
        {#if tooltip.node.isCollapsed}
          <div class="stat">
            {$t('learn.graph.expandHint', { values: { count: tooltip.node.hiddenCount } })}
          </div>
        {/if}
      </div>
    </div>
  {/if}
</div>

<style>
  .learn-graph-container {
    width: 100%;
    height: 100%;
    position: relative;
    background: var(--surface);
    border-radius: var(--r);
    overflow: hidden;
    border: 1px solid var(--border);
  }

  svg {
    width: 100%;
    height: 100%;
    display: block;
  }

  .learn-tooltip {
    position: fixed;
    z-index: var(--z-modal);
    width: 200px;
    background: var(--elevated);
    backdrop-filter: blur(10px);
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 12px;
    box-shadow: 0 10px 25px rgb(0 0 0 / 0.5);
    pointer-events: none;
    animation: fade-in var(--t-fast);
  }

  .tooltip-header {
    display: flex;
    flex-direction: column;
    gap: 4px;
    margin-bottom: 8px;
  }

  .state-tag {
    font-size: 8px;
    font-family: var(--font-mono);
    letter-spacing: 0.06em;
    text-transform: uppercase;
    padding: 1px 6px;
    border-radius: var(--r-sm);
    width: fit-content;
    border: 1px solid var(--border);
    color: var(--text-secondary);
  }
  .state-tag[data-state='available'] {
    color: var(--accent);
    border-color: var(--accent);
  }
  .state-tag[data-state='mastered'] {
    color: var(--success);
    border-color: var(--success);
  }
  .state-tag[data-state='locked'] {
    color: var(--text-muted);
    border-style: dashed;
  }

  h4 {
    margin: 0;
    font-size: 14px;
    color: var(--text-primary);
  }

  .tooltip-body {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .stat {
    font-size: 11px;
    color: var(--text-secondary);
    font-family: var(--font-mono);
  }

  @keyframes fade-in {
    from {
      opacity: 0;
      transform: translateY(5px);
    }
    to {
      opacity: 1;
      transform: translateY(0);
    }
  }
</style>
