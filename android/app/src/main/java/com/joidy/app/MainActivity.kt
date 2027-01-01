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

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        pendingPairLink.value = intent?.dataString

        val container = (application as JoidyApp).container
        container.deepLinkRoute.value = intent?.getStringExtra(DeepLinks.EXTRA_ROUTE)

        setContent {
            JoidyTheme {
                val state by container.sessionManager.state.collectAsStateWithLifecycle()
                val pairLink by pendingPairLink.collectAsStateWithLifecycle()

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
                    )
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        intent.dataString?.let { pendingPairLink.value = it }
        // Notification taps while the activity is already running — AppShell
        // consumes the route and navigates.
        intent.getStringExtra(DeepLinks.EXTRA_ROUTE)?.let {
            (application as JoidyApp).container.deepLinkRoute.value = it
        }
    }
}

@Composable
private fun Splash() {
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        CircularProgressIndicator()
    }
}
