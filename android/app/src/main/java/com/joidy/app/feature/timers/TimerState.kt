package com.joidy.app.feature.timers

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

/** A persisted focus/pomodoro countdown. `sessionId` is the server-side
 *  focus session (POST /focus/sessions) when the timer is bound to one;
 *  null means standalone pomodoro. `finished`/`doneNotified` drive the
 *  boot-restore path (BootReceiver → TimerService.rehydrate). */
data class ActiveTimer(
    val clientSessionId: String,
    val sessionId: Int? = null,
    val label: String = "Focus",
    val startedAtMs: Long,
    val endsAtMs: Long,
    val totalMs: Long,
    val finished: Boolean = false,
    val doneNotified: Boolean = false,
)

/** UI-facing timer snapshot published by TimerService via [TimerStateBus]. */
sealed interface TimerStatus {
    data object Idle : TimerStatus

    data class Running(val timer: ActiveTimer, val remainingMs: Long) : TimerStatus

    data class Done(val timer: ActiveTimer) : TimerStatus
}

/** Process-local fan-out of the running timer — the service is the single
 *  writer; overlay/screen composables collect [state]. Survives config
 *  changes; restored from [TimerStore] on process/service restart. */
object TimerStateBus {
    private val _state = MutableStateFlow<TimerStatus>(TimerStatus.Idle)
    val state: StateFlow<TimerStatus> = _state

    fun set(status: TimerStatus) {
        _state.value = status
    }
}

/** Intent contract between notifications and MainActivity — tapping a
 *  notification carries the nav route to deep-link into. */
object DeepLinks {
    const val EXTRA_ROUTE = "com.joidy.app.extra.ROUTE"
}
