type LiquidGlassOptions = {
  enabled: boolean;
  blur?: number;
  chromaticAberration?: number;
  depth?: number;
  strength?: number;
  saturate?: number;
  brightness?: number;
};

export function liquidGlass(node: HTMLElement, options: LiquidGlassOptions) {
  let ro: ResizeObserver | null = null;
  let isEnabled = options.enabled;

  let bgLayer: HTMLDivElement | null = null;
  let glassLayer: HTMLDivElement | null = null;
  let reflectionLayer: HTMLDivElement | null = null;

  function ensureAuroraFilter() {
    if (document.getElementById('aurora-svg-filter')) return;

    const SVG_NS = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(SVG_NS, 'svg');
    svg.id = 'aurora-svg-filter';
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('focusable', 'false');
    // Keep the filter definition rendered-but-invisible (not `display:none`):
    // some browsers pause SMIL timelines for display:none SVG subtrees, which
    // freezes the aurora turbulence and leaves only the background pan (#1941).
    Object.assign(svg.style, {
      position: 'absolute',
      width: '0',
      height: '0',
      overflow: 'hidden',
      pointerEvents: 'none',
    });

    const filter = document.createElementNS(SVG_NS, 'filter');
    filter.id = 'aurora-turbulence';
    // Extend the filter region so the displacement doesn't clip at edges.
    filter.setAttribute('x', '-20%');
    filter.setAttribute('y', '-20%');
    filter.setAttribute('width', '140%');
    filter.setAttribute('height', '140%');
    filter.setAttribute('color-interpolation-filters', 'sRGB');

    const turbulence = document.createElementNS(SVG_NS, 'feTurbulence');
    turbulence.setAttribute('type', 'fractalNoise');
    turbulence.setAttribute('baseFrequency', '0.005 0.01');
    turbulence.setAttribute('numOctaves', '4');
    turbulence.setAttribute('seed', '5');
    turbulence.setAttribute('result', 'noise');

    const animate = document.createElementNS(SVG_NS, 'animate');
    animate.setAttribute('attributeName', 'baseFrequency');
    animate.setAttribute('dur', '25s');
    animate.setAttribute('values', '0.005 0.01;0.01 0.02;0.005 0.01');
    animate.setAttribute('repeatCount', 'indefinite');
    turbulence.appendChild(animate);

    const displacement = document.createElementNS(SVG_NS, 'feDisplacementMap');
    displacement.setAttribute('in', 'SourceGraphic');
    // Without in2 the displacement defaults to SourceGraphic, so the animated
    // turbulence is never used and only the CSS pan appears to move (#1941).
    displacement.setAttribute('in2', 'noise');
    displacement.setAttribute('scale', '80');
    displacement.setAttribute('xChannelSelector', 'R');
    displacement.setAttribute('yChannelSelector', 'G');

    filter.append(turbulence, displacement);
    svg.appendChild(filter);
    document.body.appendChild(svg);
  }

  function ensureKeyframes() {
    if (!document.getElementById('lg-pan-style')) {
      const style = document.createElement('style');
      style.id = 'lg-pan-style';
      style.textContent = `
        @keyframes lg-pan {
          0% { background-position: 0% 50%; }
          100% { background-position: 100% 50%; }
        }
      `;
      document.head.appendChild(style);
    }
  }

  function mountLayers() {
    if (bgLayer && glassLayer) return;
    ensureAuroraFilter();
    ensureKeyframes();

    bgLayer = document.createElement('div');
    bgLayer.className = 'lg-bg-layer';
    Object.assign(bgLayer.style, {
      position: 'absolute',
      inset: '-20%',
      zIndex: '0',
      pointerEvents: 'none',
      background: `linear-gradient(
        110deg,
        var(--theme-ac) 0%,
        var(--theme-ac) 15%,
        #ff007f 25%,
        #ffea00 35%,
        var(--theme-ac) 50%,
        #00f0ff 65%,
        #7000ff 80%,
        var(--theme-ac) 100%
      )`,
      backgroundSize: '200% 200%',
      animation: 'lg-pan 8s ease-in-out infinite alternate',
      filter: 'url(#aurora-turbulence)',
      opacity: '0.9'
    });

    glassLayer = document.createElement('div');
    glassLayer.className = 'lg-glass-layer';
    Object.assign(glassLayer.style, {
      position: 'absolute',
      inset: '0',
      zIndex: '0',
      pointerEvents: 'none',
      borderRadius: 'inherit',
      background: 'rgba(255, 255, 255, 0.15)',
      boxShadow: '0 8px 32px rgba(31, 38, 135, 0.2), inset 0 4px 20px rgba(255, 255, 255, 0.3)',
      backdropFilter: 'blur(16px) saturate(180%)',
      WebkitBackdropFilter: 'blur(16px) saturate(180%)'
    });

    reflectionLayer = document.createElement('div');
    reflectionLayer.className = 'lg-reflection-layer';
    Object.assign(reflectionLayer.style, {
      position: 'absolute',
      inset: '0',
      zIndex: '2', // Above content for reflections
      pointerEvents: 'none',
      borderRadius: 'inherit',
      background: 'rgba(255, 255, 255, 0.1)',
      backdropFilter: 'blur(1px)',
      WebkitBackdropFilter: 'blur(1px)',
      boxShadow: 'inset -10px -8px 0px -11px rgba(255, 255, 255, 1), inset 0px -9px 0px -8px rgba(255, 255, 255, 1)',
      opacity: '0.6',
      filter: 'blur(1px) drop-shadow(10px 4px 6px rgba(0,0,0,0.5)) brightness(115%)'
    });

    node.appendChild(bgLayer);
    node.appendChild(glassLayer);
    node.appendChild(reflectionLayer);
    
    // Ensure node clips the oversized background
    if (window.getComputedStyle(node).overflow === 'visible') {
      node.style.overflow = 'hidden';
    }
    if (window.getComputedStyle(node).position === 'static') {
      node.style.position = 'relative';
    }
  }

  function unmountLayers() {
    if (bgLayer && bgLayer.parentNode) bgLayer.parentNode.removeChild(bgLayer);
    if (glassLayer && glassLayer.parentNode) glassLayer.parentNode.removeChild(glassLayer);
    if (reflectionLayer && reflectionLayer.parentNode) reflectionLayer.parentNode.removeChild(reflectionLayer);
    bgLayer = null;
    glassLayer = null;
    reflectionLayer = null;
  }

  function applyFilter() {
    if (!isEnabled) {
      unmountLayers();
      return;
    }
    mountLayers();
  }

  if (typeof ResizeObserver !== 'undefined') {
    ro = new ResizeObserver(() => {
      applyFilter();
    });
    ro.observe(node);
  } else {
    applyFilter();
  }

  return {
    update(newOptions: LiquidGlassOptions) {
      options = newOptions;
      isEnabled = newOptions.enabled;
      applyFilter();
    },
    destroy() {
      if (ro) ro.disconnect();
      unmountLayers();
    }
  };
}
