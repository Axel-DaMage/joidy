<script lang="ts">
  import { t } from 'svelte-i18n';
  import type { Snippet } from 'svelte';
  import type { WidgetId } from '$lib/stores/layout';
  import { WIDGET_REGISTRY } from '$lib/stores/layout';

  interface Props {
    id: WidgetId;
    /** Position inside the parent list — drives the `--m-i` stagger delay on
        the shared `m-rise` entrance (motion system, #1657). */
    index?: number;
    children?: Snippet;
  }

  const { id, index = 0, children }: Props = $props();

  const label = $derived(WIDGET_REGISTRY[id] ? $t(WIDGET_REGISTRY[id].labelKey) : id);
</script>

<div
  class="widget m-rise"
  role="listitem"
  aria-label={label}
  style="--m-i:{Math.min(index, 6)}"
>
  <div class="widget-content">
    {@render children?.()}
  </div>
</div>

<style>
  .widget {
    position: relative;
    width: 100%;
    background: transparent;
    overflow: hidden;
    box-shadow: none;
    flex-shrink: 1;
    min-height: 0;
  }

  .widget-content {
    width: 100%;
    min-height: 0;
  }

  /* Force-neutral container even if older accent styles remain in cache/builds. */
  .widget::before,
  .widget::after {
    content: none;
    display: none;
  }
</style>
