<script lang="ts">
  // Goal delete-confirmation dialog extracted from the /goals page (#1271
  // slice). `goal` is $bindable — cancel/close writes null back to the page.
  import ModalDialog from '$lib/components/ModalDialog.svelte';
  import type { Goal } from '$lib/api';
  import { t } from 'svelte-i18n';

  interface Props {
    /** The goal pending deletion; null hides the dialog. */
    goal: Goal | null;
    /** The parent owns the api call + list mutation. */
    onConfirm: () => void;
  }

  let { goal = $bindable(), onConfirm }: Props = $props();
</script>

{#if goal}
  <ModalDialog
    open={true}
    title={$t('goalsPage.deleteGoalConfirmTitle')}
    size="sm"
    onClose={() => (goal = null)}
  >
    <p style="margin: 0 0 16px; font-size: 14px; line-height: 1.5; color: var(--text-primary);">
      {$t('goalsPage.deleteGoalConfirmMessage', { values: { title: goal.title } })}
    </p>
    {#snippet footer()}
      <button
        type="button"
        class="btn btn-ghost"
        onclick={() => (goal = null)}
      >
        {$t('goalsPage.cancel')}
      </button>
      <button
        type="button"
        class="btn btn-danger"
        onclick={onConfirm}
      >
        {$t('goalsPage.delete')}
      </button>
    {/snippet}
  </ModalDialog>
{/if}
