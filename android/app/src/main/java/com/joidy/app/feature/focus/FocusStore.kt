package com.joidy.app.feature.focus

import android.app.NotificationManager
import android.content.Context
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.intPreferencesKey
import androidx.datastore.preferences.core.longPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.core.stringSetPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map

// Same DataStore-over-JSON discipline as ProfileStore: the focus session is a
// handful of scalars that must survive process death and app restart (session
// restore, #2735), with no query surface worth a Room schema.
private val Context.focusDataStore by preferencesDataStore(name = "focus_state")

/**
 * The one locally tracked focus session, mirrored from the server row.
 *
 * [startedAtEpochMs] is the wall-clock anchor for elapsed time; paused spans
 * are excluded so `elapsed_seconds` reported to POST /focus/sessions/{id}/finish
 * stays ≤ the server-side session duration (the API rejects overruns).
 *
 * [preSessionFilter] is the NotificationManager interruption filter captured
 * before DND was forced — restored verbatim on finish/abandon. `null` means
 * "no filter recorded" (permission denied, or a foreign session adopted before
 * we could observe the pre-DND state).
 */
data class ActiveFocusSession(
    val sessionId: Int,
    val clientSessionId: String,
    val startedAtEpochMs: Long,
    val plannedMinutes: Int,
    val preSessionFilter: Int?,
    val paused: Boolean,
    val pausedAccumulatedMs: Long,
    val pauseStartedAtEpochMs: Long,
) {
    /** Focused (non-paused) wall-clock milliseconds elapsed so far. */
    fun elapsedMs(nowEpochMs: Long): Long {
        val pausedMs =
            pausedAccumulatedMs + if (paused) nowEpochMs - pauseStartedAtEpochMs else 0L
        return (nowEpochMs - startedAtEpochMs - pausedMs).coerceAtLeast(0)
    }
}

class FocusStore(private val context: Context) {

    val session: Flow<ActiveFocusSession?> =
        context.focusDataStore.data.map { prefs ->
            val id = prefs[KEY_SESSION_ID] ?: return@map null
            ActiveFocusSession(
                sessionId = id,
                clientSessionId = prefs[KEY_CLIENT_SESSION_ID] ?: "",
                startedAtEpochMs = prefs[KEY_STARTED_AT_MS] ?: 0L,
                plannedMinutes = prefs[KEY_PLANNED_MINUTES] ?: 25,
                preSessionFilter = prefs[KEY_PRE_DND_FILTER]?.takeIf { it >= 0 },
                paused = prefs[KEY_PAUSED] ?: false,
                pausedAccumulatedMs = prefs[KEY_PAUSED_ACC_MS] ?: 0L,
                pauseStartedAtEpochMs = prefs[KEY_PAUSE_STARTED_MS] ?: 0L,
            )
        }

    /** Packages that never count as distractions. Always contains the app
     *  itself; the user can add a minimal set (dialer, authenticator…). */
    val allowlist: Flow<Set<String>> =
        context.focusDataStore.data.map { prefs ->
            (prefs[KEY_ALLOWLIST] ?: emptySet()) + context.packageName
        }

    suspend fun sessionNow(): ActiveFocusSession? = session.first()

    suspend fun allowlistNow(): Set<String> = allowlist.first()

    suspend fun saveSession(session: ActiveFocusSession) {
        context.focusDataStore.edit { prefs ->
            prefs[KEY_SESSION_ID] = session.sessionId
            prefs[KEY_CLIENT_SESSION_ID] = session.clientSessionId
            prefs[KEY_STARTED_AT_MS] = session.startedAtEpochMs
            prefs[KEY_PLANNED_MINUTES] = session.plannedMinutes
            prefs[KEY_PRE_DND_FILTER] = session.preSessionFilter ?: -1
            prefs[KEY_PAUSED] = session.paused
            prefs[KEY_PAUSED_ACC_MS] = session.pausedAccumulatedMs
            prefs[KEY_PAUSE_STARTED_MS] = session.pauseStartedAtEpochMs
        }
    }

    /** Record the pre-session interruption filter once — a session already
     *  carrying one keeps it, so app restarts never overwrite the original. */
    suspend fun recordPreSessionFilter(currentFilter: Int) {
        context.focusDataStore.edit { prefs ->
            if ((prefs[KEY_PRE_DND_FILTER] ?: -1) < 0) {
                prefs[KEY_PRE_DND_FILTER] = currentFilter
            }
        }
    }

    suspend fun markPaused(paused: Boolean, nowEpochMs: Long) {
        context.focusDataStore.edit { prefs ->
            val wasPaused = prefs[KEY_PAUSED] ?: false
            if (paused && !wasPaused) {
                prefs[KEY_PAUSED] = true
                prefs[KEY_PAUSE_STARTED_MS] = nowEpochMs
            } else if (!paused && wasPaused) {
                val started = prefs[KEY_PAUSE_STARTED_MS] ?: nowEpochMs
                prefs[KEY_PAUSED_ACC_MS] =
                    (prefs[KEY_PAUSED_ACC_MS] ?: 0L) + (nowEpochMs - started).coerceAtLeast(0)
                prefs[KEY_PAUSED] = false
                prefs[KEY_PAUSE_STARTED_MS] = 0L
            }
        }
    }

    suspend fun clearSession() {
        context.focusDataStore.edit { prefs ->
            prefs.remove(KEY_SESSION_ID)
            prefs.remove(KEY_CLIENT_SESSION_ID)
            prefs.remove(KEY_STARTED_AT_MS)
            prefs.remove(KEY_PLANNED_MINUTES)
            prefs.remove(KEY_PRE_DND_FILTER)
            prefs.remove(KEY_PAUSED)
            prefs.remove(KEY_PAUSED_ACC_MS)
            prefs.remove(KEY_PAUSE_STARTED_MS)
        }
    }

    suspend fun addToAllowlist(packageName: String) {
        val pkg = packageName.trim()
        if (pkg.isEmpty() || pkg == context.packageName) return
        context.focusDataStore.edit { prefs ->
            prefs[KEY_ALLOWLIST] = (prefs[KEY_ALLOWLIST] ?: emptySet()) + pkg
        }
    }

    suspend fun removeFromAllowlist(packageName: String) {
        context.focusDataStore.edit { prefs ->
            prefs[KEY_ALLOWLIST] = (prefs[KEY_ALLOWLIST] ?: emptySet()) - packageName
        }
    }

    companion object {
        /** Filter we restore when DND was forced without a recorded original
         *  (foreign session adopted mid-DND). ALL is Android's default. */
        const val FALLBACK_FILTER = NotificationManager.INTERRUPTION_FILTER_ALL

        private val KEY_SESSION_ID = intPreferencesKey("session_id")
        private val KEY_CLIENT_SESSION_ID = stringPreferencesKey("client_session_id")
        private val KEY_STARTED_AT_MS = longPreferencesKey("started_at_ms")
        private val KEY_PLANNED_MINUTES = intPreferencesKey("planned_minutes")
        private val KEY_PRE_DND_FILTER = intPreferencesKey("pre_dnd_filter")
        private val KEY_PAUSED = booleanPreferencesKey("paused")
        private val KEY_PAUSED_ACC_MS = longPreferencesKey("paused_accumulated_ms")
        private val KEY_PAUSE_STARTED_MS = longPreferencesKey("pause_started_ms")
        private val KEY_ALLOWLIST = stringSetPreferencesKey("allowlist")
    }
}
