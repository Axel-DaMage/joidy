package com.joidy.app.login

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import com.joidy.app.data.ServerProfile
import com.joidy.app.ui.components.JoidyButton
import com.joidy.app.ui.components.JoidyTextField
import com.joidy.app.net.ApiFactory
import com.joidy.app.net.LoginRequest
import com.joidy.app.net.SessionManager
import java.io.IOException
import kotlinx.coroutines.launch
import retrofit2.HttpException

/** Password login against the active profile's POST /auth/login. */
@Composable
fun LoginScreen(
    profile: ServerProfile,
    apiFactory: ApiFactory,
    sessionManager: SessionManager,
) {
    val scope = rememberCoroutineScope()
    var username by remember { mutableStateOf("user") }
    var password by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }

    Scaffold { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .padding(24.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            Text(
                "Sign in",
                style = MaterialTheme.typography.headlineLarge,
                modifier = Modifier.semantics { heading() },
            )
            Text(
                profile.baseUrl,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )

            error?.let {
                Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium)
            }

            JoidyTextField(
                value = username,
                onValueChange = { username = it },
                label = { Text("Username") },
                singleLine = true,
                enabled = !busy,
                modifier = Modifier.fillMaxWidth(),
            )
            JoidyTextField(
                value = password,
                onValueChange = { password = it },
                label = { Text("Password") },
                singleLine = true,
                enabled = !busy,
                visualTransformation = PasswordVisualTransformation(),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                modifier = Modifier.fillMaxWidth(),
            )
            JoidyButton(
                onClick = {
                    busy = true
                    error = null
                    scope.launch {
                        try {
                            val tokens = apiFactory.authApi(profile.baseUrl)
                                .login(LoginRequest(password = password, username = username))
                            sessionManager.loggedIn(profile, tokens)
                        } catch (e: HttpException) {
                            error = when (e.code()) {
                                401 -> "Invalid credentials"
                                403 -> "Account disabled"
                                else -> "Sign-in failed (HTTP ${e.code()})"
                            }
                        } catch (e: IOException) {
                            error = "Can't reach ${profile.baseUrl}"
                        } finally {
                            busy = false
                        }
                    }
                },
                enabled = !busy,
                modifier = Modifier.fillMaxWidth(),
            ) {
                if (busy) CircularProgressIndicator() else Text("Sign in")
            }
            TextButton(
                onClick = { scope.launch { sessionManager.onSessionExpired() } },
                enabled = !busy,
            ) {
                Text("Use a different server")
            }
        }
    }
}
