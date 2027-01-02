package com.joidy.app.feature.capture

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.joidy.app.net.ApiFactory
import com.joidy.app.net.GoalCreate
import com.joidy.app.net.JoidyApi
import com.joidy.app.net.MoodCreate
import com.joidy.app.net.NoteCreate
import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.encodeToJsonElement

/** The three one-tap capture actions — also the deep-link targets for the
 *  launcher shortcuts ([CaptureShortcuts]). */
enum class CaptureKind { NOTE, GOAL, MOOD }

/**
 * Quick-capture write path (#2736) with an offline outbox (#2777).
 *
 * Submit tries the server immediately; a network failure (IOException — DNS,
 * timeout, unreachable) enqueues into [CaptureOutbox] instead of dropping the
 * capture, and the outbox drains on the next WS Connected transition. A
 * non-network failure (4xx/5xx after the OkHttp authenticator's refresh) is
 * reported as a retry event — queueing a rejected payload would just poison
 * the drain pass.
 */
class CaptureViewModel(
    private val apiFactory: ApiFactory,
    private val outbox: CaptureOutbox,
) : ViewModel() {

    private val _submitting = MutableStateFlow(false)
    val submitting: StateFlow<Boolean> = _submitting

    /** Queued + failed entries — rendered under the inputs so an offline
     *  capture is never invisible. */
    val outboxEntries: StateFlow<List<CaptureOutbox.Entry>> = outbox.entries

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
        val create = NoteCreate(title = title, content = body, tags = listOf("inbox"))
        submit(
            kind = CaptureOutbox.Kind.NOTE,
            payload = { apiFactory.json.encodeToJsonElement(create) as JsonObject },
            label = title,
            success = "Note saved",
        ) { api -> api.createNote(create) }
    }

    fun submitGoal(title: String) {
        val name = title.trim()
        if (name.isEmpty() || _submitting.value) return
        val create = GoalCreate(title = name)
        submit(
            kind = CaptureOutbox.Kind.GOAL,
            payload = { apiFactory.json.encodeToJsonElement(create) as JsonObject },
            label = name,
            success = "Goal saved",
        ) { api -> api.createGoal(create) }
    }

    fun submitMood(score: Int, note: String?) {
        if (_submitting.value) return
        val create = MoodCreate(score = score, note = note?.trim()?.ifEmpty { null })
        submit(
            kind = CaptureOutbox.Kind.MOOD,
            payload = { apiFactory.json.encodeToJsonElement(create) as JsonObject },
            label = "Mood $score/5",
            success = "Mood logged",
        ) { api -> api.setMood(create) }
    }

    fun retryEntry(id: String) {
        viewModelScope.launch { outbox.retry(id) }
    }

    fun removeEntry(id: String) {
        viewModelScope.launch { outbox.remove(id) }
    }

    private fun submit(
        kind: CaptureOutbox.Kind,
        payload: () -> JsonObject,
        label: String,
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
                // Network dead — capture goes to the outbox, never dropped.
                outbox.enqueue(kind, payload(), label)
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
