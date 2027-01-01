package com.joidy.app.feature.focus

import android.app.NotificationManager
import android.content.Context
import com.joidy.app.JoidyApp
import com.joidy.app.net.FocusEventIn
import com.joidy.app.net.SessionFinish
import com.joidy.app.net.SessionStart
import java.io.IOException
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import java.util.UUID
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import retrofit2.HttpException

/** Everything the focus tab and [FocusService] render/collect. */
data class FocusState(
    val active: ActiveFocusSession? = null,
    val allowlist: Set<String> = emptySet(),
    val distractionCount: Int = 0,
    val lastDistractingPackage: String? = null,
    val busy: Boolean = false,
    val error: String? = null,
    /** HUD "Abandon" action fired — the UI owes the user a confirm dialog. */
    val abandonConfirmRequested: Boolean = false,
    /** Outcome of the most recent finish, for a one-shot summary line. */
    val lastFinishedStatus: String? = null,
    val lastFinishedXp: Int = 0,
)

/**
 * Process-wide session state machine (#2735). Singleton: [FocusService] and
 * [FocusViewModel] share one instance so notification actions and Compose
 * state stay consistent. Server remains the source of truth for sessions —
 * this class only mirrors/executes against it.
 */
class FocusController private constructor(private val app: Context) {

    private val store = FocusStore(app)
    private val container get() = (app as JoidyApp).container

    private val _state = MutableStateFlow(FocusState())
    val state: StateFlow<FocusState> = _state

    /** Push the persisted store state into the flow — used by the service on
     *  begin and by the VM on resume. */
    suspend fun refresh() {
        _state.update {
            it.copy(
                active = store.sessionNow(),
                allowlist = store.allowlistNow(),
            )
        }
    }

    // ── Session lifecycle ────────────────────────────────────────────────────

    suspend fun start(plannedMinutes: Int) {
        if (_state.value.busy || _state.value.active != null) return
        _state.update { it.copy(busy = true, error = null) }
        try {
            val clientId = UUID.randomUUID().toString()
            // client_session_id makes start idempotent server-side: a retried
            // POST returns the same row, never a duplicate session.
            val session = container.apiFactory.api()
                .startSession(SessionStart(clientSessionId = clientId, plannedMinutes = plannedMinutes))
            val record = ActiveFocusSession(
                sessionId = session.id,
                clientSessionId = session.clientSessionId ?: clientId,
                startedAtEpochMs = parseIsoUtc(session.startedAt) ?: System.currentTimeMillis(),
                plannedMinutes = session.plannedMinutes,
                preSessionFilter = null,
                paused = false,
                pausedAccumulatedMs = 0L,
                pauseStartedAtEpochMs = 0L,
            )
            store.saveSession(record)
            _state.update {
                it.copy(
                    active = record,
                    allowlist = store.allowlistNow(),
                    distractionCount = session.distractionCount,
                    lastDistractingPackage = null,
                    busy = false,
                    lastFinishedStatus = null,
                    lastFinishedXp = 0,
                )
            }
            FocusService.sendBegin(app)
        } catch (e: HttpException) {
            _state.update { it.copy(busy = false, error = "Couldn't start the session (HTTP ${e.code()}).") }
        } catch (e: IOException) {
            _state.update { it.copy(busy = false, error = "Can't reach the server — session not started.") }
        }
    }

    /** status: "completed" or "abandoned" — the only values the API accepts. */
    suspend fun finish(status: String) {
        val session = _state.value.active ?: return
        if (_state.value.busy) return
        _state.update { it.copy(busy = true, error = null) }
        val elapsedSeconds = (session.elapsedMs(System.currentTimeMillis()) / 1000).toInt()
        try {
            val done = container.apiFactory.api()
                .finishSession(session.sessionId, SessionFinish(status = status, elapsedSeconds = elapsedSeconds))
            endLocalSession(restoreFilter = session.preSessionFilter)
            _state.update {
                it.copy(
                    busy = false,
                    abandonConfirmRequested = false,
                    lastFinishedStatus = status,
                    lastFinishedXp = done.xpAwarded,
                )
            }
        } catch (e: HttpException) {
            if (e.code() == 404 || e.code() == 409) {
                // Server no longer considers it active (finished elsewhere) —
                // accept that and clean up locally.
                endLocalSession(restoreFilter = session.preSessionFilter)
                _state.update { it.copy(busy = false, abandonConfirmRequested = false) }
            } else {
                _state.update { it.copy(busy = false, error = "Finish rejected (HTTP ${e.code()}).") }
            }
        } catch (e: IOException) {
            _state.update {
                it.copy(busy = false, error = "Can't reach the server — the session is still running.")
            }
        }
    }

