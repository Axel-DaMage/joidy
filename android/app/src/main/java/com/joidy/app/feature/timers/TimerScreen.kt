package com.joidy.app.feature.timers

import android.Manifest
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.joidy.app.ui.components.JoidyButton
import com.joidy.app.ui.components.JoidyButtonVariant
import com.joidy.app.ui.theme.GeistMonoFamily

/**
 * Timer destination (#2738) — hidden nav route "timer", reached via
 * notification deep-links and the overlay chip; not a bottom-nav tab.
 */
@Composable
fun TimerScreen(controller: TimerController) {
    val status by controller.status.collectAsStateWithLifecycle()

    // POST_NOTIFICATIONS is a runtime permission on API 33+ — asked on the
    // first visit to the surface that needs it.
    val permissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { }
    LaunchedEffect(Unit) {
        if (Build.VERSION.SDK_INT >= 33) {
            permissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(24.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        when (val s = status) {
            is TimerStatus.Running -> {
                Text(
                    TimerNotifications.formatRemaining(s.remainingMs),
                    // Timers read in mono — the web's .mono clock face.
                    style = MaterialTheme.typography.displayLarge
                        .copy(fontFamily = GeistMonoFamily),
                )
                Text(
                    s.timer.label,
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Row(
                    modifier = Modifier.padding(top = 24.dp),
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    JoidyButton(
                        variant = JoidyButtonVariant.Outline,
                        onClick = { controller.extendTimer(5) },
                    ) { Text("+5 min") }
                    JoidyButton(onClick = { controller.stopTimer() }) {
                        Text("Stop")
                    }
                }
            }

            is TimerStatus.Done -> {
                Text("Time's up", style = MaterialTheme.typography.headlineMedium)
                Text(
                    "${s.timer.label} session finished",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    textAlign = TextAlign.Center,
                )
                Row(
                    modifier = Modifier.padding(top = 24.dp),
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    JoidyButton(
                        variant = JoidyButtonVariant.Outline,
                        onClick = { controller.startTimer(5, "Snooze", bindSession = false) },
                    ) { Text("Snooze 5m") }
                    JoidyButton(onClick = { controller.markDone() }) {
                        Text("Mark done")
                    }
                }
            }

            TimerStatus.Idle -> {
                Text("Focus timer", style = MaterialTheme.typography.headlineMedium)
                Text(
                    "Countdown persists in a notification and survives screen-off and app swipe-away.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.padding(top = 8.dp),
                )
                Row(
                    modifier = Modifier
                        .padding(top = 24.dp)
                        .fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(12.dp, Alignment.CenterHorizontally),
                ) {
                    JoidyButton(onClick = { controller.startTimer(25, "Focus") }) {
                        Text("25m Focus")
                    }
                    JoidyButton(
                        variant = JoidyButtonVariant.Outline,
                        onClick = { controller.startTimer(5, "Break", bindSession = false) },
                    ) { Text("5m Break") }
                    JoidyButton(
                        variant = JoidyButtonVariant.Outline,
                        onClick = { controller.startTimer(15, "Long break", bindSession = false) },
                    ) { Text("15m") }
                }
            }
        }
    }
}
