<script lang="ts">
  import { onMount, onDestroy } from 'svelte';
  import { SvelteSet } from 'svelte/reactivity';
  import { page } from '$app/state';
  import { resolve } from '$app/paths';
  import { afterNavigate, replaceState } from '$app/navigation';
  import StreakListPanel from '$lib/components/StreakListPanel.svelte';
  import StreakDetailPanel from '$lib/components/streaks/StreakDetailPanel.svelte';
  import StreakDeleteDialog from '$lib/components/streaks/StreakDeleteDialog.svelte';
  import ConfirmDialog from '$lib/components/ConfirmDialog.svelte';
  import { api, type PersonalStreak, type StreakStats } from '$lib/api';
  import {
    loadUserSettings,
    patchUserSettings,
    getCachedData,
    setCachedData,
  } from '$lib/utils/userSettings';
  import { loadPref } from '$lib/utils/persistedState';
  import { createIntentConsumer } from '$lib/utils/deepLinkIntent';
  import { captureSnapshot, getSnapshot } from '$lib/stores/pageSnapshots';
  import {
    streakLabel,
    isStreakCompleted,
    getDaysForCompletion,
  } from '$lib/utils/streaksPage';
  import { showNotification } from '$lib/stores/notifications';
  import { logger } from '$lib/utils/logger';
    import { t } from 'svelte-i18n';

  // Lazy-load heavy components so they are split into separate chunks and
  // only downloaded when actually needed (#347). Failed chunks surface an
  // error + retry instead of an invisible/infinite loader (#1459).
  import type { StreakSavePayload } from '$lib/components/StreakCreateModal.svelte';
  // StreakCreateModal (558 lines) — loaded when the user opens the create/edit modal.
  let StreakCreateModal = $state<
    typeof import('$lib/components/StreakCreateModal.svelte').default | null
  >(null);
  let modalChunkError = $state(false);
  let modalChunkLoading = false;
  function ensureStreakCreateModal() {
    if (!StreakCreateModal && !modalChunkError && !modalChunkLoading) {
      modalChunkLoading = true;
      import('$lib/components/StreakCreateModal.svelte')
        .then((m) => (StreakCreateModal = m.default))
        .catch((err) => {
          logger.error('[streaks] StreakCreateModal chunk failed:', err);
          modalChunkError = true;
        })
        .finally(() => (modalChunkLoading = false));
    }
  }
  function retryStreakCreateModal() {
    modalChunkError = false;
    ensureStreakCreateModal();
  }
  // StreakHeatmap (calendar family) — loaded when a streak is selected for detail view.
  let StreakHeatmap = $state<
    typeof import('$lib/components/StreakHeatmap.svelte').default | null
  >(null);
  let heatmapChunkError = $state(false);
  let heatmapChunkLoading = false;
  function ensureStreakHeatmap() {
    if (!StreakHeatmap && !heatmapChunkError && !heatmapChunkLoading) {
      heatmapChunkLoading = true;
      import('$lib/components/StreakHeatmap.svelte')
        .then((m) => (StreakHeatmap = m.default))
        .catch((err) => {
          logger.error('[streaks] StreakHeatmap chunk failed:', err);
          heatmapChunkError = true;
        })
        .finally(() => (heatmapChunkLoading = false));
    }
  }
  function retryStreakHeatmap() {
    heatmapChunkError = false;
    ensureStreakHeatmap();
  }

  let streaks = $state<PersonalStreak[]>([]);
  let stats = $state<StreakStats | null>(null);
  let loading = $state(true);
  let error = $state('');
  let mounted = $state(false);

  // Resizable panel synced with notes
  let panelWidth = $state(260);

  // ── Selection ─────────────────────────────────────────────────────────────
  let selectedId = $state<number | null>(null);
  const selected = $derived(streaks.find((s) => s.id === selectedId) || null);

  // ── Filter / Search ───────────────────────────────────────────────────────
  let searchQuery = $state('');
  let showArchived = $state(false);

  // ── Delete confirmation ───────────────────────────────────────────────────
  let deleteConfirm = $state<number | null>(null);
  let deleteConfirmName = $state<string>('');
  let deleteConfirmTheme = $state('solid');

  // ── Fail-day confirmation (#1901) ─────────────────────────────────────────
  let failConfirmStreak = $state<PersonalStreak | null>(null);

  const visibleStreaks = $derived(
    streaks.filter((s) => (showArchived ? s.is_archived : !s.is_archived))
  );

  const filteredStreaks = $derived(
    visibleStreaks
      .filter((s) => {
        if (searchQuery.trim()) {
          const q = searchQuery.toLowerCase();
          return s.name.toLowerCase().includes(q) || s.description.toLowerCase().includes(q);
        }
        return true;
      })
      // System streaks (e.g. the Daily Ritual) pin to the top (#1815).
      .sort((a, b) => Number(b.is_system ?? false) - Number(a.is_system ?? false))
  );

  const doneCount = $derived(filteredStreaks.filter((s) => s.today_checked).length);
  const activeCheckinCandidates = $derived(
    streaks.filter(
      (s) => !s.is_archived && !s.today_checked && !s.is_system && !isStreakCompleted(s)
    )
  );

  // ── Modal ─────────────────────────────────────────────────────────────────
  let showModal = $state(false);
  let editTarget = $state<PersonalStreak | null>(null);

  // ── Check-in state ────────────────────────────────────────────────────────
  const busy = new SvelteSet<number>();

  function notifyStreaksUpdated() {
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new Event('joidy:streaks-updated'));
    }
  }

  // Deep-link support: /streaks?new=1 opens the create modal (command palette
  // "new streak" intent, #1271). `new` is an event-like, retriggerable intent:
  // consumed on EVERY observation — a second /streaks?new=1 with an identical
  // href must still reopen the modal — so NO href dedupe (keying it on the
  // full href swallowed re-triggers). Consumption is idempotent
  // (openCreate()), which keeps the onMount + afterNavigate
  // double-observation on SPA arrival harmless. Single-use: the param is
  // stripped once handled so reloads don't reopen the modal.
  const consumeCreateDeepLink = createIntentConsumer(() => {
    openCreate();
    // /streaks consumes no other params — a bare resolve() URL is enough.
    void replaceState(resolve('/streaks'), page.state).catch((e) =>
      logger.error('[streaks] create deep-link replaceState failed:', e)
    );
  });

  // Deep-link support: /streaks?streak=<id> — status-bar streak pill (#1662).
  //
  // Kit 3 pitfall (#1700, and the crash behind #1901): a shallow `replaceState`
  // rewrites `page.state` — always a fresh object — but NEVER `page.url`. The
  // old `$effect` read `?streak=` from `page.url` and stripped it via
  // `replaceState(..., page.state)`: every call refreshed `page.state`, which
  // re-invalidated the effect while `page.url` kept the param forever — an
  // unbounded replaceState loop that hammered the History API until the tab
  // died. The param is consumed imperatively instead: `afterNavigate` covers
  // in-app navigations (Kit skips navigation callbacks for `replaceState`
  // callers, so our own cleanup can't retrigger it) and `onMount` covers the
  // initial 'enter' navigation Kit 3 never dispatches to afterNavigate — the
  // same caveat documented in routes/notes/+page.svelte.
  function consumeStreakParam(url: {
    searchParams: Pick<URLSearchParams, 'get'>;
  }): void {
    const streakParam = url.searchParams.get('streak');
    if (!streakParam) return;
    // /streaks consumes no other params — a bare resolve() URL is enough.
    void replaceState(resolve('/streaks'), page.state).catch((e) =>
      logger.error('[streaks] deep-link replaceState failed:', e)
    );
    const id = Number(streakParam);
    if (!Number.isInteger(id) || id <= 0 || selectedId === id) return;
    selectedId = id;
    ensureStreakHeatmap();
  }

  // ── Load ──────────────────────────────────────────────────────────────────
  onMount(async () => {
    mounted = true;

    // Kit 3: the initial 'enter' navigation never reaches afterNavigate —
    // consume a direct-load /streaks?new=1 deep-link here (same caveat as
    // routes/notes/+page.svelte).
    consumeCreateDeepLink(page.url);

    // Shared with the notes list (#1673): the pref lives under
    // `joidy.notes.panelWidth`; the legacy notesUi blob is the fallback.
    const savedPanelWidth = loadPref<number | undefined>(
      'notes',
      'panelWidth',
      loadUserSettings().notesUi?.panelWidth,
      { isValid: (v) => Number.isFinite(Number(v)) }
    );
    if (savedPanelWidth !== undefined) {
      panelWidth = Number(savedPanelWidth);
    }

    // Restore the last viewed streak from durable user settings — the page
    // snapshot only covers `beforeunload`, so SPA navigation used to drop
    // the selection and land on "no streak selected" (#1504).
    const savedStreaksUi = loadUserSettings().streaksUi;
    if (savedStreaksUi?.selectedId !== undefined) selectedId = savedStreaksUi.selectedId;
    if (savedStreaksUi?.showArchived !== undefined) showArchived = savedStreaksUi.showArchived;

    const snap = getSnapshot('/streaks');
    if (snap) {
      selectedId = snap.state.selectedId ?? null;
      showArchived = snap.state.showArchived ?? false;
      searchQuery = snap.state.searchQuery ?? '';
      if (selectedId) ensureStreakHeatmap();
    }

    // Kit 3: the initial 'enter' navigation never reaches afterNavigate —
    // consume a direct-load /streaks?streak=<id> deep-link here (it wins over
    // the persisted/snapshot selection restored above).
    consumeStreakParam(page.url);

    const cached = getCachedData<PersonalStreak[]>('streaks');
    const cachedStats = getCachedData<StreakStats>('stats');
    if (cached) streaks = cached;
    if (cachedStats) stats = cachedStats;
    if (cached) loading = false;

    try {
      const [s, st] = await Promise.all([
        api.personalStreaks.list({ include_archived: true }),
        api.personalStreaks.stats(),
      ]);
      streaks = s;
      stats = st;
      setCachedData('streaks', s);
      setCachedData('stats', st);
    } catch (e) {
      if (!cached || !cachedStats) {
        error = $t('streaks.connectionError');
        logger.error('[streaks]', e);
      }
    } finally {
      loading = false;
      if (selectedId && !streaks.find((s) => s.id === selectedId))
        selectedId = streaks[0]?.id ?? null;
      if (selectedId) ensureStreakHeatmap();
    }

    window.addEventListener('beforeunload', handleBeforeUnload);
  });

  // Consumed imperatively like /goals does: afterNavigate covers in-app
  // navigations and onMount the initial 'enter' load (Kit 3 never dispatches
  // it to afterNavigate) — a legacy `$:` read of page.url would not re-run on
  // SPA navigation (same caveat as routes/notes/+page.svelte).
  afterNavigate((nav) => {
    if (nav.to?.url) {
      consumeCreateDeepLink(nav.to.url);
      consumeStreakParam(nav.to.url);
    }
  });

  // Persist the viewed streak so re-entering the page restores it (#1504).
  $effect(() => {
    if (mounted) {
      patchUserSettings({ streaksUi: { selectedId, showArchived } });
    }
  });

  onDestroy(() => window.removeEventListener('beforeunload', handleBeforeUnload));

  function handleBeforeUnload() {
    const scrollEl = document.getElementById('streaks-list');
    captureSnapshot('/streaks', { selectedId, showArchived, searchQuery }, [
      { id: 'streaks-list', scrollTop: scrollEl?.scrollTop ?? 0 },
    ]);
  }

  // ── Actions ───────────────────────────────────────────────────────────────
  async function handleSave(data: StreakSavePayload) {
    const targetId = editTarget?.id ?? null;
    try {
      if (targetId !== null) {
        const updated = await api.personalStreaks.update(targetId, data);
        streaks = streaks.map((s) => (s.id === targetId ? updated : s));
      } else {
        const created = await api.personalStreaks.create(data);
        streaks = [...streaks, created];
        selectedId = created.id;
        ensureStreakHeatmap();
      }
      stats = await api.personalStreaks.stats();
      notifyStreaksUpdated();
      // Close only on success — the old close-first flow discarded the
      // user's input when the save failed (#1305).
      showModal = false;
      editTarget = null;
    } catch (e) {
      logger.error('[streaks] save error:', e);
      showNotification($t('streaks.connectionError'), 'error');
    }
  }

  async function archiveStreak(id: number, archived: boolean) {
    try {
      const streak = streaks.find((s) => s.id === id);
      if (!streak) return;
      const updated = await api.personalStreaks.update(id, { is_archived: archived });
      streaks = streaks.map((s) => (s.id === id ? updated : s));
      if (selectedId === id) selectedId = null;
      stats = await api.personalStreaks.stats();
      notifyStreaksUpdated();
      showModal = false;
      editTarget = null;
    } catch (e) {
      logger.error('[streaks] archive error:', e);
    }
  }

  async function checkin(id: number) {
    if (busy.has(id)) return;
    busy.add(id);
    try {
      const today = new Date();
      const localDate = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;

      const updated = await api.personalStreaks.checkin(id, {
        check_date: localDate,
      });
      streaks = streaks.map((s) => (s.id === id ? updated : s));
      stats = await api.personalStreaks.stats();
      notifyStreaksUpdated();
    } catch (e) {
      logger.error('[streaks] checkin error:', e);
      showNotification($t('streaks.connectionError'), 'error');
    } finally {
      busy.delete(id);
    }
  }

  // Manual per-day fail (#1901): resolves today's pending check-in without
  // counting a check-in — pendingStreaks/notifications stop nagging for the
  // day. Reversible: a real check-in flips the failed record back.
  async function failDay(id: number) {
    if (busy.has(id)) return;
    busy.add(id);
    try {
      const today = new Date();
      const localDate = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;

      const updated = await api.personalStreaks.failDay(id, { date: localDate });
      streaks = streaks.map((s) => (s.id === id ? updated : s));
      stats = await api.personalStreaks.stats();
      notifyStreaksUpdated();
    } catch (e) {
      logger.error('[streaks] fail-day error:', e);
      showNotification($t('streaks.connectionError'), 'error');
    } finally {
      busy.delete(id);
    }
  }

  function askFailDay(id: number) {
    failConfirmStreak = streaks.find((s) => s.id === id) ?? null;
  }

  async function checkinAllCurrent() {
    if (activeCheckinCandidates.length === 0) return;
    try {
      const today = new Date();
      const localDate = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;

      const results = await Promise.all(
        activeCheckinCandidates.map((s) =>
          api.personalStreaks.checkin(s.id, { check_date: localDate })
        )
      );
      const updatedById = new Map(results.map((s) => [s.id, s]));
      streaks = streaks.map((s) => updatedById.get(s.id) ?? s);
      stats = await api.personalStreaks.stats();
      notifyStreaksUpdated();
    } catch (e) {
      logger.error('[streaks] bulk checkin error:', e);
    }
  }

  function openRandomStreak() {
    if (filteredStreaks.length === 0) return;
    const next = filteredStreaks[Math.floor(Math.random() * filteredStreaks.length)];
    selectedId = next.id;
    ensureStreakHeatmap();
  }

  function toggleArchivedView() {
    showArchived = !showArchived;
    selectedId = null;
    deleteConfirm = null;
    deleteConfirmName = '';
  }

  async function deleteStreak(id: number) {
    if (deleteConfirm !== id) {
      const streak = streaks.find((s) => s.id === id);
      deleteConfirm = id;
      deleteConfirmName = streak?.name || $t('streaks.noName');
      deleteConfirmTheme = streak?.theme || 'solid';
      return;
    }
    try {
      await api.personalStreaks.delete(id);
      streaks = streaks.filter((s) => s.id !== id);
      if (selectedId === id) selectedId = null;
      stats = await api.personalStreaks.stats();
      notifyStreaksUpdated();
      deleteConfirm = null;
      deleteConfirmName = '';
      deleteConfirmTheme = 'solid';
    } catch (e) {
      logger.error('[streaks] delete error:', e);
      deleteConfirm = null;
      deleteConfirmName = '';
      deleteConfirmTheme = 'solid';
    }
  }

  function cancelDelete() {
    deleteConfirm = null;
    deleteConfirmName = '';
    deleteConfirmTheme = 'solid';
  }

  function openCreate() {
    editTarget = null;
    showModal = true;
    ensureStreakCreateModal();
  }

  function openEdit(s: PersonalStreak) {
    editTarget = s;
    showModal = true;
    ensureStreakCreateModal();
  }

  // ── Helpers ───────────────────────────────────────────────────────────────
  function freqLabel(s: PersonalStreak): string {
    if (s.frequency === 'weekly') {
      return $t('streaks.frequencyWeekly');
    }
    if (s.frequency === 'monthly') {
      return $t('streaks.frequencyMonthly');
    }
    if (s.frequency === 'every_n' && s.frequency_days > 1) {
      return $t('streaks.everyNDays', { values: { n: s.frequency_days } });
    }
    return $t('streaks.frequencyDaily');
  }
