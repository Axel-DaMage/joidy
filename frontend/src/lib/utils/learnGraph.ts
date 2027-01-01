// Learning-graph math (#2718, epic #2713) — pure helpers extracted from
// LearningGraph.svelte so the DAG layering, collapse semantics and
// state→visual mapping stay unit-testable without a DOM.
//
// Edge direction mirrors GET /learn/paths/{slug}/graph: `edge.source`
// (dependent) REQUIRES `edge.target` (prerequisite) — mastery propagates
// bottom-up from fundamentals to advanced concepts.
import type { LearnGraphEdge, LearnNodeState } from '$lib/api';

export interface LearnNodeLike {
  id: number;
  state: LearnNodeState | string;
}

export interface LayoutPoint {
  x: number;
  y: number;
  depth: number;
}

/** node → ids of its prerequisites (edge.target is required by edge.source). */
export function buildPrereqMap(edges: readonly LearnGraphEdge[]): Map<number, number[]> {
  const map = new Map<number, number[]>();
  for (const e of edges) {
    const list = map.get(e.source);
    if (list) list.push(e.target);
    else map.set(e.source, [e.target]);
  }
  return map;
}

/** prerequisite → ids of its dependents (reverse of buildPrereqMap). */
export function buildDependentMap(edges: readonly LearnGraphEdge[]): Map<number, number[]> {
  const map = new Map<number, number[]>();
  for (const e of edges) {
    const list = map.get(e.target);
    if (list) list.push(e.source);
    else map.set(e.target, [e.source]);
  }
  return map;
}

/** ids of every node reachable from `id` via prerequisite edges (strict
 * ancestors in knowledge terms — `id` itself excluded). */
export function ancestorIds(id: number, prereqs: ReadonlyMap<number, number[]>): Set<number> {
  const seen = new Set<number>();
  const stack = [...(prereqs.get(id) ?? [])];
  while (stack.length) {
    const cur = stack.pop() as number;
    if (seen.has(cur)) continue;
    seen.add(cur);
    for (const p of prereqs.get(cur) ?? []) stack.push(p);
  }
  return seen;
}

/** Longest-chain depth: 0 = no prerequisites (fundamentals), +1 per
 * prerequisite link — the "how deep does this concept sit" axis of the
 * bottom-up layout. Kahn's algorithm over the prereq→dependent DAG;
 * unreachable nodes (cycles can't occur — the API validates acyclicity)
 * fall back to depth 0 so they still render. */
export function computeDepths(
  ids: readonly number[],
  edges: readonly LearnGraphEdge[]
): Map<number, number> {
  const prereqs = buildPrereqMap(edges);
  const dependents = buildDependentMap(edges);
  const depth = new Map<number, number>();
  const remaining = new Map<number, number>();
  for (const id of ids) remaining.set(id, (prereqs.get(id) ?? []).length);
  const queue = ids.filter((id) => (remaining.get(id) ?? 0) === 0);
  for (const id of queue) depth.set(id, 0);
  while (queue.length) {
    const id = queue.shift() as number;
    const d = depth.get(id) ?? 0;
    for (const dep of dependents.get(id) ?? []) {
      if ((depth.get(dep) ?? 0) < d + 1) depth.set(dep, d + 1);
      const left = (remaining.get(dep) ?? 0) - 1;
      remaining.set(dep, left);
      if (left === 0) queue.push(dep);
    }
  }
  for (const id of ids) if (!depth.has(id)) depth.set(id, 0);
  return depth;
}

export interface LayoutOptions {
  /** Horizontal distance between adjacent nodes in a layer. */
  columnGap?: number;
  /** Vertical distance between depth layers. */
  layerGap?: number;
  /** Barycenter ordering passes (down + up per pass). */
  sweeps?: number;
}

