// Shared actions/logic for the notes page, extracted from
// routes/notes/+page.svelte (#210).
import { get } from 'svelte/store';
import { t } from 'svelte-i18n';
import { goto } from '$app/navigation';
import { resolve } from '$app/paths';
import { page } from '$app/state';
import { api, type Note } from '$lib/api';
import { logger } from '$lib/utils/logger';
import { DEFAULT_GOAL_COLOR } from '$lib/utils/goalColors';
import {
  getTodayKey,
  isDailyNoteDateFormat,
  DEFAULT_DAILY_NOTE_DATE_FORMAT,
} from '$lib/utils/clock';
import { isValidFolderPath } from '$lib/utils/onboardingPrefs';
import {
  extractFrontmatter,
  getFileIcon,
  isNoteInFolder,
  type SortMode,
} from '$lib/utils/fileTree';
import { showNotification } from '$lib/stores/notifications';
import { renameFolderMeta } from '$lib/stores/settings';
import { patchUserSettings } from '$lib/utils/userSettings';
import { savePref } from '$lib/utils/persistedState';
import { captureSnapshot } from '$lib/stores/pageSnapshots';
import {
  notes,
  loadNotes,
  createNote,
  updateNote,
  deleteNote,
  deleteSelectedNotes,
  aiSuggestions,
} from '$lib/stores/notes';
import * as ui from '$lib/stores/notesUi';

let noteEditorLoading = false;
export function ensureNoteEditor() {
  if (get(ui.NoteEditorComp) || noteEditorLoading) return;
  noteEditorLoading = true;
  ui.NoteEditorError.set(false);
  import('$lib/components/NoteEditor.svelte')
    .then((m) => ui.NoteEditorComp.set(m.default))
    // Failed chunk: flag it so the editor panel shows a retry — not an
    // infinite loader or an unhandled rejection (#1459).
    .catch((err) => {
      logger.error('[notes] NoteEditor chunk failed:', err);
      ui.NoteEditorError.set(true);
    })
    .finally(() => {
      noteEditorLoading = false;
    });
}

export function getNoteVisual(note: Note) {
  const fm = extractFrontmatter(note.content || '');
  return {
    icon: fm.icon || getFileIcon(note.title, note.content || ''),
    color: fm.color || undefined,
    pack: fm.pack || undefined,
  };
}

export function normalizeVaultFolder(path: string): string {
  return path.replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
}

/**
 * Mirrors api/services/joidy_vault_writer.py::validate_managed_folder — the
 * UI resolves the persisted folder through the same safe-default policy so a
 * note created from the UI and a note written by POST /vault/write-daily
 * can never land in different folders (#2481).
 */
export function resolveManagedFolder(value: string | null | undefined, fallback: string): string {
  const clean = (value || '').trim();
  return isValidFolderPath(clean) ? clean : fallback;
}

export function buildDailySourcePath(vaultPath: string, folder: string, fileName: string): string {
  const cleanVault = vaultPath.replace(/[\\/]+$/, '');
  const cleanFolder = normalizeVaultFolder(folder);
  return cleanFolder ? `${cleanVault}/${cleanFolder}/${fileName}` : `${cleanVault}/${fileName}`;
}

export function openSettingsForDaily() {
  window.dispatchEvent(new CustomEvent('joidy:open-settings'));
}

// ── Navigation history ──
export async function addToHistory(id: number) {
  if (get(ui.isNavigatingHistory)) return;
  const stack = get(ui.historyStack);
  const index = get(ui.historyIndex);

  // Check if we are just moving to an adjacent item (e.g. browser back/forward)
  if (index > 0 && stack[index - 1] === id) {
    ui.historyIndex.set(index - 1);
    return;
  }
  if (index >= 0 && index < stack.length - 1 && stack[index + 1] === id) {
    ui.historyIndex.set(index + 1);
    return;
  }

  // If it's the same as current, do nothing
  if (index >= 0 && stack[index] === id) return;

  // New branch: clear forward history and push
  const newStack = stack.slice(0, index + 1);
  const next = [...newStack, id].slice(-50);
  ui.historyStack.set(next);
  ui.historyIndex.set(next.length - 1);
}

async function navigateHistory(delta: -1 | 1) {
  const stack = get(ui.historyStack);
  const index = get(ui.historyIndex);
  const target = index + delta;
  if (target < 0 || target >= stack.length) return;
  ui.isNavigatingHistory.set(true);
  ui.historyIndex.set(target);
  const id = stack[target];
  const n = get(notes).find((n) => n.id === id);
  if (n) await openNote(n);
  ui.isNavigatingHistory.set(false);
}

