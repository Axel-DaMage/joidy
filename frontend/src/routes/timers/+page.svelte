<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import { Timer } from '$lib/icons';
  import { t } from 'svelte-i18n';
  import AlarmEditorModal from '$lib/components/timers/AlarmEditorModal.svelte';
  import AlarmsPanel from '$lib/components/timers/AlarmsPanel.svelte';
  import StopwatchPanel from '$lib/components/timers/StopwatchPanel.svelte';
  import TimersPanel from '$lib/components/timers/TimersPanel.svelte';
  import { appHeaderTabs } from '$lib/stores/appHeader';
  import { initTimersEngine, saveAlarm, type Alarm } from '$lib/stores/timers';

  let editor = $state<{ alarm: Alarm | null; draft?: Partial<Alarm> } | null>(null);

  // Everything lives on one screen, so the header carries the page identity
  // as its only tab; cleared on unmount so the next route owns the strip.
  $effect(() => {
    appHeaderTabs.set({
      label: $t('timers.title'),
      activeId: 'time',
      onSelect: () => {},
      tabs: [{ id: 'time', label: $t('timers.title'), icon: Timer }],
    });
  });
  onDestroy(() => appHeaderTabs.set(null));

  onMount(() => {
    initTimersEngine();
  });
</script>

<svelte:head>
  <title>{$t('timers.pageTitle')}</title>
</svelte:head>

<div class="time-hub">
  <TimersPanel />
  <div class="rail">
    <AlarmsPanel
      onEdit={(alarm) => (editor = { alarm })}
      onNew={(draft) => (editor = { alarm: null, draft })}
    />
    <StopwatchPanel />
  </div>
</div>

{#if editor}
  <AlarmEditorModal
    alarm={editor.alarm}
    draft={editor.draft}
    onSave={(payload) => {
      saveAlarm(payload);
      editor = null;
    }}
    onClose={() => (editor = null)}
  />
{/if}

<!-- The full-screen clock alert overlay is mounted globally in +layout so it
     stays unmissable on any route (#1663). -->

<style>
  .time-hub {
    /* Height shared by the bottom panel of each column (TimerLauncher and
       StopwatchPanel use Panel's `fixed` mode): pinning both to the same
       value keeps their top edges aligned no matter what runs inside. */
    --hub-bottom-h: 272px;
    display: grid;
    grid-template-columns: minmax(0, 1fr) 380px;
    gap: var(--s3);
    height: 100%;
    padding: var(--s3);
    box-sizing: border-box;
  }
  .rail {
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    min-width: 0;
    min-height: 0;
  }
  @media (max-width: 1100px) {
    .time-hub {
      --hub-bottom-h: auto;
      grid-template-columns: minmax(0, 1fr);
      grid-auto-rows: max-content;
      overflow-y: auto;
    }
    /* Natural heights once stacked: the page scrolls, not each panel. */
    .time-hub :global(.panel.fill) {
      flex: none;
      min-height: 0;
    }
  }
</style>
