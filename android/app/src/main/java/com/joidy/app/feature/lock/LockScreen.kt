package com.joidy.app.feature.lock

import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import android.provider.Settings
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricPrompt
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.fragment.app.FragmentActivity
import com.joidy.app.data.LockStore
import com.joidy.app.ui.components.JoidyButton
import com.joidy.app.ui.theme.joidy
import kotlinx.coroutines.launch

private const val ALLOWED_AUTHENTICATORS =
    BiometricManager.Authenticators.BIOMETRIC_STRONG or
        BiometricManager.Authenticators.DEVICE_CREDENTIAL

/** Compose can hand us a themed ContextWrapper — unwrap to the host activity. */
private fun Context.findFragmentActivity(): FragmentActivity? {
    var ctx = this
    while (ctx is ContextWrapper) {
        if (ctx is FragmentActivity) return ctx
        ctx = ctx.baseContext
    }
    return null
}

/**
 * Branded gate shown while [AppLockController.State] is LOCKED (#2778).
 * BiometricPrompt fires automatically on appearance; "Unlock" retries after a
 * cancel/error. When no biometric or device credential is enrolled
 * (BIOMETRIC_ERROR_NONE_ENROLLED / NO_HARDWARE), the prompt can never succeed —
 * the screen degrades to an explanation + a path to system security settings,
 * plus a "Disable app lock" escape so the user is never stranded.
 */
@Composable
fun LockScreen(controller: AppLockController, lockStore: LockStore) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val activity = remember(context) { context.findFragmentActivity() }

    val canAuthenticate = remember {
        BiometricManager.from(context)
            .canAuthenticate(ALLOWED_AUTHENTICATORS) == BiometricManager.BIOMETRIC_SUCCESS
    }

    val prompt = remember(activity) {
        activity?.let { host ->
            BiometricPrompt(
                host,
                ContextCompat.getMainExecutor(context),
                object : BiometricPrompt.AuthenticationCallback() {
                    override fun onAuthenticationSucceeded(
                        result: BiometricPrompt.AuthenticationResult,
                    ) {
                        controller.unlock()
                    }
                    // Errors/cancels leave the gate up — "Unlock" retries.
                },
            )
        }
    }
    val promptInfo = remember {
        BiometricPrompt.PromptInfo.Builder()
            .setTitle("Unlock Joidy")
            .setSubtitle("Verify it's you to continue")
            // DEVICE_CREDENTIAL covers PIN/pattern/password fallback; a
            // negative button is not allowed alongside it.
            .setAllowedAuthenticators(ALLOWED_AUTHENTICATORS)
            .build()
    }

    // Auto-prompt once per appearance — a cancel returns to the manual button.
    LaunchedEffect(prompt, canAuthenticate) {
        if (canAuthenticate) prompt?.authenticate(promptInfo)
    }

    Surface(Modifier.fillMaxSize(), color = joidy().bg) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(32.dp),
            verticalArrangement = Arrangement.Center,
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Icon(
                Icons.Filled.Lock,
                contentDescription = null,
                modifier = Modifier.size(48.dp),
                tint = MaterialTheme.colorScheme.primary,
            )
            Text(
                "Joidy",
                style = MaterialTheme.typography.headlineMedium,
                modifier = Modifier.padding(top = 16.dp),
            )
            if (canAuthenticate) {
                Text(
                    "Locked",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(top = 4.dp, bottom = 24.dp),
                )
                JoidyButton(onClick = { prompt?.authenticate(promptInfo) }) {
                    Text("Unlock")
                }
            } else {
                Text(
                    "App lock is on, but this device has no screen lock or " +
                        "biometrics enrolled.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.padding(top = 8.dp, bottom = 24.dp),
                )
                JoidyButton(onClick = {
                    runCatching {
                        context.startActivity(Intent(Settings.ACTION_SECURITY_SETTINGS))
                    }
                }) {
                    Text("Open security settings")
                }
                TextButton(onClick = {
                    // Dropping the flag unlocks via AppLockController's
                    // enabled→false transition.
                    scope.launch { lockStore.setEnabled(false) }
                }) {
                    Text("Disable app lock")
                }
            }
        }
    }
}
