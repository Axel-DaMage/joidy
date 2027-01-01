package com.joidy.app.feature.capture

import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.core.content.pm.ShortcutInfoCompat
import androidx.core.content.pm.ShortcutManagerCompat
import androidx.core.graphics.drawable.IconCompat
import com.joidy.app.MainActivity
import com.joidy.app.R

/**
 * Launcher quick actions (#2736): dynamic shortcuts "New note" / "Check-in"
 * that deep-link into the capture flow via `joidy-capture://<kind>` VIEW
 * intents on MainActivity.
 *
 * Registered once at Application start — dynamic shortcuts persist across
 * reboots, and the intents carry FLAG_ACTIVITY_SINGLE_TOP so a running app
 * gets them through `MainActivity.onNewIntent` without stacking activities
 * (no manifest launchMode change needed: MainActivity is the app's only
 * activity and always sits on top of its task).
 */
object CaptureShortcuts {

    const val DEEP_LINK_SCHEME = "joidy-capture"

    fun register(context: Context) {
        val shortcuts = listOf(
            shortcut(context, "capture_note", "New note", R.drawable.ic_shortcut_note, "note"),
            shortcut(context, "capture_mood", "Check-in", R.drawable.ic_shortcut_mood, "mood"),
        )
        ShortcutManagerCompat.setDynamicShortcuts(context, shortcuts)
    }

    /** Map an incoming deep link to a capture action; null when unknown. */
    fun kindFor(link: String?): CaptureKind? {
        val host = link?.let { runCatching { Uri.parse(it).host }.getOrNull() }
        return when (host) {
            "note" -> CaptureKind.NOTE
            "goal" -> CaptureKind.GOAL
            "mood", "checkin", "check-in" -> CaptureKind.MOOD
            else -> null
        }
    }

    fun isCaptureLink(data: String?): Boolean =
        data?.startsWith("$DEEP_LINK_SCHEME:") == true

    private fun shortcut(
        context: Context,
        id: String,
        label: String,
        iconRes: Int,
        host: String,
    ): ShortcutInfoCompat =
        ShortcutInfoCompat.Builder(context, id)
            .setShortLabel(label)
            .setLongLabel(label)
            .setIcon(IconCompat.createWithResource(context, iconRes))
            .setIntent(
                Intent(context, MainActivity::class.java)
                    .setAction(Intent.ACTION_VIEW)
                    .setData(Uri.parse("$DEEP_LINK_SCHEME://$host"))
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
            )
            .build()
}
