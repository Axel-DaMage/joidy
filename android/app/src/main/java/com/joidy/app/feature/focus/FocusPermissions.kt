package com.joidy.app.feature.focus

import android.app.AlarmManager
import android.app.AppOpsManager
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Process
import android.provider.Settings
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat

/**
 * The three grants Focus Mode rides on. All are user-controlled toggles —
 * none are install-time; denial degrades the feature, never blocks it
 * (a session still syncs and finishes without DND or distraction detection).
 */
object FocusPermissions {

    /** PACKAGE_USAGE_STATS — granted via Settings → Usage access, surfaced
     *  through AppOps (the functional check queryUsageStats would also pass
     *  for some OEMs that hide the toggle, so the op check is authoritative). */
    fun hasUsageAccess(context: Context): Boolean {
        val appOps = context.getSystemService(AppOpsManager::class.java) ?: return false
        val mode = if (Build.VERSION.SDK_INT >= 29) {
            appOps.unsafeCheckOpNoThrow(
                AppOpsManager.OPSTR_GET_USAGE_STATS,
                Process.myUid(),
                context.packageName,
            )
        } else {
            @Suppress("DEPRECATION")
            appOps.checkOpNoThrow(
                AppOpsManager.OPSTR_GET_USAGE_STATS,
                Process.myUid(),
                context.packageName,
            )
        }
        return mode == AppOpsManager.MODE_ALLOWED
    }

    /** ACCESS_NOTIFICATION_POLICY — the DND grant. */
    fun hasDndAccess(context: Context): Boolean =
        context.getSystemService(NotificationManager::class.java)
            ?.isNotificationPolicyAccessGranted == true

    /** POST_NOTIFICATIONS (API 33+) + channel master switch. Without it the
     *  session works but HUD/nags are invisible. */
    fun hasNotifications(context: Context): Boolean =
        NotificationManagerCompat.from(context).areNotificationsEnabled() &&
            (Build.VERSION.SDK_INT < 33 ||
                ContextCompat.checkSelfPermission(
                    context,
                    android.Manifest.permission.POST_NOTIFICATIONS,
                ) == android.content.pm.PackageManager.PERMISSION_GRANTED)

    /** SCHEDULE_EXACT_ALARM — special app access on API 31+. Granted by
     *  default but revocable by OEMs/user, so exact timers check first
     *  (TimerService falls back to inexact alarms when false). */
    fun canScheduleExactAlarms(context: Context): Boolean =
        Build.VERSION.SDK_INT < 31 ||
            context.getSystemService(AlarmManager::class.java)
                ?.canScheduleExactAlarms() == true

    fun usageAccessSettingsIntent(): Intent =
        Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS)

    fun dndSettingsIntent(): Intent =
        Intent(Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS)

    fun notificationSettingsIntent(context: Context): Intent =
        Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
            .putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName)

    /** API 31+ special-access screen for SCHEDULE_EXACT_ALARM. The package
     *  data URI is optional per docs but required by several OEM builds. */
    fun exactAlarmSettingsIntent(context: Context): Intent =
        Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM)
            .setData(Uri.fromParts("package", context.packageName, null))

    /** System app-details page — the fallback when a runtime permission was
     *  permanently denied ("don't ask again") and no dialog can be shown. */
    fun appDetailsSettingsIntent(context: Context): Intent =
        Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS)
            .setData(Uri.fromParts("package", context.packageName, null))
}
