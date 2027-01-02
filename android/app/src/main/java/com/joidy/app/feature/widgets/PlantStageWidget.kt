package com.joidy.app.feature.widgets

import android.content.Context
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.provideContent
import androidx.glance.background
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.ColumnScope
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.width
import androidx.glance.text.FontFamily
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import kotlinx.coroutines.flow.first

/**
 * Growth-stage home-screen widget (#2796) — the simplified port of the web
 * Plant module's 7-stage progression (thresholds
 * [PLANT_STAGE_THRESHOLDS]). Glance cannot rasterize the Plant SVG, so the
 * stage is a 7-segment bar: gold segments are reached stages, the dim
 * remainder is still to grow. Galaxy/Mountain/City/Orbit alternates are
 * Phase 2.
 *
 * Tap → Today tab; the refresh chip re-pulls via [RefreshWidgetsAction].
 */
class PlantStageWidget : GlanceAppWidget() {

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
            WidgetHeader("GROWTH")
            WidgetEmptyHint()
            return
        }
        WidgetHeader("GROWTH") {
            Text(
                text = "STAGE ${snap.plantStage + 1}/${PLANT_STAGE_NAMES.size}",
                style = TextStyle(
                    color = WidgetColors.textSecondary,
                    fontSize = 10.sp,
                    fontWeight = FontWeight.Medium,
                    fontFamily = FontFamily.Monospace,
                ),
            )
        }
        Spacer(GlanceModifier.defaultWeight())
        Text(
            text = snap.stageLabel.uppercase(),
            style = TextStyle(
                color = WidgetColors.accent,
                fontSize = 22.sp,
                fontWeight = FontWeight.Bold,
                fontFamily = FontFamily.Monospace,
            ),
            maxLines = 1,
        )
        Spacer(GlanceModifier.height(10.dp))
        StageBar(currentStage = snap.plantStage)
        Spacer(GlanceModifier.height(8.dp))
        Text(
            text = snap.xpToNextStage
                ?.let { "${it.xpFormat()} XP TO NEXT STAGE" }
                ?: "FULLY GROWN",
            style = TextStyle(
                color = WidgetColors.textMuted,
                fontSize = 10.sp,
                fontFamily = FontFamily.Monospace,
            ),
        )
        Spacer(GlanceModifier.defaultWeight())
    }

    /** Seven equal segments; reached stages (and the current one) are gold,
     *  future stages sit on the muted track color. */
    @androidx.compose.runtime.Composable
    private fun StageBar(currentStage: Int) {
        Row(
            modifier = GlanceModifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            repeat(PLANT_STAGE_NAMES.size) { index ->
                if (index > 0) Spacer(GlanceModifier.width(4.dp))
                Box(
                    modifier = GlanceModifier
                        .defaultWeight()
                        .height(if (index == currentStage) 10.dp else 6.dp)
                        .cornerRadius(3.dp)
                        .background(
                            if (index <= currentStage) WidgetColors.accent
                            else WidgetColors.track,
                        ),
                ) {}
            }
        }
    }
}

class PlantStageWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = PlantStageWidget()
}
