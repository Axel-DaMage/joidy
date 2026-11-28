<script lang="ts">
  import Circle from 'lucide-svelte/icons/circle';
  import { getLucideIcon, loadLucideIcon } from '$lib/utils/lucideIcons';
  import { logger } from '$lib/utils/logger';

  interface Props {
    name?: string;
    size?: number;
    color?: string | undefined;
  }

  let { name = '', size = 18, color = undefined }: Props = $props();

  const emojiRegex = /\p{Extended_Pictographic}/u;

  let isEmoji = $derived(emojiRegex.test(name));

  // Lucide icons resolve synchronously from the curated map (#1311). Names
  // outside it load the full set as a single lazy chunk — `Circle` shows
  // until it lands.
  let resolved = $derived.by(() => {
    if (!name) return Circle;
    return getLucideIcon(name) ?? Circle;
  });
  let lazyComp: any = $state(null);
  let lucideComp: any = $derived(lazyComp ?? resolved);

  $effect(() => {
    // Reset the lazy override whenever the synchronous resolution is already
    // a real icon, or the name is empty/an emoji (`lucideComp` is not rendered
    // in the emoji branch).
    if (!name || isEmoji || resolved !== Circle) {
      lazyComp = null;
      return;
    }
    const requested = name;
    loadLucideIcon(requested)
      .then((loaded) => {
        if (loaded && name === requested) lazyComp = loaded;
      })
      // Failed lazy chunk: keep the Circle fallback (#1459).
      .catch((err) => logger.warn('[StreakIcon] lazy icon load failed:', err));
  });
</script>

{#if isEmoji}
  <span
    style="width: {size}px; height: {size}px; display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; font-size: {size}px; line-height: 1;"
    aria-hidden="true"
  >
    {name}
  </span>
{:else}
  {@const IconComp = lucideComp}
  <IconComp
    {size}
    {color}
    style="width: {size}px; height: {size}px; color: {color ||
      'inherit'}; display: inline-flex; flex-shrink: 0;"
  />
{/if}
