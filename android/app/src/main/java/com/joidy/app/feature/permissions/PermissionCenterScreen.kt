package com.joidy.app.feature.permissions

import android.app.Activity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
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
import androidx.compose.ui.unit.dp
import androidx.core.app.ActivityCompat
import androidx.lifecycle.compose.LifecycleResumeEffect

/**
 * Guided permission center (#2784) — every user-actionable manifest
 * permission with a live status chip and a one-by-one grant action. Runtime
 * permissions show an in-app rationale before the system dialog; special
 * access permissions deep-link to their Settings toggle. Reached from the
 * shell overflow menu (route "permissions") and from Focus Mode's grant card.
 */
@Composable
fun PermissionCenterScreen(onBack: () -> Unit) {
    val context = LocalContext.current
    val permissions = remember { AppPermissions.visible() }

    // Status snapshot — refreshed on every ON_RESUME so returning from a
    // Settings screen flips the chips immediately.
    var statuses by remember { mutableStateOf(AppPermissions.snapshot(context)) }
    LifecycleResumeEffect(Unit) {
        statuses = AppPermissions.snapshot(context)
        onPauseOrDispose { }
    }

    // Runtime request flow: rationale dialog first, system dialog second.
    var pendingRationale by remember { mutableStateOf<AppPermission?>(null) }
    var pendingRequest by remember { mutableStateOf<AppPermission?>(null) }
    // Runtime permission ids whose system dialog was permanently dismissed —
    // their action becomes "Open settings" instead of "Allow".
    var settingsOnlyIds by remember { mutableStateOf(setOf<String>()) }
    val runtimeLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        val perm = pendingRequest
        pendingRequest = null
        statuses = AppPermissions.snapshot(context)
        if (!granted && perm != null) {
            val activity = context as? Activity
            // In a result callback, shouldShowRequestPermissionRationale ==
            // false means the user picked "don't ask again" — the system
            // dialog will never show again for this permission.
            val permanentlyDenied = activity != null &&
                !ActivityCompat.shouldShowRequestPermissionRationale(
                    activity,
                    perm.runtimePermission ?: "",
                )
            if (permanentlyDenied) settingsOnlyIds = settingsOnlyIds + perm.id
        }
    }

    pendingRationale?.let { perm ->
        AlertDialog(
            onDismissRequest = { pendingRationale = null },
            title = { Text(perm.title) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(perm.rationale)
                    Text(
                        perm.manifestName,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            },
            confirmButton = {
                TextButton(
                    onClick = {
                        pendingRationale = null
                        pendingRequest = perm
                        perm.runtimePermission?.let { runtimeLauncher.launch(it) }
                    },
                ) { Text("Continue") }
            },
            dismissButton = {
                TextButton(onClick = { pendingRationale = null }) { Text("Not now") }
            },
        )
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) {
                Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "Back")
            }
            Text("Permissions", style = MaterialTheme.typography.headlineLarge)
        }
        Text(
            "Everything degrades gracefully — nothing here is requested in bulk " +
                "and every grant can be revoked from system Settings.",
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )

        PermissionSection(
            header = "Required for core features",
            permissions = permissions.filter { it.need == PermissionNeed.REQUIRED },
            statuses = statuses,
            settingsOnlyIds = settingsOnlyIds,
            onRequest = { pendingRationale = it },
            onOpenSettings = { perm ->
                perm.settingsIntent?.let { runCatching { context.startActivity(it(context)) } }
            },
        )
        PermissionSection(
            header = "Optional — improves features",
            permissions = permissions.filter { it.need == PermissionNeed.OPTIONAL },
            statuses = statuses,
            settingsOnlyIds = settingsOnlyIds,
            onRequest = { pendingRationale = it },
            onOpenSettings = { perm ->
                perm.settingsIntent?.let { runCatching { context.startActivity(it(context)) } }
            },
        )

        Text(
            "Granted automatically",
            style = MaterialTheme.typography.titleSmall,
            modifier = Modifier.padding(top = 8.dp),
        )
        Card(modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.padding(16.dp)) {
                AppPermissions.AUTOMATIC_PERMISSIONS.forEachIndexed { i, (name, why) ->
                    if (i > 0) HorizontalDivider(modifier = Modifier.padding(vertical = 8.dp))
                    Text(name, style = MaterialTheme.typography.bodyMedium)
                    Text(
                        why,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        }
    }
}

@Composable
private fun PermissionSection(
    header: String,
    permissions: List<AppPermission>,
    statuses: Map<String, Boolean>,
    settingsOnlyIds: Set<String>,
    onRequest: (AppPermission) -> Unit,
    onOpenSettings: (AppPermission) -> Unit,
) {
    if (permissions.isEmpty()) return
    Text(header, style = MaterialTheme.typography.titleSmall)
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(modifier = Modifier.padding(16.dp)) {
            permissions.forEachIndexed { i, perm ->
                if (i > 0) HorizontalDivider(modifier = Modifier.padding(vertical = 10.dp))
                PermissionRow(
                    permission = perm,
                    granted = statuses[perm.id] == true,
                    forceSettings = perm.id in settingsOnlyIds,
                    onRequest = { onRequest(perm) },
                    onOpenSettings = { onOpenSettings(perm) },
                )
            }
        }
    }
}

@Composable
private fun PermissionRow(
    permission: AppPermission,
    granted: Boolean,
    forceSettings: Boolean,
    onRequest: () -> Unit,
    onOpenSettings: () -> Unit,
) {
    val isRuntime = permission.kind() == PermissionKind.RUNTIME
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Column(Modifier.weight(1f)) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Text(permission.title, style = MaterialTheme.typography.bodyMedium)
                StatusChip(permission = permission, granted = granted)
            }
            Text(
                permission.manifestName,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Text(
                permission.rationale,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        if (!granted) {
            if (isRuntime && !forceSettings) {
                TextButton(onClick = onRequest) { Text("Allow") }
            } else {
                TextButton(onClick = onOpenSettings) { Text("Open settings") }
            }
        }
    }
}

@Composable
private fun StatusChip(permission: AppPermission, granted: Boolean) {
    val (label, container, content) = when {
        granted -> Triple(
            "Granted",
            MaterialTheme.colorScheme.primaryContainer,
            MaterialTheme.colorScheme.onPrimaryContainer,
        )
        permission.need == PermissionNeed.REQUIRED -> Triple(
            "Required",
            MaterialTheme.colorScheme.errorContainer,
            MaterialTheme.colorScheme.onErrorContainer,
        )
        else -> Triple(
            "Optional",
            MaterialTheme.colorScheme.tertiaryContainer,
            MaterialTheme.colorScheme.onTertiaryContainer,
        )
    }
    Surface(color = container, shape = MaterialTheme.shapes.small) {
        Text(
            label,
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp),
            style = MaterialTheme.typography.labelSmall,
            color = content,
        )
    }
}
