/**
 * Shared UI state for the notes page, extracted from routes/notes/+page.svelte
 * (#210) so the sidebar, overlays and editor panel components can share it
 * without prop drilling.
 *
 * ── Grouped access (#1271) ──
 * Every store keeps its historical top-level export (unchanged API). The
 * `notesUi` namespace re-exports them grouped by concern for new consumers:
 *
 *   notesUi.list      — search query + vault/list data
 *   notesUi.prefs     — persisted view preferences (survive session reset)
 *   notesUi.tree      — derived tree structure (tree, flatNodes)
 *   notesUi.editor    — editor panel state + lazy NoteEditor chunk
 *   notesUi.overlays  — transient dialogs/menus (ctx menu, rename, move,
 *                       folder create/customize/delete, note delete modal)
 *   notesUi.scroll    — scroll positions + the list element handle
 *   notesUi.history   — back/forward navigation stack
 *
 * ── Reset semantics (#1271) ──
 * Three tiers, applied by `resetNotesUiState()` on SESSION_RESET_EVENT
 * (logout / 401 — #1325):
 *
 * 1. Session-scoped — RESET, because they hold per-user data (note content,
 *    vault layout, selection) that must not leak to the next session:
 *    search, selectedNote, loadingNoteContent, showEditor, editingNew,
 *    isMomentary, momentaryDraft, dailySourcePath, dailyInitialTitle,
 *    dailyNotesConfigured, newNoteFolderPath, deleteModalOpen,
 *    deleteCtxNoteId, vaultFolders, vaultPath, totalNotes, ctxMenu,
 *    renamingNode, renameValue, movingNode, editingFolder,
 *    editingFolderNote, creatingFolder, newFolderName, newFolderParent,
 *    deletingFolder, historyStack, historyIndex, isNavigatingHistory.
 *
 * 2. Persisted prefs — KEPT: viewMode, sortMode, allCollapsed, collapsed,
 *    panelWidth, notesPrefsReady (the `prefs` group). They mirror the
 *    `joidy.notes.*` user-settings blob and are re-applied from storage on
 *    the next mount, so wiping them would just re-derive the same values.
 *
 * 3. Ephemeral/transient — KEPT: scroll positions (__treeScrollTop,
 *    __listScrollTop, virtualScrollTop, scrollReady), the registered list
 *    element (listScrollEl), overlay remnant fields that hold no user data
 *    (deleteMode, folderColor, folderIcon, newFolderIcon, newFolderColor),
 *    the lazy editor chunk (NoteEditorComp, NoteEditorError) and
 *    searchDebounced (re-syncs from `search` on the next debounce tick).
 *    These either contain no user data or die with the page mount anyway.
 *    Derived stores (filtered, tree, flatNodes, editorNote, hasPrev,
 *    hasNext) recompute from their sources.
 */
import { writable, derived, get, type Readable } from 'svelte/store';
import { t } from 'svelte-i18n';
// NOTE: `$app/env` is the canonical module in this codebase's Kit version
// (see src/env.ts, `$app/env/public`) — `$app/environment` does not exist.
import { browser } from '$app/env';
import type { Note } from '$lib/api';
import type { SortMode } from '$lib/utils/fileTree';
import { buildTree, flattenTree, type FlatNode } from '$lib/utils/fileTree';
import { notes } from '$lib/stores/notes';
import { showTrash, showHiddenFiles, folderMetaStore } from '$lib/stores/settings';
import { SESSION_RESET_EVENT } from '$lib/stores/session';

// ── List/query state (notesUi.list) ──
export const search = writable('');
export const vaultFolders = writable<string[]>([]);
export const vaultPath = writable('');
export const totalNotes = writable(0);

// ── Editor panel state (notesUi.editor) ──
export const selectedNote = writable<Note | null>(null);
export const loadingNoteContent = writable(false);
export const showEditor = writable(false);
export const editingNew = writable(false);
export const isMomentary = writable(false);
export const momentaryDraft = writable<{ title: string; content: string; tags: string[] }>({
  title: '',
  content: '',
  tags: [],
});
export const dailySourcePath = writable<string | null>(null);
export const dailyInitialTitle = writable('');
export const dailyNotesConfigured = writable(false);
export const newNoteFolderPath = writable<string | null>(null);

// ── Persisted view prefs (notesUi.prefs) — survive session reset ──
export const collapsed = writable<Set<string>>(new Set());
export const viewMode = writable<'tree' | 'list'>('tree');
export const sortMode = writable<SortMode>('edit-new');
export const allCollapsed = writable(false);
export const panelWidth = writable(260);
export const notesPrefsReady = writable(false);

// ── Note delete modal (notesUi.overlays) ──
export const deleteModalOpen = writable(false);
export const deleteMode = writable<'single' | 'bulk' | 'ctx'>('single');
export const deleteCtxNoteId = writable<number | null>(null);