</script>

<div class="streaks-page">
  {#if mounted}
    <div class="streaks-layout" style="--panel-w: {panelWidth}px">
      <!-- ═══ LEFT PANEL: LIST ═══ -->
      <StreakListPanel
        {streaks}
        {filteredStreaks}
        {loading}
        {error}
        {selectedId}
        bind:searchQuery
        bind:showArchived
        {doneCount}
        {streakLabel}
        {freqLabel}
        {isStreakCompleted}
        {getDaysForCompletion}
        onToggleArchive={toggleArchivedView}
        onCreate={openCreate}
        onSelect={(id) => {
          selectedId = id;
          ensureStreakHeatmap();
        }}
        onEdit={openEdit}
        onDelete={deleteStreak}
        onFail={askFailDay}
      />

      <!-- ── Resize handle ─────────────────────────────────────────────────────── -->
      <div class="resize-handle static"></div>

      <!-- ═══ RIGHT PANEL: DETAIL ═══ -->
      <StreakDetailPanel
        {selected}
        {stats}
        {busy}
        {activeCheckinCandidates}
        {filteredStreaks}
        heatmap={StreakHeatmap}
        {heatmapChunkError}
        onClose={() => (selectedId = null)}
        onCheckin={checkin}
        onAskFail={askFailDay}
        onCheckinAll={checkinAllCurrent}
        onOpenRandom={openRandomStreak}
        onRetryHeatmap={retryStreakHeatmap}
      />
    </div>
  {/if}
</div>

<!-- Delete confirmation modal -->
<StreakDeleteDialog
  open={deleteConfirm !== null}
  name={deleteConfirmName}
  theme={deleteConfirmTheme}
  onEscape={() => (deleteConfirm = null)}
  onCancel={cancelDelete}
  onConfirm={() => deleteConfirm !== null && deleteStreak(deleteConfirm)}
/>

<!-- Fail-day confirmation (#1901) -->
<ConfirmDialog
  open={failConfirmStreak !== null}
  title={$t('streaks.failDayTitle')}
  message={failConfirmStreak
    ? $t('streaks.failDayConfirm', { values: { name: failConfirmStreak.name } })
    : ''}
  confirmLabel={$t('streaks.failDayConfirmBtn')}
  danger
  onConfirm={() => failConfirmStreak !== null && failDay(failConfirmStreak.id)}
  onClose={() => (failConfirmStreak = null)}
/>

{#if StreakCreateModal}
  <StreakCreateModal
    bind:open={showModal}
    editStreak={editTarget}
    onClose={() => {
      showModal = false;
      editTarget = null;
    }}
    onSave={handleSave}
    onArchive={() =>
      editTarget?.id != null && archiveStreak(editTarget.id, !editTarget.is_archived)}
  />
{:else if showModal && modalChunkError}
  <!-- Chunk failed while opening the modal — surface it instead of silently
       swallowing the click (#1459). -->
  <div class="modal-chunk-error" role="alert">
    <span>{$t('common.loadFailed')}</span>
    <button class="btn btn-ghost" onclick={retryStreakCreateModal}>{$t('common.retry')}</button>
    <button
      class="btn btn-ghost"
      onclick={() => {
        showModal = false;
        modalChunkError = false;
      }}>{$t('common.cancel')}</button
    >
  </div>
{/if}

<style>
  .modal-chunk-error {
    position: fixed;
    bottom: 48px;
    left: 50%;
    transform: translateX(-50%);
    z-index: var(--z-tooltip, 1000);
    display: flex;
    align-items: center;
    gap: 10px;
    background: var(--elevated);
    border: 1px solid var(--error);
    border-radius: var(--r);
    padding: 10px 14px;
    font-size: 12px;
    color: var(--text-primary);
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
  }

  .streaks-page {
    height: 100%;
    width: 100%;
    background: var(--bg);
    overflow: hidden;
  }

  .streaks-layout {
    display: grid;
    grid-template-columns: var(--panel-w) 5px 1fr;
    height: 100%;
  }

  /* ── Responsive ── */

  /* Tablet — narrow the list panel */
  @media (max-width: 1024px) {
    .streaks-layout {
      grid-template-columns: minmax(200px, 240px) 5px 1fr;
    }
  }

  @media (max-width: 768px) {
    .streaks-layout {
      grid-template-columns: 1fr;
      /* Detail pane takes the leftover viewport space so its content
         scrolls internally instead of being clipped by the page (#2088). */
      grid-template-rows: auto minmax(0, 1fr);
    }

    .resize-handle.static {
      display: none;
    }
  }
</style>
