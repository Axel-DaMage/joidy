package com.joidy.app.feature.focus

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import com.joidy.app.MainActivity
import com.joidy.app.R

/**
 * Focus notifications (#2735):
 *  - HUD: ongoing foreground-service notification carrying the session timer
 *    (system Chronometer — no per-second notification churn) and the
 *    "I'm back" / "Abandon" quick actions.
 *  - Nags: high-priority heads-up on each detected distraction. The server
 *    independently throttles its own push/Telegram fan-out (#1912), so the
 *    local nag fires on every new distracting app.
 *  - Abandon confirm: heads-up pointing into the app, where the AlertDialog
 *    does the real confirmation (spec: abandon is never a one-tap action).
 */
object FocusNotifications {

    const val CHANNEL_HUD = "focus_hud"
    const val CHANNEL_NAGS = "focus_nags"
    const val NOTIFICATION_HUD = 4101
    const val NOTIFICATION_NAG = 4102
    const val NOTIFICATION_ABANDON_CONFIRM = 4103

    fun ensureChannels(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return
        nm.createNotificationChannels(
            listOf(
                NotificationChannel(
                    CHANNEL_HUD,
                    "Focus session",
                    NotificationManager.IMPORTANCE_LOW,
                ).apply {
                    description = "Ongoing focus-session timer and quick actions"
                    setShowBadge(false)
                },
                NotificationChannel(
                    CHANNEL_NAGS,
                    "Focus nags",
                    NotificationManager.IMPORTANCE_HIGH,
                ).apply {
                    description = "Alerts when a distracting app is opened during a session"
                },
            ),
        )
    }

    private fun openAppIntent(context: Context): PendingIntent =
        PendingIntent.getActivity(
            context,
            0,
            Intent(context, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

    private fun serviceAction(context: Context, action: String, requestCode: Int): PendingIntent =
        PendingIntent.getService(
            context,
            requestCode,
            FocusService.actionIntent(context, action),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

    /** The persistent session HUD. `whenMs` is the epoch the chronometer
     *  counts from (now − elapsed, so paused time is excluded). */
    fun hud(
        context: Context,
        session: ActiveFocusSession,
        distractionCount: Int,
        distractingPackage: String?,
        nowEpochMs: Long,
    ): Notification {
        val elapsed = session.elapsedMs(nowEpochMs)
        val text = when {
            session.paused -> "Paused — ${formatElapsed(elapsed)} focused"
            distractingPackage != null ->
                "Distracted by $distractingPackage — $distractionCount distraction(s)"
            else -> "${formatElapsed(elapsed)} focused · $distractionCount distraction(s)"
        }
        return NotificationCompat.Builder(context, CHANNEL_HUD)
            .setSmallIcon(R.drawable.ic_focus)
            .setContentTitle(if (session.paused) "Focus paused" else "Focus session")
            .setContentText(text)
            .setContentIntent(openAppIntent(context))
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setSilent(true)
            .setCategory(NotificationCompat.CATEGORY_STATUS)
            // Chronometer gives a live timer in the shade without re-posting
            // the notification every second; hidden while paused.
            .setWhen(nowEpochMs - elapsed)
            .setShowWhen(true)
            .setUsesChronometer(!session.paused)
            .addAction(
                0,
                "I'm back",
                serviceAction(context, FocusService.ACTION_IM_BACK, 1),
            )
            .addAction(
                0,
                "Abandon",
                serviceAction(context, FocusService.ACTION_ABANDON, 2),
            )
            .build()
    }

    /** High-priority local nag for a detected distraction. Fixed id: repeated
     *  distractions update the same heads-up instead of stacking. */
    fun showNag(context: Context, packageName: String, distractionCount: Int) {
        if (!FocusPermissions.hasNotifications(context)) return
        ensureChannels(context)
        val notification = NotificationCompat.Builder(context, CHANNEL_NAGS)
            .setSmallIcon(R.drawable.ic_focus)
            .setContentTitle("You left focus mode")
            .setContentText("$packageName is in front — get back to it ($distractionCount this session).")
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setCategory(NotificationCompat.CATEGORY_REMINDER)
            .setAutoCancel(true)
            .setContentIntent(openAppIntent(context))
            .addAction(
                0,
                "I'm back",
                serviceAction(context, FocusService.ACTION_IM_BACK, 3),
            )
            .build()
        NotificationManagerCompat.from(context).notify(NOTIFICATION_NAG, notification)
    }

    fun cancelNag(context: Context) {
        NotificationManagerCompat.from(context).cancel(NOTIFICATION_NAG)
    }

    /** The HUD "Abandon" action can't confirm inline — this heads-up routes
     *  the user into the app where [FocusScreen] shows the AlertDialog. */
    fun showAbandonConfirm(context: Context) {
        if (!FocusPermissions.hasNotifications(context)) return
        ensureChannels(context)
        val notification = NotificationCompat.Builder(context, CHANNEL_NAGS)
            .setSmallIcon(R.drawable.ic_focus)
            .setContentTitle("Abandon focus session?")
            .setContentText("Tap to confirm — the session outcome is recorded server-side.")
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setCategory(NotificationCompat.CATEGORY_REMINDER)
            .setAutoCancel(true)
            .setContentIntent(openAppIntent(context))
            .build()
        NotificationManagerCompat.from(context).notify(NOTIFICATION_ABANDON_CONFIRM, notification)
    }

    fun cancelAbandonConfirm(context: Context) {
        NotificationManagerCompat.from(context).cancel(NOTIFICATION_ABANDON_CONFIRM)
    }

    fun formatElapsed(elapsedMs: Long): String {
        val totalSec = elapsedMs / 1000
        val h = totalSec / 3600
        val m = (totalSec % 3600) / 60
        val s = totalSec % 60
        return if (h > 0) "%d:%02d:%02d".format(h, m, s) else "%d:%02d".format(m, s)
    }
}
