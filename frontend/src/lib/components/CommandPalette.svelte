<script lang="ts">
  import { fromAction } from 'svelte/attachments';
  import { onMount, onDestroy } from 'svelte';
  import { SvelteSet } from 'svelte/reactivity';
  import { goto } from '$app/navigation';
  import { resolve } from '$app/paths';
  import { backdropIn, enter } from '$lib/utils/motion';
  import { Search, CornerDownLeft } from '$lib/icons';
    import DynamicIcon from './DynamicIcon.svelte';
  import { notes } from '$lib/stores/notes';
  import { themeMode, devMode } from '$lib/stores/settings';
  import { isOpen, close } from '$lib/stores/commandPalette';
  import { resolvedBindings } from '$lib/stores/keybindings';
  import {
    editorActionsActive,
    isEditorCommandAvailable,
    dispatchEditorCommand,
  } from '$lib/stores/editorActions';
  import { COMMANDS, formatChord } from '$lib/utils/keybindings';
  import { t } from 'svelte-i18n';
  import { createTimerRegistry } from '$lib/utils/timer';
  import { focusTrap } from '$lib/actions/focusTrap';
  import { ritualCloseAvailable } from '$lib/stores/ritual';
  import { CLOSE_DAY_REQUEST_EVENT } from './ritual/closeDay';
  import { INSERT_TEMPLATE_EVENT } from '$lib/utils/templates';

  // Component-scoped timers: cleared on destroy so callbacks can't fire after
  // unmount (#1003).
  const timers = createTimerRegistry();

  interface Command {
    type: string;
    title: string;
    icon: string;
    hint?: string;
    /** Literal (non-i18n) hint — the resolved chord for editor commands. */
    hintText?: string;
    action: () => void;
  }

  // `type`/`title`/`hint` hold i18n keys; they are resolved through $t inside
  // the filteredItems $derived so labels re-translate on locale change (#1272).
  const navCommands: Command[] = [
    {
      type: 'commandPalette.groups.navigation',
      title: 'commandPalette.items.goDashboard',
      icon: 'Home',
      action: () => goto(resolve('/')),
    },
    {
      type: 'commandPalette.groups.navigation',
      title: 'commandPalette.items.goNotes',
      icon: 'BookOpen',
      action: () => goto(resolve('/notes')),
    },
    {
      type: 'commandPalette.groups.navigation',
      title: 'commandPalette.items.goGoals',
      icon: 'Target',
      action: () => goto(resolve('/goals')),
    },
    {
      type: 'commandPalette.groups.navigation',
      title: 'commandPalette.items.goAnalytics',
      icon: 'ChartColumn',
      action: () => goto(resolve('/analytics')),
    },
    {
      type: 'commandPalette.groups.navigation',
      title: 'commandPalette.items.goGraph',
      icon: 'Network',
      action: () => goto(resolve('/graph')),
    },
    {
      type: 'commandPalette.groups.navigation',
      title: 'commandPalette.items.goSkills',
      icon: 'Zap',
      action: () => goto(resolve('/skills')),
    },
    {
      type: 'commandPalette.groups.navigation',
      title: 'commandPalette.items.goStreaks',
      icon: 'Flame',
      action: () => goto(resolve('/streaks')),
    },
    {
      type: 'commandPalette.groups.navigation',
      title: 'commandPalette.items.goAi',
      icon: 'Brain',
      action: () => goto(resolve('/ai')),
    },
    {
      type: 'commandPalette.groups.navigation',
      title: 'commandPalette.items.goCalendar',
      icon: 'Calendar',
      action: () => goto(resolve('/calendar')),
    },
    {
      type: 'commandPalette.groups.navigation',
      title: 'commandPalette.items.goStrava',
      icon: 'Activity',
      action: () => goto(resolve('/strava')),
    },
    {
      type: 'commandPalette.groups.navigation',
      title: 'commandPalette.items.goOffline',
      icon: 'CloudOff',
      action: () => goto(resolve('/offline')),
    },
    {
      type: 'commandPalette.groups.navigation',
      title: 'commandPalette.items.settings',
      icon: 'Settings',
      action: () => window.dispatchEvent(new CustomEvent('joidy:open-settings')),
    },
  ];

  const actionCommands: Command[] = [
    {
      type: 'commandPalette.groups.actions',
      title: 'commandPalette.items.createNote',
      icon: 'Plus',
      action: () => {
        goto(resolve('/notes?new=1'));
      },
    },
    {
      type: 'commandPalette.groups.actions',
      title: 'commandPalette.items.createGoal',
      icon: 'Target',
      action: () => {
        // URL-driven intent (#1271): the goals page consumes `?new=1` via its
        // afterNavigate deep-link handler, so the create form opens
        // deterministically instead of racing a timed window event.
        goto(resolve('/goals?new=1'));
      },
    },
    {
      type: 'commandPalette.groups.actions',
      title: 'commandPalette.items.createStreak',
      icon: 'Flame',
      action: () => {
        // Same contract as goals: /streaks?new=1 opens the create modal.
        goto(resolve('/streaks?new=1'));
      },
    },
    {
      type: 'commandPalette.groups.actions',
      title: 'commandPalette.items.insertTemplate',
      icon: 'NotebookPen',
      hint: 'commandPalette.items.insertTemplateHint',
      action: () => {
        // Consumed by a mounted NoteEditor (#2530): it opens the template
        // picker and inserts the choice at the cursor.
        window.dispatchEvent(new CustomEvent(INSERT_TEMPLATE_EVENT));
      },
    },
    {
      type: 'commandPalette.groups.actions',
      title: 'commandPalette.items.startPomodoro',
      icon: 'Timer',
      action: () => {
        window.dispatchEvent(new CustomEvent('joidy:start-pomodoro'));
      },
    },
    {
      type: 'commandPalette.groups.actions',
      title: 'commandPalette.items.toggleTheme',
      icon: 'SunMoon',
      action: () => {
        themeMode.toggle();
      },
    },
    {
      type: 'commandPalette.groups.actions',
      title: 'commandPalette.items.toggleDevMode',
      icon: 'Terminal',
      action: () => {
        devMode.toggle();
      },
    },
    {
      type: 'commandPalette.groups.actions',
      title: 'commandPalette.items.exportNotes',
      icon: 'Download',
      hint: 'commandPalette.items.exportHint',
      action: () => {
        // URL-driven intent (#1271): /notes?export=1 is consumed by the notes
        // page, which runs the authenticated export download and strips the
        // param. The previous timed `joidy:export-notes` window event had no
        // listener anywhere — deterministic deep-link instead.
        goto(resolve('/notes?export=1'));
      },
    },
  ];

  let query = $state('');
  let selectedIndex = $state(0);
  let searchInput = $state<HTMLInputElement | null>(null);
  let listEl = $state<HTMLElement | null>(null);
  // While keyboard-navigating (arrows/typing), a resting cursor must not steal
  // the selection — real mouse movement over the list re-enables hover.
  let suppressMouseHover = $state(false);

  interface IndexedNote {
    id: number;
    title: string;
    firstTag: string | undefined;
    titleLc: string;
    tagsLc: string[];
  }

  function fuzzyMatchLower(t: string, p: string): boolean {
    if (!p) return true;
    if (t.includes(p)) return true;
    let pi = 0;
    for (let ti = 0; ti < t.length && pi < p.length; ti++) {
      if (t[ti] === p[pi]) pi++;
    }
    return pi === p.length;
  }

  function fuzzyMatch(text: string, pattern: string): boolean {
    if (!pattern) return true;
    return fuzzyMatchLower(text.toLowerCase(), pattern.toLowerCase());
  }

  function fuzzyScore(text: string, pattern: string): number {
    if (!pattern) return 0;
    const t = text.toLowerCase();
    const p = pattern.toLowerCase();
    if (t === p) return 1000;
    const idx = t.indexOf(p);
    if (idx === 0) return 500;
    if (idx > 0) return 300 - idx;
    let pi = 0;
    for (let ti = 0; ti < t.length && pi < p.length; ti++) {
      if (t[ti] === p[pi]) pi++;
    }
    return pi === p.length ? 100 : 0;
  }

  // `$notes` (auto-subscription) is a tracked read — `get(notes)` is invisible
  // to the runes dependency graph and would serve stale tags/results while the
  // palette stays open (#1271). Precompute lowercased title/tag fields once per
  // `$notes` change and exclude `content` so keystrokes never scan note bodies
  // (#2021).
  const indexedNotes = $derived.by<IndexedNote[]>(() => {
    const ns = $notes;
    if (!ns || ns.length === 0) return [];
    return ns.map((n) => ({
      id: n.id,
      title: n.title,
      firstTag: n.tags.length ? n.tags[0] : undefined,
      titleLc: (n.title ?? '').toLowerCase(),
      tagsLc: n.tags.map((tag) => tag.toLowerCase()),
    }));
  });

  const allTags = $derived.by(() => {
    const ns = $notes;
    const set = new SvelteSet<string>();
    for (const n of ns) {
      for (const tag of n.tags) {
        if (tag) set.add(tag);
      }
    }
    return Array.from(set)
      .sort((a, b) => a.localeCompare(b))
      .map((tag) => ({ tag, tagLc: tag.toLowerCase() }));
  });

  const filteredItems = $derived.by<Command[]>(() => {
    const q = query.trim();

    if (q.startsWith('#')) {
      const tagQuery = q.slice(1).toLowerCase();
      return allTags
        .filter(({ tagLc }) => !tagQuery || fuzzyMatchLower(tagLc, tagQuery))
        .slice(0, 20)
        .map(({ tag }) => ({
          type: $t('commandPalette.groups.tags'),
          title: `#${tag}`,
          icon: 'Hash',
          hint: tag,
          action: () => goto(resolve(`/notes?tag=${encodeURIComponent(tag)}`)),
        }));
    }

    const items: Command[] = [];

    // Manual close is contextual (#1813): it appears only once today's
    // Startup is completed/skipped and disappears after the session closes.
    const closeDayCommands: Command[] = $ritualCloseAvailable
      ? [
          {
            type: 'commandPalette.groups.actions',
            title: 'commandPalette.items.closeDay',
            icon: 'Sunset',
            hint: 'commandPalette.items.closeDayHint',
            action: () => window.dispatchEvent(new CustomEvent(CLOSE_DAY_REQUEST_EVENT)),
          },
        ]
      : [];

    // Editor commands (#2558): registry-driven and gated on a mounted note
    // editor — a dispatcher-less command would be a dead click. The hint
    // shows the command's effective chord so the palette doubles as a
    // shortcut cheatsheet.
    const editorCommands: Command[] = $editorActionsActive
      ? COMMANDS.filter((c) => c.scope === 'editor' && isEditorCommandAvailable(c.id)).map(
          (c) => ({
            type: 'commandPalette.groups.editor',
            title: `commands.${c.id}`,
            icon: c.icon,
            hintText: $resolvedBindings.byCommand[c.id]?.[0]
              ? formatChord($resolvedBindings.byCommand[c.id][0])
              : undefined,
            action: () => dispatchEditorCommand(c.id),
          })
        )
      : [];

    // Command defs store i18n keys — resolve them here so search/sort/grouping
    // operate on the localized strings (#1272).
    const allCommands = [
      ...navCommands,
      ...actionCommands,
      ...closeDayCommands,
      ...editorCommands,
    ].map((c) => ({
      ...c,
      type: $t(c.type),
      title: $t(c.title),
      hint: c.hint ? $t(c.hint) : undefined,
    }));
    const matchingCommands = allCommands
      .filter((c) => fuzzyMatch(c.title, q))
      .sort((a, b) => fuzzyScore(b.title, q) - fuzzyScore(a.title, q));
    items.push(...matchingCommands);

    if (indexedNotes.length > 0) {
      const qLc = q.toLowerCase();
      let matchedNotes: IndexedNote[];
      if (!qLc) {
        matchedNotes = indexedNotes.slice(0, 10);
      } else {
        const titleMatches: IndexedNote[] = [];
        const tagMatches: IndexedNote[] = [];
        for (const n of indexedNotes) {
          if (fuzzyMatchLower(n.titleLc, qLc)) {
            titleMatches.push(n);
            if (titleMatches.length >= 10) break;
          } else if (tagMatches.length < 10 && n.tagsLc.some((tag) => fuzzyMatchLower(tag, qLc))) {
            tagMatches.push(n);
          }
        }
        matchedNotes =
          titleMatches.length >= 10
            ? titleMatches
            : titleMatches.concat(tagMatches.slice(0, 10 - titleMatches.length));
      }

      const noteType = $t('commandPalette.groups.notes');
      const untitled = $t('commandPalette.untitled');
      const matchingNotes = matchedNotes.map((n) => ({
        type: noteType,
        title: n.title || untitled,
        icon: 'FileText',
        hint: n.firstTag ? `#${n.firstTag}` : undefined,
        action: () => goto(resolve(`/notes?id=${n.id}`)),
      }));
      items.push(...matchingNotes);
    }

    return items;
  });

  $effect(() => {
    void query;
    selectedIndex = 0;
  });

  $effect(() => {
    if ($isOpen) {
      query = '';
      selectedIndex = 0;
      suppressMouseHover = false;
      timers.timeout(() => searchInput?.focus(), 20);
    }
  });

  // APG combobox pattern (#1269): the input advertises the option it would
  // activate via aria-activedescendant so screen readers can track arrow-key
  // navigation through the listbox.
  const activeDescendantId = $derived(
    filteredItems.length > 0 ? `cp-option-${selectedIndex}` : undefined
  );

  function scrollToSelected() {
    timers.timeout(() => {
      const el = listEl?.querySelector<HTMLElement>('.cp-item.is-selected');
      if (el) el.scrollIntoView({ block: 'nearest' });
    }, 0);
  }

  function selectItem(index: number) {
    const item = filteredItems[index];
    if (!item) return;
    close();
    item.action();
  }

  function handleKeydown(e: KeyboardEvent) {
    if (!$isOpen) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      close();
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (filteredItems.length === 0) return;
      suppressMouseHover = true;
      selectedIndex = (selectedIndex + 1) % filteredItems.length;
      scrollToSelected();
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      if (filteredItems.length === 0) return;
      suppressMouseHover = true;
      selectedIndex = (selectedIndex - 1 + filteredItems.length) % filteredItems.length;
      scrollToSelected();
    } else if (e.key === 'Enter') {
      e.preventDefault();
      selectItem(selectedIndex);
    }
  }

  function handleBackdropClick(e: MouseEvent) {
    if (e.target === e.currentTarget) {
      close();
    }
  }

  onMount(() => {
    window.addEventListener('keydown', handleKeydown);
  });

  onDestroy(() => {
    window.removeEventListener('keydown', handleKeydown);
    timers.clearAll();
  });
