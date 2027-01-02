package com.joidy.app.feature.capture

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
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
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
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
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.joidy.app.net.ApiFactory
import com.joidy.app.sync.STATUS_CONFLICTED
import com.joidy.app.sync.STATUS_FAILED
import com.joidy.app.sync.STATUS_PENDING
import com.joidy.app.sync.SyncEngine
import com.joidy.app.sync.SyncMutationEntity
import com.joidy.app.ui.components.JoidyButton
import com.joidy.app.ui.components.JoidyButtonVariant
import com.joidy.app.ui.components.JoidyCard
import com.joidy.app.ui.components.JoidySectionHeader
import com.joidy.app.ui.components.JoidyTextField
import com.joidy.app.ui.theme.joidy

/**
 * Quick-capture surface (#2736): three one-tap actions (note / goal / mood
 * check-in) → a single input → submit. Note and goal are ≤3 taps; a mood
 * check-in is 2 (tap the action, tap a score — the score submits itself,
 * carrying whatever optional note was typed).
 *
 * [deepLink] carries a `joidy-capture://<kind>` URI from a launcher shortcut
 * ([CaptureShortcuts]); it is consumed once so tab switches don't re-fire it.
 * [onViewAllNotes] jumps to the notes tab (#2795); null hides the link.
 */
@Composable
fun CaptureScreen(
    apiFactory: ApiFactory,
    sync: SyncEngine,
    deepLink: String? = null,
    onDeepLinkConsumed: () -> Unit = {},
    onViewAllNotes: (() -> Unit)? = null,
) {
    val vm: CaptureViewModel = viewModel(
        factory = viewModelFactory {
            initializer { CaptureViewModel(apiFactory, sync) }
        },
    )
    val submitting by vm.submitting.collectAsStateWithLifecycle()
    val queueEntries by vm.queueEntries.collectAsStateWithLifecycle()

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

            if (queueEntries.isNotEmpty()) {
                Spacer(Modifier.height(8.dp))
                OutboxSection(
                    entries = queueEntries,
                    onRetry = vm::retryEntry,
                    onRemove = vm::removeEntry,
                )
            }

            if (onViewAllNotes != null) {
                Spacer(Modifier.height(8.dp))
                JoidyButton(
                    onClick = onViewAllNotes,
                    variant = JoidyButtonVariant.Ghost,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Text("View all notes")
                }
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
    JoidyCard(onClick = onClick, modifier = Modifier.fillMaxWidth()) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(16.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(icon, contentDescription = null, tint = joidy().accent)
            Text(title, style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f))
            if (selected) {
                Icon(Icons.Filled.Check, contentDescription = "Selected", tint = joidy().accent)
            }
        }
    }
}

/** Queued + failed + conflicted writes (#2794, queue generalized from the
 *  #2777 outbox): honest state for every offline write — pending sends itself
 *  on reconnect; failed ones wait for a manual retry or discard; conflicts
 *  are resolved from the top-bar menu. */
@Composable
private fun OutboxSection(
    entries: List<SyncMutationEntity>,
    onRetry: (Long) -> Unit,
    onRemove: (Long) -> Unit,
) {
    JoidySectionHeader(title = "Outbox")
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        entries.forEach { entry ->
            JoidyCard(compact = true, modifier = Modifier.fillMaxWidth()) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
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
                                STATUS_PENDING ->
                                    "Queued — will send when you're back online"
                                STATUS_FAILED ->
                                    entry.lastError?.let { "Failed — $it" } ?: "Failed to send"
                                STATUS_CONFLICTED ->
                                    "Conflict — resolve from the Joidy menu"
                                else -> "Queued"
                            },
                            style = MaterialTheme.typography.bodySmall,
                            color = when (entry.status) {
                                STATUS_PENDING -> MaterialTheme.colorScheme.onSurfaceVariant
                                else -> MaterialTheme.colorScheme.error
                            },
                        )
                    }
                    if (entry.status == STATUS_FAILED) {
                        IconButton(onClick = { onRetry(entry.id) }) {
                            Icon(
                                Icons.Filled.Refresh,
                                contentDescription = "Retry",
                                tint = MaterialTheme.colorScheme.primary,
                            )
                        }
                    }
                    if (entry.status != STATUS_CONFLICTED) {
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
    JoidyTextField(
        value = value,
        onValueChange = onValueChange,
        label = { Text(label) },
        minLines = minLines,
        enabled = !submitting,
        modifier = Modifier
            .fillMaxWidth()
            .focusRequester(focusRequester),
    )
    JoidyButton(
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
            JoidyButton(
                onClick = { onScore(score) },
                variant = JoidyButtonVariant.Outline,
                enabled = !submitting,
                // 48dp minimum touch target (#2779).
                modifier = Modifier.weight(1f),
            ) {
                Text("$score")
            }
        }
    }
    JoidyTextField(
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
