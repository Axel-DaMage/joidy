package com.joidy.app.net

import com.joidy.app.data.ServerProfile
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.flowOn
import kotlinx.serialization.encodeToString
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okio.BufferedSource

/**
 * SSE client for POST /ai/chat/stream. Retrofit does not speak SSE, so the
 * stream is a plain OkHttp call on the authenticated client and frames are
 * parsed line-by-line (`event:`/`data:` pairs, blank line = dispatch).
 * Frame names per api/routers/ai.py: `session`, `meta`, `token`, `done`,
 * `error`.
 */
class ChatStreamClient(
    private val apiFactory: ApiFactory,
) {
    fun stream(profile: ServerProfile, request: ChatRequest): Flow<SseEvent> = flow {
        val body = apiFactory.json.encodeToString(request)
            .toRequestBody("application/json".toMediaType())
        val httpRequest = Request.Builder()
            .url(profile.baseUrl + "/ai/chat/stream")
            .post(body)
            .header("Accept", "text/event-stream")
            .build()

        apiFactory.authedClient(profile).newCall(httpRequest).execute().use { response ->
            if (!response.isSuccessful) {
                throw java.io.IOException("chat/stream failed: HTTP ${response.code}")
            }
            val source: BufferedSource = response.body?.source()
                ?: throw java.io.IOException("chat/stream: empty response body")
            var event = "message"
            val data = StringBuilder()
            while (!source.exhausted()) {
                val line = source.readUtf8Line() ?: break
                when {
                    line.isEmpty() -> {
                        if (data.isNotEmpty()) {
                            emit(SseEvent(event, data.toString().trimEnd('\n')))
                            data.clear()
                        }
                        event = "message"
                    }
                    line.startsWith("event:") -> event = line.removePrefix("event:").trim()
                    line.startsWith("data:") -> data.append(line.removePrefix("data:").trimStart()).append('\n')
                    line.startsWith(":") -> Unit // SSE comment / heartbeat
                }
            }
            if (data.isNotEmpty()) emit(SseEvent(event, data.toString().trimEnd('\n')))
        }
    }.flowOn(Dispatchers.IO)
}
