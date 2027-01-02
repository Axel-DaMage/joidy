package com.joidy.app.feature.lock

import android.os.SystemClock
import com.joidy.app.data.LockStore
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch

/**
 * App lock lifecycle (#2778). Owns the in-memory lock state; the persisted
 * opt-in flag lives in [LockStore].
 *
 * Re-lock triggers:
 *  - Cold start: state starts CHECKING and resolves to LOCKED when the flag
 *    reads `true`.
 *  - Foreground return: [onForegrounded] re-locks when the app was
 *    backgrounded longer than [RELOCK_AFTER_MS] (5 min — the common
 *    notes/banking convention; constant, not user-configurable for now).
 */
class AppLockController(private val store: LockStore) {

    enum class State { CHECKING, LOCKED, UNLOCKED }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

    private val _state = MutableStateFlow(State.CHECKING)
    val state: StateFlow<State> = _state

    private var enabled = false

    /** Uptime (ms, includes deep sleep) of the last onStop, null while
     *  foregrounded. */
    private var backgroundedAtMs: Long? = null

    init {
        scope.launch {
            store.enabled.collect { newEnabled ->
                val wasEnabled = enabled
                enabled = newEnabled
                when {
                    // First read decides the cold-start gate; later flag
                    // changes only affect the next lock opportunity.
                    _state.value == State.CHECKING ->
                        _state.value =
                            if (newEnabled) State.LOCKED else State.UNLOCKED
                    // Disabling the feature while sitting at the gate (the
                    // "no credentials enrolled" escape path) must unlock —
                    // otherwise the user is stuck on the lock screen.
                    wasEnabled && !newEnabled && _state.value == State.LOCKED ->
                        _state.value = State.UNLOCKED
                }
            }
        }
    }

    /** Activity onStop — record when the app left the foreground. */
    fun onBackgrounded() {
        backgroundedAtMs = SystemClock.elapsedRealtime()
    }

    /** Activity onStart — re-lock when the background timeout elapsed. */
    fun onForegrounded() {
        val backgroundedAt = backgroundedAtMs ?: return
        backgroundedAtMs = null
        if (enabled && _state.value == State.UNLOCKED &&
            SystemClock.elapsedRealtime() - backgroundedAt > RELOCK_AFTER_MS
        ) {
            _state.value = State.LOCKED
        }
    }

    fun unlock() {
        _state.value = State.UNLOCKED
    }

    companion object {
        /** Background timeout before the app re-locks: 5 minutes. */
        const val RELOCK_AFTER_MS = 5 * 60 * 1000L
    }
}