    /**
     * App-start restore (issue AC): GET /focus/sessions → adopt the server's
     * active session (including one started on web/desktop), or drop local
     * state when the server says there is none. Offline → keep local state;
     * the service keeps enforcing what it already has.
     */
    suspend fun restoreOnAppStart() {
        val sessions = try {
            container.apiFactory.api().listSessions(limit = 20)
        } catch (e: Exception) {
            // Offline: trust the local mirror — if a session is stored, make
            // sure the service/HUD survived the app restart.
            refresh()
            if (store.sessionNow() != null) FocusService.sendBegin(app)
            return
        }
        val serverActive = sessions.firstOrNull { it.status == STATUS_ACTIVE }
        val stored = store.sessionNow()

        if (serverActive == null) {
            if (stored != null) endLocalSession(restoreFilter = stored.preSessionFilter)
            else refresh()
            return
        }

        if (stored != null && stored.sessionId == serverActive.id) {
            // Already tracking — just make sure the service/HUD survived.
            _state.update {
                it.copy(active = stored, distractionCount = serverActive.distractionCount)
            }
            FocusService.sendBegin(app)
            return
        }

        // A session we weren't tracking (started on another surface, or local
        // state lost). The pre-session filter is unrecoverable if DND is
        // already engaged — fall back to the Android default and document it.
        val nm = app.getSystemService(NotificationManager::class.java)
        val granted = nm?.isNotificationPolicyAccessGranted == true
        val preFilter = when {
            !granted -> null
            nm.currentInterruptionFilter != NotificationManager.INTERRUPTION_FILTER_NONE ->
                nm.currentInterruptionFilter
            else -> stored?.preSessionFilter ?: FocusStore.FALLBACK_FILTER
        }
        val record = ActiveFocusSession(
            sessionId = serverActive.id,
            clientSessionId = serverActive.clientSessionId ?: "",
            startedAtEpochMs = parseIsoUtc(serverActive.startedAt) ?: System.currentTimeMillis(),
            plannedMinutes = serverActive.plannedMinutes,
            preSessionFilter = preFilter,
            paused = false,
            pausedAccumulatedMs = 0L,
            pauseStartedAtEpochMs = 0L,
        )
        store.saveSession(record)
        _state.update {
            it.copy(
                active = record,
                allowlist = store.allowlistNow(),
                distractionCount = serverActive.distractionCount,
            )
        }
        FocusService.sendBegin(app)
    }

    // ── Pause / return / abandon ─────────────────────────────────────────────

    suspend fun setPaused(paused: Boolean) {
        val session = _state.value.active ?: return
        if (session.paused == paused) return
        store.markPaused(paused, System.currentTimeMillis())
        FocusService.sendAction(app, FocusService.ACTION_SYNC)
        refresh()
    }

    /** Explicit "I'm back" — from the HUD action or the UI button. Records a
     *  ledger-only `return` event so the server sees the recovery instantly
     *  instead of on the next poll. */
    suspend fun markReturned() {
        val session = _state.value.active ?: return
        FocusNotifications.cancelNag(app)
        _state.update { it.copy(lastDistractingPackage = null) }
        postEvent(
            session.sessionId,
            EVENT_RETURN,
            metadata = mapOf("source" to "user_ack"),
        )
        FocusService.sendAction(app, FocusService.ACTION_SYNC)
    }

    fun requestAbandonConfirm() {
        _state.update { it.copy(abandonConfirmRequested = true) }
        FocusNotifications.showAbandonConfirm(app)
    }

    fun dismissAbandon() {
        _state.update { it.copy(abandonConfirmRequested = false) }
        FocusNotifications.cancelAbandonConfirm(app)
    }

    suspend fun confirmAbandon() = finish(STATUS_ABANDONED)

    fun dismissFinished() {
        _state.update { it.copy(lastFinishedStatus = null, lastFinishedXp = 0) }
    }

    fun dismissError() {
        _state.update { it.copy(error = null) }
    }

    // ── Allowlist ────────────────────────────────────────────────────────────

    suspend fun addAllowlist(packageName: String) {
        store.addToAllowlist(packageName)
        refresh()
    }

    suspend fun removeAllowlist(packageName: String) {
        store.removeFromAllowlist(packageName)
        refresh()
    }

    // ── Service callbacks ────────────────────────────────────────────────────

