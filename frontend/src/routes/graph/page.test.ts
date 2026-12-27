import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, waitFor } from '@testing-library/svelte';

const { apiMock } = vi.hoisted(() => ({
  apiMock: { tags: { graph: vi.fn() }, ai: { cluster: vi.fn() } },
}));

// Canvas rendering stays in e2e/graph.spec.ts.
vi.mock('$lib/components/KnowledgeGraphForce.svelte', () => ({ default: () => {} }));
vi.mock('$app/state', () => import('$lib/testing/kitState'));
vi.mock('$app/navigation', () => import('$lib/testing/kitNavigation'));
vi.mock('$app/paths', () => import('$lib/testing/kitPaths'));
vi.mock('$lib/api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('$lib/api')>();
  const { mockApi } = await import('$lib/testing/apiMock');
  return { ...mod, api: mockApi(mod.api, apiMock) };
});

import GraphPage from './+page.svelte';
import { find, need } from '$lib/testing/dom';

describe('/graph', () => {
  beforeEach(() => {
    cleanup();
    apiMock.tags.graph.mockResolvedValue({
      nodes: [
        { id: 'n1', type: 'note', title: 'A' },
        { id: 'n2', type: 'note', title: 'B' },
        { id: 't1', type: 'tag', name: 'svelte' },
      ],
      edges: [
        { source: 'n1', target: 'n2', type: 'linked' },
        { source: 'n1', target: 't1', type: 'tagged' },
      ],
    });
    apiMock.ai.cluster.mockResolvedValue({ clusters: [] });
    render(GraphPage);
  });

  it('shows the title, banner, stats and detected topics', async () => {
    await waitFor(() => expect(document.title).toMatch(/grafo/i));
    expect(find('.beta-banner')).not.toBeNull();
    await waitFor(() => expect(need('.stats').textContent).toMatch(/2\s+notas/i));
    expect(need('.stats').textContent).toMatch(/1\s+tags?/i);
    expect(need('.stats').textContent).toMatch(/1\s+enlaces?/i);
    expect(need('.topic-clusters').textContent).toMatch(/temas detectados/i);
  });
});
