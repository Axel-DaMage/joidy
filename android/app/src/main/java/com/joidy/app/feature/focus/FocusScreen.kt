package com.joidy.app.feature.focus

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.InputChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.viewModelFactory
import androidx.lifecycle.viewmodel.initializer
import kotlinx.coroutines.delay

/**
 * Focus Mode tab (#2735). Owns nothing durable — [FocusController] is the
 * state machine, [FocusService] does the enforcing; this screen drives them
 * and renders grants, the session timer and the allowlist.
 */
@Composable
fun FocusScreen(onOpenPermissions: (() -> Unit)? = null) {
    val context = LocalContext.current
    val app = context.applicationContext
    val vm: FocusViewModel = viewModel(
        factory = viewModelFactory {
            initializer { FocusViewModel(FocusController.get(app)) }
        },
    )
    val state by vm.state.collectAsStateWithLifecycle()
    val grants by vm.grants.collectAsStateWithLifecycle()

    // Grants change in system settings — re-check every time we resume.
    LifecycleResumeEffect(Unit) {
        vm.refreshGrants(context)
        onPauseOrDispose { }
    }

    // 1s ticker for the on-screen timer — the HUD notification uses a
    // chronometer instead, so no work happens while the screen is away.
    var nowMs by remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(state.active?.sessionId) {
        while (true) {
            nowMs = System.currentTimeMillis()
            delay(1_000)
        }
    }

    // Abandon confirm — triggered from the HUD action or the in-app button.
    if (state.abandonConfirmRequested) {
        AlertDialog(
            onDismissRequest = vm::dismissAbandon,
            title = { Text("Abandon focus session?") },
            text = {
                Text("The session is recorded as abandoned — clean-session XP is lost.")
            },
            confirmButton = {
                TextButton(onClick = vm::confirmAbandon) {
                    Text("Abandon", color = MaterialTheme.colorScheme.error)
                }
            },
            dismissButton = {
                TextButton(onClick = vm::dismissAbandon) { Text("Keep focusing") }
            },
        )
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Text("Focus", style = MaterialTheme.typography.headlineLarge)

        state.error?.let {
            Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium)
        }

        state.lastFinishedStatus?.let { status ->
            FinishedBanner(
                status = status,
                xp = state.lastFinishedXp,
                onDismiss = vm::dismissFinished,
            )
        }

        if (!grants.allGranted) {
            GrantsCard(
                grants,
                context,
                onChanged = { vm.refreshGrants(context) },
                onOpenPermissions = onOpenPermissions,
            )
        }

        val session = state.active
        if (session == null) {
            IdleContent(state = state, vm = vm)
        } else {
            ActiveContent(
                session = session,
                state = state,
                grants = grants,
                nowMs = nowMs,
                vm = vm,
            )
        }

        AllowlistCard(state = state, vm = vm)
    }
}

// ── Finished-session banner ──────────────────────────────────────────────────

@Composable
private fun FinishedBanner(status: String, xp: Int, onDismiss: () -> Unit) {
    Card(
        colors = CardDefaults.cardColors(
            containerColor = MaterialTheme.colorScheme.surfaceVariant,
        ),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Row(
            modifier = Modifier.padding(16.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Column(Modifier.weight(1f)) {
                Text(
                    if (status == FocusController.STATUS_COMPLETED) "Session completed" else "Session abandoned",
                    style = MaterialTheme.typography.titleSmall,
                )
                if (xp > 0) {
                    Text(
                        "+$xp XP — clean session",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.primary,
                    )
                }
            }
            TextButton(onClick = onDismiss) { Text("OK") }
        }
    }
}

// ── Permission grants ────────────────────────────────────────────────────────

@Composable
private fun GrantsCard(
    grants: FocusGrants,
    context: Context,
    onChanged: () -> Unit,
    onOpenPermissions: (() -> Unit)? = null,
) {
    val notifLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { onChanged() }

    Card(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text("Permissions for full Focus Mode", style = MaterialTheme.typography.titleSmall)

            GrantRow(
                title = "Do Not Disturb access",
                rationale = "Silences the phone while you focus; your previous setting is restored when the session ends.",
                granted = grants.dnd,
                onGrant = {
                    runCatching { context.startActivity(FocusPermissions.dndSettingsIntent()) }
                },
            )
            GrantRow(
                title = "Usage access",
                rationale = "Lets Joidy see which app is in front to detect distractions.",
                granted = grants.usageAccess,
                onGrant = {
                    runCatching { context.startActivity(FocusPermissions.usageAccessSettingsIntent()) }
                },
            )
            GrantRow(
                title = "Notifications",
                rationale = "Session timer HUD and distraction nags.",
                granted = grants.notifications,
                onGrant = {
                    val runtimeGranted = Build.VERSION.SDK_INT < 33 ||
                        ContextCompat.checkSelfPermission(
                            context, Manifest.permission.POST_NOTIFICATIONS,
                        ) == PackageManager.PERMISSION_GRANTED
                    if (!runtimeGranted) {
                        notifLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
                    } else {
                        runCatching {
                            context.startActivity(FocusPermissions.notificationSettingsIntent(context))
                        }
                    }
                },
            )
            Text(
                "Everything degrades gracefully — a session still syncs and finishes without any of these.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (onOpenPermissions != null) {
                TextButton(onClick = onOpenPermissions) {
                    Text("Manage all permissions")
                }
            }
        }
    }
}

