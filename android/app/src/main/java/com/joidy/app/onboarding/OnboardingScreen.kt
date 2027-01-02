package com.joidy.app.onboarding

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.joidy.app.onboarding.OnboardingViewModel.UiState
import com.joidy.app.ui.components.JoidyButton
import com.joidy.app.ui.components.JoidyButtonVariant
import com.joidy.app.ui.components.JoidyCard
import com.joidy.app.ui.components.JoidySectionHeader
import com.joidy.app.ui.components.JoidyTextField
import com.joidy.app.ui.components.BrandedLoadingInline

/**
 * Onboarding: QR pairing first (scan the `joidy-pair://` QR shown in web
 * Settings), manual base-URL entry as fallback, and the list of saved server
 * profiles for switching.
 */
@Composable
fun OnboardingScreen(
    viewModel: OnboardingViewModel,
    pendingPairLink: String?,
    onPairLinkConsumed: () -> Unit,
) {
    val uiState by viewModel.uiState.collectAsStateWithLifecycle()
    val profiles by viewModel.profiles.collectAsStateWithLifecycle(initialValue = emptyList())
    var manualMode by remember { mutableStateOf(false) }

    LaunchedEffect(pendingPairLink) {
        pendingPairLink?.let {
            viewModel.onPairLink(it)
            onPairLinkConsumed()
        }
    }

    Scaffold { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .padding(24.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            Text(
                "Joidy",
                style = MaterialTheme.typography.headlineLarge,
                modifier = Modifier.semantics { heading() },
            )
            Text(
                "Connect to your Joidy server",
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )

            // #2772 — the wait to reach the server uses the same branded
            // loading treatment as the launch/install screens.
            when (val s = uiState) {
                is UiState.Validating -> BrandedLoadingInline("Connecting to your Joidy server…")
                is UiState.Error -> Row(
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        s.message,
                        color = MaterialTheme.colorScheme.error,
                        style = MaterialTheme.typography.bodyMedium,
                        modifier = Modifier.weight(1f),
                    )
                    TextButton(onClick = viewModel::dismissError) { Text("Dismiss") }
                }
                else -> Unit
            }

            if (!manualMode) {
                // Primary path — scan the pairing QR from web Settings.
                QrScanner(
                    onResult = viewModel::onPairLink,
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(280.dp),
                )
                Text(
                    "Scan the pairing QR shown in Joidy → Settings",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.fillMaxWidth(),
                )
                JoidyButton(
                    variant = JoidyButtonVariant.Outline,
                    onClick = { manualMode = true },
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Text("Enter server URL manually")
                }
            } else {
                ManualEntry(viewModel = viewModel, busy = uiState is UiState.Validating)
            }

            if (profiles.isNotEmpty()) {
                Spacer(Modifier.height(8.dp))
                JoidySectionHeader(title = "Saved servers")
                LazyColumn(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    items(profiles, key = { it.id }) { profile ->
                        JoidyCard(
                            compact = true,
                            onClick = { viewModel.selectProfile(profile) },
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Column(Modifier.weight(1f)) {
                                    Text(profile.name, style = MaterialTheme.typography.titleSmall)
                                    Text(
                                        profile.baseUrl,
                                        style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    )
                                }
                                TextButton(onClick = { viewModel.removeProfile(profile) }) {
                                    Text("Remove")
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    (uiState as? UiState.CleartextConfirm)?.let { confirm ->
        AlertDialog(
            onDismissRequest = { viewModel.reset() },
            title = { Text("Unencrypted connection") },
            text = {
                Text(
                    "This server URL uses plain HTTP. That's allowed because the " +
                        "host looks private (LAN, .local or tailnet), but traffic " +
                        "isn't encrypted — prefer HTTPS with a tunnel or reverse proxy " +
                        "when exposing Joidy beyond your network.",
                )
            },
            confirmButton = {
                JoidyButton(onClick = { viewModel.confirmCleartext(confirm.pending) }) {
                    Text("Continue over HTTP")
                }
            },
            dismissButton = {
                TextButton(onClick = { viewModel.reset() }) { Text("Cancel") }
            },
        )
    }
}

@Composable
private fun ManualEntry(viewModel: OnboardingViewModel, busy: Boolean) {
    var url by remember { mutableStateOf("") }
    var name by remember { mutableStateOf("") }

    JoidyTextField(
        value = url,
        onValueChange = { url = it },
        label = { Text("Server URL") },
        placeholder = { Text("https://joidy.example.com") },
        singleLine = true,
        modifier = Modifier.fillMaxWidth(),
        enabled = !busy,
    )
    JoidyTextField(
        value = name,
        onValueChange = { name = it },
        label = { Text("Name (optional)") },
        placeholder = { Text("Home LAN") },
        singleLine = true,
        modifier = Modifier.fillMaxWidth(),
        enabled = !busy,
    )
    JoidyButton(
        onClick = { viewModel.submitManualUrl(url, name) },
        enabled = !busy && url.isNotBlank(),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Text("Connect")
    }
}
