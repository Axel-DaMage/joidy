import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { liquidGlass } from './liquidGlass';

describe('liquidGlass action', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    document.head.innerHTML = '';
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(private cb: ResizeObserverCallback) {}
        observe() {
          // Real ResizeObserver fires an initial observation callback, which
          // is what mounts the glass layers.
          this.cb([], this as unknown as ResizeObserver);
        }
        disconnect() {}
      }
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('mounts a rendered aurora SVG filter with an active SMIL animation', () => {
    const node = document.createElement('div');
    document.body.appendChild(node);
    const action = liquidGlass(node, { enabled: true });

    const svg = document.getElementById('aurora-svg-filter');
    expect(svg).not.toBeNull();
    expect(svg?.tagName.toLowerCase()).toBe('svg');
    // `display:none` can pause SMIL timelines for the turbulence filter; the
    // defs must stay in the render tree while taking no layout space (#1941).
    expect(svg?.style.display).not.toBe('none');
    expect(svg?.getAttribute('aria-hidden')).toBe('true');

    const turbulence = svg?.querySelector('feTurbulence');
    expect(turbulence).not.toBeNull();
    expect(turbulence?.querySelector('animate')?.getAttribute('attributeName')).toBe(
      'baseFrequency'
    );
    expect(turbulence?.querySelector('animate')?.getAttribute('repeatCount')).toBe(
      'indefinite'
    );

    const displacement = svg?.querySelector('feDisplacementMap');
    expect(displacement?.getAttribute('in')).toBe('SourceGraphic');
    // Without in2="noise" the animated turbulence is unused (#1941).
    expect(displacement?.getAttribute('in2')).toBe('noise');
    expect(turbulence?.getAttribute('result')).toBe('noise');

    const bg = node.querySelector<HTMLDivElement>('.lg-bg-layer');
    const glass = node.querySelector<HTMLDivElement>('.lg-glass-layer');
    expect(bg?.style.filter).toContain('url(');
    expect(bg?.style.filter).toContain('aurora-turbulence');
    expect(bg?.style.animation).toContain('lg-pan');
    expect(document.getElementById('lg-pan-style')?.textContent).toContain(
      '@keyframes lg-pan'
    );
    expect(glass?.style.backdropFilter).toBe('blur(16px) saturate(180%)');

    action.destroy();
  });

  it('reuses a single aurora filter and wraps SVG elements in the SVG namespace', () => {
    const a = document.createElement('div');
    const b = document.createElement('div');
    document.body.append(a, b);

    const first = liquidGlass(a, { enabled: true });
    const second = liquidGlass(b, { enabled: true });

    expect(document.querySelectorAll('#aurora-svg-filter')).toHaveLength(1);
    expect(document.querySelectorAll('#lg-pan-style')).toHaveLength(1);
    expect(a.querySelectorAll('.lg-bg-layer')).toHaveLength(1);
    expect(b.querySelectorAll('.lg-bg-layer')).toHaveLength(1);
    expect(document.getElementById('aurora-turbulence')?.namespaceURI).toBe(
      'http://www.w3.org/2000/svg'
    );

    first.destroy();
    second.destroy();
  });

  it('unmounts layers when disabled and remounts them cleanly', () => {
    const node = document.createElement('div');
    document.body.appendChild(node);
    const action = liquidGlass(node, { enabled: false });
    expect(node.querySelector('.lg-bg-layer')).toBeNull();

    action.update({ enabled: true });
    expect(node.querySelectorAll('.lg-bg-layer')).toHaveLength(1);
    expect(node.querySelectorAll('.lg-glass-layer')).toHaveLength(1);
    expect(node.querySelectorAll('.lg-reflection-layer')).toHaveLength(1);

    action.update({ enabled: false });
    expect(node.querySelector('.lg-bg-layer')).toBeNull();
    expect(node.querySelector('.lg-glass-layer')).toBeNull();
    expect(node.querySelector('.lg-reflection-layer')).toBeNull();

    action.destroy();
  });
});
