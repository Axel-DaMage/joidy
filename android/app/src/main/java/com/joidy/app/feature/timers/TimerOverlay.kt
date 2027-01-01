package com.joidy.app.feature.timers

import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SmallFloatingActionButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle

/**
 * Floating timer affordance over every tab (#2738) — the feature's UI
 * surface, since it owns no bottom-nav tab.
 *
 *  - Idle    → a small FAB that opens the timer destination.
 *  - Running → a live countdown chip; tap opens the timer destination.
 *  - Done    → a "finished" chip until the state is acknowledged.
 */
@Composable
fun BoxScope.TimerOverlay(
    controller: TimerController,
    onOpenTimer: () -> Unit,
) {
    val status by controller.status.collectAsStateWithLifecycle()
    val alignment = Alignment.BottomEnd
    when (val s = status) {
        TimerStatus.Idle -> SmallFloatingActionButton(
            onClick = onOpenTimer,
            modifier = Modifier
                .align(alignment)
                .padding(16.dp),
            containerColor = MaterialTheme.colorScheme.surfaceVariant,
        ) {
            Icon(Icons.Filled.PlayArrow, contentDescription = "Timer")
        }

        is TimerStatus.Running -> FilledTonalButton(
            onClick = onOpenTimer,
            modifier = Modifier
                .align(alignment)
                .padding(16.dp),
        ) {
            Text("${s.timer.label} ${TimerNotifications.formatRemaining(s.remainingMs)}")
        }

        is TimerStatus.Done -> FilledTonalButton(
            onClick = onOpenTimer,
            modifier = Modifier
                .align(alignment)
                .padding(16.dp),
        ) {
            Text("${s.timer.label} finished")
        }
    }
}
