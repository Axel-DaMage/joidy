<script lang="ts">
  // Keyboard-shortcuts settings section (#2558): every registered command
  // (utils/keybindings.COMMANDS) listed per scope with capture-based
  // rebinding, per-row reset and inline collision warnings (warn — never
  // block). Persistence rides the synced user-settings blob via
  // stores/keybindings.ts, so bindings follow the account across devices.
  import { RotateCcw, TriangleAlert, X, Plus } from '$lib/icons';
  import DynamicIcon from './DynamicIcon.svelte';
  import { keybindingState, resolvedBindings } from '$lib/stores/keybindings';
  import {
    COMMANDS,
    VIM_SCOPES,
    eventToChord,
    formatChord,
    isMacLike,
    collisionsByCommand,
    isBareChord,
    type CommandDef,
    type KeyScope,
    type VimScope,
  } from '$lib/utils/keybindings';
  import { t } from 'svelte-i18n';

  const mac = isMacLike();

  const globalCommands = COMMANDS.filter((c) => c.scope === 'global');
  const editorCommands = COMMANDS.filter((c) => c.scope === 'editor');

  /** Which (command, scope) cell is armed to capture the next keydown. */
  interface SlotKey {
    commandId: string;
    scope: KeyScope;
  }
  let recording = $state<SlotKey | null>(null);
  let rejectedBareChord = $state<string | null>(null);

  const isRecording = (commandId: string, scope: KeyScope) =>
    recording?.commandId === commandId && recording.scope === scope;

  // commandId → collisions — the warn-not-block surfacing.
  const collisions = $derived(collisionsByCommand($resolvedBindings));

  const overrideCount = $derived(
    Object.keys($keybindingState.overrides).length +
      VIM_SCOPES.reduce(
        (n, s) => n + Object.keys($keybindingState.vim[s] ?? {}).length,
        0
      )
  );

  const isOverridden = (commandId: string) =>
    commandId in $keybindingState.overrides;

  function startCapture(commandId: string, scope: KeyScope) {
    rejectedBareChord = null;
    recording = { commandId, scope };
  }

  /** Keydown on an armed record button — capture the chord into the slot.
   *  Bare Escape cancels (it doubles as the vim/zen escape path); a modified
   *  Escape chord still captures. */
  function handleCaptureKeydown(e: KeyboardEvent) {
    if (!recording) return;
    if (e.key === 'Escape' && !e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey) {
      e.preventDefault();
      e.stopPropagation();
      recording = null;
      rejectedBareChord = null;
      return;
    }
    const chord = eventToChord(e);
    if (!chord) return; // modifier-only press — keep listening for the combo
    e.preventDefault();
    e.stopPropagation();
    const { commandId, scope } = recording;
    if (!scope.startsWith('vim-') && isBareChord(chord)) {
      rejectedBareChord = chord;
      return;
    }
    rejectedBareChord = null;
    recording = null;
    applyChord(commandId, scope, chord);
  }

  function applyChord(commandId: string, scope: KeyScope, chord: string) {
    if (scope.startsWith('vim-')) {
      // Vim slots hold a single chord per command — capture replaces.
      keybindingState.setVimChord(scope as VimScope, commandId, chord);
      return;
    }
    const current = $resolvedBindings.byCommand[commandId] ?? [];
    if (!current.includes(chord)) {
      keybindingState.setCommandChords(commandId, [...current, chord]);
    }
  }

  function removeChord(commandId: string, chord: string) {
    const current = $resolvedBindings.byCommand[commandId] ?? [];
    keybindingState.setCommandChords(
      commandId,
      current.filter((c) => c !== chord)
    );
  }

  function resetCommand(commandId: string) {
    keybindingState.setCommandChords(commandId, null);
  }

  function resetAll() {
    recording = null;
    keybindingState.resetAll();
  }

  const conflictLabel = (commandIds: string[]) =>
    commandIds.map((id) => $t(`commands.${id}`)).join(', ');
</script>

