<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import { AlarmClock, Timer, Hourglass, Plus } from '$lib/icons';
  import { t } from 'svelte-i18n';
  import AlarmsPanel from '$lib/components/timers/AlarmsPanel.svelte';
  import TimersPanel from '$lib/components/timers/TimersPanel.svelte';
  import StopwatchPanel from '$lib/components/timers/StopwatchPanel.svelte';
  import NextUpHero from '$lib/components/timers/NextUpHero.svelte';
  import AlarmEditorModal from '$lib/components/timers/AlarmEditorModal.svelte';
  import { initTimersEngine, saveAlarm, type Alarm } from '$lib/stores/timers';
  import { appHeaderTabs } from '$lib/stores/appHeader';
  import { rise } from '$lib/utils/motion';

  type TimeHubTab = 'timers' | 'stopwatch' | 'alarms';

  let tab = $state<TimeHubTab>('timers');
  let editorOpen = $state(false);
  let editing = $state<Alarm | null>(null);

  function openNewAlarm() {
    editing = null;
    editorOpen = true;
  }
  function openEditAlarm(a: Alarm) {
    editing = a;
    editorOpen = true;
  }
  function onAlarmSave(payload: Omit<Alarm, 'id'> & { id?: string }) {
    saveAlarm(payload);
    editorOpen = false;
    editing = null;
  }

  // Page identity + tool tabs live in the global app header; cleared on
  // unmount so the next route owns the strip.
  $effect(() => {
    appHeaderTabs.set({
      label: $t('timers.title'),
      activeId: tab,
      onSelect: (id) => {
        if (id === 'timers' || id === 'stopwatch' || id === 'alarms') {
          tab = id;
        }
      },
      tabs: [
        { id: 'timers', label: $t('timers.sections.timers'), icon: Timer },
        { id: 'stopwatch', label: $t('timers.sections.stopwatch'), icon: Hourglass },
        { id: 'alarms', label: $t('timers.sections.alarms'), icon: AlarmClock },
      ],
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

<div class="timers-page">
  <!-- "What's next" stays visible across tabs — it summarizes all three
       tools and its alarm shortcut switches to the Alarms tab. -->
  <NextUpHero onNavigate={(id) => (tab = id)} />

  {#if tab === 'timers'}
    <section
      class="panel card"
      aria-label={$t('timers.sections.timers')}
      in:rise
    >
      <header class="panel-head">
        <Timer size={15} strokeWidth={1.8} />
        <h2>{$t('timers.sections.timers')}</h2>
      </header>
      <TimersPanel />
    </section>
  {:else if tab === 'stopwatch'}
    <section
      class="panel card"
      aria-label={$t('timers.sections.stopwatch')}
      in:rise
    >
      <header class="panel-head">
        <Hourglass size={15} strokeWidth={1.8} />
        <h2>{$t('timers.sections.stopwatch')}</h2>
      </header>
      <StopwatchPanel />
    </section>
  {:else}
    <section
      class="panel card"
      aria-label={$t('timers.sections.alarms')}
      in:rise
    >
      <header class="panel-head">
        <AlarmClock size={15} strokeWidth={1.8} />
        <h2>{$t('timers.sections.alarms')}</h2>
        <button type="button" class="btn btn-ghost head-action" onclick={openNewAlarm}>
          <Plus size={14} />
          {$t('timers.alarm.new')}
        </button>
      </header>
      <AlarmsPanel onEdit={openEditAlarm} />
    </section>
  {/if}
</div>

{#if editorOpen}
  <AlarmEditorModal
    alarm={editing}
    onSave={onAlarmSave}
    onClose={() => {
      editorOpen = false;
      editing = null;
    }}
  />
{/if}

<!-- The full-screen clock alert overlay is mounted globally in +layout so it
     stays unmissable on any route (#1663). -->

<style>
  .timers-page {
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    padding: var(--s3);
    box-sizing: border-box;
    height: 100%;
    overflow-y: auto;
  }
  .panel {
    padding: var(--s3);
    display: flex;
    flex-direction: column;
    gap: var(--s3);
    min-width: 0;
    flex: 1;
  }
  .panel-head {
    display: flex;
    align-items: center;
    gap: var(--s2);
    color: var(--text-secondary);
  }
  .panel-head h2 {
    margin: 0;
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0.01em;
    color: var(--text-primary);
  }
  .head-action {
    margin-left: auto;
    padding: var(--s1) var(--s2);
    font-size: 12px;
  }
</style>