</script>

<svelte:window onmousemove={() => (suppressMouseHover = false)} />

{#if $isOpen}
  <!-- svelte-ignore a11y_click_events_have_key_events -->
  <div
    class="cp-backdrop"
    role="dialog"
    aria-modal="true"
    aria-label={$t('commandPalette.label')}
    tabindex="-1"
    onclick={handleBackdropClick}
    transition:backdropIn
  >
    <div
      class="cp-modal"
      transition:enter={{ y: -20 }}
      {@attach fromAction(focusTrap)}
    >
      <div class="cp-header">
        <Search size={16} />
        <input
          bind:this={searchInput}
          bind:value={query}
          oninput={() => (suppressMouseHover = true)}
          class="cp-input"
          type="text"
          role="combobox"
          aria-autocomplete="list"
          aria-expanded={filteredItems.length > 0}
          aria-controls="cp-listbox"
          aria-activedescendant={activeDescendantId}
          placeholder={$t('commandPalette.searchPlaceholder')}
          aria-label={$t('commandPalette.searchLabel')}
          autocomplete="off"
          spellcheck="false"
        />
        <span class="cp-esc mono">ESC</span>
      </div>

      <!-- Result count is announced through a persistent live region so SR
           users hear how many options the query produced (#1269). -->
      <div class="visually-hidden" role="status">
        {$t('commandPalette.resultCount', { values: { count: filteredItems.length } })}
      </div>

      <div
        class="cp-body"
        bind:this={listEl}
        role="listbox"
        id="cp-listbox"
        aria-label={$t('commandPalette.resultsLabel')}
      >
        {#if filteredItems.length === 0}
          <div class="cp-empty">{$t('commandPalette.noResults')}</div>
        {:else}
          {#each filteredItems as item, index (item.title + index)}
            {#if index === 0 || filteredItems[index - 1].type !== item.type}
              <div class="cp-group-title mono" role="presentation">{item.type}</div>
            {/if}
            <button
              class={['cp-item', { 'is-selected': index === selectedIndex }]}
              role="option"
              id="cp-option-{index}"
              aria-selected={index === selectedIndex}
              aria-posinset={index + 1}
              aria-setsize={filteredItems.length}
              onmouseenter={() => {
                if (!suppressMouseHover) selectedIndex = index;
              }}
              onclick={() => selectItem(index)}
            >
              <DynamicIcon name={item.icon} size={14} />
              <span class="cp-item-title">{item.title}</span>
              <span class="visually-hidden">{item.type}</span>
              {#if item.hintText}
                <kbd class="cp-chord mono">{item.hintText}</kbd>
              {/if}
              {#if index === selectedIndex}
                <span class="cp-item-hint">
                  <CornerDownLeft size={12} />
                </span>
              {/if}
            </button>
          {/each}
        {/if}
      </div>
    </div>
  </div>
{/if}

<style>
  .cp-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.5);
    backdrop-filter: blur(2px);
    z-index: var(--z-modal);
    display: flex;
    align-items: flex-start;
    justify-content: center;
    padding-top: 15vh;
  }

  .cp-modal {
    width: 100%;
    max-width: 560px;
    background: var(--elevated);
    border: 1px solid var(--border);
    border-radius: var(--r-lg);
    box-shadow: 0 10px 30px rgba(0, 0, 0, 0.3);
    overflow: hidden;
    display: flex;
    flex-direction: column;
    max-height: 60vh;
  }

  .cp-header {
    display: flex;
    align-items: center;
    padding: 12px 16px;
    border-bottom: 1px solid var(--border);
    gap: 12px;
    color: var(--text-muted);
  }

  .cp-input {
    flex: 1;
    background: none;
    border: none;
    color: var(--text-primary);
    font-size: 15px;
    outline: none;
    border-radius: var(--r-sm);
  }

  /* The input itself has no border, so keyboard focus needs an explicit
     visible indicator (#1269, WCAG 2.4.7). */
  .cp-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
  }

  .cp-input:focus-visible {
    outline: 2px solid var(--xp);
    outline-offset: 2px;
    border-radius: var(--r-sm);
  }

  .cp-input::placeholder {
    color: var(--text-muted);
  }

  .cp-esc {
    font-size: 10px;
    padding: 2px 6px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r-sm);
    color: var(--text-secondary);
  }

  .cp-body {
    padding: 8px 0;
    overflow-y: auto;
  }

  .cp-empty {
    padding: 24px;
    text-align: center;
    color: var(--text-muted);
    font-size: 13px;
  }

  .cp-group-title {
    padding: 4px 16px;
    font-size: 10px;
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.1em;
    margin-top: 8px;
  }

  .cp-item {
    width: 100%;
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 10px 16px;
    background: none;
    border: none;
    color: var(--text-secondary);
    cursor: pointer;
    text-align: left;
  }

  .cp-item.is-selected {
    background: var(--hover);
    color: var(--text-primary);
  }

  .cp-item-title {
    font-size: 13px;
    flex: 1;
  }

  .cp-item-hint {
    color: var(--text-muted);
    display: flex;
    align-items: center;
  }

  .cp-chord {
    font-size: 10px;
    padding: 2px 6px;
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--r-sm);
    color: var(--text-muted);
    white-space: nowrap;
  }

  @media (max-width: 560px) {
    .cp-backdrop {
      padding-top: 8vh;
      padding-left: var(--s2);
      padding-right: var(--s2);
    }
    .cp-modal {
      max-width: 100%;
      max-height: 70vh;
      border-radius: var(--r);
    }
    .cp-item {
      padding: var(--s3_5) var(--s4);
    }
    .cp-item-title {
      font-size: 14px;
    }
  }
</style>
