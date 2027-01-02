package com.joidy.app.feature.timers

import android.app.AlarmManager
import android.app.Notification
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.ServiceCompat
import com.joidy.app.AppContainer
import com.joidy.app.JoidyApp
import com.joidy.app.net.FocusEventIn
import com.joidy.app.net.SessionFinish
import com.joidy.app.net.SessionStart
import com.joidy.app.net.SessionState
import java.util.UUID
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/**
 * Foreground service for #2738 — owns three things while running:
 *
 *  1. The /ws connection ([AppContainer.wsClient]) and the
 *     [WsEventBridge] fan-out, so server events keep landing as native
 *     notifications with the app backgrounded or swiped away.
 *  2. The focus/pomodoro countdown. AlarmManager
 *     ([setExactAndAllowWhileIdle]) is the authoritative deadline — the
 *     in-service ticker only repaints the progress notification and may lag
 *     under Doze without losing correctness.
 *  3. Notification actions that call the API directly: "Mark done" →
 *     POST /focus/sessions/{id}/finish, "I'm back" → POST
 *     /focus/sessions/{id}/events (type=return), "Snooze 5m" → local re-arm.
 *
 * Lifecycle: started by [TimerController] (UI / boot / alarm). Stays alive
 * while a session is active or a timer exists; stops itself when the session
 * ends with no timer running. START_STICKY + [TimerStore] rehydration covers
 * process death.
 */
