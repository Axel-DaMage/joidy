package com.joidy.app.feature.timers

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import androidx.core.content.ContextCompat

/**
 * BOOT_COMPLETED → re-arm timers and the realtime bridge without user
 * intervention (#2738).
 *
 * If a timer was persisted (running or finished-but-unacknowledged) the
 * service is started with ACTION_ENSURE — its rehydrate() path re-arms the
 * exact alarm for a live deadline or re-fires the completion for a lapsed
 * one. Re-starting the service also re-establishes the /ws connection and
 * focus-session state hooks while a session is still logged in.
 */
class BootReceiver : BroadcastReceiver() {

    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED) return
        val pending = goAsync()
        try {
            val store = TimerStore(context)
            val timer = store.load()
            // Restore when there's real state: an unfinished timer always,
            // or a finished one whose alarm notification never reached the
            // user before the reboot.
            if (timer != null && (!timer.finished || !timer.doneNotified)) {
                ContextCompat.startForegroundService(
                    context,
                    TimerService.intent(context, TimerService.ACTION_ENSURE),
                )
            }
        } finally {
            pending.finish()
        }
    }
}
