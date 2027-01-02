package com.joidy.app.feature.sync

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.joidy.app.sync.SyncMutationEntity
import com.joidy.app.ui.theme.JoidyTextStyles
import com.joidy.app.ui.theme.joidy

/**
 * Minimal honest conflict surface (#2794): every queued write the server
 * refused with 409 — the entity moved past the client's `expected_updated_at`
 * — is listed with a per-item choice. "Keep mine" re-queues the write without
 * the precondition (explicit last-writer-wins); "Keep server's" drops the
 * write and takes the server copy. Nothing resolves silently.
 */
@Composable
fun SyncConflictsDialog(
    conflicts: List<SyncMutationEntity>,
    onKeepMine: (Long) -> Unit,
    onKeepServer: (Long) -> Unit,
    onDismiss: () -> Unit,
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Sync conflicts") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Text(
                    "These changes were edited on the server too. " +
                        "Pick which version wins — the other is discarded.",
                    style = JoidyTextStyles.Caption,
                    color = joidy().textMuted,
                )
                conflicts.forEach { m ->
                    Column(
                        modifier = Modifier.fillMaxWidth(),
                        verticalArrangement = Arrangement.spacedBy(4.dp),
                    ) {
                        Text(m.label, style = MaterialTheme.typography.titleSmall, maxLines = 1)
                        Text(
                            "${m.entityType} · ${m.lastError ?: "Changed on the server"}",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.End,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            TextButton(onClick = { onKeepServer(m.id) }) {
                                Text("Keep server's")
                            }
                            TextButton(onClick = { onKeepMine(m.id) }) {
                                Text("Keep mine", color = MaterialTheme.colorScheme.primary)
                            }
                        }
                    }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onDismiss) { Text("Close") }
        },
    )
}
