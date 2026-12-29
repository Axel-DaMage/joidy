<script lang="ts" generics="T extends PresetChipOption">
  import type { PresetChipOption } from './primitives';

  interface Props {
    options: T[];
    ariaLabel: string;
    /** Pass (null = none) when the chips show a current choice. */
    activeId?: string | null;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onSelect: (option: T) => void;
  }

  const { options, ariaLabel, activeId, onSelect }: Props = $props();
</script>

<div class="preset-chips" role="group" aria-label={ariaLabel}>
  {#each options as opt (opt.id)}
    {const Icon = $derived(opt.icon)}
    <button type="button" class={['tag-chip', { active: opt.id === activeId }]} aria-pressed={activeId === undefined ? undefined : opt.id === activeId} onclick={() => onSelect(opt)}>
      {#if Icon}<Icon size={11} />{/if}
      {opt.label}
    </button>
  {/each}
</div>

<style>
  .preset-chips {
    display: flex;
    flex-wrap: wrap;
    gap: var(--s1_5);
  }
  .tag-chip {
    min-height: 32px;
    padding: 0 var(--s3);
    font-family: var(--font-sans);
    font-size: 12px;
  }
  @media (pointer: coarse), (max-width: 640px) {
    .tag-chip {
      min-height: 40px;
    }
  }
  .tag-chip.active {
    color: var(--xp-text);
    border-color: var(--accent-border);
    background: var(--xp-tint);
  }
</style>
