<script lang="ts" generics="T extends PresetChipOption">
  import type { PresetChipOption } from './primitives';

  interface Props {
    options: T[];
    ariaLabel: string;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onSelect: (option: T) => void;
  }

  const { options, ariaLabel, onSelect }: Props = $props();
</script>

<div class="preset-chips" role="group" aria-label={ariaLabel}>
  {#each options as opt (opt.id)}
    {const Icon = $derived(opt.icon)}
    <button type="button" class="preset-chip" onclick={() => onSelect(opt)}>
      {#if Icon}<Icon size={11} />{/if}
      {opt.label}
    </button>
  {/each}
</div>

<style>
  .preset-chips {
    display: flex;
    gap: var(--s1_5);
    flex-wrap: wrap;
  }
  /* Ghost chip — the calendar layer-toggle convention: transparent chip,
     muted text, accent tint on press. Single metric for timer presets and
     alarm repeat presets (#2092). */
  .preset-chip {
    display: inline-flex;
    align-items: center;
    gap: var(--s1);
    padding: var(--s1_5) var(--s3);
    font-size: 12px;
    font-family: var(--font-sans);
    background: transparent;
    border: 1px solid var(--border);
    border-radius: var(--r-full);
    color: var(--text-muted);
    cursor: pointer;
    white-space: nowrap;
    transition:
      color var(--t-fast),
      background var(--t-fast),
      border-color var(--t-fast);
  }
  .preset-chip:hover {
    color: var(--text-primary);
    border-color: var(--text-muted);
  }
  .preset-chip:focus-visible {
    outline: 1px solid var(--xp);
    outline-offset: 2px;
  }
  .preset-chip:active {
    background: color-mix(in srgb, var(--link) 14%, transparent);
    border-color: color-mix(in srgb, var(--link) 45%, var(--border));
    color: var(--link);
  }
  @media (prefers-reduced-motion: reduce) {
    .preset-chip {
      transition: none;
    }
  }
</style>
