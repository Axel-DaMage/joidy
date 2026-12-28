<script lang="ts">
  interface Props {
    checked: boolean;
    ariaLabel: string;
    title?: string;
    disabled?: boolean;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onchange?: (checked: boolean) => void;
  }

  const {
    checked,
    ariaLabel,
    title = undefined,
    disabled = false,
    onchange = undefined,
  }: Props = $props();
</script>

<label class="switch" {title}>
  <input
    type="checkbox"
    {checked}
    {disabled}
    onchange={(e) => onchange?.(e.currentTarget.checked)}
    aria-label={ariaLabel}
  />
  <span class="slider"></span>
</label>

<style>
  /* Shared toggle — extracted from AlarmsPanel (#2092) so panels stop
     reinventing the same switch. */
  .switch {
    position: relative;
    display: inline-block;
    width: 36px;
    height: 20px;
    margin-right: var(--s1);
    flex-shrink: 0;
  }
  .switch input {
    opacity: 0;
    width: 0;
    height: 0;
    position: absolute;
  }
  .slider {
    position: absolute;
    inset: 0;
    border-radius: var(--r-full);
    background: var(--border);
    transition: background var(--t-fast);
    cursor: pointer;
  }
  .slider::before {
    content: '';
    position: absolute;
    width: 14px;
    height: 14px;
    left: 3px;
    top: 3px;
    border-radius: 50%;
    background: var(--text-primary);
    transition: transform var(--t-fast);
  }
  .switch input:checked + .slider {
    background: var(--xp);
  }
  .switch input:checked + .slider::before {
    transform: translateX(16px);
    background: var(--xp-contrast-text, var(--bg));
  }
  .switch input:focus-visible + .slider {
    outline: 2px solid var(--xp-2);
    outline-offset: 2px;
  }
  .switch input:disabled + .slider {
    opacity: 0.5;
    cursor: default;
  }
  @media (prefers-reduced-motion: reduce) {
    .slider,
    .slider::before {
      transition: none;
    }
  }
</style>
