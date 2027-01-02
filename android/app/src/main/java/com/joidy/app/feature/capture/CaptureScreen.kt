package com.joidy.app.feature.capture

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.Face
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Star
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ElevatedCard
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.joidy.app.net.ApiFactory

/**
 * Quick-capture surface (#2736): three one-tap actions (note / goal / mood
 * check-in) → a single input → submit. Note and goal are ≤3 taps; a mood
 * check-in is 2 (tap the action, tap a score — the score submits itself,
 * carrying whatever optional note was typed).
 *
 * [deepLink] carries a `joidy-capture://<kind>` URI from a launcher shortcut
 * ([CaptureShortcuts]); it is consumed once so tab switches don't re-fire it.
 */
@Composable
fun CaptureScreen(
    apiFactory: ApiFactory,
    outbox: CaptureOutbox,
    deepLink: String? = null,
    onDeepLinkConsumed: () -> Unit = {},
) {
    val vm: CaptureViewModel = viewModel(
        factory = viewModelFactory {
            initializer { CaptureViewModel(apiFactory, outbox) }
        },
    )
    val submitting by vm.submitting.collectAsStateWithLifecycle()
    val outboxEntries by vm.outboxEntries.collectAsStateWithLifecycle()

    var selected by remember { mutableStateOf<CaptureKind?>(null) }
    var text by remember { mutableStateOf("") }
    var moodNote by remember { mutableStateOf("") }
    val snackbar = remember { SnackbarHostState() }
    val focusRequester = remember { FocusRequester() }

    LaunchedEffect(deepLink) {
        val kind = CaptureShortcuts.kindFor(deepLink)
        if (kind != null) selected = kind
        if (deepLink != null) onDeepLinkConsumed()
    }

    LaunchedEffect(Unit) {
        vm.events.collect { event ->
            when (event) {
                is CaptureViewModel.CaptureEvent.Saved -> {
                    selected = null
                    text = ""
                    moodNote = ""
                    snackbar.showSnackbar(event.message)
                }
                // Offline (#2777): the capture is queued in the local outbox
                // and the input clears as if saved — the entry below shows
                // it is pending, not yet on the server.
                CaptureViewModel.CaptureEvent.Queued -> {
                    selected = null
                    text = ""
                    moodNote = ""
                    snackbar.showSnackbar("Offline — queued. Will send when you're back online.")
                }
                CaptureViewModel.CaptureEvent.Failed -> snackbar.showSnackbar(
                    "Couldn't reach the server — nothing was saved. Try again.",
                )
            }
        }
    }

    LaunchedEffect(selected) {
        if (selected == CaptureKind.NOTE || selected == CaptureKind.GOAL) {
            focusRequester.requestFocus()
        }
    }

    Box(Modifier.fillMaxSize()) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text("Quick capture", style = MaterialTheme.typography.headlineSmall)
            Text(
                "One tap to log it — it lands in your Joidy inbox.",
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Spacer(Modifier.height(4.dp))

            CaptureActionRow(
                icon = Icons.Filled.Edit,
                title = "New note",
                selected = selected == CaptureKind.NOTE,
                onClick = { selected = CaptureKind.NOTE },
            )
            CaptureActionRow(
                icon = Icons.Filled.Star,
                title = "New goal",
                selected = selected == CaptureKind.GOAL,
                onClick = { selected = CaptureKind.GOAL },
            )
            CaptureActionRow(
                icon = Icons.Filled.Face,
                title = "Mood check-in",
                selected = selected == CaptureKind.MOOD,
                onClick = { selected = CaptureKind.MOOD },
            )

            when (selected) {
                CaptureKind.NOTE -> TextCaptureInput(
                    value = text,
                    onValueChange = { text = it },
                    label = "What's on your mind?",
                    minLines = 3,
                    submitting = submitting,
                    submitLabel = "Save note",
                    focusRequester = focusRequester,
                    onSubmit = { vm.submitNote(text) },
                )

                CaptureKind.GOAL -> TextCaptureInput(
                    value = text,
                    onValueChange = { text = it },
                    label = "Goal title",
                    minLines = 1,
                    submitting = submitting,
                    submitLabel = "Save goal",
                    focusRequester = focusRequester,
                    onSubmit = { vm.submitGoal(text) },
                )

                CaptureKind.MOOD -> MoodCaptureInput(
                    note = moodNote,
                    onNoteChange = { moodNote = it },
                    submitting = submitting,
                    onScore = { score -> vm.submitMood(score, moodNote) },
                )

                null -> Unit
            }

            if (outboxEntries.isNotEmpty()) {
                Spacer(Modifier.height(8.dp))
                OutboxSection(
                    entries = outboxEntries,
                    onRetry = vm::retryEntry,
                    onRemove = vm::removeEntry,
                )
            }
        }
        SnackbarHost(snackbar, Modifier.align(Alignment.BottomCenter))
    }
}

