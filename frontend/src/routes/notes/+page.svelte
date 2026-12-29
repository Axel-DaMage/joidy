<script lang="ts">
  import { onMount, onDestroy, tick, untrack } from 'svelte';
  import { get } from 'svelte/store';
  // Kit 3 eliminó $app/stores y $app/state es runes-only: en este componente
  // legacy ($:) las lecturas de page.url dentro de $: NO reaccionan (quedan
  // congeladas al primer valor) — abrir una nota con click (?id=) nunca
  // montaba el editor; solo funcionaba la carga directa con ?id en la URL.
  // afterNavigate es la vía reactiva soportada en componentes legacy, con dos
  // salvedades de Kit 3: el objeto de navegación ya no trae url/params en el
  // nivel superior (viven en nav.to), y el dispatch de la navegación inicial
  // (type 'enter') corre antes de que onMount registre el callback, así que
  // en una carga directa (F5 o link externo) afterNavigate NO se dispara —
  // el estado inicial se sincroniza también en onMount desde page ($app/state,
  // lectura puntual no reactiva).
  import { afterNavigate, replaceState } from '$app/navigation';
  import { page } from '$app/state';
  import { notes, loadNotes } from '$lib/stores/notes';
  import { api } from '$lib/api';
  import { getToken } from '$lib/stores/session';
  import { showNotification } from '$lib/stores/notifications';
  import { logger } from '$lib/utils/logger';
  import { loadUserSettings } from '$lib/utils/userSettings';
  import { loadPref } from '$lib/utils/persistedState';
  import { getSnapshot } from '$lib/stores/pageSnapshots';
  import { localDayKey } from '$lib/utils/date';
  import {
    search,
    viewMode,
    sortMode,
    collapsed,
    allCollapsed,
    panelWidth,
    notesPrefsReady,
    selectedNote,
    showEditor,
    editingNew,
    dailyInitialTitle,
    dailyNotesConfigured,
    vaultPath,
    totalNotes,
    deleteModalOpen,
    __treeScrollTop,
    __listScrollTop,
  } from '$lib/stores/notesUi';
  import {
    isSortMode,
    loadFolders,
    openNote,
    openNew,
    captureNotesSnapshot,
    persist,
  } from '$lib/utils/notesPage';
  import NotesToolbar from '$lib/components/NotesToolbar.svelte';
  import NotesListBody from '$lib/components/NotesListBody.svelte';
  import NotesOverlays from '$lib/components/NotesOverlays.svelte';
  import NotesEditorPanel from '$lib/components/NotesEditorPanel.svelte';
  import NotesDeleteModal from '$lib/components/NotesDeleteModal.svelte';
  import { t } from 'svelte-i18n';

  // Resizable panel — min width matches the dashboard's default panel width
  // so the left sidebar (plant, timer, etc.) on the index page is never
  // crushed below its intended size. Moving right is unrestricted up to MAX_W.
  const MIN_W = 260;
  const MAX_W = 520;
  let dragging = $state(false);

  let showNew = $state(false);
  let selectedId = $state<string | null>(null);
  let urlSearch = $state<string | null>(null);
  let urlTitle = $state<string | null>(null);

  // Kit 3: sincroniza los params de la URL con variables reactivas del
  // componente (afterNavigate corre también en la navegación inicial).
  //
  // afterNavigate es además el ÚNICO driver de abrir/cerrar el editor: es
  // imperativo y ordenado. Antes, un `$:` con guard `!selectedId` corría entre
  // el click (showEditor=true vía openNote) y la sincronización del id, y
  // cerraba el editor de inmediato; el re-open posterior se saltaba porque
  // $selectedNote ya coincidía — el editor quedaba cerrado para siempre.
  function openFromUrl(id: string) {
    const n = get(notes).find((x) => String(x.id) === id);
    if (n && ($selectedNote?.id !== n.id || !$showEditor)) {
      openNote(n);
    }
  }

  function closeEditorIfUrlHasNoId() {
    if (!selectedId && $showEditor && !$editingNew) {
      $showEditor = false;
      $selectedNote = null;
    }
  }

  function syncFromUrl(url: {
    searchParams: {
      // eslint-disable-next-line no-unused-vars -- type-position param name is documentation
      get(name: string): string | null;
    };
  }) {
    selectedId = url.searchParams.get('id');
    showNew = url.searchParams.get('new') === '1';
    urlSearch = url.searchParams.get('search');
    urlTitle = url.searchParams.get('title');
    if (selectedId) {
      openFromUrl(selectedId);
    } else {
      closeEditorIfUrlHasNoId();
    }
  }

  // Deep-link /notes?export=1 (intención "export notes" de la paleta, #1271):
  // dispara la descarga del ZIP de notas y elimina el param para que una
  // recarga no repita la descarga. A diferencia de `?new=1`, exportar NO es
  // idempotente — dos ejecuciones = dos descargas — así que se deduplica con
  // un guard en vuelo en lugar de confiar en la idempotencia del handler
  // (la doble observación onMount + afterNavigate al llegar por SPA queda
  // coalescida). Kit 3 nunca despacha callbacks de navegación a quien llama
  // replaceState, así que la limpieza del param no puede re-dispararse
  // (mismo patrón que routes/streaks/+page.svelte).
  let exportInFlight = false;

  function consumeExportParam(url: {
    searchParams: Pick<URLSearchParams, 'get'>;
    href: string;
  }): void {
    if (url.searchParams.get('export') !== '1') return;
    // /notes consume otros params (id, new, search, title) — se elimina solo
    // `export` conservando el resto, a diferencia de /streaks que usa una URL
    // desnuda. page.url.searchParams es ReadonlyURLSearchParams (Kit 3), así
    // que se opera sobre una copia.
    const clean = new URL(url.href);
    clean.searchParams.delete('export');
    // eslint-disable-next-line svelte/no-navigation-without-resolve -- url.pathname already includes the base path; resolve() would prepend it twice
    void replaceState(`${clean.pathname}${clean.search}${clean.hash}`, page.state).catch(
      (e) => logger.error('[notes] export deep-link replaceState failed:', e)
    );
    if (exportInFlight) return;
    exportInFlight = true;
    downloadNotesExport()
      .catch((e) => {
        logger.error('[notes] Notes export failed:', e);
        showNotification($t('notesPage.exportError'), 'error');
      })
      .finally(() => {
        exportInFlight = false;
      });
  }

  // Los endpoints de exportación exigen Bearer, así que un <a href> o un goto
  // a api.export.zipUrl() devolvería 401: se hace fetch autenticado y se
  // guarda el blob con un anchor sintético (mismo patrón que los adjuntos de
  // Gmail en lib/utils/gmail.ts).
  async function downloadNotesExport(): Promise<void> {
    const token = getToken();
    const res = await fetch(api.export.zipUrl(), {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!res.ok) throw new Error(`Notes export failed with status ${res.status}`);
    const blob = await res.blob();
    const disposition = res.headers.get('Content-Disposition') ?? '';
    const filename =
      /filename="?([^";]+)"?/.exec(disposition)?.[1] ??
      `joidy-notes-${localDayKey(new Date())}.zip`;
    const objectUrl = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = objectUrl;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    // Se revoca tras dar al click tiempo de iniciar la descarga.
    setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
  }

  afterNavigate((nav) => {
    const url = nav.to?.url;
    if (!url) return;
    syncFromUrl(url);
    consumeExportParam(url);
  });

  // Handle URL changes reactively
  $effect(() => {
    if (urlSearch !== null) {
      $search = urlSearch;
    }
  });

  $effect(() => {
    if (showNew && $notesPrefsReady) {
      if (!$editingNew || $dailyInitialTitle !== (urlTitle ?? '')) {
        openNew();
        if (urlTitle) {
          $dailyInitialTitle = urlTitle;
        }
      }
    }
  });

  // Las notas pueden llegar (de la API/cache) DESPUÉS de la navegación —
  // reintenta la apertura cuando existan. Solo abre; el cierre lo decide
  // afterNavigate (fuente única de verdad de la URL). openFromUrl reads
  // $selectedNote/$showEditor internally — untracked so the effect keeps the
  // legacy dependency set (selectedId + $notes only) and a close-editor store
  // write can never retrigger the open.
  $effect(() => {
    const id = selectedId;
    if (id && $notes.length > 0) {
      untrack(() => openFromUrl(id));
    }
  });

  onMount(async () => {
    // Kit 3: la navegación inicial ('enter') no pasa por afterNavigate (ver
    // arriba) — sincroniza el estado URL (?id, ?new, ?search, ?title) aquí.
    syncFromUrl(page.url);
    // Misma salvedad: un deep-link directo /notes?export=1 se consume aquí.
    consumeExportParam(page.url);

    // Load prefs from localStorage FIRST (synchronous) — before any async
    // operation so we know the target scroll position ASAP. View prefs live
    // under `joidy.notes.*` (#1673); the notesUi user-settings blob still
    // holds the session-scoped fields (search, selection, scroll).
    const saved = loadUserSettings().notesUi;
    const savedPanelWidth = loadPref<number | undefined>('notes', 'panelWidth', undefined, {
      isValid: (v) => Number.isFinite(Number(v)),
    });
    if (savedPanelWidth !== undefined) {
      $panelWidth = Math.max(MIN_W, Math.min(MAX_W, Number(savedPanelWidth)));
    }
    const savedSortMode = loadPref<unknown>('notes', 'sortMode', undefined, {
      isValid: isSortMode,
    });
    if (isSortMode(savedSortMode)) {
      $sortMode = savedSortMode;
    }
    const savedViewMode = loadPref<unknown>('notes', 'viewMode', undefined, {
      isValid: (v) => v === 'tree' || v === 'list',
    });
    if (savedViewMode === 'tree' || savedViewMode === 'list') {
      $viewMode = savedViewMode;
    }
    $allCollapsed = loadPref<boolean>('notes', 'allCollapsed', false, {
      isValid: (v) => typeof v === 'boolean',
    });
    if (typeof saved?.search === 'string') {
      $search = saved.search;
    }
    if (Array.isArray(saved?.collapsedPaths)) {
      $collapsed = new Set(saved.collapsedPaths.filter((p) => typeof p === 'string'));
    }
    if (Number.isFinite(Number(saved?.treeScrollTop))) {
      __treeScrollTop.set(Number(saved?.treeScrollTop));
    }
    if (Number.isFinite(Number(saved?.listScrollTop))) {
      __listScrollTop.set(Number(saved?.listScrollTop));
    }

    const snap = getSnapshot('/notes');
    if (snap) {
      $search = snap.state.search ?? '';
      $viewMode = snap.state.viewMode ?? 'tree';
      $sortMode = snap.state.sortMode ?? 'edit-new';
      $allCollapsed = snap.state.allCollapsed ?? false;
      if (snap.state.collapsedPaths) $collapsed = new Set(snap.state.collapsedPaths);
      if (snap.state.selectedNoteId) selectedId = String(snap.state.selectedNoteId);
    }

    $notesPrefsReady = true;

    // Kick off note loading (loads from cache synchronously inside loadNotes,
    // then fetches from API asynchronously).
    loadNotes();
    loadFolders();

    // Fire async config/stats fetches in parallel (non-blocking).
    refreshVaultConfig();

    api.stats
      .system()
      .then((stats) => {
        $totalNotes = stats.notes;
      })
      .catch(() => {
        $totalNotes = 0;
      });

    requestAnimationFrame(async () => {
      await tick();
      if (showNew) openNew();
      if (selectedId) {
        const n = $notes.find((n) => String(n.id) === selectedId);
        if (n) openNote(n);
      } else if (typeof saved?.selectedNoteId === 'number') {
        const n = $notes.find((note) => note.id === saved.selectedNoteId);
        if (n) openNote(n);
      }
    });

    window.addEventListener('beforeunload', handleBeforeUnload);
    // Settings may configure daily_notes_folder while this page is mounted —
    // refetch the daily-note readiness when the panel closes (#1099).
    window.addEventListener('joidy:settings-closed', refreshVaultConfig);
  });

  onDestroy(() => window.removeEventListener('beforeunload', handleBeforeUnload));
  onDestroy(() => {
    window.removeEventListener('joidy:settings-closed', refreshVaultConfig);
  });

  function refreshVaultConfig() {
    api.config
      .get()
      .then((config) => {
        $vaultPath = (config.obsidian_vault_path || '').trim();
        $dailyNotesConfigured = Boolean(
          config.obsidian_vault_path?.trim() && config.daily_notes_folder?.trim()
        );
      })
      .catch(() => {
        $dailyNotesConfigured = false;
      });
  }

  function handleBeforeUnload() {
    captureNotesSnapshot();
  }

  // ── Resize ──
  function startResize(e: MouseEvent) {
    e.preventDefault();
    dragging = true;
    const startX = e.clientX;
    const startW = $panelWidth;
    function onMove(e: MouseEvent) {
      $panelWidth = Math.max(MIN_W, Math.min(MAX_W, startW + (e.clientX - startX)));
    }
    function onUp() {
      dragging = false;
      if ($notesPrefsReady) persist();
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    }
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  }

  // Keyboard resize (APG window-splitter pattern): Left/Down shrink,
  // Right/Up grow, Home/End jump to min/max. Shift = large step (#1268).
  function handleSeparatorKeydown(e: KeyboardEvent) {
    const step = e.shiftKey ? 50 : 10;
    let next: number | null = null;
    if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') next = $panelWidth - step;
    else if (e.key === 'ArrowRight' || e.key === 'ArrowUp') next = $panelWidth + step;
    else if (e.key === 'Home') next = MIN_W;
    else if (e.key === 'End') next = MAX_W;
    if (next === null) return;
    e.preventDefault();
    $panelWidth = Math.max(MIN_W, Math.min(MAX_W, next));
    if ($notesPrefsReady) persist();
  }
