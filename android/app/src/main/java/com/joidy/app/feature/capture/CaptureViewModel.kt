package com.joidy.app.feature.capture

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.joidy.app.net.ApiFactory
import com.joidy.app.net.GoalCreate
import com.joidy.app.net.MoodCreate
import com.joidy.app.net.NoteCreate
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch

/** The three one-tap capture actions — also the deep-link targets for the
 *  launcher shortcuts ([CaptureShortcuts]). */
enum class CaptureKind { NOTE, GOAL, MOOD }

/**
 * Quick-capture write path (#2736).
 *
 * Offline: api/routers/sync.py only exposes conflict-resolution reads — there
 * is no server-side write outbox to enqueue against, so a failed submit is
 * reported as a retry event instead of inventing a parallel queue.
 */
class CaptureViewModel(
    private val apiFactory: ApiFactory,
) : ViewModel() {

    private val _submitting = MutableStateFlow(false)
    val submitting: StateFlow<Boolean> = _submitting

    /** One-shot snackbar events: `success` carries the confirmation message,
     *  `failure` the retry prompt. */
    private val _events = MutableSharedFlow<CaptureEvent>()
    val events: SharedFlow<CaptureEvent> = _events

    sealed interface CaptureEvent {
        data class Saved(val message: String) : CaptureEvent
        data object Failed : CaptureEvent
    }

    fun submitNote(text: String) {
        val body = text.trim()
        if (body.isEmpty() || _submitting.value) return
        // First line becomes the title (server requires a non-empty title);
        // the "inbox" tag lands it in the managed vault inbox (#1811).
        val title = body.lineSequence().first().take(TITLE_MAX).trim()
            .ifEmpty { "Quick note" }
        submit {
            apiFactory.api().createNote(
                NoteCreate(title = title, content = body, tags = listOf("inbox")),
            )
            CaptureEvent.Saved("Note saved")
        }
    }

    fun submitGoal(title: String) {
        val name = title.trim()
        if (name.isEmpty() || _submitting.value) return
        submit {
            apiFactory.api().createGoal(GoalCreate(title = name))
            CaptureEvent.Saved("Goal saved")
        }
    }

    fun submitMood(score: Int, note: String?) {
        if (_submitting.value) return
        val trimmed = note?.trim()?.ifEmpty { null }
        submit {
            apiFactory.api().setMood(MoodCreate(score = score, note = trimmed))
            CaptureEvent.Saved("Mood logged")
        }
    }

    private fun submit(block: suspend () -> CaptureEvent) {
        viewModelScope.launch {
            _submitting.value = true
            val event = runCatching { block() }
                .getOrElse { CaptureEvent.Failed }
            _submitting.value = false
            _events.emit(event)
        }
    }

    private companion object {
        const val TITLE_MAX = 200
    }
}
