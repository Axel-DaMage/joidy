package com.joidy.app.feature.focus

import android.app.NotificationManager
import android.app.Service
import android.app.usage.UsageEvents
import android.app.usage.UsageStatsManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ServiceInfo
import android.os.IBinder
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/**
 * The Focus Mode enforcer (#2735): a `specialUse` foreground service that
 * lives for the duration of one session.
 *
 *  - DND: on begin, the current interruption filter is persisted (once) and
 *    `INTERRUPTION_FILTER_NONE` is applied; on end the recorded filter is
 *    restored verbatim. Denied ACCESS_NOTIFICATION_POLICY → session still
 *    runs, just without DND.
 *  - Distractions: every ~4s the foreground package is resolved via
 *    UsageStatsManager and checked against the DataStore allowlist; each new
 *    non-allowed package produces a `nav` event + local nag, each return to
 *    an allowed package a `return` event. A `heartbeat` rides every ~60s.
 *  - Screen off pauses foreground detection deliberately: the phone being
 *    face-down is the desired behavior, not a distraction — and polling a
 *    dark screen wastes battery.
 *  - The HUD is a chronometer-backed ongoing notification (see
 *    [FocusNotifications]) with "I'm back" / "Abandon" actions.
 *
 * No WAKE_LOCK: distractions require the user to interact with the device,
 * which keeps the CPU awake; holding a partial lock for hours would only
 * drain battery. Boot auto-resume (RECEIVE_BOOT_COMPLETED) is an explicitly
 * deferred stretch — after a reboot the session survives server-side and is
 * re-adopted on next app open via [FocusController.restoreOnAppStart].
 */
class FocusService : Service() {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private lateinit var controller: FocusController
    private lateinit var store: FocusStore

    private var pollJob: Job? = null
    private var screenReceiver: BroadcastReceiver? = null

    /** Mirrors of the state the loop needs without hitting DataStore each tick. */
    @Volatile
    private var paused = false

    @Volatile
    private var screenOn = true

    @Volatile
    private var lastForeground: String? = null

    @Volatile
    private var distractingPackage: String? = null

    @Volatile
    private var hudDistractionCount = 0

    override fun onCreate() {
        super.onCreate()
        controller = FocusController.get(this)
        store = FocusStore(this)
        FocusNotifications.ensureChannels(this)
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_BEGIN -> scope.launch { begin() }
            ACTION_SYNC -> scope.launch { syncFromStore() }
            ACTION_IM_BACK -> scope.launch {
                // Fast path so the HUD stops showing "distracted" immediately;
                // the poll loop's own return detection stays a no-op after.
                distractingPackage = null
                controller.markReturned()
                updateHud()
            }
            ACTION_ABANDON -> controller.requestAbandonConfirm()
            ACTION_END -> scope.launch {
                end(intent.getIntExtra(EXTRA_RESTORE_FILTER, NO_FILTER_OVERRIDE))
            }
            else -> scope.launch { syncFromStore() }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        pollJob?.cancel()
        unregisterScreenReceiver()
        // Deliberately NOT restoring DND here: a system kill leaves the
        // session active server-side, and the filter is restored on the
        // explicit finish/abandon path only.
        super.onDestroy()
    }

    // ── Lifecycle ────────────────────────────────────────────────────────────

    private suspend fun begin() {
        val session = store.sessionNow() ?: run {
            stopSelf()
            return
        }
        paused = session.paused
        hudDistractionCount = controller.state.value.distractionCount
        applyDnd()
        goForeground(session)
        registerScreenReceiver()
        startPolling()
    }

    /** Pull the persisted session again — pause toggles and "I'm back" land
     *  here so service and store never diverge. The controller owns the
     *  authoritative distracted flag (cleared by markReturned). */
    private suspend fun syncFromStore() {
        val session = store.sessionNow()
        if (session == null) {
            end(NO_FILTER_OVERRIDE)
            return
        }
        paused = session.paused
        distractingPackage = controller.state.value.lastDistractingPackage
        updateHud()
    }

