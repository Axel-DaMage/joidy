package com.joidy.app.feature.notes

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.joidy.app.net.NoteDto
import com.joidy.app.net.NoteUpdate
import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.FlowPreview
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.debounce
import kotlinx.coroutines.flow.filterNotNull
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import retrofit2.HttpException

/**
 * Note reader/editor (#2795): loads `GET /notes/{id}`, keeps the editable
 * draft (title/tags/content) and writes back via `PUT /notes/{id}`.
 *
 * Autosave: every edit bumps [drafts]; a 2s debounce collapses typing into
 * one PUT. The PUT body only carries fields that differ from the last
 * synced snapshot — the server contract is partial update.
 *
 * There is no optimistic-concurrency token yet (the sync-foundation issue
 * may add `expected_updated_at`): a web-side edit landing between load and
 * save is silently overwritten — same trade-off the web editor had before
 * collab CRDT (#1430).
 */
@OptIn(FlowPreview::class)
class NoteDetailViewModel(
    private val repo: NotesRepository,
    private val noteId: Int,
) : ViewModel() {

    data class UiState(
        val loading: Boolean = true,
        /** Hard failure — note never loaded (404 / offline). */
        val error: String? = null,
        val notFound: Boolean = false,
        val note: NoteDto? = null,
        // Editable draft — title/tags are plain text, content is raw markdown.
        val title: String = "",
        val content: String = "",
        val tagsText: String = "",
        val dirty: Boolean = false,
        val saving: Boolean = false,
        /** Last write failed — the status pill + Save button both reflect it. */
        val saveFailed: Boolean = false,
        val backlinks: List<NoteDto> = emptyList(),
        val deleting: Boolean = false,
        val deleted: Boolean = false,
        val deleteFailed: Boolean = false,
    )

    /** One consistent draft snapshot — dirty iff it differs from [savedDraft]. */
    private data class Draft(
        val title: String,
        val content: String,
        val tags: List<String>,
    )

    private val _ui = MutableStateFlow(UiState())
    val ui: StateFlow<UiState> = _ui

    /** Latest draft — debounced collector drives autosave. */
    private val drafts = MutableStateFlow<Draft?>(null)

    /** Last state the server confirmed (load or successful PUT). */
    private var savedDraft: Draft? = null

    init {
        viewModelScope.launch {
            drafts.filterNotNull()
                .debounce(AUTOSAVE_MS)
                .collect { save() }
        }
        load()
    }

    fun load() {
        viewModelScope.launch {
            _ui.update { it.copy(loading = true, error = null, notFound = false) }
            try {
                val note = repo.getNote(noteId)
                val draft = Draft(
                    title = note.title,
                    content = note.content,
                    tags = note.tags,
                )
                savedDraft = draft
                drafts.value = null
                _ui.update {
                    it.copy(
                        loading = false,
                        note = note,
                        title = draft.title,
                        content = draft.content,
                        tagsText = draft.tags.joinToString(", "),
                        dirty = false,
                        saveFailed = false,
                    )
                }
                // Backlinks are supplementary — they don't gate the reader.
                val links = repo.backlinks(noteId)
                _ui.update { it.copy(backlinks = links) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: HttpException) {
                _ui.update {
                    it.copy(
                        loading = false,
                        notFound = e.code() == 404,
                        error = if (e.code() == 404) {
                            "This note doesn't exist anymore."
                        } else {
                            "Server error: ${e.code()}"
                        },
                    )
                }
            } catch (e: Exception) {
                _ui.update { it.copy(loading = false, error = errorMessage(e)) }
            }
        }
    }

    fun onTitleChange(value: String) = edit { it.copy(title = value) }
    fun onContentChange(value: String) = edit { it.copy(content = value) }
    fun onTagsChange(value: String) = edit { it.copy(tagsText = value) }

    private fun edit(mutate: (UiState) -> UiState) {
        _ui.update { prev ->
            val next = mutate(prev)
            next.copy(dirty = currentDraft(next) != savedDraft)
        }
        drafts.value = currentDraft(_ui.value)
    }

    private fun currentDraft(s: UiState = _ui.value): Draft = Draft(
        title = s.title.trim(),
        content = s.content,
        tags = parseTags(s.tagsText),
    )

    /** Explicit save (button / "save & exit") — also runs from the autosave
     *  debounce. No-op when the draft already matches the synced snapshot. */
    fun save() {
        val draft = currentDraft()
        if (draft == savedDraft || _ui.value.saving || _ui.value.deleted) return
        viewModelScope.launch {
            _ui.update { it.copy(saving = true, saveFailed = false) }
            val base = savedDraft
            val update = NoteUpdate(
                // Server requires a non-empty title — a cleared field stays
                // unsent and snaps back to the server title after save.
                title = draft.title.takeIf { it.isNotEmpty() && it != base?.title },
                content = draft.content.takeIf { it != base?.content },
                tags = draft.tags.takeIf { it != base?.tags },
            )
            try {
                val saved = repo.updateNote(noteId, update)
                savedDraft = currentDraft().copy(title = saved.title)
                _ui.update {
                    it.copy(
                        saving = false,
                        note = saved,
                        // A blank draft title snaps back to the persisted one —
                        // the server cannot store an empty title anyway.
                        title = it.title.ifBlank { saved.title },
                        dirty = currentDraft(it.copy(title = it.title.ifBlank { saved.title })) != savedDraft,
                        saveFailed = false,
                    )
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _ui.update { it.copy(saving = false, saveFailed = true) }
            }
            // Edits typed while the PUT was in flight: their debounced
            // emission was already consumed and bounced off the `saving`
            // guard — re-drive autosave for them. On failure we stop (the
            // pill shows "save failed"); the next keystroke re-arms it.
            if (_ui.value.dirty && !_ui.value.saveFailed) save()
        }
    }

    fun delete() {
        if (_ui.value.deleting || _ui.value.deleted) return
        viewModelScope.launch {
            _ui.update { it.copy(deleting = true, deleteFailed = false) }
            try {
                repo.deleteNote(noteId)
                _ui.update { it.copy(deleting = false, deleted = true) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _ui.update { it.copy(deleting = false, deleteFailed = true) }
            }
        }
    }

    private fun parseTags(text: String): List<String> =
        text.split(',').map { it.trim().removePrefix("#") }
            .filter { it.isNotEmpty() }
            .distinct()

    private fun errorMessage(t: Throwable): String = when (t) {
        is IOException -> "Can't reach the server — check your connection."
        else -> "Server error${t.message?.let { ": $it" } ?: ""}"
    }

    private companion object {
        const val AUTOSAVE_MS = 2000L
    }
}