@Composable
private fun GrantRow(
    title: String,
    rationale: String,
    granted: Boolean,
    onGrant: () -> Unit,
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Icon(
            if (granted) Icons.Filled.Check else Icons.Filled.Warning,
            contentDescription = null,
            tint = if (granted) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error,
        )
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyMedium)
            if (!granted) {
                Text(
                    rationale,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
        if (!granted) {
            TextButton(onClick = onGrant) { Text("Grant") }
        }
    }
}

// ── Idle state ───────────────────────────────────────────────────────────────

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun IdleContent(state: FocusState, vm: FocusViewModel) {
    val plannedOptions = listOf(15, 25, 45, 60, 90)
    var planned by remember { mutableStateOf(25) }

    Card(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text("Start a focus session", style = MaterialTheme.typography.titleSmall)
            Text(
                "Do Not Disturb turns on and distracting apps trigger a nag — synced with the server.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                plannedOptions.forEach { minutes ->
                    FilterChip(
                        selected = planned == minutes,
                        onClick = { planned = minutes },
                        label = { Text("$minutes min") },
                    )
                }
            }
            Button(
                onClick = { vm.start(planned) },
                enabled = !state.busy,
                modifier = Modifier.fillMaxWidth(),
            ) {
                Icon(Icons.Filled.PlayArrow, contentDescription = null)
                Text(if (state.busy) "Starting…" else "Start focus")
            }
        }
    }
}

// ── Active session ───────────────────────────────────────────────────────────

@Composable
private fun ActiveContent(
    session: ActiveFocusSession,
    state: FocusState,
    grants: FocusGrants,
    nowMs: Long,
    vm: FocusViewModel,
) {
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text(
                if (session.paused) "Paused" else "Focusing",
                style = MaterialTheme.typography.titleSmall,
            )
            Text(
                FocusNotifications.formatElapsed(session.elapsedMs(nowMs)),
                style = MaterialTheme.typography.displaySmall,
            )
            Text(
                "${state.distractionCount} distraction(s) · goal ${session.plannedMinutes} min",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )

            state.lastDistractingPackage?.let {
                Text(
                    "Distracted by $it — come back.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.error,
                )
            }

            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                AssistChip(
                    onClick = {},
                    enabled = false,
                    label = { Text(if (grants.dnd) "DND on" else "DND off") },
                )
                AssistChip(
                    onClick = {},
                    enabled = false,
                    label = { Text(if (grants.usageAccess) "Watching apps" else "No app watch") },
                )
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                OutlinedButton(
                    onClick = vm::togglePause,
                    enabled = !state.busy,
                    modifier = Modifier.weight(1f),
                ) {
                    Text(if (session.paused) "Resume" else "Pause")
                }
                if (state.lastDistractingPackage != null) {
                    OutlinedButton(
                        onClick = vm::imBack,
                        enabled = !state.busy,
                        modifier = Modifier.weight(1f),
                    ) {
                        Icon(Icons.Filled.Refresh, contentDescription = null)
                        Text("I'm back")
                    }
                }
            }
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Button(
                    onClick = vm::finishCompleted,
                    enabled = !state.busy,
                    modifier = Modifier.weight(1f),
                ) {
                    Icon(Icons.Filled.Check, contentDescription = null)
                    Text("Finish")
                }
                OutlinedButton(
                    onClick = vm::requestAbandon,
                    enabled = !state.busy,
                    modifier = Modifier.weight(1f),
                ) {
                    Text("Abandon", color = MaterialTheme.colorScheme.error)
                }
            }
        }
    }
}

// ── Allowlist ────────────────────────────────────────────────────────────────

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun AllowlistCard(state: FocusState, vm: FocusViewModel) {
    var newPackage by remember { mutableStateOf("") }

    Card(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text("Allowed apps", style = MaterialTheme.typography.titleSmall)
            Text(
                "Apps that never count as distractions. Keep it minimal — e.g. your dialer.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                state.allowlist.forEach { pkg ->
                    InputChip(
                        selected = false,
                        onClick = { vm.removeAllowlist(pkg) },
                        label = { Text(pkg.substringAfterLast('.')) },
                        trailingIcon = {
                            Icon(
                                Icons.Filled.Close,
                                contentDescription = "Remove",
                                modifier = Modifier.size(16.dp),
                            )
                        },
                    )
                }
            }
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                OutlinedTextField(
                    value = newPackage,
                    onValueChange = { newPackage = it },
                    label = { Text("package.name") },
                    singleLine = true,
                    modifier = Modifier.weight(1f),
                )
                TextButton(
                    onClick = {
                        vm.addAllowlist(newPackage)
                        newPackage = ""
                    },
                    enabled = newPackage.isNotBlank(),
                ) {
                    Text("Add")
                }
            }
        }
    }
}