    private suspend fun end(restoreFilterOverride: Int) {
        pollJob?.cancel()
        pollJob = null
        unregisterScreenReceiver()
        restoreDnd(restoreFilterOverride)
        FocusNotifications.cancelNag(this)
        FocusNotifications.cancelAbandonConfirm(this)
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    // ── DND ──────────────────────────────────────────────────────────────────

    private suspend fun applyDnd() {
        val nm = getSystemService(NotificationManager::class.java) ?: return
        if (!nm.isNotificationPolicyAccessGranted) return // graceful degradation
        // Record the pre-session filter once — a restart must not snapshot
        // the NONE we already applied.
        store.recordPreSessionFilter(nm.currentInterruptionFilter)
        nm.setInterruptionFilter(NotificationManager.INTERRUPTION_FILTER_NONE)
    }

    private suspend fun restoreDnd(filterOverride: Int) {
        val nm = getSystemService(NotificationManager::class.java) ?: return
        if (!nm.isNotificationPolicyAccessGranted) return
        val filter = when {
            filterOverride != NO_FILTER_OVERRIDE -> filterOverride
            else -> store.sessionNow()?.preSessionFilter ?: FocusStore.FALLBACK_FILTER
        }
        nm.setInterruptionFilter(filter)
    }

    // ── Foreground / HUD ─────────────────────────────────────────────────────

    private suspend fun goForeground(session: ActiveFocusSession) {
        val notification = FocusNotifications.hud(
            this, session, hudDistractionCount, distractingPackage, System.currentTimeMillis(),
        )
        ServiceCompat.startForeground(
            this,
            FocusNotifications.NOTIFICATION_HUD,
            notification,
            ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE,
        )
    }

    private suspend fun updateHud() {
        val session = store.sessionNow() ?: return
        FocusNotifications.ensureChannels(this)
        val nm = getSystemService(NotificationManager::class.java) ?: return
        nm.notify(
            FocusNotifications.NOTIFICATION_HUD,
            FocusNotifications.hud(
                this, session, hudDistractionCount, distractingPackage, System.currentTimeMillis(),
            ),
        )
    }

    // ── Distraction polling ──────────────────────────────────────────────────

    private fun startPolling() {
        if (pollJob?.isActive == true) return
        pollJob = scope.launch {
            var ticks = 0
            while (isActive) {
                if (!paused && screenOn) {
                    pollForeground()
                    // heartbeat ≈ every HEARTBEAT_TICKS polls, ledger-only
                    if (++ticks >= HEARTBEAT_TICKS) {
                        ticks = 0
                        controller.heartbeat()
                    }
                }
                delay(POLL_INTERVAL_MS)
            }
        }
    }

    private suspend fun pollForeground() {
        if (store.sessionNow() == null) return
        val fg = foregroundPackage() ?: return
        if (fg == lastForeground) return
        lastForeground = fg
        val allowed = store.allowlistNow().contains(fg)

        if (!allowed) {
            if (fg != distractingPackage) {
                distractingPackage = fg
                // The server increments the counter; controller.state carries
                // it back for the HUD/nag text.
                controller.recordDistraction(fg)
                hudDistractionCount = controller.state.value.distractionCount
                FocusNotifications.showNag(this, fg, hudDistractionCount)
                updateHud()
            }
        } else if (distractingPackage != null) {
            // Back to an allowed app — record the return once.
            distractingPackage = null
            controller.recordReturn()
            updateHud()
        }
    }

    /** Foreground package via UsageStats: the last MOVE_TO_FOREGROUND event in
     *  the window, falling back to the max-lastTimeUsed bucket for ROMs with
     *  sparse event streams. Returns null when usage access isn't granted. */
    private fun foregroundPackage(): String? {
        if (!FocusPermissions.hasUsageAccess(this)) return null
        val usm = getSystemService(UsageStatsManager::class.java) ?: return null
        val now = System.currentTimeMillis()
        val windowStart = now - EVENT_WINDOW_MS

        var foreground: String? = null
        var foregroundTs = 0L
        val events = usm.queryEvents(windowStart, now)
        val event = UsageEvents.Event()
        while (events.hasNextEvent()) {
            events.getNextEvent(event)
            if (event.eventType == UsageEvents.Event.ACTIVITY_RESUMED &&
                event.timeStamp >= foregroundTs
            ) {
                foreground = event.packageName
                foregroundTs = event.timeStamp
            }
        }
        if (foreground != null) return foreground

        // Fallback: newest lastTimeUsed within the window.
        return usm.queryUsageStats(
            UsageStatsManager.INTERVAL_BEST, windowStart, now,
        )?.maxByOrNull { it.lastTimeUsed }?.packageName
    }

    // ── Screen state ─────────────────────────────────────────────────────────

    private fun registerScreenReceiver() {
        if (screenReceiver != null) return
        val receiver = object : BroadcastReceiver() {
            override fun onReceive(context: Context, intent: Intent) {
                when (intent.action) {
                    Intent.ACTION_SCREEN_OFF -> screenOn = false
                    Intent.ACTION_SCREEN_ON -> {
                        screenOn = true
                        // Force re-detection on next tick: the foreground may
                        // have changed while the screen was off.
                        lastForeground = null
                    }
                }
            }
        }
        ContextCompat.registerReceiver(
            this,
            receiver,
            IntentFilter(Intent.ACTION_SCREEN_ON).apply {
                addAction(Intent.ACTION_SCREEN_OFF)
            },
            ContextCompat.RECEIVER_NOT_EXPORTED,
        )
        screenReceiver = receiver
    }

    private fun unregisterScreenReceiver() {
        screenReceiver?.let { runCatching { unregisterReceiver(it) } }
        screenReceiver = null
    }

    companion object {
        const val ACTION_BEGIN = "com.joidy.app.focus.BEGIN"
        const val ACTION_SYNC = "com.joidy.app.focus.SYNC"
        const val ACTION_IM_BACK = "com.joidy.app.focus.IM_BACK"
        const val ACTION_ABANDON = "com.joidy.app.focus.ABANDON"
        const val ACTION_END = "com.joidy.app.focus.END"

        const val EXTRA_RESTORE_FILTER = "com.joidy.app.focus.extra.RESTORE_FILTER"
        const val NO_FILTER_OVERRIDE = Int.MIN_VALUE

        private const val POLL_INTERVAL_MS = 4_000L
        private const val HEARTBEAT_TICKS = 15 // ~60s at the poll cadence
        private const val EVENT_WINDOW_MS = 30_000L

        fun actionIntent(context: Context, action: String): Intent =
            Intent(context, FocusService::class.java).setAction(action)

        /** Session start — the app is in the foreground here, so the specialUse
         *  FGS start is allowed. */
        fun sendBegin(context: Context) {
            runCatching {
                ContextCompat.startForegroundService(context, actionIntent(context, ACTION_BEGIN))
            }
        }

        fun sendAction(context: Context, action: String) {
            runCatching { context.startService(actionIntent(context, action)) }
        }

        /** Pass the pre-session filter explicitly — the store may be cleared
         *  before the service reads it, and the restore must be exact. */
        fun sendEnd(context: Context, restoreFilter: Int?) {
            val intent = actionIntent(context, ACTION_END)
                .putExtra(EXTRA_RESTORE_FILTER, restoreFilter ?: NO_FILTER_OVERRIDE)
            runCatching { context.startService(intent) }
        }
    }
}