    /** A new distracting package came to the foreground: POST the event
     *  (`nav` — the API's "switched away" type), update state for the HUD.
     *  Metadata shape mirrors the web client ({"route": "/graph"} in
     *  test_focus.py) — free-form dict, bounded server-side at 2KB. */
    suspend fun recordDistraction(packageName: String) {
        val session = _state.value.active ?: return
        val result = postEvent(
            session.sessionId,
            EVENT_NAV,
            metadata = mapOf("package" to packageName, "detector" to "usage_stats"),
        )
        _state.update {
            it.copy(
                distractionCount = result?.distractionCount ?: it.distractionCount + 1,
                lastDistractingPackage = packageName,
            )
        }
    }

    /** The poll loop saw the foreground go back to an allowlisted package. */
    suspend fun recordReturn() {
        val session = _state.value.active ?: return
        FocusNotifications.cancelNag(app)
        _state.update { it.copy(lastDistractingPackage = null) }
        postEvent(session.sessionId, EVENT_RETURN, metadata = mapOf("detector" to "usage_stats"))
    }

    /** Cheap ledger ping so the server knows the client is still enforcing —
     *  never counted as a distraction. */
    suspend fun heartbeat() {
        val session = _state.value.active ?: return
        postEvent(session.sessionId, EVENT_HEARTBEAT)
    }

    /** A server call answered 404/409 — the session no longer exists
     *  server-side, so local enforcement must stop too. */
    suspend fun onSessionGone() {
        val session = _state.value.active
        endLocalSession(restoreFilter = session?.preSessionFilter)
        _state.update {
            it.copy(
                abandonConfirmRequested = false,
                error = "The session ended elsewhere — local state was cleaned up.",
            )
        }
    }

    private suspend fun postEvent(
        sessionId: Int,
        type: String,
        metadata: Map<String, String>? = null,
    ): com.joidy.app.net.FocusEventResult? {
        return try {
            container.apiFactory.api().recordEvent(
                sessionId,
                FocusEventIn(
                    type = type,
                    occurredAt = ISO_NOW.get()?.format(Date()),
                    metadata = metadata?.let { m ->
                        JsonObject(m.mapValues { JsonPrimitive(it.value) })
                    },
                ),
            )
        } catch (e: HttpException) {
            if (e.code() == 404 || e.code() == 409) onSessionGone()
            null
        } catch (e: IOException) {
            null // offline: the service retries naturally on the next event
        }
    }

    /** Stop the service (which restores DND) and wipe the local mirror. */
    private suspend fun endLocalSession(restoreFilter: Int?) {
        FocusService.sendEnd(app, restoreFilter)
        store.clearSession()
        _state.update {
            it.copy(active = null, distractionCount = 0, lastDistractingPackage = null)
        }
    }

    companion object {
        const val STATUS_ACTIVE = "active"
        const val STATUS_COMPLETED = "completed"
        const val STATUS_ABANDONED = "abandoned"

        // Event types defined by api/services/focus_service.py.
        const val EVENT_NAV = "nav"
        const val EVENT_RETURN = "return"
        const val EVENT_HEARTBEAT = "heartbeat"

        @Volatile
        private var instance: FocusController? = null

        fun get(context: Context): FocusController =
            instance ?: synchronized(this) {
                instance
                    ?: FocusController(context.applicationContext).also { instance = it }
            }

        // java.time is unavailable on minSdk 23 without desugaring —
        // SimpleDateFormat is the correct primitive here.
        private val ISO_NOW = object : ThreadLocal<SimpleDateFormat>() {
            override fun initialValue(): SimpleDateFormat =
                SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'", Locale.US).apply {
                    timeZone = TimeZone.getTimeZone("UTC")
                }
        }

        private val ISO_PARSE = object : ThreadLocal<SimpleDateFormat>() {
            override fun initialValue(): SimpleDateFormat =
                SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss", Locale.US).apply {
                    timeZone = TimeZone.getTimeZone("UTC")
                    isLenient = false
                }
        }

        /**
         * Server emits naive-UTC `datetime.isoformat()`; tolerate a trailing
         * `Z`/offset/fraction and interpret the result as UTC.
         */
        fun parseIsoUtc(value: String?): Long? {
            if (value.isNullOrBlank()) return null
            var s = value.trim().removeSuffix("Z")
            s = s.substringBefore("+")
            s = s.replace(Regex("\\.\\d+$"), "")
            return runCatching { ISO_PARSE.get()?.parse(s)?.time }.getOrNull()
        }
    }
}
