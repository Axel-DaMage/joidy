package com.joidy.app.feature.notes

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.joidy.app.net.NoteDto
import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.FlowPreview
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.debounce
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/**
 * Notes list (#2795): paged `GET /notes/` (created_at DESC, metadata-only
 * items), pull-to-refresh, server-side `tag` filter, client-side text query
 * over the loaded window.
 *
 * Subscribes to [NotesRepository.changes] so edits/deletes on the detail
 * screen revalidate the list silently — same "keep stale data, flag the
 * failure" contract as TodayViewModel (#2737).
 */
@OptIn(FlowPreview::class) // debounce on the repo change flow
class NotesViewModel(
    private val repo: NotesRepository,
) : ViewModel() {

    data class UiState(
        /** First page in flight and nothing to show yet. */
        val loading: Boolean = true,
        /** A revalidation (pull-to-refresh / change event) is in flight. */
        val refreshing: Boolean = false,
        /** Next page in flight. */
        val loadingMore: Boolean = false,
        /** Last page fetch failed — footer offers a retry. */
        val loadMoreFailed: Boolean = false,
        /** Hard failure with no items on screen. */
        val error: String? = null,
        /** Revalidation failed but stale items stay visible. */
        val refreshFailed: Boolean = false,
        val notes: List<NoteDto> = emptyList(),
        /** X-Total-Count from the last page — server total before paging. */
        val total: Int = 0,
        val hasMore: Boolean = false,
        /** Active server-side tag filter; null = all. */
        val tag: String? = null,
        /** Client-side query — filters the loaded window only. */
        val query: String = "",
    ) {
        val hasData: Boolean get() = notes.isNotEmpty()
    }

    private val _ui = MutableStateFlow(UiState())
    val ui: StateFlow<UiState> = _ui

    private var loadJob: Job? = null

    init {
        // Detail-screen mutations (save/delete) flow back here — debounce so
        // an autosave burst collapses into one silent revalidation.
        viewModelScope.launch {
            repo.changes
                .debounce(CHANGES_DEBOUNCE_MS)
                .collect { refresh() }
        }
        refresh()
    }

    /** Full reload — resets paging to the first window. */
    fun refresh() {
        if (loadJob?.isActive == true) return
        loadJob = viewModelScope.launch { load(reset = true) }
    }

    /** Next page — footer sentinel calls this; no-op while a load runs. */
    fun loadMore() {
        val s = _ui.value
        if (loadJob?.isActive == true || s.loadingMore || !s.hasMore || s.error != null) return
        loadJob = viewModelScope.launch { load(reset = false) }
    }

    /** Server-side `tag` param — reloads the list for that tag. */
    fun setTag(tag: String?) {
        if (_ui.value.tag == tag) return
        _ui.update { it.copy(tag = tag) }
        if (loadJob?.isActive == true) loadJob?.cancel()
        refresh()
    }

    /** Client-side filter over loaded items (MVP — the API has no text
     *  search param; semantic search is a separate ai-service endpoint). */
    fun setQuery(query: String) {
        _ui.update { it.copy(query = query) }
    }

    private suspend fun load(reset: Boolean) {
        val tag = _ui.value.tag
        val skip = if (reset) 0 else _ui.value.notes.size
        _ui.update {
            it.copy(
                loading = reset && !it.hasData,
                refreshing = reset,
                loadingMore = !reset,
                loadMoreFailed = false,
                refreshFailed = false,
                error = null,
            )
        }
        try {
            val page = repo.listNotes(skip = skip, limit = NotesRepository.PAGE_SIZE, tag = tag)
            _ui.update { prev ->
                prev.copy(
                    loading = false,
                    refreshing = false,
                    loadingMore = false,
                    notes = if (reset) page.items else prev.notes + page.items,
                    total = page.total,
                    hasMore = page.hasMore,
                    error = null,
                )
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            _ui.update { prev ->
                if (reset && !prev.hasData) {
                    prev.copy(loading = false, refreshing = false, error = errorMessage(e))
                } else if (reset) {
                    // Stale items beat a blank screen — banner offers retry.
                    prev.copy(loading = false, refreshing = false, refreshFailed = true)
                } else {
                    prev.copy(loadingMore = false, loadMoreFailed = true)
                }
            }
        }
    }

    private fun errorMessage(t: Throwable): String = when (t) {
        is IOException -> "Can't reach the server — check your connection."
        else -> "Server error${t.message?.let { ": $it" } ?: ""}"
    }

    private companion object {
        const val CHANGES_DEBOUNCE_MS = 400L
    }
}
