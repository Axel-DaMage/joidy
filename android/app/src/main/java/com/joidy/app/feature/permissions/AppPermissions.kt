package com.joidy.app.feature.permissions

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.content.ContextCompat
import com.joidy.app.feature.focus.FocusPermissions

/**
 * Permission registry (#2784) — the single audit of every manifest permission
 * the user can meaningfully act on. Each entry maps a manifest permission to:
 *
 *  - a category ([kind]): RUNTIME (system dialog via
 *    ActivityResultContracts.RequestPermission) vs SETTINGS_ONLY (special app
 *    access toggles that can only change in system Settings),
 *  - a rationale shown before the request,
 *  - a live status checker ([isGranted]),
 *  - an action: the runtime permission string, and/or a Settings intent.
 *
 * Install-time permissions (INTERNET, WAKE_LOCK, …) are listed separately in
 * [AUTOMATIC_PERMISSIONS] — always granted, no action exists for them.
 * Battery optimization is deliberately absent: the manifest does not declare
 * REQUEST_IGNORE_BATTERY_OPTIMIZATIONS.
 */

/** How a grant is obtained. */
enum class PermissionKind {
    /** System runtime dialog — RequestPermission contract. */
    RUNTIME,

    /** Special app access — a toggle in system Settings (Usage access, DND, …)
     *  or, for notifications below API 33, the app's notification settings. */
    SETTINGS_ONLY,
}

/** Whether a missing grant blocks or merely degrades a feature. */
enum class PermissionNeed { REQUIRED, OPTIONAL }

data class AppPermission(
    val id: String,
    /** User-facing name. */
    val title: String,
    /** The manifest name (android.permission.*) — shown so the row is
     *  unambiguous about which permission it controls. */
    val manifestName: String,
    /** Why the app wants it — surfaced before any request. */
    val rationale: String,
    val need: PermissionNeed,
    /** Entry hidden below this SDK (e.g. exact alarms only exist on 31+). */
    val minSdk: Int = 1,
    /** Manifest name passed to RequestPermission — null when the grant can
     *  never come from a runtime dialog. */
    val runtimePermission: String? = null,
    /** SDK at which [runtimePermission] becomes a runtime request. Below it
     *  the permission is install-time, so the entry acts as SETTINGS_ONLY. */
    val runtimeMinSdk: Int = 1,
    /** Status checker — re-run on every resume. */
    val isGranted: (Context) -> Boolean,
    /** Deep-link into the right system Settings surface. */
    val settingsIntent: ((Context) -> Intent)? = null,
) {
    fun kind(sdkInt: Int = Build.VERSION.SDK_INT): PermissionKind =
        if (runtimePermission != null && sdkInt >= runtimeMinSdk) {
            PermissionKind.RUNTIME
        } else {
            PermissionKind.SETTINGS_ONLY
        }
}

object AppPermissions {

    private fun runtimeGranted(context: Context, permission: String): Boolean =
        ContextCompat.checkSelfPermission(context, permission) ==
            PackageManager.PERMISSION_GRANTED

    /** Ordered: required grants first, optional after — the screen partitions
     *  on [PermissionNeed] for section headers. */
    val ALL: List<AppPermission> = listOf(
        AppPermission(
            id = "notifications",
            title = "Notifications",
            manifestName = Manifest.permission.POST_NOTIFICATIONS,
            rationale = "Timer countdowns, the focus-session HUD and realtime " +
                "event alerts are delivered as notifications.",
            need = PermissionNeed.REQUIRED,
            runtimePermission = Manifest.permission.POST_NOTIFICATIONS,
            // Only a runtime permission on API 33+; below that it was granted
            // at install and the toggle lives in notification settings.
            runtimeMinSdk = 33,
            isGranted = { ctx -> FocusPermissions.hasNotifications(ctx) },
            settingsIntent = { ctx -> FocusPermissions.notificationSettingsIntent(ctx) },
        ),
        AppPermission(
            id = "exact_alarms",
            title = "Alarms & reminders",
            manifestName = Manifest.permission.SCHEDULE_EXACT_ALARM,
            rationale = "Lets pomodoro timers fire at the exact deadline even " +
                "in Doze. Without it a timer can ring late.",
            need = PermissionNeed.REQUIRED,
            // SCHEDULE_EXACT_ALARM special access only exists on API 31+.
            minSdk = 31,
            isGranted = { ctx -> FocusPermissions.canScheduleExactAlarms(ctx) },
            settingsIntent = { ctx -> FocusPermissions.exactAlarmSettingsIntent(ctx) },
        ),
        AppPermission(
            id = "dnd",
            title = "Do Not Disturb access",
            manifestName = Manifest.permission.ACCESS_NOTIFICATION_POLICY,
            rationale = "Silences the phone during a focus session; your " +
                "previous setting is restored when the session ends.",
            need = PermissionNeed.OPTIONAL,
            isGranted = { ctx -> FocusPermissions.hasDndAccess(ctx) },
            settingsIntent = { FocusPermissions.dndSettingsIntent() },
        ),
        AppPermission(
            id = "usage_access",
            title = "Usage access",
            manifestName = Manifest.permission.PACKAGE_USAGE_STATS,
            rationale = "Lets Joidy see which app is in front to detect " +
                "distracting apps during Focus.",
            need = PermissionNeed.OPTIONAL,
            isGranted = { ctx -> FocusPermissions.hasUsageAccess(ctx) },
            settingsIntent = { FocusPermissions.usageAccessSettingsIntent() },
        ),
        AppPermission(
            id = "camera",
            title = "Camera",
            manifestName = Manifest.permission.CAMERA,
            rationale = "Scans the pairing QR during onboarding. Entering the " +
                "server URL manually works without it.",
            need = PermissionNeed.OPTIONAL,
            runtimePermission = Manifest.permission.CAMERA,
            // Runtime since API 23 — also this app's minSdk, so always RUNTIME.
            runtimeMinSdk = 23,
            isGranted = { ctx -> runtimeGranted(ctx, Manifest.permission.CAMERA) },
            settingsIntent = { ctx -> FocusPermissions.appDetailsSettingsIntent(ctx) },
        ),
    )

    /** Manifest permissions granted at install time — no user action exists,
     *  listed so the audit covers the whole manifest. */
    val AUTOMATIC_PERMISSIONS: List<Pair<String, String>> = listOf(
        "android.permission.INTERNET" to "Server sync, chat and realtime events.",
        "android.permission.ACCESS_NETWORK_STATE" to "Detects connectivity for offline capture queueing.",
        "android.permission.FOREGROUND_SERVICE" to "Keeps timer and focus sessions alive in the background.",
        "android.permission.FOREGROUND_SERVICE_SPECIAL_USE" to "Android 14 subtype for the persistent timer/focus services.",
        "android.permission.RECEIVE_BOOT_COMPLETED" to "Restores pending timer alarms after a reboot.",
        "android.permission.WAKE_LOCK" to "Keeps timer deadlines accurate while the screen is off.",
        "android.permission.VIBRATE" to "Timer and notification haptics.",
    )

    fun visible(): List<AppPermission> =
        ALL.filter { Build.VERSION.SDK_INT >= it.minSdk }

    /** One-shot status map — refreshed on ON_RESUME so Settings round-trips
     *  update the chips immediately. */
    fun snapshot(context: Context): Map<String, Boolean> =
        visible().associate { it.id to it.isGranted(context) }
}
