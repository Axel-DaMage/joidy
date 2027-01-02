package com.joidy.app.feature.widgets

import android.content.Context
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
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
import androidx.glance.text.TextDecoration
import androidx.glance.text.TextStyle
import kotlinx.coroutines.flow.first

/**
 * Today's-goals home-screen widget (#2796): "n/m done" header plus the
 * first [WidgetSync.GOALS_SHOWN] rows of the today selection with their
 * day-check state — the glanceable twin of the web Today goal list.
 *
 * Tap → Today tab deep link; the refresh chip re-pulls via
 * [RefreshWidgetsAction].
 */
class TodayGoalsWidget : GlanceAppWidget() {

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
        WidgetHeader("TODAY") {
            if (snap.goalsTotal > 0) {
                Text(
                    text = "${snap.goalsDone}/${snap.goalsTotal}",
                    style = TextStyle(
                        color = WidgetColors.accent,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.Bold,
                        fontFamily = FontFamily.Monospace,
                    ),
                )
            }
        }
        Spacer(GlanceModifier.height(8.dp))
        when {
            snap.updatedAtMs == 0L -> WidgetEmptyHint()
            snap.goals.isEmpty() -> Text(
                text = "All clear for today.",
                style = TextStyle(
                    color = WidgetColors.textMuted,
                    fontSize = 12.sp,
                ),
            )
            else -> snap.goals.forEachIndexed { index, goal ->
                GoalRow(goal)
                if (index < snap.goals.lastIndex) Spacer(GlanceModifier.height(6.dp))
            }
        }
        Spacer(GlanceModifier.defaultWeight())
    }

    @androidx.compose.runtime.Composable
    private fun GoalRow(goal: WidgetGoal) {
        Row(
            modifier = GlanceModifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = if (goal.done) "[x]" else "[ ]",
                style = TextStyle(
                    color = if (goal.done) WidgetColors.accent else WidgetColors.textMuted,
                    fontSize = 11.sp,
                    fontWeight = FontWeight.Medium,
                    fontFamily = FontFamily.Monospace,
                ),
            )
            Spacer(GlanceModifier.padding(start = 8.dp))
            Text(
                text = goal.title,
                style = TextStyle(
                    color = if (goal.done) WidgetColors.textMuted else WidgetColors.textPrimary,
                    fontSize = 13.sp,
                    textDecoration = if (goal.done) TextDecoration.LineThrough else null,
                ),
                maxLines = 1,
            )
        }
    }
}

class TodayGoalsWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = TodayGoalsWidget()
}
