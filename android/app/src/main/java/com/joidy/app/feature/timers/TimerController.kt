package com.joidy.app.feature.timers

import android.content.Context
import androidx.core.content.ContextCompat
import kotlinx.coroutines.flow.StateFlow

/**
 * UI-facing API for the timers feature (#2738). Lives on [AppContainer];
 * composables never talk to the service directly — every operation is an
 * explicit intent so it works whether the service is already running or not.
 */
class TimerController(private val context: Context) {

    /** Current timer state, published by TimerService. */
    val status: StateFlow<TimerStatus> = TimerStateBus.state

    /** Start the foreground service if it isn't running. Called from the
     *  app shell while a session is active — the service keeps the /ws
     *  bridge alive so realtime notifications land in the background. */
    fun ensureService() {
        TimerNotifications.ensureChannels(context)
        if (TimerService.isRunning) return
        ContextCompat.startForegroundService(
            context,
            TimerService.intent(context, TimerService.ACTION_ENSURE),
        )
    }

    fun startTimer(minutes: Int, label: String? = null, bindSession: Boolean = true) {
        ContextCompat.startForegroundService(
            context,
            TimerService.intent(context, TimerService.ACTION_START_TIMER).apply {
                putExtra(TimerService.EXTRA_MINUTES, minutes)
                putExtra(TimerService.EXTRA_LABEL, label)
                putExtra(TimerService.EXTRA_BIND_SESSION, bindSession)
            },
        )
    }

    fun stopTimer() {
        if (!TimerService.isRunning) return
        ContextCompat.startForegroundService(
            context,
            TimerService.intent(context, TimerService.ACTION_STOP_TIMER),
        )
    }

    /** "Mark done" — finish the bound focus session as completed. */
    fun markDone() {
        if (!TimerService.isRunning) return
        ContextCompat.startForegroundService(
            context,
            TimerService.intent(context, TimerService.ACTION_MARK_DONE),
        )
    }

    /** Clear the finished state without touching the server session. */
    fun dismissDone() {
        if (!TimerService.isRunning) return
        ContextCompat.startForegroundService(
            context,
            TimerService.intent(context, TimerService.ACTION_DISMISS_DONE),
        )
    }

    fun extendTimer(minutes: Int = 5) {
        if (!TimerService.isRunning) return
        ContextCompat.startForegroundService(
            context,
            TimerService.intent(context, TimerService.ACTION_EXTEND).apply {
                putExtra(TimerService.EXTRA_MINUTES, minutes)
            },
        )
    }
}
