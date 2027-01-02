package com.joidy.app.feature.timers

import android.content.Context
import android.content.SharedPreferences

/**
 * Durable copy of the active timer — plain SharedPreferences so
 * BroadcastReceivers (boot, alarm) can read it synchronously without a
 * coroutine. The file holds at most one record.
 */
class TimerStore(context: Context) {

    private val prefs: SharedPreferences =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun load(): ActiveTimer? {
        if (!prefs.getBoolean(KEY_ACTIVE, false)) return null
        val clientSessionId = prefs.getString(KEY_CLIENT_SESSION_ID, null) ?: return null
        return ActiveTimer(
            clientSessionId = clientSessionId,
            sessionId = prefs.getLong(KEY_SESSION_ID, -1L).takeIf { it > 0 }?.toInt(),
            label = prefs.getString(KEY_LABEL, "Focus") ?: "Focus",
            startedAtMs = prefs.getLong(KEY_STARTED_AT, 0L),
            endsAtMs = prefs.getLong(KEY_ENDS_AT, 0L),
            totalMs = prefs.getLong(KEY_TOTAL_MS, 0L),
            finished = prefs.getBoolean(KEY_FINISHED, false),
            doneNotified = prefs.getBoolean(KEY_DONE_NOTIFIED, false),
        )
    }

    fun save(timer: ActiveTimer) {
        prefs.edit()
            .putBoolean(KEY_ACTIVE, true)
            .putString(KEY_CLIENT_SESSION_ID, timer.clientSessionId)
            .putLong(KEY_SESSION_ID, timer.sessionId?.toLong() ?: -1L)
            .putString(KEY_LABEL, timer.label)
            .putLong(KEY_STARTED_AT, timer.startedAtMs)
            .putLong(KEY_ENDS_AT, timer.endsAtMs)
            .putLong(KEY_TOTAL_MS, timer.totalMs)
            .putBoolean(KEY_FINISHED, timer.finished)
            .putBoolean(KEY_DONE_NOTIFIED, timer.doneNotified)
            .apply()
    }

    fun update(updater: (ActiveTimer) -> ActiveTimer) {
        load()?.let { save(updater(it)) }
    }

    fun clear() {
        prefs.edit().clear().apply()
    }

    private companion object {
        const val PREFS = "joidy_timers"
        const val KEY_ACTIVE = "active"
        const val KEY_CLIENT_SESSION_ID = "client_session_id"
        const val KEY_SESSION_ID = "session_id"
        const val KEY_LABEL = "label"
        const val KEY_STARTED_AT = "started_at"
        const val KEY_ENDS_AT = "ends_at"
        const val KEY_TOTAL_MS = "total_ms"
        const val KEY_FINISHED = "finished"
        const val KEY_DONE_NOTIFIED = "done_notified"
    }
}
