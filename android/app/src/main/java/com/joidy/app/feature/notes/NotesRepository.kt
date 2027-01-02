package com.joidy.app.feature.notes

import com.joidy.app.net.ApiFactory
import com.joidy.app.net.NoteDto
import com.joidy.app.net.NoteUpdate
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.SharedFlow
import retrofit2.HttpException

/**
 * Notes read/write gateway (#2795) — network-first over JoidyApi.
 *
 * This is deliberately the *only* place notes screens talk to the network:
 * the sync engine (#2794) slots its Room cache in behind this same surface
 * (reads become cache-first, writes enqueue outbox) without touching the
 * ViewModels.
 *
 * [changes] fires after any mutation that invalidates list/detail reads —
 * the list subscribes and silently revalidates, so an edit or delete on the
 * detail screen is reflected on back-navigation without a manual refresh.
 */
class NotesRepository(private val apiFactory: ApiFactory) {

    data class NotesPage(
        val items: List<NoteDto>,
        /** X-Total-Count — total matching rows before pagination. */
        val total: Int,
        /** X-Has-More — false when the last page was returned. */
        val hasMore: Boolean,
        /** Offset this page started at — next page is skip + items.size. */
        val skip: Int,
    )

    private val _changes = MutableSharedFlow<Unit>(extraBufferCapacity = 8)

    /** Emitted (conflated) after update/delete/create mutations. */
    val changes: SharedFlow<Unit> = _changes

    suspend fun listNotes(
        skip: Int = 0,
        limit: Int = PAGE_SIZE,
        tag: String? = null,
        sourcePath: String? = null,
    ): NotesPage {
        val response = apiFactory.api().listNotes(
            skip = skip,
            limit = limit,
            tag = tag,
            sourcePath = sourcePath,
        )
        if (!response.isSuccessful) throw HttpException(response)
        val items = response.body().orEmpty()
        val total = response.headers()["X-Total-Count"]?.toIntOrNull()
            ?: (skip + items.size)
        val hasMore = response.headers()["X-Has-More"]?.let { it == "true" }
            ?: ((skip + items.size) < total)
        return NotesPage(items = items, total = total, hasMore = hasMore, skip = skip)
    }

    suspend fun getNote(noteId: Int): NoteDto =
        apiFactory.api().getNote(noteId)

    /** Partial update: only the fields present in [update] are sent. */
    suspend fun updateNote(noteId: Int, update: NoteUpdate): NoteDto {
        val note = apiFactory.api().updateNote(noteId, update)
        _changes.tryEmit(Unit)
        return note
    }

    suspend fun deleteNote(noteId: Int) {
        apiFactory.api().deleteNote(noteId)
        _changes.tryEmit(Unit)
    }

    /** Notes that [[wikilink]] into [noteId]. Errors degrade to an empty
     *  list — the section is supplementary, not worth an error state. */
    suspend fun backlinks(noteId: Int): List<NoteDto> =
        runCatching { apiFactory.api().noteBacklinks(noteId) }.getOrDefault(emptyList())

    /** Best-effort wikilink resolution: scan the recent notes window for a
     *  title match (server list has no title-search param). Returns null
     *  when no note with that exact title exists — the caller shows a quiet
     *  "not found" hint rather than an error. */
    suspend fun findNoteIdByTitle(title: String): Int? =
        runCatching { listNotes(skip = 0, limit = TITLE_SCAN_LIMIT) }
            .getOrNull()
            ?.items
            ?.firstOrNull { it.title.equals(title, ignoreCase = true) }
            ?.id

    companion object {
        const val PAGE_SIZE = 50

        /** Title-scan window for wikilink taps — the API caps limit at 1000. */
        const val TITLE_SCAN_LIMIT = 1000
    }
}
