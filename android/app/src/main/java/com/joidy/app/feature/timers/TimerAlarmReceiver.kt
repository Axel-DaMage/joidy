package com.joidy.app.feature.timers

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import androidx.core.content.ContextCompat

/**
 * Exact-alarm landing point (#2738). AlarmManager delivers the deadline here
 * even under Doze/app-standby; the broadcast hands off to the foreground
 * service, which owns the actual completion (notification + state). An app
 * receiving an exact alarm is temporarily allowed to start a foreground
 * service, so this survives the process being warm-started by the alarm.
 */
class TimerAlarmReceiver : BroadcastReceiver() {

    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != ACTION_TIMER_FIRED) return
        val pending = goAsync()
        try {
            ContextCompat.startForegroundService(
                context,
                TimerService.intent(context, TimerService.ACTION_TIMER_DONE),
            )
        } finally {
            pending.finish()
        }
    }

    companion object {
        const val ACTION_TIMER_FIRED = "com.joidy.app.timers.TIMER_FIRED"
    }
}
