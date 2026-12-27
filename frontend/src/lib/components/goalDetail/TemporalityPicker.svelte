<script lang="ts">
  import type { Goal } from '$lib/api';

  const TEMPORALITIES: Goal['temporality'][] = ['DAILY', 'WEEKLY', 'MONTHLY', 'ANNUAL', 'ONEOFF'];

  let {
    value = $bindable(),
  }: {
    value: Goal['temporality'];
  } = $props();
</script>

<div class="ng-freq-grid">
  {#each TEMPORALITIES as temp (temp)}
    <button class="ng-freq-btn" class:active={value === temp} onclick={() => value = temp}>
      {temp === 'DAILY' ? 'Diario' : temp === 'WEEKLY' ? 'Semanal' : temp === 'MONTHLY' ? 'Mensual' : temp === 'ANNUAL' ? 'Anual' : 'Único'}
    </button>
  {/each}
</div>

<style>
  .ng-freq-grid {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 8px;
  }

  .ng-freq-btn {
    padding: 10px;
    font-size: 12px;
    background: var(--surface-hover);
    border: 1px solid var(--border);
    border-radius: var(--r);
    color: var(--text-muted);
    cursor: pointer;
    transition: all 0.2s;
  }

  .ng-freq-btn:hover { border-color: var(--text-muted); }
  .ng-freq-btn.active { background: var(--hover); color: var(--text-primary); border-color: var(--text-primary); }

  /* ── Responsive ── */
  @media (max-width: 768px) {
    .ng-freq-grid {
      grid-template-columns: repeat(2, 1fr);
    }
  }

  @media (max-width: 480px) {
    .ng-freq-grid {
      grid-template-columns: 1fr 1fr;
    }
  }
</style>
