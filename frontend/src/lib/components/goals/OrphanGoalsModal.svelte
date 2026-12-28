<script lang="ts">
  // Pending-removal resolver ("Modal de Consistencia") extracted from the
  // /goals page (#1271 slice). Non-dismissible: the parent renders it only
  // while `pendingGoals.length > 0` and every goal must be actioned.
  import ModalDialog from '$lib/components/ModalDialog.svelte';
  import type { Goal } from '$lib/api';
  import { formatFailConfig, temporalityLabels } from '$lib/utils/goalsDerived';
  import { t } from 'svelte-i18n';

  interface Props {
    /** Goals flagged `pending_removal` — orphaned by linked-note edits. */
    goals: Goal[];
    /** The parent owns the api call + list mutation. */
    onResolve: (goalId: number, action: 'delete' | 'manual' | 'cancel') => void;
  }

  let { goals, onResolve }: Props = $props();
</script>

<ModalDialog open={true} title={$t('goalsPage.orphans.title')} size="md" onClose={() => {}}>
  <p class="removal-desc">
    {$t('goalsPage.orphans.description')}
  </p>
  {#each goals as pg (pg.id)}
    <div class="removal-item">
      <div class="removal-info">
        <span class="removal-title">{pg.title}</span>
        <span class="removal-meta">{temporalityLabels($t)[pg.temporality] ?? pg.temporality} · {formatFailConfig(pg.fail_config, $t)}</span>
      </div>
      <div class="removal-actions">
        <button
          class="btn btn-ghost removal-btn manual"
          title={$t('goalsPage.keepManual')}
          onclick={() => onResolve(pg.id, 'manual')}
        >
          {$t('goalsPage.orphans.manual')}
        </button>
        <button
          class="btn btn-ghost removal-btn cancel"
          title={$t('goalsPage.cancelArchive')}
          onclick={() => onResolve(pg.id, 'cancel')}
        >
          {$t('common.cancel')}
        </button>
        <button
          class="btn btn-ghost removal-btn delete"
          title={$t('goalsPage.deletePermanent')}
          onclick={() => onResolve(pg.id, 'delete')}
        >
          {$t('common.delete')}
        </button>
      </div>
    </div>
  {/each}
</ModalDialog>

<style>
  /* Modal de Consistencia */
  .removal-desc {
    font-size: 13px;
    color: var(--text-muted);
    line-height: 1.5;
    margin: 0;
  }
  .removal-item {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: var(--s3);
    background: var(--surface-hover);
    border: 1px solid var(--border);
    border-radius: var(--r);
    gap: var(--s3);
    margin-top: var(--s3);
  }
  .removal-info {
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
  }
  .removal-title {
    font-size: 14px;
    font-weight: 500;
    color: var(--text-primary);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .removal-meta {
    font-size: 11px;
    color: var(--text-muted);
    font-family: var(--font-mono);
  }
  .removal-actions {
    display: flex;
    gap: 6px;
    flex-shrink: 0;
  }
  .removal-btn {
    font-size: 11px;
    padding: 4px 10px;
    border-radius: var(--r);
    font-family: var(--font-mono);
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }
  .removal-btn.manual {
    color: var(--success);
    border: 1px solid color-mix(in srgb, var(--success) 30%, transparent);
  }
  .removal-btn.manual:hover {
    background: color-mix(in srgb, var(--success) 10%, transparent);
  }
  .removal-btn.cancel {
    color: var(--warning);
    border: 1px solid color-mix(in srgb, var(--warning) 30%, transparent);
  }
  .removal-btn.cancel:hover {
    background: color-mix(in srgb, var(--warning) 10%, transparent);
  }
  .removal-btn.delete {
    color: var(--error);
    border: 1px solid color-mix(in srgb, var(--error) 30%, transparent);
  }
  .removal-btn.delete:hover {
    background: color-mix(in srgb, var(--error) 10%, transparent);
  }
</style>
