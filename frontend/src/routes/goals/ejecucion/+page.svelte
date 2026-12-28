<script lang="ts">
  import { onMount } from 'svelte';
  import { goto } from '$app/navigation';
  import { resolve } from '$app/paths';
  import { api } from '$lib/api';
  import { logger } from '$lib/utils/logger';
  import { t } from 'svelte-i18n';

  /**
   * «Modo Ejecución» deprecated (#2089): the view duplicated what Focus Mode
   * and the goal detail page already do better. The route stays alive as a
   * redirect so surviving deep links (status-bar pills, notifications,
   * bookmarks) land somewhere sensible:
   *   1. top of the execution queue → its goal detail,
   *   2. else the first ACTIVE goal → its detail,
   *   3. else → /goals.
   */
  onMount(() => {
    void (async () => {
      try {
        const queue = await api.goals.executionQueue('auto');
        const next = queue.items[0];
        if (next) {
          await goto(resolve('/goals/[id]', { id: String(next.id) }), {
            replaceState: true,
          });
          return;
        }
        const goals = await api.goals.list();
        const active = goals.find((g) => g.state === 'ACTIVE');
        if (active) {
          await goto(resolve('/goals/[id]', { id: String(active.id) }), {
            replaceState: true,
          });
          return;
        }
      } catch (e) {
        logger.error('[execution] redirect resolution failed:', e);
      }
      await goto(resolve('/goals'), { replaceState: true });
    })();
  });
</script>

<svelte:head>
  <title>{$t('executionPage.pageTitle')}</title>
</svelte:head>

<div class="exec-redirect">
  <span class="caption">{$t('executionPage.loading')}</span>
</div>

<style>
  .exec-redirect {
    height: 100%;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: var(--s4) var(--s5);
  }

  .caption {
    font-size: 12px;
    color: var(--text-muted);
  }
</style>