</script>

<svelte:window onkeydown={(e) => e.key === 'Escape' && deleteModalOpen.set(false)} />

<div class={['notes-page', { dragging }]} style="--panel-w: {$panelWidth}px">
  <!-- ── List / Tree panel ─────────────────────────────────────────────────── -->
  <aside class="notes-list">
    <NotesToolbar />
    <NotesListBody />
  </aside>

  <NotesOverlays />

  <!-- ── Resize handle ─────────────────────────────────────────────────────── -->
  <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
  <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
  <div
    class="resize-handle"
    role="separator"
    aria-orientation="vertical"
    aria-label={$t('notesPage.resizePanel')}
    aria-valuenow={Math.round($panelWidth)}
    aria-valuemin={MIN_W}
    aria-valuemax={MAX_W}
    tabindex="0"
    onmousedown={startResize}
    onkeydown={handleSeparatorKeydown}
  ></div>

  <!-- ── Editor panel ──────────────────────────────────────────────────────── -->
  <NotesEditorPanel />
</div>

<NotesDeleteModal />

<style>
  .notes-page {
    display: grid;
    grid-template-columns: var(--panel-w) 5px 1fr;
    height: 100%;
    overflow: hidden;
  }
  .notes-page.dragging {
    user-select: none;
  }
  .notes-page.dragging * {
    cursor: col-resize;
  }

  /* ── Panel ── */
  .notes-list {
    display: flex;
    flex-direction: column;
    height: 100%;
    overflow: hidden;
    min-width: 0;
  }

  /* ── Resize handle ── */
  /* Moved to app.css for global consistency */

  /* ── Responsive ──
     Restaurado: el bloque completo se perdió en el split #1067 (las reglas de
     clases que migraron a otros componentes viven allí ahora). */
  @media (max-width: 1024px) {
    .notes-page {
      grid-template-columns: minmax(200px, 240px) 5px 1fr;
    }
  }

  @media (max-width: 768px) {
    .notes-page {
      grid-template-columns: 1fr;
      grid-template-rows: auto;
    }

    .notes-list {
      max-height: none;
      border-bottom: 1px solid var(--border);
      overflow: visible;
    }

    .resize-handle {
      display: none;
    }
  }

  @media (max-width: 480px) {
    .notes-list {
      max-height: none;
    }
  }

  @media (max-width: 360px) {
    .notes-list {
      max-height: 35vh;
    }
  }
</style>
