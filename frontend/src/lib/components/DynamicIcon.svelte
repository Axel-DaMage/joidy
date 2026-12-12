<script lang="ts">
  // Dynamic icons (name comes from data/config) — resolves reactively against
  // the active icon pack via IconBase. The `pack` prop is accepted for
  // backwards compatibility but ignored: the pack is a single global setting.
  import IconBase from '$lib/icons/IconBase.svelte';

  interface Props {
    name: string;
    size?: number;
    color?: string | undefined;
    pack?: string | undefined;
  }

  const { name, size = 18, color = undefined }: Props = $props();

  const emojiRegex = /\p{Extended_Pictographic}/u;
  const isEmoji = $derived(emojiRegex.test(name));
</script>

{#if isEmoji}
  <span
    style="width: {size}px; height: {size}px; display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; font-size: {size}px; line-height: 1;"
    aria-hidden="true"
  >
    {name}
  </span>
{:else}
  <IconBase {name} {size} {color} />
{/if}