// NoteEditor is lazy-loaded (see #347) — the component class lives in a store so
// the loader can be shared between the page and the editor panel.
export const NoteEditorComp = writable<
  typeof import('$lib/components/NoteEditor.svelte').default | null
>(null);
// True when the NoteEditor chunk failed to load — drives the retry affordance
// in NotesEditorPanel instead of an infinite "Cargando editor…" (#1459).
export const NoteEditorError = writable(false);

export const editorNote = derived(
  [editingNew, isMomentary, momentaryDraft, selectedNote],
  ([$editingNew, $isMomentary, $momentaryDraft, $selectedNote]) =>
    $editingNew
      ? $isMomentary
        ? ({
            ...$momentaryDraft,
            title: $momentaryDraft.title || get(t)('notesPage.momentaryTitle'),
            id: -1,
            source: 'momentary',
          } as Note)
        : null
      : $selectedNote
);

// ── Tree overlay/modal state (notesUi.overlays) ──
export const ctxMenu = writable<{ x: number; y: number; node: FlatNode } | null>(null);
export const renamingNode = writable<FlatNode | null>(null);
export const renameValue = writable('');
export const movingNode = writable<FlatNode | null>(null);
export const editingFolder = writable<string | null>(null);
export const folderColor = writable('');
export const folderIcon = writable('Folder');
export const editingFolderNote = writable<Note | null>(null);
export const creatingFolder = writable(false);
export const newFolderName = writable('');
export const newFolderParent = writable('');
export const newFolderIcon = writable('Folder');
export const newFolderColor = writable('');
// Pending folder deletion, confirmed via ConfirmDialog (replaces window.confirm, #1308).
export const deletingFolder = writable<{ path: string; name: string } | null>(null);

// ── Scroll state (notesUi.scroll) ──
// Internal scroll/positions shared between the page (prefs persist) and the
// sidebar (list scroll owner). Underscore-prefixed = not part of the public API.
export const __treeScrollTop = writable(0);
export const __listScrollTop = writable(0);
export const scrollReady = writable(false);
export const virtualScrollTop = writable(0);

// The scrollable list container is DOM state owned by NotesListBody — not app
// state — so it is exposed only as a read-only store (#1271).
// NotesListBody registers the element via the `use:registerListScrollEl`
// action; `listScrollEl` below is the read-only handle for consumers
// (`$listScrollEl` reads and `get(listScrollEl)`).
const _listScrollEl = writable<HTMLDivElement | null>(null);

/** Read-only view of the scrollable list container owned by NotesListBody. */
export const listScrollEl: Readable<HTMLDivElement | null> = {
  subscribe: _listScrollEl.subscribe,
};

/**
 * Svelte action — mount on the notes list scroll container. Sole writer of
 * the `listScrollEl` handle; clears it when the element is destroyed.
 */
export function registerListScrollEl(node: HTMLDivElement) {
  _listScrollEl.set(node);
  return {
    destroy() {
      _listScrollEl.set(null);
    },
  };
}

// Debounced mirror of `search`: the `tree`/`filtered` deriveds run buildTree
// (frontmatter regex + ~30 icon regexes per node + sort) — doing that per
// keystroke stalls typing on large vaults (#1311). Input-bound code keeps
// using `search`; consumers needing the raw value (persist, maybeLoadMore)
// also keep it.
export const searchDebounced = writable('');
let searchTimer: ReturnType<typeof setTimeout> | null = null;
search.subscribe((value) => {
  if (searchTimer) clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    searchTimer = null;
    searchDebounced.set(value);
  }, 200);
});

// ── Derived tree/list data (notesUi.tree; moved from the page's reactive
// block, #210). ──
export const filtered = derived([notes, searchDebounced], ([$notes, $search]) =>
  $notes.filter(
    (n) =>
      !$search ||
      n.title.toLowerCase().includes($search.toLowerCase()) ||
      n.tags.some((t) => t.includes($search.toLowerCase()))
  )
);

export const tree = derived(
  [notes, viewMode, searchDebounced, showTrash, showHiddenFiles, sortMode, folderMetaStore, vaultFolders],
  ([
    $notes,
    $viewMode,
    $search,
    $showTrash,
    $showHiddenFiles,
    $sortMode,
    $folderMetaStore,
    $vaultFolders,
  ]) =>
    buildTree(
      $notes,
      $viewMode === 'tree' ? $search : '',
      $showTrash,
      $showHiddenFiles,
      $sortMode,
      $folderMetaStore,
      $vaultFolders
    )
);

export const flatNodes = derived([tree, collapsed], ([$tree, $collapsed]) =>
  flattenTree($tree, $collapsed)
);

// ── Navigation history (notesUi.history) ──
export const historyStack = writable<number[]>([]);
export const historyIndex = writable(-1);
export const isNavigatingHistory = writable(false);
export const hasPrev = derived(historyIndex, (i) => i > 0);
export const hasNext = derived([historyIndex, historyStack], ([i, stack]) => i < stack.length - 1);