/**
 * Deterministic layered DAG layout (Sugiyama-lite — documented choice for
 * #2718): longest-path layering + median-barycenter sweeps to reduce edge
 * crossings. Fundamentals (depth 0) sit at the BOTTOM; mastery flows upward,
 * matching the bottom-up model. Positions are centered on (0,0); the canvas
 * seeds d3-force with them and keeps weak x/y anchors so physics adds
 * liveliness without destroying the hierarchy.
 */
export function layoutDag(
  ids: readonly number[],
  edges: readonly LearnGraphEdge[],
  opts: LayoutOptions = {}
): Map<number, LayoutPoint> {
  const columnGap = opts.columnGap ?? 200;
  const layerGap = opts.layerGap ?? 140;
  const sweeps = opts.sweeps ?? 4;
  const depths = computeDepths(ids, edges);
  const maxDepth = Math.max(0, ...depths.values());
  const prereqs = buildPrereqMap(edges);
  const dependents = buildDependentMap(edges);

  const layers: number[][] = Array.from({ length: maxDepth + 1 }, () => []);
  for (const id of ids) layers[depths.get(id) ?? 0].push(id);

  // Position index within each layer — evolved by the barycenter sweeps.
  const order = new Map<number, number>();
  for (const layer of layers) layer.forEach((id, i) => order.set(id, i));

  const barycenter = (id: number, neighbors: ReadonlyMap<number, number[]>): number => {
    const xs = (neighbors.get(id) ?? [])
      .map((n) => order.get(n))
      .filter((x): x is number => x !== undefined);
    if (!xs.length) return order.get(id) ?? 0;
    xs.sort((a, b) => a - b);
    const mid = Math.floor(xs.length / 2);
    return xs.length % 2 ? xs[mid] : (xs[mid - 1] + xs[mid]) / 2;
  };

  for (let s = 0; s < sweeps; s++) {
    // Down-sweep: pull each layer toward its prerequisites' columns.
    for (let d = 1; d <= maxDepth; d++) {
      layers[d].sort((a, b) => barycenter(a, prereqs) - barycenter(b, prereqs) || a - b);
      layers[d].forEach((id, i) => order.set(id, i));
    }
    // Up-sweep: pull each layer toward its dependents' columns.
    for (let d = maxDepth - 1; d >= 0; d--) {
      layers[d].sort((a, b) => barycenter(a, dependents) - barycenter(b, dependents) || a - b);
      layers[d].forEach((id, i) => order.set(id, i));
    }
  }

  const out = new Map<number, LayoutPoint>();
  layers.forEach((layer, d) => {
    const n = layer.length;
    layer.forEach((id, i) => {
      out.set(id, {
        x: (i - (n - 1) / 2) * columnGap,
        y: (maxDepth - d) * layerGap - (maxDepth * layerGap) / 2,
        depth: d,
      });
    });
  });
  return out;
}

/**
 * Mastered nodes with at least one prerequisite start collapsed (#2718
 * progressive disclosure): every prerequisite of a mastered node is mastered
 * transitively, so its fundamentals compress into it ("POO ✓ · 5/5"). The
 * user expands on demand; overrides are kept per-session by the page.
 */
export function defaultCollapsed<T extends LearnNodeLike>(
  nodes: readonly T[],
  edges: readonly LearnGraphEdge[]
): Set<number> {
  const prereqs = buildPrereqMap(edges);
  return new Set(
    nodes
      .filter((n) => n.state === 'mastered' && (prereqs.get(n.id)?.length ?? 0) > 0)
      .map((n) => n.id)
  );
}

/**
 * The mastered strict ancestors of every collapsed node — minus "shared
 * prerequisites" that a visible, non-collapsed node still directly requires
 * (those stay visible so no edge dangles into nothing). Edges whose hidden
 * endpoint belongs to a kept node's subtree are dropped — a kept mastered
 * node displays its own compress affordance instead.
 */
