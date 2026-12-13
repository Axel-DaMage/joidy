<script lang="ts">
  import { displayTagName } from '$lib/utils/format';
  import { t } from 'svelte-i18n';

  interface Props {
    tag: string;
    removable?: boolean;
    isAI?: boolean;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onremove?: ((tag: string) => void) | undefined;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onclick?: ((tag: string) => void) | undefined;
  }

  const {
    tag,
    removable = false,
    isAI = false,
    onremove = undefined,
    onclick = undefined,
  }: Props = $props();

  function handleClick(e: MouseEvent) {
    e.stopPropagation();
    onclick?.(tag);
  }

  function handleKeydown(e: KeyboardEvent) {
    if (e.key === 'Enter') {
      e.preventDefault();
      e.stopPropagation();
      onclick?.(tag);
    }
  }

  function handleRemove(e: MouseEvent) {
    e.stopPropagation();
    onremove?.(tag);
  }
</script>

<span 
  class="tag-chip" 
  class:ai={isAI} 
  onclick={handleClick}
  onkeydown={handleKeydown}
  role="button"
  tabindex="0"
>
  {displayTagName(tag)}
  {#if isAI}
    <span class="ai-badge" title={$t('tagChip.aiSuggestion')}>ia</span>
  {/if}
  {#if removable}
    <button onclick={handleRemove} aria-label={$t('tagChip.removeTag', { values: { name: displayTagName(tag) } })}>×</button>
  {/if}
</span>

<style>
  .ai-badge {
    font-size: 9px;
    opacity: 0.7;
    letter-spacing: 0.05em;
  }
</style>
