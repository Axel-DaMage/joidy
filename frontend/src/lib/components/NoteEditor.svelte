<script lang="ts">
  import { onDestroy, onMount, tick, untrack } from 'svelte';
  import 'highlight.js/styles/github-dark.css';
  import NoteEditorToolbar from './NoteEditorToolbar.svelte';
  import NoteTagsBar from './NoteTagsBar.svelte';
  import NoteEditorContent from './NoteEditorContent.svelte';
  import NoteTitleRow from './NoteTitleRow.svelte';
  import NoteRecoveryBanner from './NoteRecoveryBanner.svelte';
  import NoteShareModal from './NoteShareModal.svelte';
  import PromptDialog from './PromptDialog.svelte';
  import type { CollabStatus, CollabUser } from '$lib/utils/collab';
  import { fetchAISuggestions } from '$lib/stores/notes';
  import { showFrontmatter, hideTagsLine } from '$lib/stores/settings';
  import { vimModeEnabled, vimEditorMode, isTouchDevice } from '$lib/stores/vim';
  import { api, type Note } from '$lib/api';
  import { extractTagsFromContent, recomposeHiddenSlices } from '$lib/utils/noteContent';
  import { computeFormatEdit, applyWysiwygFormat, insertTextAt } from '$lib/utils/markdownFormat';
  import { UndoHistory } from '$lib/utils/undoHistory';
  import { loadDraft, persistDraft, clearDraft } from '$lib/utils/noteDrafts';
  import { handleEditorKeydown } from '$lib/utils/editorKeys';
  import { t } from 'svelte-i18n';
  import type WysiwygEditor from './WysiwygEditor.svelte';

  const AUTOSAVE_DELAY = 2000;
  const DRAFT_PREFIX = 'joidy-draft-';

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
  // unsaved work (including a just-applied draft), a refreshed `note`
  // object must not clobber the editor back to server state — that was the
  // "Recover does nothing" bug.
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
  let previewMode = $state(false);
  // Rendered markdown is the default editing surface (Obsidian-style): the
  // WYSIWYG pane shows formatted content while typing; the toolbar toggle
  // still drops to the raw textarea per session when needed.
  let wysiwygMode = $state(true);
  let wysiwygRef = $state<WysiwygEditor | undefined>();
  let contentRef = $state<NoteEditorContent | undefined>();
  let textareaEl = $state<HTMLTextAreaElement | undefined>();
  let aiTimeout: ReturnType<typeof setTimeout>;
  let autosaveTimer: ReturnType<typeof setTimeout> | undefined;
  let hasUnsavedChanges = $state(false);
  let showRecoveryPrompt = $state(false);
  let recoveredDraft = $state<{ title: string; content: string; tags: string[] } | null>(null);
  let savedTimer: ReturnType<typeof setTimeout> | undefined;
  let collaborators = $state<CollabUser[]>([]);
  let collabStatus = $state<CollabStatus>('disabled');
  let shareModalOpen = $state(false);

  // New notes (note === null) also get a draft slot so untitled content is never lost (#1129). It is cleared in handleSave once the note is created with a real title.
  const draftKey = $derived(note ? `${DRAFT_PREFIX}${note.id}` : `${DRAFT_PREFIX}new`);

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

  /**
   * Editor state as it looks right after the note→editor sync: server tags
   * PLUS the tags extracted from the content (the sync effect merges them
   * in). Comparing drafts/editor state against raw `note.tags` would flag
   * every note with inline `# Tags:` markers as "changed" — phantom drafts.
   */
  function serverBaseline(): { title: string; content: string; tags: string[] } | null {
    if (!note) return null;
    const tags = [...(note.tags || [])];
    for (const t of extractTagsFromContent(note.content ?? '')) {
      if (!tags.includes(t)) tags.push(t);
    }
    return {
      title: (note.title ?? '').trim(),
      content: note.content ?? '',
      tags,
    };
  }

  /** True when the editor fields hold nothing the server does not already
   * have — persisting a draft then would only resurrect the recovery
   * banner on the next open for a note nobody changed. */
  function editorMatchesServer(): boolean {
    const baseline = serverBaseline();
    if (!baseline) {
      return !title.trim() && !content.trim() && tags.length === 0;
    }
    return (
      title.trim() === baseline.title &&
      content === baseline.content &&
      sameTags(tags, baseline.tags)
    );
  }

  function saveDraft() {
    if (!draftKey) return;
    if (editorMatchesServer()) return;
    // Persist even with an empty title (#1129): content typed before the note
    // is titled must survive a reload (recovered via the banner).
    persistDraft(draftKey, { title: title.trim(), content, tags });
  }

  function triggerAutosave() {
    hasUnsavedChanges = true;
    clearTimeout(autosaveTimer);
    autosaveTimer = setTimeout(() => {
      saveDraft();
      if (title.trim()) handleSave();
      else hasUnsavedChanges = false;
    }, AUTOSAVE_DELAY);
  }

  onMount(() => {
    const draft = loadDraft(draftKey);
    if (!draft) return;
    // A draft older than the server note means a vault sync or another device
    // already moved past it — offering it back would resurrect stale content
    // and is what made the recovery banner appear for nothing (#1947). Only
    // genuinely newer drafts (crash before the autosave landed) earn the prompt.
    const serverUpdated = note ? Date.parse(note.updated_at) : NaN;
    if (draft.savedAt > 0 && !Number.isNaN(serverUpdated) && draft.savedAt < serverUpdated) {
      clearDraft(draftKey);
      return;
    }
    // Compare the draft against the SERVER baseline (same shape the
    // note→editor sync produces), not the live editor fields: at mount
    // `content` may still be '' because the sync effect has not run yet,
    // which made every draft look different and the banner appear "out of
    // nowhere". A draft identical to the saved note is dropped instead of
    // prompted.
    const baseline = serverBaseline();
    // loadDraft only guarantees `content` is truthy — normalize the rest so
    // a hand-edited/corrupt localStorage entry cannot crash the comparison.
    const draftTags = Array.isArray(draft.tags) ? draft.tags : [];
    const draftTitle = typeof draft.title === 'string' ? draft.title.trim() : '';
    const draftContent = typeof draft.content === 'string' ? draft.content : '';
    const baselineTags = baseline?.tags ?? [];
    const sameTags =
      draftTags.length === baselineTags.length &&
      draftTags.every((tg) => baselineTags.includes(tg));
    if (
      draftContent === (baseline?.content ?? '') &&
      draftTitle === (baseline?.title ?? '') &&
      sameTags
    ) {
      clearDraft(draftKey);
      return;
    }
    recoveredDraft = { title: draftTitle, content: draftContent, tags: draftTags };
    showRecoveryPrompt = true;
  });

  // Snapshot of the editor state before a draft was applied — powers the
  // "Draft restored → Undo" notice so a bad recovery is never a dead end.
  let restoreUndo = $state<{ title: string; content: string; tags: string[] } | null>(null);
  let showRestoreUndo = $state(false);

  function applyDraft() {
    if (recoveredDraft) {
      restoreUndo = { title, content, tags: [...tags] };
      title = recoveredDraft.title;
      content = recoveredDraft.content;
      tags = [...recoveredDraft.tags];
      showRecoveryPrompt = false;
      recoveredDraft = null;
      showRestoreUndo = true;
      triggerAutosave();
    }
  }

  function undoRestore() {
    if (!restoreUndo) return;
    title = restoreUndo.title;
    content = restoreUndo.content;
    tags = [...restoreUndo.tags];
    restoreUndo = null;
    showRestoreUndo = false;
    triggerAutosave();
  }

  function dismissDraft() {
    showRecoveryPrompt = false;
    recoveredDraft = null;
    if (draftKey) clearDraft(draftKey);
  }

  onDestroy(() => {
    clearTimeout(aiTimeout);
    clearTimeout(autosaveTimer);
    history.clear();
    clearTimeout(savedTimer);
    // Only re-persist what the server does not have yet: an unconditional
    // write here resurrected drafts handleSave had just cleared (e.g. the
    // `joidy-draft-new` slot after note creation), making the recovery
    // banner reappear for notes that were already saved (#1947). Untitled
    // notes keep their draft slot (#1129) as long as there is content.
    if (draftKey && !editorMatchesServer()) {
      saveDraft();
    }
  });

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
    clearDraft(draftKey);
    hasUnsavedChanges = false;
    clearTimeout(savedTimer);
    savedTimer = setTimeout(() => (saved = false), 2000);
  }

  function onKeydown(e: KeyboardEvent) {
    handleEditorKeydown(e, {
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
    });
  }

  // Vim badge in the toolbar (#1666): only meaningful while the raw textarea
  // is actually on screen — hidden in preview/WYSIWYG and on touch devices.
  const vimBadgeMode = $derived(
    $vimModeEnabled && !isTouchDevice() && !previewMode && !wysiwygMode ? $vimEditorMode : null
  );

  let zenMode = $state(false);

  // Sync zen mode with a body class so the layout (nav, header, footer, sidebar)
  // can be hidden via CSS — not just covered by an overlay (#270).
  $effect(() => {
    if (typeof document !== 'undefined') {
      document.body.classList.toggle('zen-mode-active', zenMode);
    }
  });

  onDestroy(() => {
    if (typeof document !== 'undefined') {
      document.body.classList.remove('zen-mode-active');
    }
  });

  // Link-URL dialog state (replaces window.prompt(), #1308).
  let linkDialogOpen = $state(false);
  let linkDialogUrl = $state('');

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
  <NoteRecoveryBanner
    bind:show={showRecoveryPrompt}
    onApply={applyDraft}
    onDismiss={dismissDraft}
  />
  <NoteRecoveryBanner
    bind:show={showRestoreUndo}
    restored
    onUndo={undoRestore}
    onDismiss={() => (showRestoreUndo = false)}
  />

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
