<script lang="ts">
  import { displayTagName } from '$lib/utils/format';
  import { t } from 'svelte-i18n';

  interface Props {
    tag: string;
    removable?: boolean;
    isAI?: boolean;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onRemove?: ((tag: string) => void) | undefined;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onClick?: ((tag: string) => void) | undefined;
  }

  const {
    tag,
    removable = false,
    isAI = false,
    onRemove = undefined,
    onClick = undefined,
  }: Props = $props();

  function handleClick(e: MouseEvent) {
    e.stopPropagation();
    onClick?.(tag);
  }

  function handleKeydown(e: KeyboardEvent) {
    if (e.key === 'Enter') {
      e.preventDefault();
      e.stopPropagation();
      onClick?.(tag);
    }
  }

  function handleRemove(e: MouseEvent) {
    e.stopPropagation();
    onRemove?.(tag);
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
    <span class="ai-badge" title={$t('tagChip.aiSuggestion')}>{$t('tagChip.aiBadge')}</span>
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