/**
 * Reset the session-scoped notes-page state (tier 1 in the file-header
 * docblock): everything holding per-user data — note content, vault layout,
 * selection and navigation history. Persisted prefs (tier 2) and
 * ephemeral/transient fields (tier 3) are intentionally left alone.
 * Wired to SESSION_RESET_EVENT (logout / 401 — #1325); also callable directly.
 */
export function resetNotesUiState() {
  search.set('');
  selectedNote.set(null);
  loadingNoteContent.set(false);
  showEditor.set(false);
  editingNew.set(false);
  isMomentary.set(false);
  momentaryDraft.set({ title: '', content: '', tags: [] });
  dailySourcePath.set(null);
  dailyInitialTitle.set('');
  dailyNotesConfigured.set(false);
  newNoteFolderPath.set(null);
  deleteModalOpen.set(false);
  deleteCtxNoteId.set(null);
  vaultFolders.set([]);
  vaultPath.set('');
  totalNotes.set(0);
  ctxMenu.set(null);
  renamingNode.set(null);
  renameValue.set('');
  movingNode.set(null);
  editingFolder.set(null);
  editingFolderNote.set(null);
  creatingFolder.set(false);
  newFolderName.set('');
  newFolderParent.set('');
  deletingFolder.set(null);
  historyStack.set([]);
  historyIndex.set(-1);
  isNavigatingHistory.set(false);
}

// Drop notes-page state on session reset (logout / 401) — selectedNote and
// momentaryDraft hold full note content, vaultFolders/vaultPath expose the
// vault layout; none of it may leak to the next user (#1325).
if (browser) {
  window.addEventListener(SESSION_RESET_EVENT, resetNotesUiState);
}

/**
 * Grouped view over the stores above — the preferred access pattern for new
 * consumers (#1271). Top-level exports remain the canonical API and are kept
 * for backward compatibility; both point at the same store instances.
 */
export const notesUi = {
  /**
   * Search query + vault/list data.
   * Session-scoped: reset by `resetNotesUiState` (except `searchDebounced`
   * and the `filtered` derived, which re-sync/recompute from `search`).
   */
  list: {
    search,
    searchDebounced,
    filtered,
    vaultFolders,
    vaultPath,
    totalNotes,
  },
  /**
   * Persisted view preferences (mirrored to the `joidy.notes.*` user-settings
   * blob via `persist()`). NOT cleared on session reset — they re-apply from
   * storage on the next mount. `notesPrefsReady` gates persist writes until
   * prefs have been loaded.
   */
  prefs: {
    viewMode,
    sortMode,
    allCollapsed,
    collapsed,
    panelWidth,
    notesPrefsReady,
  },
  /** Derived tree structure built from notes + the view prefs above. */
  tree: {
    tree,
    flatNodes,
  },
  /**
   * Editor panel state, including the lazy NoteEditor chunk.
   * Session-scoped: reset by `resetNotesUiState` (the chunk handles
   * `NoteEditorComp`/`NoteEditorError` are kept — no user data).
   */
  editor: {
    selectedNote,
    loadingNoteContent,
    showEditor,
    editingNew,
    isMomentary,
    momentaryDraft,
    editorNote,
    dailySourcePath,
    dailyInitialTitle,
    dailyNotesConfigured,
    newNoteFolderPath,
    NoteEditorComp,
    NoteEditorError,
  },
  /**
   * Transient overlay/dialog state: context menu, rename, move, folder
   * create/customize/delete, note delete modal.
   * Session-scoped: the fields holding user data are reset by
   * `resetNotesUiState`; picker remnants (deleteMode, folder/newFolder
   * icon+color) are transient and kept.
   */
  overlays: {
    ctxMenu,
    renamingNode,
    renameValue,
    movingNode,
    editingFolder,
    folderColor,
    folderIcon,
    editingFolderNote,
    creatingFolder,
    newFolderName,
    newFolderParent,
    newFolderIcon,
    newFolderColor,
    deletingFolder,
    deleteModalOpen,
    deleteMode,
    deleteCtxNoteId,
  },
  /**
   * Scroll positions shared between the page (pref persistence) and the
   * list body. `listScrollEl` is a read-only handle — the DOM element is
   * owned by NotesListBody and registered via `registerListScrollEl`.
   * Ephemeral: not reset (positions hold no user data).
   */
  scroll: {
    listScrollEl,
    registerListScrollEl,
    __treeScrollTop,
    __listScrollTop,
    scrollReady,
    virtualScrollTop,
  },
  /**
   * Back/forward navigation stack over opened notes.
   * Session-scoped: reset by `resetNotesUiState`.
   */
  history: {
    historyStack,
    historyIndex,
    isNavigatingHistory,
    hasPrev,
    hasNext,
  },
  /** Reset session-scoped state (see file-header docblock, tier 1). */
  reset: resetNotesUiState,
} as const;