export function computeHidden<T extends LearnNodeLike>(
  nodes: readonly T[],
  edges: readonly LearnGraphEdge[],
  collapsed: ReadonlySet<number>
): Set<number> {
  const prereqs = buildPrereqMap(edges);
  const stateOf = new Map(nodes.map((n) => [n.id, n.state]));
  const candidates = new Set<number>();
  for (const id of collapsed) {
    for (const p of ancestorIds(id, prereqs)) {
      if (stateOf.get(p) === 'mastered') candidates.add(p);
    }
  }
  const keepers = new Set<number>();
  for (const e of edges) {
    if (!candidates.has(e.source) && !collapsed.has(e.source) && candidates.has(e.target)) {
      keepers.add(e.target);
    }
  }
  for (const k of keepers) candidates.delete(k);
  return candidates;
}

export interface CollapseView {
  /** In the collapsed set AND actually hiding ≥1 node right now. */
  isCollapsed: boolean;
  /** Mastered ancestors this node's collapse hides (the "✓ · N" badge). */
  hiddenCount: number;
  /** Collapsing this node would hide ≥1 mastered ancestor. */
  collapsible: boolean;
}

export function applyCollapse<T extends LearnNodeLike>(
  nodes: readonly T[],
  edges: readonly LearnGraphEdge[],
  collapsed: ReadonlySet<number>
): { nodes: (T & CollapseView)[]; edges: LearnGraphEdge[] } {
  const hidden = computeHidden(nodes, edges, collapsed);
  const prereqs = buildPrereqMap(edges);
  const visibleNodes = nodes
    .filter((n) => !hidden.has(n.id))
    .map((n) => {
      let hiddenCount = 0;
      for (const a of ancestorIds(n.id, prereqs)) if (hidden.has(a)) hiddenCount++;
      return {
        ...n,
        isCollapsed: collapsed.has(n.id) && hiddenCount > 0,
        hiddenCount,
        // Collapsing shows an affordance whenever this node alone would hide
        // mastered ancestors — keepers under the full set may differ, but the
        // affordance is a hint, not a promise.
        collapsible: computeHidden(nodes, edges, new Set([n.id])).size > 0,
      };
    });
  const visibleEdges = edges.filter((e) => !hidden.has(e.source) && !hidden.has(e.target));
  return { nodes: visibleNodes, edges: visibleEdges };
}

/**
 * Expand whichever collapsed ancestors hide `id` so it can be focused. A
 * hidden node is covered by collapsed nodes whose mastered-ancestor set
 * contains it; removing those collapses reveals it. Returns the next set —
 * unchanged members keep their collapse flag.
 */
export function revealNode<T extends LearnNodeLike>(
  nodes: readonly T[],
  edges: readonly LearnGraphEdge[],
  collapsed: ReadonlySet<number>,
  id: number
): Set<number> {
  const stateOf = new Map(nodes.map((n) => [n.id, n.state]));
  if (stateOf.get(id) !== 'mastered') return new Set(collapsed);
  const prereqs = buildPrereqMap(edges);
  const next = new Set(collapsed);
  for (const c of collapsed) {
    if (c === id) continue;
    if (ancestorIds(c, prereqs).has(id)) next.delete(c);
  }
  return next;
}

/** state → visual mapping. Colors are CSS tokens (never hex — #2118);
 * `dashed`/`glyph` provide the non-color cues WCAG 1.4.1 requires (#1309). */
export function nodeVisual(state: string): {
  color: string;
  opacity: number;
  radius: number;
  glyph: 'lock' | 'check' | 'none';
  pulse: boolean;
  dashed: boolean;
} {
  switch (state) {
    case 'mastered':
      return { color: 'var(--success)', opacity: 1, radius: 20, glyph: 'check', pulse: false, dashed: false };
    case 'available':
      return { color: 'var(--accent)', opacity: 1, radius: 18, glyph: 'none', pulse: true, dashed: false };
    default:
      return { color: 'var(--text-muted)', opacity: 0.45, radius: 14, glyph: 'lock', pulse: false, dashed: true };
  }
}
