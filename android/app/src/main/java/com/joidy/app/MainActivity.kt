package com.joidy.app

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.viewModelFactory
import androidx.lifecycle.viewmodel.initializer
import com.joidy.app.data.ThemeSettings
import com.joidy.app.feature.capture.CaptureShortcuts
import com.joidy.app.feature.timers.DeepLinks
import com.joidy.app.login.LoginScreen
import com.joidy.app.net.SessionState
import com.joidy.app.onboarding.OnboardingScreen
import com.joidy.app.onboarding.OnboardingViewModel
import com.joidy.app.ui.shell.AppShell
import com.joidy.app.ui.theme.JoidyTheme
import kotlinx.coroutines.flow.MutableStateFlow

class MainActivity : ComponentActivity() {

    /** joidy-pair:// links arriving while the activity is already running
     *  (singleTask-safe: forwarded via onNewIntent). */
    private val pendingPairLink = MutableStateFlow<String?>(null)

    /** joidy-capture:// links from launcher shortcuts (#2736) — routed to the
     *  capture tab by AppShell. */
    private val pendingCaptureLink = MutableStateFlow<String?>(null)

    private fun routeIncomingLink(intent: Intent?) {
        // Notification taps while the activity is already running — AppShell
        // consumes the route and navigates (#2738).
        intent?.getStringExtra(DeepLinks.EXTRA_ROUTE)?.let {
            (application as JoidyApp).container.deepLinkRoute.value = it
        }
        val data = intent?.dataString ?: return
        if (CaptureShortcuts.isCaptureLink(data)) {
            pendingCaptureLink.value = data
        } else {
            pendingPairLink.value = data
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        routeIncomingLink(intent)

        val container = (application as JoidyApp).container

        setContent {
            // Theme prefs (#2775): collected outside JoidyTheme so a change
            // recomposes the whole tree with the new color scheme.
            val themeSettings by container.themeStore.settings
                .collectAsStateWithLifecycle(initialValue = ThemeSettings())

            JoidyTheme(
                themeMode = themeSettings.mode,
                dynamicColor = themeSettings.dynamicColor,
            ) {
                val state by container.sessionManager.state.collectAsStateWithLifecycle()
                val pairLink by pendingPairLink.collectAsStateWithLifecycle()
                val captureLink by pendingCaptureLink.collectAsStateWithLifecycle()

                LaunchedEffect(Unit) { container.sessionManager.bootstrap() }

                when (val s = state) {
                    SessionState.Loading -> Splash()

                    SessionState.NeedsServer -> {
                        val vm: OnboardingViewModel = viewModel(
                            factory = viewModelFactory {
                                initializer {
                                    OnboardingViewModel(
                                        container.profileStore,
                                        container.sessionManager,
                                        container.apiFactory,
                                    )
                                }
                            },
                        )
                        OnboardingScreen(
                            viewModel = vm,
                            pendingPairLink = pairLink,
                            onPairLinkConsumed = { pendingPairLink.value = null },
                        )
                    }

                    is SessionState.NeedsLogin -> LoginScreen(
                        profile = s.profile,
                        apiFactory = container.apiFactory,
                        sessionManager = container.sessionManager,
                    )

                    is SessionState.Active -> AppShell(
                        profile = s.profile,
                        container = container,
                        captureLink = captureLink,
                        onCaptureLinkConsumed = { pendingCaptureLink.value = null },
                    )
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        routeIncomingLink(intent)
    }
}

@Composable
private fun Splash() {
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        CircularProgressIndicator()
    }
}
