package com.joidy.app.feature.timers

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.media.RingtoneManager
import android.os.Build
import androidx.core.app.NotificationCompat
import com.joidy.app.MainActivity
import com.joidy.app.R

/**
 * Notification surface for #2738.
 *
 * Channels:
 *  - [CHANNEL_SYNC]  — persistent low-importance "connected" notification
 *    that keeps the foreground service (and therefore the /ws bridge) legal.
 *  - [CHANNEL_TIMER] — ongoing countdown, same importance: progress + actions,
 *    never makes noise.
 *  - [CHANNEL_ALARM] — timer completion: high importance, alarm sound +
 *    vibration, full-screen intent so it surfaces over the lockscreen.
 *  - [CHANNEL_EVENTS]— one-shot WS events (goal_completed, xp_gained, …).
 */
object TimerNotifications {

    const val CHANNEL_SYNC = "joidy_sync"
    const val CHANNEL_TIMER = "joidy_timer"
    const val CHANNEL_ALARM = "joidy_timer_alarm"
    const val CHANNEL_EVENTS = "joidy_events"

    /** Single id for the foreground-service notification — its content
     *  morphs between "connected" and the running countdown. */
    const val NOTIF_FOREGROUND = 1
    const val NOTIF_ALARM = 2

    /** Event notifications get a stable id per WS type so repeats replace. */
    const val NOTIF_EVENT_BASE = 1000