export const goToPrev = () => navigateHistory(-1);
export const goToNext = () => navigateHistory(1);

// ── Note actions ──
export async function openNote(note: Note) {
  const selectedId = page.url.searchParams.get('id');
  if (selectedId !== String(note.id)) {
    goto(resolve(`/notes?id=${note.id}`), { reset: false });
  }
  ui.selectedNote.set(note);
  addToHistory(note.id);
  ui.showEditor.set(true);
  ui.editingNew.set(false);
  aiSuggestions.set([]);
  ensureNoteEditor();

  // Notes fetched via list_notes have content deferred (content: "").
  // Fetch full note content if empty or to ensure freshness.
  const noteId = note.id;
  ui.loadingNoteContent.set(true);
  try {
    const fullNote = await api.notes.get(noteId);
    // Ensure the user hasn't switched to another note while fetching
    if (get(ui.selectedNote)?.id === noteId) {
      ui.selectedNote.set(fullNote);
      notes.update((ns) => ns.map((n) => (n.id === noteId ? fullNote : n)));
    }
  } catch (e) {
    logger.error('[notes] Failed to load note details:', e);
  } finally {
    if (get(ui.selectedNote)?.id === noteId) {
      ui.loadingNoteContent.set(false);
    }
  }
}

export function openNew(folderPath?: string) {
  ui.selectedNote.set(null);
  ui.showEditor.set(true);
  ui.editingNew.set(true);
  ui.isMomentary.set(false);
  ui.dailySourcePath.set(null);
  ui.newNoteFolderPath.set(folderPath ?? null);
  ui.dailyInitialTitle.set('');
  aiSuggestions.set([]);
  ensureNoteEditor();
}

export function openMomentary() {
  ui.selectedNote.set(null);
  ui.showEditor.set(true);
  ui.editingNew.set(true);
  ui.isMomentary.set(true);
  ui.dailySourcePath.set(null);
  ui.newNoteFolderPath.set(null);
  ui.dailyInitialTitle.set('');
  ensureNoteEditor();
}

export async function openDaily() {
  if (!get(ui.dailyNotesConfigured)) {
    openSettingsForDaily();
    return;
  }

  const config = await api.config.get();

  const vaultPathVal = (config.vault_path || '').trim();
  const rawFolder = (config.daily_notes_folder || '').trim();

  if (!vaultPathVal || !rawFolder) return;

  // Resolve the persisted folder through the same safe-default policy the
  // backend applies (validate_managed_folder) — an invalid hand-edited .env
  // value must point the UI at the same Diario/ fallback, not a divergent
  // path (#2481).
  const dailyFolder = resolveManagedFolder(rawFolder, 'Diario');
  // The filename must match what POST /vault/write-daily produces for the
  // configured preset (#2482); unknown persisted values fall back to ISO.
  const dateFormat = isDailyNoteDateFormat(config.daily_notes_date_format)
    ? config.daily_notes_date_format
    : DEFAULT_DAILY_NOTE_DATE_FORMAT;

  const today = getTodayKey(undefined, undefined, dateFormat);
  ui.selectedNote.set(null);
  ui.showEditor.set(true);
  ui.editingNew.set(true);
  ui.isMomentary.set(false); // Usually daily notes are real
  ui.dailyInitialTitle.set(today);
  ui.dailySourcePath.set(buildDailySourcePath(vaultPathVal, dailyFolder, `${today}.md`));
  ui.newNoteFolderPath.set(null);
  aiSuggestions.set([]);
  ensureNoteEditor();
}

export function closeEditor() {
  ui.showEditor.set(false);
  ui.selectedNote.set(null);
  ui.loadingNoteContent.set(false);
  ui.dailySourcePath.set(null);
  ui.newNoteFolderPath.set(null);
  ui.dailyInitialTitle.set('');
  goto(resolve('/notes'));
}

