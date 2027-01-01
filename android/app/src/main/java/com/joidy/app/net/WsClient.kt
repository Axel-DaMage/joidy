package com.joidy.app.net

import com.joidy.app.data.ProfileStore
import com.joidy.app.data.TokenStore
import kotlin.coroutines.cancellation.CancellationException
import kotlin.random.Random
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener

/**
 * OkHttp WebSocket client for `WS /ws`.
 *
 * Auth: the server verifies the JWT offered via `Sec-WebSocket-Protocol` —
 * `bearer` marker + token, per `WS_AUTH_SUBPROTOCOL` in
 * api/routers/websocket.py (`_ws_user_id_from_subprotocols`). Query-string
 * tokens are not accepted server-side.
 *
 * Resilience: exponential backoff with jitter on transport failure (1s → 30s
 * cap); an auth close (4001) triggers a token refresh before reconnecting;
 * inbound `{"type":"ping"}` frames every 25s keep the server's idle timeout
 * (90s, `_IDLE_TIMEOUT`) fed with client traffic.
 */
class WsClient(
    private val profileStore: ProfileStore,
    private val tokenStore: TokenStore,
    private val sessionManager: SessionManager,
    private val apiFactory: ApiFactory,
) {
    enum class Connection { Disconnected, Connecting, Connected }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val client = OkHttpClient.Builder().build()

    private val _connection = MutableStateFlow(Connection.Disconnected)
    val connection: StateFlow<Connection> = _connection

    /** Raw JSON event frames from /ws (`note_created`, `xp_gained`, …). */
    private val _events = MutableSharedFlow<JsonObject>(extraBufferCapacity = 64)
    val events: SharedFlow<JsonObject> = _events

    private var loopJob: Job? = null
    private var socket: WebSocket? = null
    private var pingJob: Job? = null

    @Synchronized
    fun start() {
        if (loopJob?.isActive == true) return
        loopJob = scope.launch { connectLoop() }
    }

    @Synchronized
    fun stop() {
        loopJob?.cancel()
        loopJob = null
        pingJob?.cancel()
        pingJob = null
        socket?.close(1000, null)
        socket = null
        _connection.value = Connection.Disconnected
    }

    private suspend fun connectLoop() {
        var attempts = 0
        while (scope.isActive) {
            val profile = profileStore.activeProfileNow() ?: break
            val token = tokenStore.tokens(profile.id)?.accessToken
            if (token == null) {
                _connection.value = Connection.Disconnected
                break
            }

            _connection.value = Connection.Connecting
            val closeCode = CompletableDeferred<Int>()
            val request = Request.Builder()
                .url(wsUrl(profile.baseUrl))
                .header("Sec-WebSocket-Protocol", "bearer, $token")
                .build()
            socket = client.newWebSocket(request, Listener(closeCode))
            val code = try {
                closeCode.await()
            } catch (e: CancellationException) {
                socket?.close(1000, null)
                throw e
            }
            pingJob?.cancel()
            _connection.value = Connection.Disconnected
            socket = null
            if (!scope.isActive) break

            if (code == CLOSE_AUTH_FAILURE) {
                // Server rejected the offered token — rotate before retrying;
                // a failed refresh means the session is dead, not flaky.
                if (!sessionManager.refreshTokens(profile, apiFactory)) {
                    sessionManager.onSessionExpired()
                    break
                }
                attempts = 0
                continue
            }

            attempts += 1
            val backoffMs = minOf(
                MAX_BACKOFF_MS,
                BASE_BACKOFF_MS shl (attempts - 1).coerceAtMost(5),
            ) + Random.nextLong(0, JITTER_MS)
            delay(backoffMs)
        }
        _connection.value = Connection.Disconnected
    }

    private inner class Listener(
        private val closeCode: CompletableDeferred<Int>,
    ) : WebSocketListener() {

        override fun onOpen(webSocket: WebSocket, response: Response) {
            _connection.value = Connection.Connected
            startPing(webSocket)
        }

        override fun onMessage(webSocket: WebSocket, text: String) {
            val obj = runCatching { Json.parseToJsonElement(text) }.getOrNull()
                as? JsonObject ?: return
            _events.tryEmit(obj)
        }

        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
            webSocket.close(code, null)
        }

        override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
            closeCode.complete(code)
        }

        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
            // HTTP 401/403 during the upgrade surfaces here with a response —
            // map it to the same auth-close path as a clean 4001 close.
            closeCode.complete(response?.code?.let { if (it == 401 || it == 403) CLOSE_AUTH_FAILURE else it } ?: -1)
        }

        private fun startPing(webSocket: WebSocket) {
            pingJob?.cancel()
            pingJob = scope.launch {
                while (isActive) {
                    delay(PING_INTERVAL_MS)
                    webSocket.send("{\"type\":\"ping\"}")
                }
            }
        }
    }

    private fun wsUrl(baseUrl: String): String =
        baseUrl.replaceFirst(Regex("^http"), "ws") + "/ws"

    private companion object {
        /** Server-side auth close code (api/routers/websocket.py). */
        const val CLOSE_AUTH_FAILURE = 4001
        const val BASE_BACKOFF_MS = 1_000L
        const val MAX_BACKOFF_MS = 30_000L
        const val JITTER_MS = 1_000L
        const val PING_INTERVAL_MS = 25_000L
    }
}
