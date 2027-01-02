package com.joidy.app.feature.update

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import com.joidy.app.BuildConfig
import com.joidy.app.ui.components.JoidyButton
import com.joidy.app.data.KnownUpdate

/**
 * "Update available" prompt (#2780). Follows the ThemeSettingsDialog pattern —
 * a plain AlertDialog rendered by AppShell when UpdateChecker.pending emits.
 *
 * "Download APK" hands the release asset URL to the browser via ACTION_VIEW:
 * the download and the package installer (including the unknown-sources
 * prompt) are Android's job, so the app never needs REQUEST_INSTALL_PACKAGES.
 */
@Composable
fun UpdateDialog(
    update: KnownUpdate,
    onClose: (skipThisVersion: Boolean) -> Unit,
) {
    val context = LocalContext.current
    var skipThis by remember { mutableStateOf(false) }

    fun openDownload() {
        runCatching {
            context.startActivity(
                Intent(Intent.ACTION_VIEW, Uri.parse(update.apkUrl)),
            )
        }.onFailure {
            // No browser / malformed URL — fall back to the release page.
            runCatching {
                context.startActivity(
                    Intent(Intent.ACTION_VIEW, Uri.parse(update.releaseUrl)),
                )
            }
        }
    }

    AlertDialog(
        onDismissRequest = { onClose(skipThis) },
        title = { Text("Update available") },
        text = {
            Column {
                Text(
                    "Joidy ${update.version} is available — you're on " +
                        BuildConfig.JOIDY_VERSION_NAME + ".",
                )
                if (update.notes.isNotBlank()) {
                    Text(
                        "What's new",
                        style = MaterialTheme.typography.titleSmall,
                        modifier = Modifier.padding(top = 12.dp),
                    )
                    Text(
                        update.notes,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier
                            .padding(top = 4.dp)
                            .heightIn(max = 200.dp)
                            .verticalScroll(rememberScrollState()),
                    )
                }
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(top = 8.dp)
                        .toggleable(
                            value = skipThis,
                            onValueChange = { skipThis = it },
                            role = Role.Checkbox,
                        )
                        .padding(vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Checkbox(checked = skipThis, onCheckedChange = null)
                    Text(
                        "Don't remind me for this version",
                        Modifier.padding(start = 8.dp),
                    )
                }
            }
        },
        confirmButton = {
            JoidyButton(
                compact = true,
                onClick = {
                    openDownload()
                    onClose(skipThis)
                },
            ) { Text("Download APK") }
        },
        dismissButton = {
            TextButton(onClick = { onClose(skipThis) }) { Text("Later") }
        },
    )
}