class TimerService : Service() {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private lateinit var container: AppContainer
    private lateinit var store: TimerStore
    private var tickerJob: Job? = null
    private var eventsJob: Job? = null
    private var sessionJob: Job? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        container = (application as JoidyApp).container
        store = TimerStore(this)
        TimerNotifications.ensureChannels(this)
        isRunning = true
        // Must foreground promptly — the connected/sync notification is the
        // default standing payload until a timer takes it over.
        promote(TimerNotifications.foregroundConnected(this))
        startRealtime()
        watchSession()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_START_TIMER -> onStartTimer(
                minutes = intent.getIntExtra(EXTRA_MINUTES, DEFAULT_MINUTES),
                label = intent.getStringExtra(EXTRA_LABEL),
                bindSession = intent.getBooleanExtra(EXTRA_BIND_SESSION, true),
            )
            ACTION_STOP_TIMER -> onStopTimer()
            ACTION_EXTEND -> onExtend(intent.getIntExtra(EXTRA_MINUTES, 5))
            ACTION_TIMER_DONE -> onTimerDone()
            ACTION_MARK_DONE -> scope.launch { onMarkDone() }
            ACTION_IM_BACK -> scope.launch { onImBack() }
            ACTION_DISMISS_DONE -> onDismissDone()
            ACTION_CHECKIN_GOAL -> scope.launch {
                onCheckinGoal(
                    goalId = intent.getIntExtra(EXTRA_GOAL_ID, -1),
                    notificationId = intent.getIntExtra(EXTRA_NOTIFICATION_ID, -1),
                )
            }
            else -> rehydrate() // null intent (sticky restart), ACTION_ENSURE, boot
        }
        return START_STICKY
    }

    override fun onDestroy() {
        isRunning = false
        tickerJob?.cancel()
        eventsJob?.cancel()
        sessionJob?.cancel()
        scope.cancel()
        // wsClient is deliberately not stopped here — AppShell may still be
        // consuming it, and the client exits on its own once tokens are gone.
        super.onDestroy()
    }

    // ── Realtime bridge ─────────────────────────────────────────────────────

    private fun startRealtime() {
        container.wsClient.start()
        eventsJob = scope.launch {
            container.wsClient.events.collect { event ->
                val spec = WsEventBridge.map(event) ?: return@collect
                runCatching {
                    NotificationManagerCompat.from(this@TimerService)
                        .notify(spec.id, TimerNotifications.event(this@TimerService, spec))
                }
            }
        }
    }

    /** Logout/session-expiry → the WS bridge has nothing to talk to; without
     *  a live timer the service has no reason to stay foreground. Loading is
     *  deliberately ignored: it's the transient pre-bootstrap state, and
     *  wsClient resolves tokens from the stores directly anyway. */
    private fun watchSession() {
        sessionJob = scope.launch {
            container.sessionManager.state.collect { state ->
                val loggedOut = state is SessionState.NeedsServer || state is SessionState.NeedsLogin
                if (loggedOut && store.load() == null) {
                    container.wsClient.stop()
                    stopSelf()
                }
            }
        }
    }

    // ── Timer lifecycle ─────────────────────────────────────────────────────

    private fun onStartTimer(minutes: Int, label: String?, bindSession: Boolean) {
        val now = System.currentTimeMillis()
        val totalMs = minutes.coerceAtLeast(1) * 60_000L
        val timer = ActiveTimer(
            clientSessionId = UUID.randomUUID().toString(),
            label = label ?: "Focus",
            startedAtMs = now,
            endsAtMs = now + totalMs,
            totalMs = totalMs,
        )
        store.save(timer)
        scheduleAlarm(timer.endsAtMs)
        TimerStateBus.set(TimerStatus.Running(timer, totalMs))
        startTicker()

        // Server-side focus session — best-effort: an offline server must not
        // block a local pomodoro.
        if (bindSession) {
            scope.launch {
                val sessionId = runCatching {
                    container.apiFactory.api().startSession(
                        SessionStart(
                            clientSessionId = timer.clientSessionId,
                            plannedMinutes = minutes,
                        ),
                    ).id
                }.getOrNull()
                if (sessionId != null) {
                    store.update { it.copy(sessionId = sessionId) }
                }
            }
        }
    }

    private fun onStopTimer() {
        val timer = store.load()
        cancelAlarm()
        tickerJob?.cancel()
        store.clear()
        TimerStateBus.set(TimerStatus.Idle)
        promote(TimerNotifications.foregroundConnected(this))
        NotificationManagerCompat.from(this).cancel(TimerNotifications.NOTIF_ALARM)
        // Early stop = abandoned session (best-effort, like every action call).
        timer?.sessionId?.let { sessionId ->
            val elapsed = ((System.currentTimeMillis() - timer.startedAtMs) / 1000).toInt()
            scope.launch {
                runCatching {
                    container.apiFactory.api()
                        .finishSession(sessionId, SessionFinish(status = "abandoned", elapsedSeconds = elapsed))
                }
            }
        }
    }

    private fun onExtend(minutes: Int) {
        val timer = store.load() ?: return
        if (timer.finished) return
        val extraMs = minutes.coerceAtLeast(1) * 60_000L
        val extended = timer.copy(endsAtMs = timer.endsAtMs + extraMs, totalMs = timer.totalMs + extraMs)
        store.save(extended)
        scheduleAlarm(extended.endsAtMs)
    }

    /** Deadline reached — fired by TimerAlarmReceiver even if the process
     *  slept through the ticker (Doze). */
    private fun onTimerDone() {
        val timer = store.load() ?: return
        tickerJob?.cancel()
        val done = timer.copy(finished = true, doneNotified = true)
        store.save(done)
        TimerStateBus.set(TimerStatus.Done(done))
        promote(TimerNotifications.foregroundConnected(this))
        runCatching {
            NotificationManagerCompat.from(this)
                .notify(TimerNotifications.NOTIF_ALARM, TimerNotifications.alarm(this, done))
        }
    }

    /** "Mark done" — terminal completion of the bound focus session. */
    private suspend fun onMarkDone() {
        val timer = store.load()
        timer?.sessionId?.let { sessionId ->
            runCatching {
                container.apiFactory.api().finishSession(
                    sessionId,
                    SessionFinish(
                        status = "completed",
                        elapsedSeconds = (
                            (minOf(System.currentTimeMillis(), timer.endsAtMs) - timer.startedAtMs) / 1000
                            ).toInt(),
                        pomodorosDone = 1,
                    ),
                )
            }
        }
        dismissDone()
    }

    /** "I'm back" — ledger `return` event on the bound focus session. */
    private suspend fun onImBack() {
        val sessionId = store.load()?.sessionId ?: return
        runCatching {
            container.apiFactory.api()
                .recordEvent(sessionId, FocusEventIn(type = "return"))
        }
    }

    /** Generic goal check-in action — reserved for future reminder events
     *  carrying a goal id; the API endpoint exists today. */
    private suspend fun onCheckinGoal(goalId: Int, notificationId: Int) {
        if (goalId <= 0) return
        runCatching { container.apiFactory.api().checkinGoal(goalId) }
        if (notificationId > 0) {
            NotificationManagerCompat.from(this).cancel(notificationId)
        }
    }

    private fun onDismissDone() = dismissDone()

    private fun dismissDone() {
        NotificationManagerCompat.from(this).cancel(TimerNotifications.NOTIF_ALARM)
        store.clear()
        TimerStateBus.set(TimerStatus.Idle)
    }

    // ── Persistence / restart ───────────────────────────────────────────────

    /** Restore after process death (sticky restart) or BOOT_COMPLETED —
     *  whatever TimerStore says is the truth. */
    private fun rehydrate() {
        val timer = store.load()
        val now = System.currentTimeMillis()
        when {
            timer == null -> {
                TimerStateBus.set(TimerStatus.Idle)
                promote(TimerNotifications.foregroundConnected(this))
            }
            timer.finished -> {
                TimerStateBus.set(TimerStatus.Done(timer))
                promote(TimerNotifications.foregroundConnected(this))
                if (!timer.doneNotified) {
                    store.update { it.copy(doneNotified = true) }
                    runCatching {
                        NotificationManagerCompat.from(this)
                            .notify(TimerNotifications.NOTIF_ALARM, TimerNotifications.alarm(this, timer))
                    }
                }
            }
            timer.endsAtMs <= now -> onTimerDone()
            else -> {
                scheduleAlarm(timer.endsAtMs)
                TimerStateBus.set(TimerStatus.Running(timer, timer.endsAtMs - now))
                startTicker()
            }
        }
    }

    private fun startTicker() {
        tickerJob?.cancel()
        tickerJob = scope.launch {
            while (isActive) {
                val timer = store.load() ?: break
                if (timer.finished) break
                val remaining = timer.endsAtMs - System.currentTimeMillis()
                if (remaining <= 0) break // AlarmManager owns the completion
                TimerStateBus.set(TimerStatus.Running(timer, remaining))
                promote(TimerNotifications.foregroundTimer(this@TimerService, timer, remaining))
                delay(TICK_MS)
            }
        }
    }

    private fun scheduleAlarm(triggerAtMs: Long) {
        val alarmManager = getSystemService(AlarmManager::class.java) ?: return
        if (Build.VERSION.SDK_INT >= 31 && !alarmManager.canScheduleExactAlarms()) {
            // Degraded mode: inexact idle-tolerant alarm (documented in the
            // PR — SCHEDULE_EXACT_ALARM is declared but OEMs/user can revoke).
            alarmManager.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, triggerAtMs, alarmIntent())
        } else {
            alarmManager.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, triggerAtMs, alarmIntent())
        }
    }

    private fun cancelAlarm() {
        getSystemService(AlarmManager::class.java)?.cancel(alarmIntent())
    }

    private fun alarmIntent(): PendingIntent =
        PendingIntent.getBroadcast(
            this,
            REQUEST_ALARM,
            Intent(this, TimerAlarmReceiver::class.java).setAction(TimerAlarmReceiver.ACTION_TIMER_FIRED),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

    private fun promote(notification: Notification) {
        ServiceCompat.startForeground(
            this,
            TimerNotifications.NOTIF_FOREGROUND,
            notification,
            ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE,
        )
    }

    companion object {
        @Volatile
        var isRunning: Boolean = false
            private set

        const val ACTION_ENSURE = "com.joidy.app.timers.ENSURE"
        const val ACTION_START_TIMER = "com.joidy.app.timers.START"
        const val ACTION_STOP_TIMER = "com.joidy.app.timers.STOP"
        const val ACTION_EXTEND = "com.joidy.app.timers.EXTEND"
        const val ACTION_TIMER_DONE = "com.joidy.app.timers.DONE"
        const val ACTION_MARK_DONE = "com.joidy.app.timers.MARK_DONE"
        const val ACTION_IM_BACK = "com.joidy.app.timers.IM_BACK"
        const val ACTION_DISMISS_DONE = "com.joidy.app.timers.DISMISS_DONE"
        const val ACTION_CHECKIN_GOAL = "com.joidy.app.timers.CHECKIN_GOAL"

        const val EXTRA_MINUTES = "minutes"
        const val EXTRA_LABEL = "label"
        const val EXTRA_BIND_SESSION = "bind_session"
        const val EXTRA_GOAL_ID = "goal_id"
        const val EXTRA_NOTIFICATION_ID = "notification_id"

        const val DEFAULT_MINUTES = 25
        private const val REQUEST_ALARM = 20
        private const val TICK_MS = 1_000L

        fun intent(context: Context, action: String): Intent =
            Intent(context, TimerService::class.java).setAction(action)
    }
}