<div class="section-content">
  <div class="row-hint">{$t('settings.shortcuts.hint')}</div>

  <div class="row">
    <div class="row-label">
      <span>
        {$t('settings.shortcuts.customized', { values: { count: overrideCount } })}
      </span>
    </div>
    <button class="toggle" disabled={overrideCount === 0} onclick={resetAll}>
      <RotateCcw size={11} />
      <span>{$t('settings.shortcuts.resetAll')}</span>
    </button>
  </div>

  <!-- ── Global scope ── -->
  <div class="kb-group-title mono">{$t('settings.shortcuts.groupGlobal')}</div>
  {#each globalCommands as cmd (cmd.id)}
    <div class="kb-row">
      <div class="kb-name">
        <DynamicIcon name={cmd.icon} size={13} />
        <span>{$t(`commands.${cmd.id}`)}</span>
      </div>
      <div class="kb-cell">
        {@render primarySlot(cmd, $resolvedBindings.byCommand[cmd.id] ?? [])}
      </div>
    </div>
    {@render conflictRow(collisions.get(cmd.id) ?? [])}
  {/each}

  <!-- ── Editor scope (+ per-vim-mode slots) ── -->
  <div class="kb-group-title mono">{$t('settings.shortcuts.groupEditor')}</div>
  <div class="kb-head">
    <span class="kb-col-label"></span>
    <span class="kb-col-label mono">{$t('settings.shortcuts.colEditor')}</span>
    <span class="kb-col-label mono">{$t('settings.shortcuts.colVimNormal')}</span>
    <span class="kb-col-label mono">{$t('settings.shortcuts.colVimInsert')}</span>
  </div>
  {#each editorCommands as cmd (cmd.id)}
    <div class="kb-row kb-row-grid">
      <div class="kb-name">
        <DynamicIcon name={cmd.icon} size={13} />
        <span>{$t(`commands.${cmd.id}`)}</span>
      </div>
      <div class="kb-cell">
        {@render primarySlot(cmd, $resolvedBindings.byCommand[cmd.id] ?? [])}
      </div>
      {#each VIM_SCOPES as scope (scope)}
        <div class="kb-cell">
          {@render vimSlot(cmd, scope, $resolvedBindings.vim[scope]?.[cmd.id])}
        </div>
      {/each}
    </div>
    {@render conflictRow(collisions.get(cmd.id) ?? [])}
  {/each}
  <div class="row-hint">{$t('settings.shortcuts.vimHint')}</div>
</div>

<!-- Primary-scope binding cell: all effective chords as removable chips +
     an add/record affordance + a reset when overridden. -->
{#snippet primarySlot(cmd: CommandDef, chords: string[])}
  {#if isRecording(cmd.id, cmd.scope)}
    {@render recordButton()}
  {:else}
    {#each chords as chord (chord)}
      <span class="kb-chip mono">
        {formatChord(chord, mac)}
        <button
          class="kb-chip-x"
          aria-label={$t('settings.shortcuts.removeBinding', {
            values: { chord: formatChord(chord, mac) },
          })}
          onclick={() => removeChord(cmd.id, chord)}
        >
          <X size={9} />
        </button>
      </span>
    {/each}
    {#if chords.length === 0}
      <span class="kb-unbound mono">{$t('settings.shortcuts.unbound')}</span>
    {/if}
    <button
      class="kb-add"
      title={$t('settings.shortcuts.addBinding')}
      aria-label={$t('settings.shortcuts.addBinding')}
      onclick={() => startCapture(cmd.id, cmd.scope)}
    >
      <Plus size={11} />
    </button>
    {#if isOverridden(cmd.id)}
      <button
        class="kb-add"
        title={$t('settings.shortcuts.resetDefault')}
        aria-label={$t('settings.shortcuts.resetDefault')}
        onclick={() => resetCommand(cmd.id)}
      >
        <RotateCcw size={10} />
      </button>
    {/if}
  {/if}
{/snippet}

<!-- Vim-mode slot: single optional chord per command per mode. -->
{#snippet vimSlot(cmd: CommandDef, scope: VimScope, chord: string | undefined)}
  {#if isRecording(cmd.id, scope)}
    {@render recordButton()}
  {:else}
    {#if chord}
      <span class="kb-chip mono">
        {formatChord(chord, mac)}
        <button
          class="kb-chip-x"
          aria-label={$t('settings.shortcuts.removeBinding', {
            values: { chord: formatChord(chord, mac) },
          })}
          onclick={() => keybindingState.setVimChord(scope, cmd.id, null)}
        >
          <X size={9} />
        </button>
      </span>
    {/if}
    <button
      class="kb-add"
      title={$t('settings.shortcuts.addBinding')}
      aria-label={$t('settings.shortcuts.addBinding')}
      onclick={() => startCapture(cmd.id, scope)}
    >
      <Plus size={11} />
    </button>
  {/if}
{/snippet}

<!-- Armed capture button: focused by the click that armed it, so the next
     keydown on it is the chord. Blur cancels. -->
{#snippet recordButton()}
  <button
    class="kb-chip kb-recording mono"
    onkeydown={handleCaptureKeydown}
    onblur={() => {
      recording = null;
      rejectedBareChord = null;
    }}
  >
    {$t('settings.shortcuts.recording')}
  </button>
  {#if rejectedBareChord}
    <span class="kb-capture-warning" role="alert">
      <TriangleAlert size={10} />
      {$t('settings.shortcuts.bareChordRejected', {
        values: { chord: formatChord(rejectedBareChord, mac) },
      })}
    </span>
  {/if}
{/snippet}

{#snippet conflictRow(conflicts: { chord: string; commandIds: string[] }[])}
  {#if conflicts.length > 0}
    <div class="kb-conflict" role="alert">
      <TriangleAlert size={11} />
      <span>
        {#each conflicts as conflict, i (conflict.chord)}
          {#if i > 0}·{/if}
          {$t('settings.shortcuts.conflict', {
            values: {
              chord: formatChord(conflict.chord, mac),
              commands: conflictLabel(conflict.commandIds),
            },
          })}
        {/each}
      </span>
    </div>
  {/if}
{/snippet}

<style>
  .section-content {
    display: flex;
    flex-direction: column;
  }

  .row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 6px 0;
  }

  .row-label {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: 12px;
    color: var(--text-secondary);
  }

  .row-hint {
    font-size: 10px;
    color: var(--text-muted);
    line-height: 1.4;
    padding: 0 0 4px;
  }

  .toggle {
    background: none;
    border: 1px solid var(--border);
    border-radius: var(--r);
    padding: 3px 8px;
    font-size: 11px;
    font-family: var(--font-mono);
    color: var(--text-muted);
    cursor: pointer;
    display: flex;
    align-items: center;
    gap: 4px;
    white-space: nowrap;
    transition: border-color var(--t-fast);
  }
  .toggle:hover:not(:disabled) {
    border-color: var(--text-muted);
  }
  .toggle:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .kb-group-title {
    font-size: 10px;
    text-transform: uppercase;
    letter-spacing: 0.1em;
    color: var(--text-muted);
    padding: var(--s3) 0 var(--s1);
  }

  .kb-head {
    display: grid;
    grid-template-columns: minmax(0, 1fr) repeat(3, minmax(0, 150px));
    gap: var(--s2);
    padding-bottom: 2px;
  }
  .kb-col-label {
    font-size: 9px;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--text-muted);
    text-align: left;
  }

  .kb-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--s2);
    padding: 3px 0;
  }
  .kb-row-grid {
    display: grid;
    grid-template-columns: minmax(0, 1fr) repeat(3, minmax(0, 150px));
    align-items: center;
  }

  .kb-name {
    display: flex;
    align-items: center;
    gap: 7px;
    font-size: 12px;
    color: var(--text-secondary);
    min-width: 0;
  }

  .kb-cell {
    display: flex;
    align-items: center;
    gap: 4px;
    flex-wrap: wrap;
    min-width: 0;
  }

  .kb-chip {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 2px 6px;
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r-sm);
    font-size: 10px;
    color: var(--text-primary);
  }

  .kb-chip-x {
    display: inline-flex;
    align-items: center;
    background: none;
    border: none;
    color: var(--text-muted);
    cursor: pointer;
    padding: 0;
  }
  .kb-chip-x:hover {
    color: var(--error);
  }

  .kb-capture-warning {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    margin-left: 6px;
    color: var(--warning, #d99526);
    font-size: 10px;
    line-height: 1.3;
  }

  .kb-recording {
    color: var(--xp);
    border-color: var(--xp);
    animation: kb-pulse 1.2s ease-in-out infinite;
  }
  @keyframes kb-pulse {
    0%,
    100% {
      opacity: 1;
    }
    50% {
      opacity: 0.45;
    }
  }

  .kb-unbound {
    font-size: 10px;
    color: var(--text-muted);
  }

  .kb-add {
    display: inline-flex;
    align-items: center;
    background: none;
    border: 1px dashed var(--border);
    border-radius: var(--r-sm);
    color: var(--text-muted);
    cursor: pointer;
    padding: 2px 4px;
  }
  .kb-add:hover {
    color: var(--text-primary);
    border-color: var(--text-muted);
  }

  .kb-conflict {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 10px;
    color: var(--warning);
    padding: 0 0 4px;
  }

  @media (max-width: 720px) {
    .kb-head {
      display: none;
    }
    .kb-row-grid {
      grid-template-columns: minmax(0, 1fr);
      gap: 4px;
      padding: 6px 0;
    }
  }
</style>
