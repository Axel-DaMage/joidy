package com.joidy.app.feature.capture

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.joidy.app.net.ApiFactory
import com.joidy.app.net.GoalCreate
import com.joidy.app.net.JoidyApi
import com.joidy.app.net.MoodCreate
import com.joidy.app.net.NoteCreate
import com.joidy.app.sync.SyncEngine
import com.joidy.app.sync.SyncMutationEntity
import java.io.IOException
import java.util.UUID
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch

/** The three one-tap capture actions — also the deep-link targets for the
 *  launcher shortcuts ([CaptureShortcuts]). */
enum class CaptureKind { NOTE, GOAL, MOOD }

/**
 * Quick-capture write path (#2736) routed through the sync engine's mutation
 * queue (#2794 — generalizes the #2777 CaptureOutbox).
 *
 * Submit tries the server immediately with a `client_request_id` minted
 * up-front; a network failure (IOException — DNS, timeout, unreachable)
 * enqueues into the Room-backed queue instead of dropping the capture, and
 * the queue drains on the next WS Connected transition. Because the queued
 * retry replays the same idempotency key, a send whose *response* was lost
 * can never duplicate server-side. A non-network failure (4xx/5xx after the
 * OkHttp authenticator's refresh) is reported as a retry event — queueing a
 * rejected payload would just poison the drain pass.
 */
class CaptureViewModel(
    private val apiFactory: ApiFactory,
    private val sync: SyncEngine,
) : ViewModel() {

    private val _submitting = MutableStateFlow(false)
    val submitting: StateFlow<Boolean> = _submitting

    /** Queued + failed + conflicted writes — rendered under the inputs so an
     *  offline capture is never invisible. */
    val queueEntries: StateFlow<List<SyncMutationEntity>> =
        sync.queue.stateIn(viewModelScope, SharingStarted.Eagerly, emptyList())

    /** One-shot snackbar events: `success` carries the confirmation message,
     *  `queued` the offline notice, `failure` the retry prompt. */
    private val _events = MutableSharedFlow<CaptureEvent>()
    val events: SharedFlow<CaptureEvent> = _events

    sealed interface CaptureEvent {
        data class Saved(val message: String) : CaptureEvent
        data object Queued : CaptureEvent
        data object Failed : CaptureEvent
    }

    fun submitNote(text: String) {
        val body = text.trim()
        if (body.isEmpty() || _submitting.value) return
        // First line becomes the title (server requires a non-empty title);
        // the "inbox" tag lands it in the managed vault inbox (#1811).
        val title = body.lineSequence().first().take(TITLE_MAX).trim()
            .ifEmpty { "Quick note" }
        val create = NoteCreate(
            title = title,
            content = body,
            tags = listOf("inbox"),
            clientRequestId = UUID.randomUUID().toString(),
        )
        submit(
            enqueue = { sync.enqueueNoteCreate(create, title) },
            success = "Note saved",
        ) { api ->
            sync.ingestNote(api.createNote(create))
        }
    }

    fun submitGoal(title: String) {
        val name = title.trim()
        if (name.isEmpty() || _submitting.value) return
        val create = GoalCreate(
            title = name,
            clientRequestId = UUID.randomUUID().toString(),
        )
        submit(
            enqueue = { sync.enqueueGoalCreate(create, name) },
            success = "Goal saved",
        ) { api ->
            sync.ingestGoal(api.createGoal(create))
        }
    }

    fun submitMood(score: Int, note: String?) {
        if (_submitting.value) return
        val create = MoodCreate(
            score = score,
            note = note?.trim()?.ifEmpty { null },
            clientRequestId = UUID.randomUUID().toString(),
        )
        submit(
            enqueue = { sync.enqueueMoodCreate(create, "Mood $score/5") },
            success = "Mood logged",
        ) { api ->
            sync.ingestMood(api.setMood(create))
        }
    }

    fun retryEntry(id: Long) {
        viewModelScope.launch { sync.retryMutation(id) }
    }

    fun removeEntry(id: Long) {
        viewModelScope.launch { sync.discardMutation(id) }
    }

    private fun submit(
        enqueue: suspend () -> Unit,
        success: String,
        send: suspend (JoidyApi) -> Unit,
    ) {
        viewModelScope.launch {
            _submitting.value = true
            val event = try {
                send(apiFactory.api())
                CaptureEvent.Saved(success)
            } catch (e: CancellationException) {
                throw e
            } catch (e: IOException) {
                // Network dead — capture goes to the sync queue, never dropped.
                enqueue()
                CaptureEvent.Queued
            } catch (e: Exception) {
                CaptureEvent.Failed
            }
            _submitting.value = false
            _events.emit(event)
        }
    }

    private companion object {
        const val TITLE_MAX = 200
    }
}
