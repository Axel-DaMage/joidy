import { describe, expect, it } from 'vitest';
import type { LearnGraphEdge } from '$lib/api';
import {
  ancestorIds,
  applyCollapse,
  buildPrereqMap,
  computeDepths,
  computeHidden,
  defaultCollapsed,
  layoutDag,
  nodeVisual,
  revealNode,
} from './learnGraph';

interface N {
  id: number;
  state: string;
}

const node = (id: number, state: string): N => ({ id, state });
// source requires target — e.g. `e(2, 1)` means "2 needs 1 mastered first".
const e = (source: number, target: number): LearnGraphEdge => ({ source, target });

describe('ancestorIds', () => {
  it('collects the full transitive prerequisite set (excludes the node itself)', () => {
    const prereqs = buildPrereqMap([e(2, 1), e(3, 2), e(3, 4)]);
    expect(ancestorIds(3, prereqs)).toEqual(new Set([1, 2, 4]));
    expect(ancestorIds(1, prereqs)).toEqual(new Set());
  });
});

describe('buildPrereqMap', () => {
  it('maps dependents to their prerequisites', () => {
    const m = buildPrereqMap([e(2, 1), e(3, 1), e(3, 2)]);
    expect(m.get(2)).toEqual([1]);
    expect(m.get(3)).toEqual([1, 2]);
    expect(m.get(1)).toBeUndefined();
  });
});

describe('computeDepths', () => {
  it('assigns fundamentals depth 0 and dependents the longest chain', () => {
    // 1←2←3 and 1←4 (shared root), 4←5: depths 0,1,2 / 0,1,2
    const ids = [1, 2, 3, 4, 5];
    const depths = computeDepths(ids, [e(2, 1), e(3, 2), e(4, 1), e(5, 4)]);
    expect(depths.get(1)).toBe(0);
    expect(depths.get(2)).toBe(1);
    expect(depths.get(3)).toBe(2);
    expect(depths.get(4)).toBe(1);
    expect(depths.get(5)).toBe(2);
  });

  it('uses the longest prerequisite chain in a diamond DAG', () => {
    // 1←2←4, 1←3←4: 4's depth is 2 (via 2 or 3), not 1.
    const depths = computeDepths([1, 2, 3, 4], [e(2, 1), e(3, 1), e(4, 2), e(4, 3)]);
    expect(depths.get(4)).toBe(2);
  });
});

describe('layoutDag', () => {
  const ids = [1, 2, 3, 4];
  const edges = [e(2, 1), e(3, 1), e(4, 2), e(4, 3)];

  it('places fundamentals below dependents (bottom-up)', () => {
    const pos = layoutDag(ids, edges);
    // depth 0 → largest y (bottom of the canvas); depth grows upward.
    expect(pos.get(1)!.y).toBeGreaterThan(pos.get(2)!.y);
    expect(pos.get(2)!.y).toBeGreaterThan(pos.get(4)!.y);
    expect(pos.get(1)!.depth).toBe(0);
    expect(pos.get(4)!.depth).toBe(2);
  });

  it('centers each layer on x=0 and separates nodes by columnGap', () => {
    const pos = layoutDag(ids, edges, { columnGap: 100 });
    const xs = [pos.get(2)!.x, pos.get(3)!.x].sort((a, b) => a - b);
    expect(xs[0]).toBe(-50);
    expect(xs[1]).toBe(50);
  });

  it('is deterministic across calls', () => {
    expect(layoutDag(ids, edges)).toEqual(layoutDag(ids, edges));
  });

  it('handles a 60-node layered DAG without overlap inside a layer', () => {
    const bigIds = Array.from({ length: 60 }, (_, i) => i + 1);
    const bigEdges: LearnGraphEdge[] = [];
    for (let i = 1; i <= 40; i++) bigEdges.push(e(i + 20, i));
    for (let i = 1; i <= 20; i++) bigEdges.push(e(i + 40, i + 20));
    const pos = layoutDag(bigIds, bigEdges, { columnGap: 50 });
    const byLayer = new Map<number, number[]>();
    for (const p of pos.values()) {
      const xs = byLayer.get(p.depth) ?? [];
      xs.push(p.x);
      byLayer.set(p.depth, xs);
    }
    for (const xs of byLayer.values()) {
      expect(new Set(xs).size).toBe(xs.length); // no two nodes share a column
    }
  });
});

describe('defaultCollapsed', () => {
  it('collapses mastered nodes that have prerequisites', () => {
    const nodes = [node(1, 'mastered'), node(2, 'mastered'), node(3, 'available')];
    const edges = [e(2, 1), e(3, 2)];
    expect(defaultCollapsed(nodes, edges)).toEqual(new Set([2]));
  });

  it('leaves leaf mastered nodes (nothing to hide) expanded', () => {
    expect(defaultCollapsed([node(1, 'mastered')], [])).toEqual(new Set());
  });
});

