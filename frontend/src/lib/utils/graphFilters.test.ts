import { describe, it, expect } from 'vitest';
import type { GraphEdge, GraphNode } from '$lib/api';
import { filterGraphData, type GraphFilterOptions } from './graphFilters';

function node(id: number | string, type: GraphNode['type'], extra: Partial<GraphNode> = {}): GraphNode {
	return { id, type, group: type, ...extra };
}

function edge(
	source: number | string,
	target: number | string,
	type: GraphEdge['type'] = 'linked'
): GraphEdge {
	return { source, target, type };
}

const ALL_ON: GraphFilterOptions = {
	showNotes: true,
	showTags: true,
	showUnresolved: true,
	showAttachments: true,
	showOrphans: true,
	showCooccurrences: true
};

describe('filterGraphData', () => {
	it('returns a copy of the input when everything is visible', () => {
		const src = {
			nodes: [node(1, 'note'), node(2, 'tag')],
			edges: [edge(1, 2)]
		};
		const out = filterGraphData(src, ALL_ON);
		expect(out.nodes).toEqual(src.nodes);
		expect(out.edges).toEqual(src.edges);
		expect(out.nodes).not.toBe(src.nodes);
		expect(out.edges).not.toBe(src.edges);
	});

	it('drops hidden node types and the edges touching them', () => {
		const src = {
			nodes: [node(1, 'note'), node(2, 'tag'), node(3, 'unresolved')],
			edges: [edge(1, 2), edge(2, 3)]
		};
		const out = filterGraphData(src, { ...ALL_ON, showTags: false });
		expect(out.nodes.map((n) => n.id)).toEqual([1, 3]);
		// Both edges referenced tag 2.
		expect(out.edges).toEqual([]);
	});

	it('honors the attachment pseudo-type cast', () => {
		const attachment = node('att-1', 'note');
		// The graph fabricates attachment nodes outside the GraphNode union.
		(attachment as { type: string }).type = 'attachment';
		const src = {
			nodes: [node(1, 'note'), attachment],
			edges: [edge(1, 'att-1')]
		};
		const visible = filterGraphData(src, ALL_ON);
		expect(visible.nodes).toHaveLength(2);
		const hidden = filterGraphData(src, { ...ALL_ON, showAttachments: false });
		expect(hidden.nodes.map((n) => n.id)).toEqual([1]);
		expect(hidden.edges).toEqual([]);
	});

	it('filters cooccurrence edges independently of node visibility', () => {
		const src = {
			nodes: [node(1, 'tag'), node(2, 'tag')],
			edges: [edge(1, 2, 'cooccurrence'), edge(1, 2, 'linked')]
		};
		const out = filterGraphData(src, { ...ALL_ON, showCooccurrences: false });
		expect(out.edges).toEqual([edge(1, 2, 'linked')]);
	});

	it('supports edges whose endpoints are resolved node objects', () => {
		const src = {
			nodes: [node(1, 'note'), node(2, 'note')],
			edges: [
				{
					source: { id: 1 } as unknown as number,
					target: { id: 2 } as unknown as number,
					type: 'linked'
				} as GraphEdge
			]
		};
		const out = filterGraphData(src, ALL_ON);
		expect(out.edges).toHaveLength(1);
	});

	it('showOrphans=false removes degree-0 nodes and re-prunes edges', () => {
		const src = {
			nodes: [node(1, 'note'), node(2, 'note'), node(3, 'note')],
			edges: [edge(1, 2)]
		};
		const out = filterGraphData(src, { ...ALL_ON, showOrphans: false });
		expect(out.nodes.map((n) => n.id)).toEqual([1, 2]);
		expect(out.edges).toHaveLength(1);
	});

	it('orphan pruning runs after type filtering, so a "linked" orphan still goes', () => {
		// Tag 2 is hidden → note 3's only edge dies with it → note 3 is an orphan.
		const src = {
			nodes: [node(1, 'note'), node(2, 'tag'), node(3, 'note')],
			edges: [edge(2, 3)]
		};
		const out = filterGraphData(src, {
			...ALL_ON,
			showTags: false,
			showOrphans: false
		});
		expect(out.nodes.map((n) => n.id)).toEqual([]);
		expect(out.edges).toEqual([]);
	});

	it('keeps orphan nodes when showOrphans=true', () => {
		const src = {
			nodes: [node(1, 'note'), node(2, 'note')],
			edges: [] as GraphEdge[]
		};
		const out = filterGraphData(src, ALL_ON);
		expect(out.nodes).toHaveLength(2);
	});
});
