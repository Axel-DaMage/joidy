package com.joidy.app.feature.lock

import android.content.Intent
import android.provider.Settings
import androidx.biometric.BiometricManager
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.joidy.app.data.LockStore
import kotlinx.coroutines.launch

private const val ALLOWED_AUTHENTICATORS =
    BiometricManager.Authenticators.BIOMETRIC_STRONG or
        BiometricManager.Authenticators.DEVICE_CREDENTIAL

/**
 * App lock settings (#2778): the opt-in toggle. Opened from the shell's
 * top-bar menu next to Appearance — same pattern as [ThemeSettingsDialog].
 * When nothing is enrolled the switch is disabled with an explanation and a
 * link to system security settings instead of arming a gate that can never
 * open.
 */
@Composable
fun LockSettingsDialog(store: LockStore, onDismiss: () -> Unit) {
    val enabled by store.enabled.collectAsStateWithLifecycle(initialValue = false)
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    val canAuthenticate = remember {
        BiometricManager.from(context)
            .canAuthenticate(ALLOWED_AUTHENTICATORS) == BiometricManager.BIOMETRIC_SUCCESS
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("App lock") },
        text = {
            Column {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(Modifier.weight(1f)) {
                        Text("Require unlock")
                        Text(
                            if (canAuthenticate) {
                                "Fingerprint, face or device PIN on launch " +
                                    "and after 5 min in background"
                            } else {
                                "No screen lock or biometrics enrolled on " +
                                    "this device"
                            },
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    Switch(
                        checked = enabled,
                        onCheckedChange = {
                            scope.launch { store.setEnabled(it) }
                        },
                        enabled = canAuthenticate,
                    )
                }
                if (!canAuthenticate) {
                    TextButton(
                        onClick = {
                            runCatching {
                                context.startActivity(
                                    Intent(Settings.ACTION_SECURITY_SETTINGS),
                                )
                            }
                        },
                        modifier = Modifier.padding(top = 8.dp),
                    ) {
                        Text("Open security settings")
                    }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onDismiss) { Text("Done") }
        },
    )
}