describe('computeHidden', () => {
  it('hides mastered ancestors of collapsed nodes', () => {
    const nodes = [node(1, 'mastered'), node(2, 'mastered'), node(3, 'mastered')];
    const edges = [e(2, 1), e(3, 2)];
    expect(computeHidden(nodes, edges, new Set([3]))).toEqual(new Set([1, 2]));
  });

  it('keeps shared prerequisites visible when a visible node needs them', () => {
    // 3 collapsed hides 1..2, but 1 is also a prereq of visible 4 → stays.
    const nodes = [
      node(1, 'mastered'),
      node(2, 'mastered'),
      node(3, 'mastered'),
      node(4, 'available'),
    ];
    const edges = [e(2, 1), e(3, 2), e(4, 1)];
    expect(computeHidden(nodes, edges, new Set([3]))).toEqual(new Set([2]));
  });

  it('never hides non-mastered ancestors (locked chain stays explorable)', () => {
    const nodes = [node(1, 'locked'), node(2, 'mastered'), node(3, 'mastered')];
    const edges = [e(2, 1), e(3, 2)];
    // 2's ancestor 1 is locked (inconsistent data — the API can't produce
    // it, but the collapse math must not hide non-mastered nodes).
    expect(computeHidden(nodes, edges, new Set([3]))).toEqual(new Set([2]));
  });
});

describe('applyCollapse', () => {
  const nodes = [
    node(1, 'mastered'),
    node(2, 'mastered'),
    node(3, 'mastered'),
    node(4, 'available'),
  ];
  const edges = [e(2, 1), e(3, 2), e(4, 3)];

  it('drops hidden nodes and their edges, annotating the collapsed parent', () => {
    const view = applyCollapse(nodes, edges, new Set([3]));
    expect(view.nodes.map((n) => n.id)).toEqual([3, 4]); // 1 and 2 compress into 3
    expect(view.edges).toEqual([e(4, 3)]);
  });

  it('marks the collapsed node with its hidden count', () => {
    const view = applyCollapse(nodes, edges, new Set([3]));
    const n3 = view.nodes.find((n) => n.id === 3)!;
    expect(n3.isCollapsed).toBe(true);
    expect(n3.hiddenCount).toBe(2); // hides 2 (and 1 via 2)
    const n4 = view.nodes.find((n) => n.id === 4)!;
    expect(n4.isCollapsed).toBe(false);
  });

  it('reports collapsible nodes even when expanded', () => {
    const view = applyCollapse(nodes, edges, new Set());
    const n3 = view.nodes.find((n) => n.id === 3)!;
    expect(n3.collapsible).toBe(true); // has mastered ancestors
    const n4 = view.nodes.find((n) => n.id === 4)!;
    expect(n4.collapsible).toBe(true); // 3 is mastered
    const n1 = view.nodes.find((n) => n.id === 1)!;
    expect(n1.collapsible).toBe(false);
  });

  it('a collapsed node with nothing hidden renders as expanded', () => {
    const view = applyCollapse([node(1, 'locked'), node(2, 'locked')], [e(2, 1)], new Set([2]));
    const n2 = view.nodes.find((n) => n.id === 2)!;
    expect(n2.isCollapsed).toBe(false);
    expect(n2.hiddenCount).toBe(0);
  });
});

describe('revealNode', () => {
  const nodes = [node(1, 'mastered'), node(2, 'mastered'), node(3, 'mastered')];
  const edges = [e(2, 1), e(3, 2)];

  it('expands the collapsed ancestors covering the target', () => {
    const next = revealNode(nodes, edges, new Set([2, 3]), 1);
    // 1 is covered by both 2 and 3's collapse → both open.
    expect(next.has(2)).toBe(false);
    expect(next.has(3)).toBe(false);
  });

  it('leaves unrelated collapses untouched', () => {
    const next = revealNode(nodes, edges, new Set([3]), 2);
    expect(next.has(3)).toBe(false); // 2 covered by 3 → 3 opens
    const still = revealNode(nodes, edges, new Set([3]), 3);
    expect(still.has(3)).toBe(true); // revealing the collapsed node itself is a no-op
  });
});

describe('nodeVisual (state → visual mapping)', () => {
  it('maps locked to a dimmed, dashed, lock-glyph node', () => {
    const v = nodeVisual('locked');
    expect(v.opacity).toBeLessThan(1);
    expect(v.dashed).toBe(true);
    expect(v.glyph).toBe('lock');
    expect(v.pulse).toBe(false);
    expect(v.color.startsWith('var(')).toBe(true);
  });

  it('maps available to the accent + pulse (non-color cue)', () => {
    const v = nodeVisual('available');
    expect(v.color).toBe('var(--accent)');
    expect(v.pulse).toBe(true);
    expect(v.glyph).toBe('none');
  });

  it('maps mastered to success color + check glyph', () => {
    const v = nodeVisual('mastered');
    expect(v.color).toBe('var(--success)');
    expect(v.glyph).toBe('check');
    expect(v.radius).toBeGreaterThan(nodeVisual('locked').radius);
  });
});