export async function handleSave(payload: {
  title: string;
  content: string;
  tags: string[];
}) {
  const { title, content, tags } = payload;
  if (get(ui.isMomentary)) {
    ui.momentaryDraft.set({ title, content, tags });
    return;
  }
  if (get(ui.editingNew)) {
    const dsp = get(ui.dailySourcePath);
    // The old guard silently swallowed saves when there was a pre-filled
    // title but no vault path (quick capture via /notes?new=1&title=...) —
    // saving is now allowed without a vault path; the note lands in the
    // "✦ joidy" virtual folder instead of being dropped (#1099).
    let sp = dsp;
    const folder = get(ui.newNoteFolderPath);
    if (!sp && folder && title.trim()) {
      sp = buildDailySourcePath(get(ui.vaultPath) || '/vault', folder, `${title.trim()}.md`);
    }
    const n = await createNote(title, content, tags, sp);
    if (n) {
      ui.selectedNote.set(n);
      ui.editingNew.set(false);
    } else {
      // createNote swallows the API error and returns null — surface it so
      // the user knows the save failed (editor stays open for retry, #1305).
      showNotification(get(t)('notesPage.saveError'), 'error');
    }
  } else {
    const sel = get(ui.selectedNote);
    if (sel) {
      await updateNote(sel.id, { title, content, tags });
      // updateNote refreshes the notes list but not selectedNote — sync it
      // so the editor's note prop (content/updated_at) does not stay stale
      // after autosave. The NoteEditor sync effect skips identical refetches,
      // so this does not disturb the undo history.
      const fresh = get(notes).find((n) => n.id === sel.id);
      if (fresh && get(ui.selectedNote)?.id === sel.id) {
        ui.selectedNote.set({ ...fresh });
      }
    }
  }
}

export async function handleDelete() {
  ui.deleteMode.set('single');
  ui.deleteModalOpen.set(true);
}

export async function confirmDelete() {
  const mode = get(ui.deleteMode);
  if (mode === 'bulk') {
    deleteSelectedNotes();
  } else if (mode === 'ctx') {
    const id = get(ui.deleteCtxNoteId);
    if (id !== null) {
      await deleteNote(id);
      ui.deleteCtxNoteId.set(null);
    }
  } else {
    const sel = get(ui.selectedNote);
    if (mode === 'single' && sel) {
      await deleteNote(sel.id);
      closeEditor();
    }
  }
  ui.deleteModalOpen.set(false);
}

// ── Vault folders / tree ──
export async function loadFolders() {
  try {
    const res = await api.folders.list();
    ui.vaultFolders.set(res.folders);
  } catch (e) {
    logger.warn('[notes] Failed to load vault folders:', e);
  }
}

export async function refreshTree() {
  try {
    const [ns, fs] = await Promise.all([api.notes.list(), api.folders.list()]);
    notes.set(ns);
    ui.vaultFolders.set(fs.folders);
  } catch (e) {
    logger.error('[notes] Failed to refresh tree:', e);
  }
}

// ── Context menu & folder modals ──
export function handleContextMenu(e: MouseEvent, node: import('$lib/utils/fileTree').FlatNode) {
  e.preventDefault();
  e.stopPropagation();
  ui.ctxMenu.set({ x: e.clientX, y: e.clientY, node });
}

export function handleRename() {
  const menu = get(ui.ctxMenu);
  if (!menu) return;
  ui.renamingNode.set(menu.node);
  ui.renameValue.set(menu.node.name);
  ui.ctxMenu.set(null);
}

export async function confirmRename() {
  const node = get(ui.renamingNode);
  const value = get(ui.renameValue);
  if (!node || !value.trim()) {
    ui.renamingNode.set(null);
    return;
  }
  ui.renamingNode.set(null);
  const trimmed = value.trim();
  if (node.type === 'file' && node.note) {
    await updateNote(node.note.id, { title: trimmed });
    return;
  }
  if (node.type === 'folder') {
    // A '/' in the input means "full vault-relative path" (nested move);
    // otherwise the folder keeps its parent and only its name changes.
    let newPath: string;
    if (trimmed.includes('/')) {
      newPath = trimmed;
    } else {
      const idx = node.path.lastIndexOf('/');
      const parent = idx >= 0 ? node.path.slice(0, idx) : '';
      newPath = parent ? `${parent}/${trimmed}` : trimmed;
    }
    if (!isValidFolderPath(newPath) || newPath === node.path) {
      if (newPath !== node.path) {
        showNotification(get(t)('settings.vault.folderInvalid'), 'error');
      }
      return;
    }
    try {
      await api.folders.rename(node.path, newPath);
    } catch (e) {
      logger.error('[notes] Failed to rename folder:', e);
      showNotification(get(t)('notesPage.renameFolderError'), 'error');
      return;
    }
    // Retarget client-side per-path state: customized icons/colors are keyed
    // by tree path and by vault-prefixed source_path (file meta), and the
    // collapsed set holds tree paths.
    renameFolderMeta(node.path, newPath, get(ui.vaultPath) || '/vault');
    const collapsed = new Set(get(ui.collapsed));
    for (const p of [...collapsed]) {
      if (p === node.path || p.startsWith(`${node.path}/`)) {
        collapsed.delete(p);
        collapsed.add(`${newPath}${p.slice(node.path.length)}`);
      }
    }
    ui.collapsed.set(collapsed);
    if (get(ui.notesPrefsReady)) persist();
    await refreshTree();
  }
}

