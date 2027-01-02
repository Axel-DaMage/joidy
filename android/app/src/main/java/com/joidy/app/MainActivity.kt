package com.joidy.app

import android.content.Intent
import android.os.Bundle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.core.splashscreen.SplashScreen.Companion.installSplashScreen
import androidx.fragment.app.FragmentActivity
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.joidy.app.data.ThemeSettings
import com.joidy.app.feature.capture.CaptureShortcuts
import com.joidy.app.feature.lock.AppLockController
import com.joidy.app.feature.lock.LockScreen
import com.joidy.app.feature.timers.DeepLinks
import com.joidy.app.login.LoginScreen
import com.joidy.app.net.SessionState
import com.joidy.app.onboarding.OnboardingScreen
import com.joidy.app.onboarding.OnboardingViewModel
import com.joidy.app.ui.components.BrandedLoadingScreen
import com.joidy.app.ui.shell.AppShell
import com.joidy.app.ui.theme.JoidyTheme
import kotlinx.coroutines.flow.MutableStateFlow

// FragmentActivity (a ComponentActivity) because BiometricPrompt requires a
// FragmentActivity host (#2778).
class MainActivity : FragmentActivity() {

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
        // Branded system splash (#2779): must be installed before
        // super.onCreate. Held until the local session bootstrap resolves so
        // the user never sees a spinner flash between splash and first frame.
        val splashScreen = installSplashScreen()
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        routeIncomingLink(intent)

        val container = (application as JoidyApp).container
        splashScreen.setKeepOnScreenCondition {
            container.sessionManager.state.value == SessionState.Loading
        }

        setContent {
            // Theme prefs (#2775): collected outside JoidyTheme so a change
            // recomposes the whole tree with the new color scheme.
            val themeSettings by container.themeStore.settings
                .collectAsStateWithLifecycle(initialValue = ThemeSettings())

            JoidyTheme(
                themeMode = themeSettings.mode,
                dynamicColor = themeSettings.dynamicColor,
                accentColors = themeSettings.accentColors,
                palette = themeSettings.palette,
            ) {
                val state by container.sessionManager.state.collectAsStateWithLifecycle()
                val pairLink by pendingPairLink.collectAsStateWithLifecycle()
                val captureLink by pendingCaptureLink.collectAsStateWithLifecycle()

                // App lock gate (#2778): CHECKING shows Splash until the
                // DataStore flag resolves; LOCKED replaces all content.
                val lockState by container.appLock.state.collectAsStateWithLifecycle()

                LaunchedEffect(Unit) { container.sessionManager.bootstrap() }

                when (lockState) {
                    // Lock flag resolving or session bootstrap: branded
                    // loading, same visual as onboarding (#2772).
                    AppLockController.State.CHECKING -> BrandedLoadingScreen("Starting up…")
                    AppLockController.State.LOCKED -> LockScreen(
                        controller = container.appLock,
                        lockStore = container.lockStore,
                    )
                    AppLockController.State.UNLOCKED -> SessionContent(
                        state = state,
                        container = container,
                        pairLink = pairLink,
                        captureLink = captureLink,
                        onPairLinkConsumed = { pendingPairLink.value = null },
                        onCaptureLinkConsumed = { pendingCaptureLink.value = null },
                    )
                }
            }
        }
    }

    override fun onStart() {
        super.onStart()
        // App lock (#2778): re-lock when returning from >5 min in background.
        (application as JoidyApp).container.appLock.onForegrounded()
    }

    override fun onStop() {
        super.onStop()
        (application as JoidyApp).container.appLock.onBackgrounded()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        routeIncomingLink(intent)
    }
}

/** Session-routed content — only composed once the app lock gate is open. */
@Composable
private fun SessionContent(
    state: SessionState,
    container: AppContainer,
    pairLink: String?,
    captureLink: String?,
    onPairLinkConsumed: () -> Unit,
    onCaptureLinkConsumed: () -> Unit,
) {
    when (val s = state) {
        // Fallback frame while the kept-on-screen splash exits (#2772).
        SessionState.Loading -> BrandedLoadingScreen("Starting up…")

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
                onPairLinkConsumed = onPairLinkConsumed,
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
            onCaptureLinkConsumed = onCaptureLinkConsumed,
        )
    }
}
