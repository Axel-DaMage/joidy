import { beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render } from '@testing-library/svelte';
import GraphSettingsPanel from './GraphSettingsPanel.svelte';
import { click, find, need } from '$lib/testing/dom';

describe('GraphSettingsPanel', () => {
  beforeEach(async () => {
    cleanup();
    render(GraphSettingsPanel, {
      searchQuery: '',
      showNotes: true,
      showTags: true,
      showUnresolved: true,
      showAttachments: true,
      showOrphans: true,
      showCooccurrences: true,
      colorGroups: [],
      showLabels: true,
      showArrows: true,
      nodeSizeScale: 1,
      linkThicknessScale: 1,
      textScale: 1,
      labelThreshold: 1,
      enableCollision: true,
      centerForce: 1,
      repelForce: 1,
      linkForce: 1,
      linkDistance: 1,
      applyStyling: vi.fn(),
      rebuildGraph: vi.fn(),
      saveGroups: vi.fn(),
      addColorGroup: vi.fn(),
      removeColorGroup: vi.fn(),
      resetForces: vi.fn(),
    });
    await click('.settings-toggle-btn');
  });

  it('opens with its four sections and closes from the header', async () => {
    expect(need('.sidebar-header').textContent).toContain('Ajustes del Grafo');
    const sections = [...document.querySelectorAll('.accordion-header h5')].map(
      (el) => el.textContent
    );
    expect(sections).toEqual(['Filtros', 'Grupos de color', 'Visualización', 'Fuerzas']);
    await click('.close-panel-btn');
    expect(find('.settings-sidebar')).toBeNull();
  });

  it('expands one section at a time', async () => {
    expect(find('.accordion-content .panel-search')).not.toBeNull();
    await click('.accordion-header', 'Filtros');
    expect(find('.accordion-content')).toBeNull();
    await click('.accordion-header', 'Fuerzas');
    expect(document.querySelectorAll('.accordion-content')).toHaveLength(1);
    expect(need('.accordion-header', 'Fuerzas').getAttribute('aria-expanded')).toBe('true');
  });
});