    fun ensureChannels(context: Context) {
        if (Build.VERSION.SDK_INT < 26) return
        val nm = context.getSystemService(NotificationManager::class.java) ?: return

        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_SYNC, "Joidy connection", NotificationManager.IMPORTANCE_LOW).apply {
                description = "Keeps the realtime link to your Joidy server alive"
                setShowBadge(false)
            },
        )
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_TIMER, "Timer", NotificationManager.IMPORTANCE_LOW).apply {
                description = "Countdown of the running focus timer"
                setShowBadge(false)
            },
        )
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_ALARM, "Timer finished", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "Alarm when a focus timer completes"
                enableVibration(true)
                vibrationPattern = longArrayOf(0, 400, 200, 400)
                setSound(
                    RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM)
                        ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION),
                    null,
                )
            },
        )
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_EVENTS, "Joidy events", NotificationManager.IMPORTANCE_DEFAULT).apply {
                description = "Realtime events from your Joidy server"
            },
        )
    }

    /** PendingIntent that opens the app on a given nav route. */
    fun contentIntent(context: Context, route: String): PendingIntent =
        PendingIntent.getActivity(
            context,
            route.hashCode(),
            Intent(context, MainActivity::class.java).apply {
                action = Intent.ACTION_VIEW
                putExtra(DeepLinks.EXTRA_ROUTE, route)
                flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP
            },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

    private fun serviceAction(
        context: Context,
        action: String,
        requestCode: Int,
        extras: Intent.() -> Unit = {},
    ): PendingIntent {
        val intent = TimerService.intent(context, action).apply(extras)
        val flags = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        // getForegroundService (not getService): if the service was killed
        // the notification interaction is what grants the temporary
        // exemption to start it back as a foreground service. Pre-26 has no
        // FGS-start restrictions, so a plain service pending intent is fine.
        return if (Build.VERSION.SDK_INT >= 26) {
            PendingIntent.getForegroundService(context, requestCode, intent, flags)
        } else {
            PendingIntent.getService(context, requestCode, intent, flags)
        }
    }

    /** Persistent notification shown while no timer runs — this is what keeps
     *  the /ws bridge (and realtime notifications) alive in the background. */
    fun foregroundConnected(context: Context): Notification =
        NotificationCompat.Builder(context, CHANNEL_SYNC)
            .setSmallIcon(R.drawable.ic_timers_notification)
            .setContentTitle("Joidy is connected")
            .setContentText("Realtime events and timers are live")
            .setOngoing(true)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .setContentIntent(contentIntent(context, "timer"))
            .build()

    /** Countdown notification — updated once per second by the service
     *  ticker; the AlarmManager broadcast remains the authoritative end. */
    fun foregroundTimer(context: Context, timer: ActiveTimer, remainingMs: Long): Notification {
        val totalSeconds = (timer.totalMs / 1000).toInt().coerceAtLeast(1)
        val remainingSeconds = (remainingMs / 1000).toInt().coerceAtLeast(0)
        val builder = NotificationCompat.Builder(context, CHANNEL_TIMER)
            .setSmallIcon(R.drawable.ic_timers_notification)
            .setContentTitle("${timer.label} — ${formatRemaining(remainingMs)}")
            .setProgress(totalSeconds, remainingSeconds, false)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setCategory(NotificationCompat.CATEGORY_PROGRESS)
            .setContentIntent(contentIntent(context, "timer"))
            .addAction(
                0,
                "Stop",
                serviceAction(context, TimerService.ACTION_STOP_TIMER, REQ_STOP),
            )
            .addAction(
                0,
                "+5 min",
                serviceAction(context, TimerService.ACTION_EXTEND, REQ_EXTEND) {
                    putExtra(TimerService.EXTRA_MINUTES, 5)
                },
            )
        if (timer.sessionId != null) {
            // "I'm back" records a `return` focus event — meaningful once the
            // distraction monitor (#2735) starts firing blur/idle nags.
            builder.addAction(
                0,
                "I'm back",
                serviceAction(context, TimerService.ACTION_IM_BACK, REQ_IM_BACK),
            )
        }
        return builder.build()
    }

    /** Completion alarm — high importance, default alarm sound + vibration
     *  (both bound to CHANNEL_ALARM on O+), full-screen intent so it can wake
     *  over the lockscreen like a clock alarm. */
    fun alarm(context: Context, timer: ActiveTimer): Notification {
        val builder = NotificationCompat.Builder(context, CHANNEL_ALARM)
            .setSmallIcon(R.drawable.ic_timers_notification)
            .setContentTitle("${timer.label} finished")
            .setContentText(if (timer.sessionId != null) "Session complete — mark it done?" else "Time's up")
            .setAutoCancel(true)
            .setCategory(NotificationCompat.CATEGORY_ALARM)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setDefaults(NotificationCompat.DEFAULT_ALL)
            .setContentIntent(contentIntent(context, "timer"))
            .setFullScreenIntent(contentIntent(context, "timer"), true)
            .addAction(
                0,
                "Snooze 5m",
                serviceAction(context, TimerService.ACTION_START_TIMER, REQ_SNOOZE) {
                    putExtra(TimerService.EXTRA_MINUTES, 5)
                    putExtra(TimerService.EXTRA_LABEL, "Snooze")
                    putExtra(TimerService.EXTRA_BIND_SESSION, false)
                },
            )
        if (timer.sessionId != null) {
            builder.addAction(
                0,
                "Mark done",
                serviceAction(context, TimerService.ACTION_MARK_DONE, REQ_MARK_DONE),
            )
        } else {
            builder.addAction(
                0,
                "Dismiss",
                serviceAction(context, TimerService.ACTION_DISMISS_DONE, REQ_DISMISS),
            )
        }
        return builder.build()
    }

    /** One-shot notification for a mapped WS event. */
    fun event(context: Context, spec: WsEventBridge.EventSpec): Notification =
        NotificationCompat.Builder(context, CHANNEL_EVENTS)
            .setSmallIcon(R.drawable.ic_timers_notification)
            .setContentTitle(spec.title)
            .setContentText(spec.text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(spec.text))
            .setAutoCancel(true)
            .setContentIntent(contentIntent(context, spec.route))
            .build()

    fun formatRemaining(remainingMs: Long): String {
        val totalSeconds = (remainingMs / 1000).coerceAtLeast(0)
        val minutes = totalSeconds / 60
        val seconds = totalSeconds % 60
        return "%d:%02d".format(minutes, seconds)
    }

    private const val REQ_STOP = 10
    private const val REQ_EXTEND = 11
    private const val REQ_IM_BACK = 12
    private const val REQ_SNOOZE = 13
    private const val REQ_MARK_DONE = 14
    private const val REQ_DISMISS = 15
}
