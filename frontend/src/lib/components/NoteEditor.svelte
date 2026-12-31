<script lang="ts">
  import { onDestroy, onMount, tick, untrack } from 'svelte';
  import 'highlight.js/styles/github-dark.css';
  import NoteEditorToolbar from './NoteEditorToolbar.svelte';
  import NoteTagsBar from './NoteTagsBar.svelte';
  import NotePropertiesPanel from './NotePropertiesPanel.svelte';
  import NoteEditorContent from './NoteEditorContent.svelte';
  import NoteTitleRow from './NoteTitleRow.svelte';
  import NoteShareModal from './NoteShareModal.svelte';
  import PromptDialog from './PromptDialog.svelte';
  import TemplatePicker from './TemplatePicker.svelte';
  import type { CollabStatus, CollabUser } from '$lib/utils/collab';
  import {
    INSERT_TEMPLATE_EVENT,
    applyTemplateVars,
    type VaultTemplate,
  } from '$lib/utils/templates';
  import { fetchAISuggestions } from '$lib/stores/notes';
  import { showFrontmatter, hideTagsLine } from '$lib/stores/settings';
  import { vimModeEnabled, vimEditorMode, isTouchDevice } from '$lib/stores/vim';
  import { editorPrefs, loadEditorPrefs, type EditorDefaultMode } from '$lib/stores/editorPrefs';
  import { api, type Note } from '$lib/api';
  import { extractTagsFromContent, recomposeHiddenSlices } from '$lib/utils/noteContent';
  import { setFrontmatterInContent } from '$lib/utils/frontmatter';
  import { computeFormatEdit, applyWysiwygFormat, insertTextAt } from '$lib/utils/markdownFormat';
  import { UndoHistory } from '$lib/utils/undoHistory';
  import { handleEditorKeydown } from '$lib/utils/editorKeys';
  import { resolvedBindings } from '$lib/stores/keybindings';
  import {
    registerEditorActions,
    EDITOR_UPLOAD_EVENT,
    type EditorUploadKind,
  } from '$lib/stores/editorActions';
  import { downloadMarkdown, downloadHTML, copyNoteAsMarkdown } from '$lib/utils/export';
  import { showNotification } from '$lib/stores/gamification';
  import { get } from 'svelte/store';
  import { t } from 'svelte-i18n';
  import type WysiwygEditor from './WysiwygEditor.svelte';

  interface NoteEditorProps {
    note?: Note | null;
    momentary?: boolean;
    hasPrev?: boolean;
    hasNext?: boolean;
    initialTitle?: string;
    // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
    onSave?: (payload: { title: string; content: string; tags: string[] }) => void;
    onCancel?: () => void;
    onDelete?: () => void;
    onPrev?: () => void;
    onNext?: () => void;
  }

  const {
    note = null,
    momentary = false,
    hasPrev = false,
    hasNext = false,
    initialTitle = '',
    onSave = undefined,
    onCancel = undefined,
    onDelete = undefined,
    onPrev = undefined,
    onNext = undefined,
  }: NoteEditorProps = $props();

  let title = $state('');
  let content = $state('');
  let tags = $state<string[]>([]);
  let previousContentTags = $state<string[]>([]);

  // Sync editor state when the `note` prop changes. The body reads `content`
  // and `tags` (via extractTagsFromContent / tags.includes) after writing them,
  // which would create a self-dependency loop: tags = [...note.tags] makes a
  // new array reference every run, the read re-triggers the effect, and it
  // never converges. Wrap the writes in untrack() so only `note` is a
  // dependency — user edits to content/tags no longer reset the editor.
  //
  // syncedNoteId guards refetches of the SAME note: once the user has
  // unsaved work, a refreshed `note` object must not clobber the editor back
  // to server state.
  let syncedNoteId = $state<number | null>(null);
  $effect(() => {
    const n = note;
    if (!n) {
      syncedNoteId = null;
      return;
    }
    untrack(() => {
      const sameNote = syncedNoteId === n.id;
      if (sameNote && hasUnsavedChanges) return;
      const nextTitle = n.title ?? initialTitle;
      const nextContent = n.content ?? '';
      const nextTags = [...(n.tags || [])];
      for (const t of extractTagsFromContent(nextContent)) {
        if (!nextTags.includes(t)) nextTags.push(t);
      }
      // Identical refetch (e.g. selectedNote refreshed after autosave):
      // skip the writes so the undo history is not reset under the user.
      if (
        sameNote &&
        title === nextTitle &&
        content === nextContent &&
        sameTags(tags, nextTags)
      ) {
        syncedNoteId = n.id;
        return;
      }
      title = nextTitle;
      content = nextContent;
      tags = nextTags;
      previousContentTags = extractTagsFromContent(content);
      history.reset(content || '');
      syncedNoteId = n.id;
    });
  });
  let saving = $state(false);
  let saved = $state(false);
  // previewMode and zenMode stay transient per session on purpose (#2556) —
  // they are view states, not preferences, so they deliberately do NOT ride
  // the synced settings blob.
  let previewMode = $state(false);
  // The surface each note opens on comes from `editorUi.defaultMode` in the
  // synced settings blob (#2556) — NotesEditorPanel remounts this component
  // per note (`{#key}`), so the preference is applied on every note open
  // while the toolbar / Ctrl+Shift+V toggle keeps working within the view.
  let wysiwygMode = $state(loadEditorPrefs().defaultMode === 'wysiwyg');
  // Persist the chosen surface so every note — every session, every device —
  // opens on it. The guard skips the write while the toggle still matches
  // the stored pref.
  $effect(() => {
    const mode: EditorDefaultMode = wysiwygMode ? 'wysiwyg' : 'raw';
    if ($editorPrefs.defaultMode !== mode) editorPrefs.patch({ defaultMode: mode });
  });
  // Autosave debounce is a synced preference (#2555) — read the live value on
  // every trigger so a Settings change applies without reload.
  const autosaveDelayMs = $derived($editorPrefs.autosaveDelayMs);
  let wysiwygRef = $state<WysiwygEditor | undefined>();
  let contentRef = $state<NoteEditorContent | undefined>();
  let textareaEl = $state<HTMLTextAreaElement | undefined>();
  let aiTimeout: ReturnType<typeof setTimeout>;
  let autosaveTimer: ReturnType<typeof setTimeout> | undefined;
  let hasUnsavedChanges = $state(false);
  let savedTimer: ReturnType<typeof setTimeout> | undefined;
  let collaborators = $state<CollabUser[]>([]);
  let collabStatus = $state<CollabStatus>('disabled');
  let shareModalOpen = $state(false);

  const history = new UndoHistory();

  function scheduleSnapshot() {
    history.schedule(() => content);
  }

  function handleUndo() {
    const snapshot = history.undo();
    if (snapshot === undefined) return;
    content = snapshot;
    tags = extractTagsFromContent(content) || note?.tags?.slice() || [];
  }

  function handleRedo() {
    const snapshot = history.redo();
    if (snapshot === undefined) return;
    content = snapshot;
    tags = extractTagsFromContent(content) || note?.tags?.slice() || [];
  }

  let backlinks = $state<Note[]>([]);
  let similarNotes = $state<{ note: Note; score: number }[]>([]);

  // Fetch backlinks and semantically similar notes on mount or when note changes.
  // Momentary notes carry a synthetic id (-1) — hitting /notes/-1/* 404s and
  // pops a "note not found" toast, so they are excluded entirely.
  $effect(() => {
    if (note && !momentary) {
      api.notes
        .backlinks(note.id)
        .then((res) => (backlinks = res))
        .catch(() => (backlinks = []));
      api.notes
        .similar(note.id, 5)
        .then((res) => (similarNotes = res))
        .catch(() => (similarNotes = []));
    } else {
      backlinks = [];
      similarNotes = [];
    }
  });

  const rawFrontmatterMatch = $derived(content.match(/^---\r?\n[\s\S]*?\r?\n---/));
  const rawFrontmatter = $derived(rawFrontmatterMatch ? rawFrontmatterMatch[0] : '');

  const tagsLineMatch = $derived(content.match(/^#\s*Tags?:\s*.*$/im));
  const currentTagsLine = $derived(tagsLineMatch ? tagsLineMatch[0] : '');

  const visibleEditorContent = $derived(
    (() => {
      let val = content;
      if (!$showFrontmatter && rawFrontmatter) {
        val = val.replace(/^---\r?\n[\s\S]*?\r?\n---[\r\n]*/, '');
      }
      if ($hideTagsLine && tags.length > 0 && currentTagsLine) {
        val = val.replace(/^#\s*Tags?:\s*.*$/im, '').trim();
      }
      return val;
    })()
  );

  // charCount is O(1) — instant feedback. wordCount splits the whole document
  // per keystroke (~2k string allocations for a 12KB note); it is a display
  // stat, so it trails typing by 200ms instead of adding GC pressure to the
  // hot path.
  const charCount = $derived(visibleEditorContent.length);
  let wordCount = $state(0);
  $effect(() => {
    const text = visibleEditorContent;
    const timer = setTimeout(() => {
      wordCount = text.trim() ? text.trim().split(/\s+/).length : 0;
    }, 200);
    return () => clearTimeout(timer);
  });

  let pendingTagSync = false;

  function handleCollabStatusChange(status: CollabStatus) {
    collabStatus = status;
    if (status === 'live' && pendingTagSync && note && !momentary) {
      pendingTagSync = false;
      api.notes.update(note.id, { tags }).catch(() => {
        pendingTagSync = true;
      });
    }
  }

  function onTagsChange() {
    if (note && !momentary && collabStatus !== 'disabled') {
      // Persist metadata-only tag updates when collaboration is active or
      // temporarily offline so we never queue a stale full-body REST save (#771).
      if (collabStatus === 'offline') {
        pendingTagSync = true;
        return;
      }
      pendingTagSync = false;
      api.notes.update(note.id, { tags }).catch(() => {
        pendingTagSync = true;
      });
      return;
    }
    onContentChange();
  }

  // Properties panel (#2529): frontmatter edits rewrite the hidden `---` slice
  // directly on `content`, so they flow through the same recompose path as
  // every other edit and the 2s REST autosave persists them. Collab caveat:
  // frontmatter lives OUTSIDE the Yjs doc — property edits are not synced to
  // collab peers in realtime, REST autosave is the only persistence path.
  function handleFrontmatterChange(yamlBody: string) {
    scheduleSnapshot();
    content = setFrontmatterInContent(content, yamlBody);
    onContentChange();
  }

  function onContentChange() {
    triggerAutosave();
    if (!note || momentary || content.length < 20) return;
    clearTimeout(aiTimeout);
    aiTimeout = setTimeout(() => {
      if (note) fetchAISuggestions(note.id, content, tags);
    }, 2000);
  }

  function sameTags(a: string[], b: string[]): boolean {
    return a.length === b.length && a.every((t) => b.includes(t));
  }

  function triggerAutosave() {
    hasUnsavedChanges = true;
    clearTimeout(autosaveTimer);
    autosaveTimer = setTimeout(() => {
      if (title.trim()) handleSave();
      else hasUnsavedChanges = false;
    }, autosaveDelayMs);
  }

  // Browser-level guard (#1129): warn before closing the tab with unsaved work.
  function handleBeforeUnload(e: BeforeUnloadEvent) {
    if (!hasUnsavedChanges) return;
    e.preventDefault();
    e.returnValue = '';
  }

  async function handleSave() {
    if (!title.trim()) return;
    // Tag extraction is debounced per keystroke (#1311) — flush before the
    // save payload is built so a just-typed `# Tags:` line is not lost.
    contentRef?.flushTagSync?.();
    saving = true;
    onSave?.({ title: title.trim(), content, tags });
    saving = false;
    saved = true;
    hasUnsavedChanges = false;
    clearTimeout(savedTimer);
    savedTimer = setTimeout(() => (saved = false), 2000);
  }

  function onKeydown(e: KeyboardEvent) {
    handleEditorKeydown(
      e,
      {
        save: handleSave,
        undo: handleUndo,
        redo: handleRedo,
        togglePreview: () => (previewMode = !previewMode),
        toggleWysiwyg: () => (wysiwygMode = !wysiwygMode),
        exitZen: () => (zenMode = false),
        zenMode,
        hasPrev,
        hasNext,
        prev: () => onPrev?.(),
        next: () => onNext?.(),
        runCommand: runEditorCommand,
      },
      {
        // Resolved on every keypress so a rebind in Settings takes effect
        // without remounting the editor (#2558).
        bindings: get(resolvedBindings),
        vimMode: vimBadgeMode,
      }
    );
  }

  // ── Command dispatch (#2558) ─────────────────────────────────────────────
  // One dispatcher backs every entry point: palette clicks (via the
  // editorActions registration below), user-bound chords (ctx.runCommand
  // above) and future surfaces. Every command id comes from
  // utils/keybindings.COMMANDS.
  function runEditorCommand(commandId: string) {
    switch (commandId) {
      case 'editor.save':
        handleSave();
        return;
      case 'editor.undo':
        handleUndo();
        return;
      case 'editor.redo':
        handleRedo();
        return;
      case 'editor.togglePreview':
        previewMode = !previewMode;
        return;
      case 'editor.toggleWysiwyg':
        wysiwygMode = !wysiwygMode;
        return;
      case 'editor.toggleZen':
        zenMode = !zenMode;
        return;
      case 'editor.exitZen':
        zenMode = false;
        return;
      case 'editor.prevNote':
        if (hasPrev) onPrev?.();
        return;
      case 'editor.nextNote':
        if (hasNext) onNext?.();
        return;
      case 'editor.insertTemplate':
        templatePickerOpen = true;
        return;
      case 'editor.insertImage':
      case 'editor.insertFile': {
        // The upload inputs live inside the toolbar — same decoupled window
        // event pattern as INSERT_TEMPLATE_EVENT.
        const kind: EditorUploadKind =
          commandId === 'editor.insertImage' ? 'image' : 'file';
        window.dispatchEvent(new CustomEvent(EDITOR_UPLOAD_EVENT, { detail: kind }));
        return;
      }
      case 'editor.exportMarkdown':
        if (note && !momentary) downloadMarkdown(note);
        return;
      case 'editor.exportHtml':
        if (note && !momentary) downloadHTML(note);
        return;
      case 'editor.copyMarkdown':
        if (note && !momentary) {
          void copyNoteAsMarkdown(note).then((ok) => {
            if (ok) showNotification(get(t)('noteExport.copied'), 'success');
          });
        }
        return;
      case 'editor.delete':
        // Goes through the notes page confirm modal (delete-with-confirm) —
        // same path as the toolbar trash button.
        if (note && !momentary) onDelete?.();
        return;
      default:
        if (commandId.startsWith('editor.format.')) {
          formatMarkdown(commandId.slice('editor.format.'.length));
        }
    }
  }

  /** Palette availability gate — hides commands that are dead ends right now
   *  (export/delete without a persisted note, prev/next without history). */
  function isEditorCommandAvailable(commandId: string): boolean {
    if (commandId === 'editor.prevNote') return hasPrev;
    if (commandId === 'editor.nextNote') return hasNext;
    if (commandId === 'editor.exitZen') return zenMode;
    if (commandId === 'editor.delete' || commandId.startsWith('editor.export') || commandId === 'editor.copyMarkdown') {
      return Boolean(note) && !momentary;
    }
    if (
      commandId === 'editor.insertImage' ||
      commandId === 'editor.insertFile' ||
      commandId === 'editor.insertTemplate' ||
      commandId.startsWith('editor.format.')
    ) {
      return !previewMode;
    }
    return true;
  }

  // Vim badge in the toolbar (#1666): shown whenever vim is active on the
  // visible editing surface — the raw textarea and, since #2557, the
  // TipTap WYSIWYG editor share the vimEditorMode store. Still hidden in
  // preview mode and on touch devices where vim is never enabled.
  const vimBadgeMode = $derived(
    $vimModeEnabled && !isTouchDevice() && !previewMode ? $vimEditorMode : null
  );

  let zenMode = $state(false);

  // Sync zen mode with a body class so the layout (nav, header, footer, sidebar)
  // can be hidden via CSS — not just covered by an overlay (#270).
  $effect(() => {
    if (typeof document !== 'undefined') {
      document.body.classList.toggle('zen-mode-active', zenMode);
    }
  });

  onMount(() => {
    const openTemplatePicker = () => (templatePickerOpen = true);
    window.addEventListener(INSERT_TEMPLATE_EVENT, openTemplatePicker);
    // Publish the editor's command surface to the palette (#2558).
    const unregisterActions = registerEditorActions({
      dispatch: runEditorCommand,
      isAvailable: isEditorCommandAvailable,
    });
    return () => {
      window.removeEventListener(INSERT_TEMPLATE_EVENT, openTemplatePicker);
      unregisterActions();
    };
  });

  onDestroy(() => {
    if (typeof document !== 'undefined') {
      document.body.classList.remove('zen-mode-active');
    }
  });

  // Link-URL dialog state (replaces window.prompt(), #1308).
  let linkDialogOpen = $state(false);
  let linkDialogUrl = $state('');

  // Template picker (#2530): the command palette's "Insert template" action
  // dispatches INSERT_TEMPLATE_EVENT; a mounted editor opens the picker and
  // inserts the chosen template — variables substituted — at the cursor.
  let templatePickerOpen = $state(false);

  function insertTemplate(template: VaultTemplate) {
    insertAtCursor(applyTemplateVars(template.content, { title: title.trim() }));
    // Programmatic inserts don't go through the input handlers — schedule
    // the autosave/AI pass explicitly like a real edit.
    onContentChange();
  }

  // The textarea edits `visibleEditorContent` (frontmatter/tags line may be
  // stripped), so selection indices are visible-space. Format/insert must run
  // on the visible string and then reattach the hidden slices — applying them
  // to `content` shifted every edit by the hidden prefix length (#1304).
  function recomposeVisible(visible: string): string {
    return recomposeHiddenSlices(visible, {
      tagsLine: $hideTagsLine && tags.length > 0 ? currentTagsLine : '',
      frontmatter: !$showFrontmatter ? rawFrontmatter : '',
    });
  }

  function formatMarkdown(type: string) {
    if (previewMode) return;
    if (wysiwygMode && wysiwygRef) {
      if (type === 'link') {
        linkDialogUrl = '';
        linkDialogOpen = true;
        return;
      }
      applyWysiwygFormat(wysiwygRef, type);
      return;
    }
    if (!textareaEl) return;
    const res = computeFormatEdit(
      visibleEditorContent,
      textareaEl.selectionStart,
      textareaEl.selectionEnd,
      type
    );
    if (!res) return;
    content = recomposeVisible(res.content);

    tick().then(() => {
      textareaEl?.focus();
      textareaEl?.setSelectionRange(res.caret, res.caret);
    });
  }

  function insertAtCursor(text: string) {
    if (wysiwygMode && wysiwygRef) {
      wysiwygRef.insertContent(text);
      return;
    }
    if (!textareaEl) return;
    const res = insertTextAt(
      visibleEditorContent,
      textareaEl.selectionStart,
      textareaEl.selectionEnd,
      text
    );
    content = recomposeVisible(res.content);
    tick().then(() => {
      textareaEl?.focus();
      textareaEl?.setSelectionRange(res.caret, res.caret);
    });
  }
</script>

<svelte:window onkeydown={onKeydown} onbeforeunload={handleBeforeUnload} />

<div class={['editor-shell', { 'zen-mode': zenMode }]}>
  <!-- Toolbar -->
  <NoteEditorToolbar
    {note}
    {momentary}
    {hasPrev}
    {hasNext}
    bind:zenMode
    bind:wysiwygMode
    bind:previewMode
    {wordCount}
    {charCount}
    {saving}
    {saved}
    {hasUnsavedChanges}
    {formatMarkdown}
    {insertAtCursor}
    vimMode={vimBadgeMode}
    onPrev={() => onPrev?.()}
    onNext={() => onNext?.()}
    onDelete={() => onDelete?.()}
    onCancel={() => onCancel?.()}
  />

  <!-- Title -->
  <NoteTitleRow
    {note}
    bind:title
    bind:content
    {collaborators}
    {collabStatus}
    onShareClick={() => (shareModalOpen = true)}
    {triggerAutosave}
    {onContentChange}
    {handleSave}
  />

  <!-- Tags bar -->
  <NoteTagsBar bind:tags bind:content bind:previousContentTags {onTagsChange} />

  <!-- Frontmatter properties panel (#2529): typed rows over the hidden YAML
       block. Augments the raw view — when `showFrontmatter` is on the same
       YAML also appears in the raw textarea; edits stay consistent either
       way since both write through `content`. -->
  <NotePropertiesPanel {rawFrontmatter} onFrontmatterChange={handleFrontmatterChange} />

  <!-- Content area -->
  <NoteEditorContent
    bind:this={contentRef}
    noteId={note?.id ?? null}
    collabEnabled={Boolean(note?.id) && !momentary}
    onCollaboratorsChange={(users) => (collaborators = users)}
    onCollabStatusChange={handleCollabStatusChange}
    bind:content
    bind:tags
    bind:previousContentTags
    bind:previewMode
    bind:wysiwygMode
    bind:wysiwygRef
    bind:textareaEl
    {visibleEditorContent}
    {currentTagsLine}
    {rawFrontmatter}
    {backlinks}
    {similarNotes}
    {scheduleSnapshot}
    {onContentChange}
    {handleSave}
    onUndo={handleUndo}
    onRedo={handleRedo}
  />

  <PromptDialog
    open={linkDialogOpen}
    title={$t('noteEditor.linkUrlTitle')}
    label={$t('noteEditor.linkUrlPrompt')}
    bind:value={linkDialogUrl}
    placeholder="https://"
    confirmLabel={$t('noteEditor.linkUrlInsert')}
    onSubmit={(url) => wysiwygRef?.setLink(url)}
    onClose={() => (linkDialogOpen = false)}
  />

  <TemplatePicker
    open={templatePickerOpen}
    onSelect={insertTemplate}
    onClose={() => (templatePickerOpen = false)}
  />

  <NoteShareModal
    open={shareModalOpen}
    noteId={note?.id ?? null}
    noteTitle={title}
    onClose={() => (shareModalOpen = false)}
  />
</div>

<style>
  .editor-shell {
    display: flex;
    flex-direction: column;
    height: 100%;
    background: var(--surface);
  }

  .editor-shell.zen-mode {
    position: fixed;
    top: 0;
    left: 0;
    width: 100vw;
    height: 100vh;
    z-index: var(--z-tooltip);
    background: var(--bg);
    padding-top: 40px;
  }
</style>
