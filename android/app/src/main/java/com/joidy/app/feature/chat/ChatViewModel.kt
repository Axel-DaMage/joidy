package com.joidy.app.feature.chat

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.joidy.app.data.ServerProfile
import com.joidy.app.net.ApiFactory
import com.joidy.app.net.ChatHistoryResponse
import com.joidy.app.net.ChatMessage
import com.joidy.app.net.ChatRequest
import com.joidy.app.net.ChatStreamClient
import com.joidy.app.net.SseEvent
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.serialization.json.decodeFromJsonElement
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

/**
 * Conversational chat over POST /ai/chat/stream (SSE) with server-side
 * `chat_sessions` persistence (#2736) — mirrors the web chat store
 * (frontend/src/lib/stores/chat.ts): last ≤20 turns are re-sent per request,
 * the server appends only the last user turn, and the reply streams as
 * `token` frames between `session`/`meta` and `done`/`error`.
 *
 * Degradation: any failure (transport error, upstream `error` frame, or the
 * JSON `disabled` response the stream endpoint returns instead of SSE) raises
 * [aiUnavailable] and records [failedText] so the UI can offer a retry — the
 * capture tab is a separate surface and keeps working.
 */
class ChatViewModel(
    private val profile: ServerProfile,
    private val apiFactory: ApiFactory,
) : ViewModel() {

    data class UiMessage(
        val role: String, // "user" | "assistant"
        val content: String,
        val isError: Boolean = false,
        val streaming: Boolean = false,
        val sources: List<String> = emptyList(),
    )

    private val streamClient = ChatStreamClient(apiFactory)

    private val _messages = MutableStateFlow<List<UiMessage>>(emptyList())
    val messages: StateFlow<List<UiMessage>> = _messages

    private val _sending = MutableStateFlow(false)
    val sending: StateFlow<Boolean> = _sending

    /** Follow-up suggestion chips — server-localized when `done` carries
     *  them, seeded with common intents otherwise. */
    private val _suggestions = MutableStateFlow(DEFAULT_SUGGESTIONS)
    val suggestions: StateFlow<List<String>> = _suggestions

    /** Last user text whose send failed — drives the retry affordance. */
    private val _failedText = MutableStateFlow<String?>(null)
    val failedText: StateFlow<String?> = _failedText

    private val _aiUnavailable = MutableStateFlow(false)
    val aiUnavailable: StateFlow<Boolean> = _aiUnavailable

    private var sessionId: Int? = null
    private var historyLoaded = false

    /** Restore the most recent server-side session once per screen entry —
     *  same contract as the web chat (GET /ai/chat/history). */
    fun loadHistory() {
        if (historyLoaded) return
        historyLoaded = true
        viewModelScope.launch {
            runCatching {
                val raw = apiFactory.api().chatHistory()
                apiFactory.json.decodeFromJsonElement<ChatHistoryResponse>(raw)
            }.onSuccess { history ->
                sessionId = history.sessionId
                _messages.value = history.messages.map {
                    UiMessage(role = it.role, content = it.content, isError = it.error)
                }
            }
        }
    }

    /** Send [raw]; [reuseLast] resends the failed tail without a new bubble
     *  (the web `retryLast` semantics). */
    fun send(raw: String, reuseLast: Boolean = false) {
        val content = raw.trim()
        if (content.isEmpty() || _sending.value) return
        if (!reuseLast) {
            append(UiMessage(role = "user", content = content))
        } else {
            dropTrailingAssistant()
        }
        _sending.value = true
        _failedText.value = null
        _suggestions.value = emptyList()

        val wire = _messages.value
            .takeLast(HISTORY_LIMIT)
            .map { ChatMessage(role = it.role, content = it.content) }

        viewModelScope.launch {
            val streamed = StringBuilder()
            var assistantStarted = false
            var sawFrame = false
            var failed = false
            var streamError: String? = null
            var sources: List<String> = emptyList()

            try {
                streamClient.stream(profile, ChatRequest(wire, sessionId)).collect { frame ->
                    sawFrame = true
                    when (frame.event) {
                        "session" -> {
                            sessionId = frame.obj()?.get("session_id")?.jsonPrimitive?.intOrNull
                                ?: sessionId
                        }
                        "meta" -> sources = frame.stringList("sources")
                        "token" -> {
                            val token = frame.obj()?.get("text")?.jsonPrimitive?.content ?: ""
                            if (token.isNotEmpty()) {
                                streamed.append(token)
                                upsertStreamingAssistant(streamed.toString())
                                assistantStarted = true
                            }
                        }
                        "done" -> {
                            finishStreaming(sources)
                            _suggestions.value = frame.stringList("suggestions")
                        }
                        "error" -> {
                            failed = true
                            streamError = frame.obj()?.get("message")?.jsonPrimitive?.content
                        }
                    }
                }
                if (!sawFrame) {
                    // The stream endpoint answers with a plain JSON dict when
                    // AI is disabled (api/routers/ai.py::_ai_disabled_response)
                    // — no SSE frames at all. Re-issue through POST /ai/chat
                    // to surface the server's localized message; the repeated
                    // last user turn is deduped server-side (_append_message).
                    failed = !fallbackChat(wire)
                } else if (!assistantStarted && !failed) {
                    // Stream ended without a single token — a failed attempt
                    // (web parity: chatError + retry).
                    failed = true
                }
            } catch (e: Exception) {
                failed = true
            }

            if (failed) {
                if (assistantStarted) dropTrailingAssistant()
                appendError(streamError)
                _failedText.value = content
                _aiUnavailable.value = true
            } else {
                _aiUnavailable.value = false
            }
            _sending.value = false
        }
    }

    /** Resend the last failed user message. */
    fun retry() {
        _failedText.value?.let { send(it, reuseLast = true) }
    }

    /** Clear the conversation locally + server-side (same as web clearChat). */
    fun clear() {
        viewModelScope.launch {
            runCatching { apiFactory.api().clearChatHistory() }
            _messages.value = emptyList()
            sessionId = null
            _failedText.value = null
            _aiUnavailable.value = false
            _suggestions.value = DEFAULT_SUGGESTIONS
        }
    }

    /** Non-streaming POST /ai/chat fallback — returns false when the reply
     *  still reports a non-success status (AI disabled/unavailable). */
    private suspend fun fallbackChat(wire: List<ChatMessage>): Boolean {
        val resp = runCatching {
            apiFactory.api().chat(ChatRequest(wire, sessionId))
        }.getOrNull() ?: return false
        sessionId = resp.sessionId ?: sessionId
        val ok = resp.status == "success" && !resp.response.isNullOrBlank()
        append(
            UiMessage(
                role = "assistant",
                content = resp.response ?: "The assistant is unavailable right now.",
                isError = !ok,
            ),
        )
        if (resp.suggestions.isNotEmpty()) _suggestions.value = resp.suggestions
        return ok
    }

    private fun SseEvent.obj() =
        runCatching {
            apiFactory.json.parseToJsonElement(data).jsonObject
        }.getOrNull()

    /** `data` field as a JSON string list — empty on any shape mismatch. */
    private fun SseEvent.stringList(key: String): List<String> =
        runCatching {
            obj()?.get(key)?.jsonArray
                ?.mapNotNull { runCatching { it.jsonPrimitive.content }.getOrNull() }
                ?: emptyList()
        }.getOrDefault(emptyList())

    private fun append(message: UiMessage) {
        _messages.value = _messages.value + message
    }

    private fun updateLastAssistant(transform: (UiMessage) -> UiMessage) {
        val msgs = _messages.value
        val last = msgs.lastOrNull() ?: return
        if (last.role != "assistant") return
        _messages.value = msgs.dropLast(1) + transform(last)
    }

    private fun upsertStreamingAssistant(content: String) {
        val last = _messages.value.lastOrNull()
        if (last?.role == "assistant" && last.streaming) {
            updateLastAssistant { it.copy(content = content) }
        } else {
            append(UiMessage(role = "assistant", content = content, streaming = true))
        }
    }

    private fun finishStreaming(sources: List<String>) {
        updateLastAssistant { it.copy(streaming = false, sources = sources) }
    }

    private fun appendError(message: String?) {
        val last = _messages.value.lastOrNull()
        // A just-appended partial bubble was already dropped by the caller;
        // mark any other trailing assistant turn as failed, else append one.
        if (last?.role == "assistant" && !last.streaming) {
            updateLastAssistant {
                it.copy(
                    content = message ?: it.content.ifEmpty { "The assistant is unavailable right now." },
                    isError = true,
                )
            }
        } else if (last?.role != "assistant") {
            append(
                UiMessage(
                    role = "assistant",
                    content = message ?: "The assistant is unavailable right now.",
                    isError = true,
                ),
            )
        }
    }

    private fun dropTrailingAssistant() {
        val msgs = _messages.value
        if (msgs.lastOrNull()?.role == "assistant") {
            _messages.value = msgs.dropLast(1)
        }
    }

    private companion object {
        const val HISTORY_LIMIT = 20
        val DEFAULT_SUGGESTIONS = listOf(
            "What are my goals today?",
            "Log mood 4",
            "Summarize my recent notes",
        )
    }
}
