<script lang="ts">
  // Streak icons — same pack-reactive resolution as DynamicIcon, with an
  // emoji fallback for streaks configured with emoji instead of icon names.
  import IconBase from '$lib/icons/IconBase.svelte';

  interface Props {
    name?: string;
    size?: number;
    color?: string | undefined;
  }

  const { name = '', size = 18, color = undefined }: Props = $props();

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
{:else if name}
  <IconBase {name} {size} {color} />
{/if}
