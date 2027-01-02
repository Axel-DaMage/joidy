package com.joidy.app.feature.capture

import android.content.Context
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.joidy.app.net.ApiFactory
import com.joidy.app.net.GoalCreate
import com.joidy.app.net.JoidyApi
import com.joidy.app.net.MoodCreate
import com.joidy.app.net.NoteCreate
import com.joidy.app.net.WsClient
import java.io.IOException
import java.util.UUID
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.filter
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.decodeFromJsonElement
import retrofit2.HttpException

// Same DataStore-over-Room rationale as ProfileStore: the outbox is a small,
// append-mostly queue with no relational queries — a single atomically
// re-written JSON list is simpler than a Room schema + migration surface.
private val Context.captureOutboxStore by preferencesDataStore(name = "capture_outbox")

/**
 * Offline write outbox for quick-capture submissions (#2777).
 *
 * `POST /notes`, `POST /goals` and `POST /mood` have no server-side
 * idempotency key (only /focus sessions support `client_session_id`), so a
 * send whose *response* was lost can duplicate on retry — acknowledged
 * trade-off; FIFO order plus the user-visible FAILED state is the mitigation
 * until the API grows a client id.
 *
 * Drain triggers: WS `Connected` transitions (also fires on app start once
 * the shell connects), a post-enqueue attempt, and explicit user retries.
 * Entries are sent FIFO; a network failure stops the pass, a 4xx marks the
 * entry FAILED (poison — surfaced to the user, never retried automatically),
 * and a 5xx/unknown error keeps it PENDING up to [MAX_ATTEMPTS].
 */
class CaptureOutbox(
    context: Context,
    private val apiFactory: ApiFactory,
    private val wsClient: WsClient,
) {
    enum class Kind { NOTE, GOAL, MOOD }
    enum class Status { PENDING, FAILED }

    @Serializable
    data class Entry(
        val id: String,
        val kind: Kind,
        /** Serialized request body (NoteCreate / GoalCreate / MoodCreate). */
        val payload: JsonObject,
        /** Human label for the outbox list (note title, goal title, "Mood 3/5"). */
        val label: String,
        val createdAtEpochMs: Long,
        val attempts: Int = 0,
        val status: Status = Status.PENDING,
        val lastError: String? = null,
    )

    private val appContext = context.applicationContext
    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true }
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val drainMutex = Mutex()

    val entries: StateFlow<List<Entry>> =
        appContext.captureOutboxStore.data
            .map { prefs -> prefs[KEY_ENTRIES]?.let(::decode).orEmpty() }
            .stateIn(scope, SharingStarted.Eagerly, emptyList())

    private val _draining = MutableStateFlow(false)
    val draining: StateFlow<Boolean> = _draining

    init {
        // App-start drain: anything queued from a previous run gets a shot as
        // soon as a profile exists; the WS transition below covers reconnects.
        scope.launch { drain() }
        scope.launch {
            // StateFlow only emits on value change, so each Connected event is
            // a fresh (re)connect transition.
            wsClient.connection
                .filter { it == WsClient.Connection.Connected }
                .collect { drain() }
        }
    }

    suspend fun enqueue(kind: Kind, payload: JsonObject, label: String) {
        update { list ->
            list + Entry(
                id = UUID.randomUUID().toString(),
                kind = kind,
                payload = payload,
                label = label,
                createdAtEpochMs = System.currentTimeMillis(),
            )
        }
        // Cheap immediate retry — the failure that triggered the enqueue may
        // have been per-call, and drain() stops fast on a still-dead network.
        drain()
    }

    /** FIFO pass over PENDING entries. Mutex-guarded — concurrent triggers
     *  (WS reconnect + enqueue + manual retry) must not double-send. */
    suspend fun drain() {
        drainMutex.withLock {
            val pending = entries.value.filter { it.status == Status.PENDING }
            if (pending.isEmpty()) return
            val api = try {
                apiFactory.api()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                return // no active profile yet — entries stay queued
            }
            _draining.value = true
            try {
                for (entry in pending.sortedBy { it.createdAtEpochMs }) {
                    when (val result = send(api, entry)) {
                        SendResult.Ok -> update { list -> list.filterNot { it.id == entry.id } }
                        is SendResult.Failed -> markFailed(entry, result.error)
                        SendResult.StopDrain -> return
                    }
                }
            } finally {
                _draining.value = false
            }
        }
    }

    suspend fun retry(id: String) {
        update { list ->
            list.map { if (it.id == id) it.copy(status = Status.PENDING, attempts = 0, lastError = null) else it }
        }
        drain()
    }

    suspend fun remove(id: String) {
        update { list -> list.filterNot { it.id == id } }
    }

    private sealed interface SendResult {
        data object Ok : SendResult
        /** Stop the whole pass — the network is dead or the session is gone;
         *  every later entry would fail the same way. */
        data object StopDrain : SendResult
        /** This entry is poison (4xx) or exhausted — mark FAILED, keep going. */
        data class Failed(val error: String) : SendResult
    }

    private suspend fun send(api: JoidyApi, entry: Entry): SendResult {
        if (entry.attempts >= MAX_ATTEMPTS) {
            return SendResult.Failed("Gave up after ${entry.attempts} tries")
        }
        update { list ->
            list.map { if (it.id == entry.id) it.copy(attempts = it.attempts + 1) else it }
        }
        return try {
            when (entry.kind) {
                Kind.NOTE -> api.createNote(json.decodeFromJsonElement<NoteCreate>(entry.payload))
                Kind.GOAL -> api.createGoal(json.decodeFromJsonElement<GoalCreate>(entry.payload))
                Kind.MOOD -> api.setMood(json.decodeFromJsonElement<MoodCreate>(entry.payload))
            }
            SendResult.Ok
        } catch (e: HttpException) {
            when {
                // Session dead (the authenticator already tried refresh+retry)
                // or the payload is rejected — poison either way. 401/403
                // stops the pass: every later entry shares the same token.
                e.code() == 401 || e.code() == 403 -> {
                    markFailed(entry, "Sign-in expired (HTTP ${e.code()})")
                    SendResult.StopDrain
                }
                e.code() in 400..499 -> SendResult.Failed("Rejected by server (HTTP ${e.code()})")
                else -> SendResult.StopDrain // 5xx — server is down; retry later
            }
        } catch (e: IOException) {
            SendResult.StopDrain
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            SendResult.Failed("Couldn't decode queued capture")
        }
    }

    private suspend fun markFailed(entry: Entry, error: String) {
        update { list ->
            list.map {
                if (it.id == entry.id) it.copy(status = Status.FAILED, lastError = error) else it
            }
        }
    }

    private suspend fun update(transform: (List<Entry>) -> List<Entry>) {
        appContext.captureOutboxStore.edit { prefs ->
            val current = prefs[KEY_ENTRIES]?.let(::decode).orEmpty()
            prefs[KEY_ENTRIES] = json.encodeToString(transform(current))
        }
    }

    private fun decode(raw: String): List<Entry> =
        runCatching { json.decodeFromString<List<Entry>>(raw) }.getOrElse { emptyList() }

    private companion object {
        val KEY_ENTRIES = stringPreferencesKey("entries")
        /** Sends before a PENDING entry is marked FAILED — bounds retry loops
         *  against a persistently failing server. */
        const val MAX_ATTEMPTS = 8
    }
}
