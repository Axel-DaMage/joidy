package com.joidy.app.feature.widgets

import android.content.Context
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.LinearProgressIndicator
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.provideContent
import androidx.glance.layout.Alignment
import androidx.glance.layout.ColumnScope
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.text.FontFamily
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import kotlinx.coroutines.flow.first

/**
 * Level/XP home-screen widget (#2796) — the Android twin of the web
 * dashboard's XPBar + streak cell: big level number, streak count, and a
 * progress bar to the next level. Reads the cached [WidgetSnapshot] — it
 * never touches the network itself; WidgetSync pushes fresh data.
 *
 * Tap anywhere → deep-links into the Today tab (the app's gamification
 * surface); the refresh chip re-pulls via [RefreshWidgetsAction].
 */
class LevelXpWidget : GlanceAppWidget() {

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val snapshot = WidgetStateStore(context).snapshot.first()
        provideContent {
            WidgetFrame(context = context, route = "today") {
                Content(snapshot)
            }
        }
    }

    @androidx.compose.runtime.Composable
    private fun ColumnScope.Content(snap: WidgetSnapshot) {
        if (snap.updatedAtMs == 0L) {
            WidgetHeader("LEVEL")
            WidgetEmptyHint()
            return
        }
        WidgetHeader("LEVEL") {
            Text(
                text = "STREAK ${snap.currentStreak}d",
                style = TextStyle(
                    color = WidgetColors.textSecondary,
                    fontSize = 10.sp,
                    fontWeight = FontWeight.Medium,
                    fontFamily = FontFamily.Monospace,
                ),
            )
        }
        Spacer(GlanceModifier.defaultWeight())
        Row(
            modifier = GlanceModifier.fillMaxWidth(),
            verticalAlignment = Alignment.Bottom,
        ) {
            Text(
                text = "LVL",
                style = TextStyle(
                    color = WidgetColors.textMuted,
                    fontSize = 12.sp,
                    fontFamily = FontFamily.Monospace,
                ),
            )
            Spacer(GlanceModifier.padding(start = 6.dp))
            Text(
                text = "${snap.level}",
                style = TextStyle(
                    color = WidgetColors.accent,
                    fontSize = 32.sp,
                    fontWeight = FontWeight.Bold,
                    fontFamily = FontFamily.Monospace,
                ),
            )
            Spacer(GlanceModifier.defaultWeight())
            Text(
                text = "${snap.totalXp.xpFormat()} XP",
                style = TextStyle(
                    color = WidgetColors.textMuted,
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Monospace,
                ),
            )
        }
        Spacer(GlanceModifier.height(8.dp))
        LinearProgressIndicator(
            progress = snap.levelProgress.toFloat().coerceIn(0f, 1f),
            modifier = GlanceModifier.fillMaxWidth().height(6.dp).cornerRadius(3.dp),
            color = WidgetColors.accent,
            backgroundColor = WidgetColors.track,
        )
        Spacer(GlanceModifier.height(6.dp))
        Text(
            text = snap.xpToNextLevel
                ?.let { "${it.xpFormat()} XP TO LVL ${snap.level + 1}" }
                ?: "MAX LEVEL",
            style = TextStyle(
                color = WidgetColors.textMuted,
                fontSize = 10.sp,
                fontFamily = FontFamily.Monospace,
            ),
        )
        Spacer(GlanceModifier.defaultWeight())
    }
}

class LevelXpWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = LevelXpWidget()
}
