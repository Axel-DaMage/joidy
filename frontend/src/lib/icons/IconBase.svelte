<script lang="ts">
  // Reactive icon renderer: resolves `name` (canonical lucide PascalCase, or
  // any legacy/kebab variant) against the active icon pack. Lucide is always
  // synchronous; phosphor swaps in once its shared chunk lands, falling back
  // per-icon to lucide for the few names without an equivalent.
  import { activeIconPack } from '$lib/stores/settings';
  import {
    getLucideIcon,
    loadLucideIcon,
    canonicalLucideName,
  } from '$lib/utils/lucideIcons';
  import { phosphorIcons, ensurePhosphorLoaded } from './packLoader';
  import Circle from 'lucide-svelte/icons/circle';
  import { logger } from '$lib/utils/logger';
  import type { IconProps } from './types';

  interface Props extends IconProps {
    name: string;
  }

  const { name, size = 18, color = undefined, style = '', ...rest }: Props = $props();

  // eslint-disable-next-line @typescript-eslint/no-explicit-any -- lazy lucide icons are legacy SvelteComponent classes
  let lazyComp: any = $state(null);

  const IconComp = $derived.by(() => {
    const lucideComp = getLucideIcon(name) ?? lazyComp ?? Circle;
    if ($activeIconPack === 'phosphor') {
      const set = $phosphorIcons;
      if (set) {
        const ph = set[canonicalLucideName(name)];
        if (ph) return ph;
      }
    }
    return lucideComp;
  });

  $effect(() => {
    if ($activeIconPack === 'phosphor' && !$phosphorIcons) {
      ensurePhosphorLoaded();
    }
  });

  $effect(() => {
    // Names outside the curated map (user-picked picker icons not referenced
    // in code) load the full lucide set as a single lazy chunk — the curated
    // fallback shows until it lands.
    if (getLucideIcon(name)) {
      lazyComp = null;
      return;
    }
    const requested = name;
    loadLucideIcon(requested)
      .then((loaded) => {
        if (loaded && name === requested) lazyComp = loaded;
      })
      .catch((err) => logger.warn('[IconBase] lazy icon load failed:', err));
  });
</script>

<IconComp
  {size}
  width={size}
  height={size}
  {color}
  style="width: {size}px; height: {size}px; color: {color
    ? color
    : 'inherit'}; display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0;{style}"
  {...rest}
/>