@Composable
private fun CaptureActionRow(
    icon: ImageVector,
    title: String,
    selected: Boolean,
    onClick: () -> Unit,
) {
    ElevatedCard(onClick = onClick, modifier = Modifier.fillMaxWidth()) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(16.dp),
            horizontalArrangement = Arrangement.spacedBy(16.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(icon, contentDescription = null, tint = MaterialTheme.colorScheme.primary)
            Text(title, style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f))
            if (selected) {
                Icon(Icons.Filled.Check, contentDescription = "Selected", tint = MaterialTheme.colorScheme.primary)
            }
        }
    }
}

/** Queued + failed captures (#2777): honest state for every offline write —
 *  pending sends itself on reconnect; failed ones wait for a manual retry or
 *  delete. */
@Composable
private fun OutboxSection(
    entries: List<CaptureOutbox.Entry>,
    onRetry: (String) -> Unit,
    onRemove: (String) -> Unit,
) {
    Text(
        "Outbox",
        style = MaterialTheme.typography.titleMedium,
        modifier = Modifier.semantics { heading() },
    )
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        entries.forEach { entry ->
            ElevatedCard(Modifier.fillMaxWidth()) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(start = 16.dp, top = 4.dp, bottom = 4.dp, end = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(Modifier.weight(1f)) {
                        Text(
                            entry.label,
                            style = MaterialTheme.typography.bodyMedium,
                            maxLines = 1,
                        )
                        Text(
                            when (entry.status) {
                                CaptureOutbox.Status.PENDING ->
                                    "Queued — will send when you're back online"
                                CaptureOutbox.Status.FAILED ->
                                    entry.lastError?.let { "Failed — $it" } ?: "Failed to send"
                            },
                            style = MaterialTheme.typography.bodySmall,
                            color = when (entry.status) {
                                CaptureOutbox.Status.PENDING -> MaterialTheme.colorScheme.onSurfaceVariant
                                CaptureOutbox.Status.FAILED -> MaterialTheme.colorScheme.error
                            },
                        )
                    }
                    if (entry.status == CaptureOutbox.Status.FAILED) {
                        IconButton(onClick = { onRetry(entry.id) }) {
                            Icon(
                                Icons.Filled.Refresh,
                                contentDescription = "Retry",
                                tint = MaterialTheme.colorScheme.primary,
                            )
                        }
                    }
                    IconButton(onClick = { onRemove(entry.id) }) {
                        Icon(
                            Icons.Filled.Close,
                            contentDescription = "Discard",
                            tint = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun TextCaptureInput(
    value: String,
    onValueChange: (String) -> Unit,
    label: String,
    minLines: Int,
    submitting: Boolean,
    submitLabel: String,
    focusRequester: FocusRequester,
    onSubmit: () -> Unit,
) {
    OutlinedTextField(
        value = value,
        onValueChange = onValueChange,
        label = { Text(label) },
        minLines = minLines,
        enabled = !submitting,
        modifier = Modifier
            .fillMaxWidth()
            .focusRequester(focusRequester),
    )
    Button(
        onClick = onSubmit,
        enabled = !submitting && value.isNotBlank(),
        modifier = Modifier.fillMaxWidth(),
    ) {
        if (submitting) {
            CircularProgressIndicator(
                modifier = Modifier.size(18.dp),
                strokeWidth = 2.dp,
                color = MaterialTheme.colorScheme.onPrimary,
            )
            Spacer(Modifier.size(8.dp))
        }
        Text(submitLabel)
    }
}

@Composable
private fun MoodCaptureInput(
    note: String,
    onNoteChange: (String) -> Unit,
    submitting: Boolean,
    onScore: (Int) -> Unit,
) {
    Text(
        "How are you feeling? Tapping a score logs it.",
        style = MaterialTheme.typography.bodyMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        for (score in 1..5) {
            OutlinedButton(
                onClick = { onScore(score) },
                enabled = !submitting,
                // 48dp minimum touch target (#2779) — OutlinedButton's
                // default height is only 40dp.
                modifier = Modifier
                    .weight(1f)
                    .heightIn(min = 48.dp),
            ) {
                Text("$score")
            }
        }
    }
    OutlinedTextField(
        value = note,
        onValueChange = onNoteChange,
        label = { Text("Optional note") },
        singleLine = true,
        enabled = !submitting,
        modifier = Modifier.fillMaxWidth(),
    )
    if (submitting) {
        Row(
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            CircularProgressIndicator(modifier = Modifier.size(16.dp), strokeWidth = 2.dp)
            Text("Logging mood…", style = MaterialTheme.typography.bodySmall)
        }
    }
}