export function handleMove() {
  const menu = get(ui.ctxMenu);
  if (!menu) return;
  ui.movingNode.set(menu.node);
  ui.ctxMenu.set(null);
}

export async function confirmMove(targetPath: string) {
  const node = get(ui.movingNode);
  if (!node || !node.note) {
    ui.movingNode.set(null);
    return;
  }
  const note = node.note;
  ui.movingNode.set(null);
  // Route through the notes store so the in-memory list reflects the move;
  // the previous direct api.notes.update + loadNotes() no-op'd on the
  // notesLoaded early-return and left the stale source_path behind (#1305).
  // Paths use the same vault-rooted shape as buildDailySourcePath (the
  // backend normalizes them onto the container /vault domain).
  const newPath = buildDailySourcePath(get(ui.vaultPath) || '/vault', targetPath, node.name);
  try {
    await updateNote(note.id, { source_path: newPath });
    await loadNotes(undefined, true);
  } catch (e) {
    logger.error('[notes] Failed to move note:', e);
  }
}

export function handleDeleteNote() {
  const menu = get(ui.ctxMenu);
  if (!menu || !menu.node.note) {
    ui.ctxMenu.set(null);
    return;
  }
  const note = menu.node.note;
  ui.ctxMenu.set(null);
  ui.deleteMode.set('ctx');
  ui.deleteCtxNoteId.set(note.id);
  ui.deleteModalOpen.set(true);
}

export function handleNewNoteInFolder() {
  const menu = get(ui.ctxMenu);
  if (!menu) return;
  const path = menu.node.path;
  ui.ctxMenu.set(null);
  openNew(path);
}

export function handleDeleteFolder() {
  const menu = get(ui.ctxMenu);
  if (!menu) return;
  const path = menu.node.path;
  const name = menu.node.name;
  ui.ctxMenu.set(null);
  // Defer to a ConfirmDialog rendered by NotesOverlays (#1308).
  ui.deletingFolder.set({ path, name });
}

export function confirmDeleteFolder() {
  const pending = get(ui.deletingFolder);
  if (!pending) return;
  const path = pending.path;
  ui.deletingFolder.set(null);
  // Delete notes in this folder
  const ids = get(notes)
    .filter((n) => n.source_path && isNoteInFolder(n.source_path, path))
    .map((n) => n.id);
  Promise.all(ids.map((id) => deleteNote(id)))
    .then(async () => {
      try {
        await api.folders.delete(path);
      } catch (e) {
        logger.warn('[notes] Failed to delete folder on disk:', e);
      }
      await refreshTree();
    })
    .catch((e) => logger.error('[notes] Failed to delete folder notes:', e));
}

export async function openFolderCustomizer(node: {
  path: string;
  color?: string | null;
  icon?: string | null;
  note?: Note;
}) {
  ui.editingFolder.set(node.path);
  ui.folderColor.set(node.color || DEFAULT_GOAL_COLOR);
  ui.folderIcon.set(node.icon || 'Folder');
  ui.editingFolderNote.set(node.note || null);
}

export function handleCreateFolder() {
  ui.creatingFolder.set(true);
  ui.newFolderName.set('');
  ui.newFolderParent.set('');
  ui.newFolderIcon.set('Folder');
  ui.newFolderColor.set(DEFAULT_GOAL_COLOR);
}

