package com.joidy.app.feature.widgets

import android.content.Context
import android.content.Intent
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.ColorFilter
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.action.ActionParameters
import androidx.glance.action.clickable
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.appWidgetBackground
import androidx.glance.appwidget.cornerRadius
import androidx.glance.background
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.Column
import androidx.glance.layout.ColumnScope
import androidx.glance.layout.Row
import androidx.glance.layout.RowScope
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.text.FontFamily
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import androidx.glance.unit.ColorProvider
import com.joidy.app.MainActivity
import com.joidy.app.R
import com.joidy.app.feature.timers.DeepLinks
import java.util.Locale

/** `1,245` grouping for XP figures — monospace looks broken without it. */
internal fun Int.xpFormat(): String = String.format(Locale.US, "%,d", this)

/**
 * Widget theming (#2796): Glance cannot read the Compose `JoidyColors`
 * token set, so the values below are literal ports of the tokens in
 * ui/theme/Color.kt — gold accent trio on the near-black launcher backdrop
 * (#141419, the same `joidy_background` the icon/splash use) for dark, and
 * the light preset for day. `values-night` resources make each provider
 * follow the system dark mode; per-user accent customization is Phase 2.
 */
object WidgetColors {
    /** Not the token `bg` #000000 — pure black loses the corner silhouette
     *  on dark wallpapers; #141419 is the brand's near-black backdrop. */
    val background = ColorProvider(R.color.widget_bg)
    val surfaceAccent = ColorProvider(R.color.widget_surface_accent)
    val border = ColorProvider(R.color.widget_border)
    val textPrimary = ColorProvider(R.color.widget_text_primary)
    val textSecondary = ColorProvider(R.color.widget_text_secondary)
    val textMuted = ColorProvider(R.color.widget_text_muted)
    val textDisabled = ColorProvider(R.color.widget_text_disabled)
    /** --xp default gold: #9a7a45 light preset, #c8a96e dark preset. */
    val accent = ColorProvider(R.color.widget_accent)
    /** Progress/growth track — reads as "empty" against the surface. */
    val track = ColorProvider(R.color.widget_track)
}

/** Tap-through target for every widget surface: open the app on a nav
 *  route through the same `DeepLinks.EXTRA_ROUTE` contract notifications
 *  use (MainActivity → AppContainer.deepLinkRoute → AppShell navigate). */
fun openAppAction(route: String, context: Context) = actionStartActivity(
    Intent(context, MainActivity::class.java)
        .putExtra(DeepLinks.EXTRA_ROUTE, route)
        .setFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP),
)

/**
 * Root chrome for every Joidy widget: rounded app-widget background in the
 * brand surface color, uniform padding, and a tap that deep-links into
 * [route]. The `appWidgetBackground` modifier keeps the system corner mask
 * working on API 31+; `cornerRadius` covers older launchers.
 */
@androidx.compose.runtime.Composable
fun WidgetFrame(
    context: Context,
    route: String,
    modifier: GlanceModifier = GlanceModifier,
    content: @androidx.compose.runtime.Composable ColumnScope.() -> Unit,
) {
    Column(
        modifier = modifier
            .fillMaxSize()
            .appWidgetBackground()
            .background(WidgetColors.background)
            .cornerRadius(20.dp)
            .clickable(openAppAction(route, context))
            .padding(horizontal = 16.dp, vertical = 12.dp),
    ) {
        content()
    }
}

/** Upper header row shared by the widgets: monospace section label on the
 *  left, trailing slot, then the refresh chip. */
@androidx.compose.runtime.Composable
fun WidgetHeader(
    title: String,
    trailing: @androidx.compose.runtime.Composable RowScope.() -> Unit = {},
) {
    Row(
        modifier = GlanceModifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text = title.uppercase(),
            style = TextStyle(
                color = WidgetColors.textMuted,
                fontSize = 10.sp,
                fontWeight = FontWeight.Medium,
                fontFamily = FontFamily.Monospace,
            ),
        )
        Spacer(GlanceModifier.defaultWeight())
        trailing()
        RefreshChip()
    }
}

/** Manual refresh — hits the network via [RefreshWidgetsAction] and
 *  repaints all Joidy widgets on success. */
@androidx.compose.runtime.Composable
fun RefreshChip() {
    Box(
        modifier = GlanceModifier
            .padding(start = 8.dp)
            .clickable(actionRunCallback<RefreshWidgetsAction>()),
        contentAlignment = Alignment.Center,
    ) {
        Image(
            provider = ImageProvider(R.drawable.ic_widget_refresh),
            contentDescription = "Refresh",
            colorFilter = ColorFilter.tint(WidgetColors.textMuted),
            modifier = GlanceModifier.size(14.dp),
        )
    }
}

/** Widget-wide refresh action — standalone entry point that builds its own
 *  minimal API stack (the app process may not be running). Best-effort:
 *  on failure the cached snapshot stays on screen. */
class RefreshWidgetsAction : ActionCallback {
    override suspend fun onAction(
        context: Context,
        glanceId: GlanceId,
        parameters: ActionParameters,
    ) {
        WidgetSync.refreshFromNetwork(context)
    }
}

/** "Opens Joidy to sync" placeholder when no snapshot has ever been
 *  fetched (fresh install, never foregrounded). */
@androidx.compose.runtime.Composable
fun WidgetEmptyHint() {
    Text(
        text = "OPEN JOIDY TO SYNC",
        modifier = GlanceModifier.padding(top = 8.dp),
        style = TextStyle(
            color = WidgetColors.textMuted,
            fontSize = 10.sp,
            fontFamily = FontFamily.Monospace,
        ),
    )
}
