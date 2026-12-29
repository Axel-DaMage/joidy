<script lang="ts">
  import type { Goal } from '$lib/api';
  import { t } from 'svelte-i18n';

  let {
    value = $bindable(),
  }: {
    value: Goal['fail_config'];
  } = $props();
</script>

<div class="ng-fail-options">
  <button class={['ng-fail-btn', { active: value === 'STATIC' }]} onclick={() => value = 'STATIC'}>
    <strong>{$t('goalDetail.static')}</strong>
    <span>{$t('goalDetail.staticDesc')}</span>
  </button>
  <button class={['ng-fail-btn', { active: value === 'ROLLOVER' }]} onclick={() => value = 'ROLLOVER'}>
    <strong>{$t('goalDetail.rollover')}</strong>
    <span>{$t('goalDetail.rolloverDesc')}</span>
  </button>
  <button class={['ng-fail-btn', { active: value === 'SNOWBALL' }]} onclick={() => value = 'SNOWBALL'}>
    <strong>{$t('goalDetail.snowball')}</strong>
    <span>{$t('goalDetail.snowballDesc')}</span>
  </button>
</div>

<style>
  .ng-fail-options {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .ng-fail-btn {
    display: flex;
    flex-direction: column;
    padding: 12px;
    background: var(--surface-hover);
    border: 1px solid var(--border);
    border-radius: var(--r);
    text-align: left;
    cursor: pointer;
    transition: all var(--t-normal);
  }

  .ng-fail-btn strong { font-size: 13px; color: var(--text-secondary); }
  .ng-fail-btn span { font-size: 11px; color: var(--text-muted); margin-top: 2px; }
  .ng-fail-btn:hover { border-color: var(--text-muted); }
  .ng-fail-btn.active { background: rgba(var(--primary-rgb, 139, 92, 246), 0.1); border-color: var(--primary); }
</style>
