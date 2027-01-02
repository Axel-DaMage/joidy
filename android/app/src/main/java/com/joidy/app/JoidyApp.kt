package com.joidy.app

import android.app.Application
import android.content.Context
import com.joidy.app.data.LockStore
import com.joidy.app.data.ProfileStore
import com.joidy.app.data.ThemeStore
import com.joidy.app.data.TokenStore
import com.joidy.app.data.UpdateStore
import com.joidy.app.feature.capture.CaptureShortcuts
import com.joidy.app.feature.timers.TimerController
import com.joidy.app.feature.update.UpdateChecker
import com.joidy.app.feature.widgets.WidgetSync
import com.joidy.app.net.ApiFactory
import com.joidy.app.net.SessionManager
import com.joidy.app.net.WsClient
import com.joidy.app.sync.SyncEngine
import kotlinx.coroutines.flow.MutableStateFlow

class JoidyApp : Application() {

    lateinit var container: AppContainer
        private set

    override fun onCreate() {
        super.onCreate()
        container = AppContainer(this)
        // Launcher quick actions (#2736): "New note" / "Check-in" deep-link
        // into the capture tab via joidy-capture:// intents on MainActivity.
        CaptureShortcuts.register(this)
    }
}

/** Manual service locator — the app is deliberately small; no DI framework. */
class AppContainer(context: Context) {
    val appContext: Context = context.applicationContext
    val profileStore = ProfileStore(appContext)
    val themeStore = ThemeStore(appContext)
    // Biometric app lock (#2778): LockStore persists the opt-in flag,
    // AppLockController owns the in-memory locked state.
    val lockStore = LockStore(appContext)
    val appLock = com.joidy.app.feature.lock.AppLockController(lockStore)
    val tokenStore = TokenStore(appContext)
    val sessionManager = SessionManager(profileStore, tokenStore)
    val apiFactory = ApiFactory(profileStore, tokenStore, sessionManager)
    val wsClient = WsClient(profileStore, tokenStore, sessionManager, apiFactory)
    // Offline-first sync engine (#2794): Room cache + ordered bidirectional
    // sync. Pulls on WS Connected / realtime events / app start / profile
    // switch; the mutation queue generalizes the #2777 capture outbox and
    // drains itself on the same triggers.
    val sync = SyncEngine(appContext, profileStore, apiFactory, wsClient)
    // In-app update check (#2780): GitHub Releases is the distribution
    // channel — throttled to one remote call per 24h, prompted once/session.
    val updateStore = UpdateStore(appContext)
    val updates = UpdateChecker(updateStore, apiFactory.json)
    val timers = TimerController(appContext)
    // Home-screen widgets (#2796): writes the widget_state snapshot the
    // Glance widgets render — started by AppShell on mount.
    val widgets = WidgetSync(appContext, apiFactory, wsClient)

    /** Notification deep-links (#2738): MainActivity writes the tapped
     *  notification's target route; AppShell consumes + clears it. */
    val deepLinkRoute = MutableStateFlow<String?>(null)
}