// ── Preferences persistence ──
// currentScroll is provided by the caller (the sidebar owns the list's scroll
// position). Mirrors the original page-local persistNotesPrefs.
// Pure view prefs live under `joidy.notes.*` (device-level, survives logout,
// #1673); user-scoped state (search text, selected note, vault folder paths,
// scroll offsets) stays in userSettings, which logout purges (#1325).
export function persistNotesPrefs(currentScroll: number) {
  ui.__treeScrollTop.set(currentScroll);

  savePref('notes', 'panelWidth', get(ui.panelWidth));
  savePref('notes', 'sortMode', get(ui.sortMode));
  savePref('notes', 'allCollapsed', get(ui.allCollapsed));

  patchUserSettings({
    notesUi: {
      collapsedPaths: Array.from(get(ui.collapsed)),
      search: get(ui.search),
      selectedNoteId: get(ui.selectedNote)?.id ?? null,
      treeScrollTop: currentScroll,
    },
  });
}

export function captureNotesSnapshot() {
  // Scroll position is persisted via onListScroll/onVirtualScrollChange
  // → persistNotesPrefs → localStorage. No need to capture it in the
  // snapshot (which is stale in SPA navigation anyway).
  captureSnapshot(
    '/notes',
    {
      search: get(ui.search),
      sortMode: get(ui.sortMode),
      allCollapsed: get(ui.allCollapsed),
      collapsedPaths: Array.from(get(ui.collapsed)),
      selectedNoteId: get(ui.selectedNote)?.id,
    },
    []
  );
}

export const SORT_MODES: SortMode[] = [
  'az',
  'za',
  'edit-new',
  'edit-old',
  'create-new',
  'create-old',
];

export function isSortMode(value: unknown): value is SortMode {
  return typeof value === 'string' && SORT_MODES.includes(value as SortMode);
}

// ── List scroll & persistence helpers (sidebar list body owns the DOM el and
// registers it via use:registerListScrollEl; listScrollEl is a read-only
// handle — see notesUi.ts). ──
export function currentItemCount() {
  return get(ui.flatNodes).length;
}

function currentScroll() {
  return currentItemCount() > 50
    ? get(ui.virtualScrollTop)
    : (get(ui.listScrollEl)?.scrollTop ?? 0);
}

export function persist() {
  persistNotesPrefs(currentScroll());
}

// Scroll events fire per frame — serializing the whole user-settings blob on
// each one is write amplification (#1311). Trail to a single write 300 ms
// after the last scroll; discrete actions (sort, collapse, folder toggles)
// still persist immediately via persist().
let persistTimer: ReturnType<typeof setTimeout> | null = null;
export function persistSoon() {
  if (persistTimer) clearTimeout(persistTimer);
  persistTimer = setTimeout(() => {
    persistTimer = null;
    persist();
  }, 300);
}

// Do not lose the trailing write when the page is closed or navigated away
// inside the debounce window.
if (typeof window !== 'undefined') {
  window.addEventListener('pagehide', () => {
    if (persistTimer) {
      clearTimeout(persistTimer);
      persistTimer = null;
      persist();
    }
  });
}

export function setSortMode(mode: SortMode) {
  ui.sortMode.set(mode);
  if (get(ui.notesPrefsReady)) persist();
}

export function toggleCollapseAll() {
  const next = !get(ui.allCollapsed);
  ui.allCollapsed.set(next);
  if (next) {
    const folders = get(ui.flatNodes).filter((n) => n.type === 'folder');
    const nextSet = new Set(get(ui.collapsed));
    for (const f of folders) nextSet.add(f.path);
    ui.collapsed.set(nextSet);
  } else {
    ui.collapsed.set(new Set());
  }
  if (get(ui.notesPrefsReady)) persist();
}

export function toggleFolder(path: string) {
  const nextSet = new Set(get(ui.collapsed));
  if (nextSet.has(path)) nextSet.delete(path);
  else nextSet.add(path);
  ui.collapsed.set(nextSet);
  if (get(ui.notesPrefsReady)) persist();
}

export function onListScroll() {
  const el = get(ui.listScrollEl);
  if (!get(ui.notesPrefsReady) || !el) return;
  // When VirtualList is used (>50 items), the outer .list-scroll container
  // doesn't scroll — VirtualList has its own internal scroll container.
  if (currentItemCount() > 50) return;
  ui.__treeScrollTop.set(el.scrollTop);
  persistSoon();
}

// Called by VirtualList when its internal scroll position changes.
export function onVirtualScrollChange(scrollVal: number) {
  if (!get(ui.notesPrefsReady)) return;
  ui.virtualScrollTop.set(scrollVal);
  ui.__treeScrollTop.set(scrollVal);
  persistSoon();
}
