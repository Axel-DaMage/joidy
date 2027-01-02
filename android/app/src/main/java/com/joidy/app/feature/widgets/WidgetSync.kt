package com.joidy.app.feature.widgets

import android.content.Context
import com.joidy.app.data.ProfileStore
import com.joidy.app.data.TokenStore
import com.joidy.app.net.ApiFactory
import com.joidy.app.net.GoalDto
import com.joidy.app.net.RitualPlan
import com.joidy.app.net.SessionManager
import com.joidy.app.net.WsClient
import androidx.glance.appwidget.updateAll
import java.time.LocalDate
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.FlowPreview
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.debounce
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/**
 * Feeds the home-screen widgets (#2796): pulls the gamification + today
 * payloads, persists them in [WidgetStateStore], then pokes every
 * GlanceAppWidget via `updateAll`.
 *
 * Refresh strategy (deliberately WorkManager-free — the dep is not in the
 * tree and the pull cadence doesn't justify it):
 *  1. **App events** — [start] is called when AppShell mounts (app
 *     foreground) and collects /ws events; the gamification engine only
 *     broadcasts `xp_gained`/`streak_updated`, and every goal/streak/XP
 *     mutation funnels through those two types (same reasoning as
 *     TodayViewModel), so they are the only invalidating events.
 *  2. **Widget refresh action** — each widget renders a refresh chip wired
 *     to [refreshFromNetwork].
 *  3. **`updatePeriodMillis` = 30 min** — the platform minimum; covers day
 *     rollover and missed events while the app stays closed.
 *
 * Widgets themselves never hit the network: a refresh with no active
 * profile or a dead server leaves the cached snapshot on screen.
 */
@OptIn(FlowPreview::class) // debounce() on the WS event flow
class WidgetSync(
    private val context: Context,
    private val apiFactory: ApiFactory,
    private val wsClient: WsClient,
) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val store = WidgetStateStore(context)
    private val started = AtomicBoolean(false)
    private val refreshMutex = Mutex()

    /** Idempotent — AppShell calls this on mount; safe across recomposes. */
    fun start() {
        if (!started.compareAndSet(false, true)) return
        scope.launch { refreshSafely() }
        scope.launch {
            wsClient.events
                .debounce(WS_DEBOUNCE_MS)
                .collect { event ->
                    val type = (event["type"] as? JsonPrimitive)?.contentOrNull
                    if (type in INVALIDATING_EVENTS) refreshSafely()
                }
        }
    }

    /** Collapses bursts (app mount + WS event) into one network round-trip. */
    private suspend fun refreshSafely() {
        if (!refreshMutex.tryLock()) return
        try {
            val snapshot = runCatching { fetchSnapshot(apiFactory) }.getOrNull()
                ?: return
            store.save(snapshot)
            notifyChanged(context)
        } finally {
            refreshMutex.unlock()
        }
    }

    companion object {
        /** Broadcast types that can change widget data — the gamification
         *  engine's only emitters (api/services/gamification_engine.py). */
        val INVALIDATING_EVENTS = setOf("xp_gained", "streak_updated")
        const val WS_DEBOUNCE_MS = 600L
        const val GOALS_SHOWN = 3

        /**
         * Refresh entry point for contexts without a running app process —
         * the widget refresh chip lands here via [RefreshWidgetsAction].
         * Builds the minimal read-only stack locally (no WsClient, no
         * container); returns false when nothing could be fetched, leaving
         * the cached snapshot untouched.
         */
        suspend fun refreshFromNetwork(context: Context): Boolean {
            val appContext = context.applicationContext
            val profileStore = ProfileStore(appContext)
            val tokenStore = TokenStore(appContext)
            val apiFactory = ApiFactory(
                profileStore,
                tokenStore,
                SessionManager(profileStore, tokenStore),
            )
            val snapshot = runCatching { fetchSnapshot(apiFactory) }.getOrNull()
                ?: return false
            WidgetStateStore(appContext).save(snapshot)
            notifyChanged(appContext)
            return true
        }

        /** Repaints every Joidy widget instance with the cached snapshot. */
        suspend fun notifyChanged(context: Context) {
            LevelXpWidget().updateAll(context)
            PlantStageWidget().updateAll(context)
            TodayGoalsWidget().updateAll(context)
        }

        private suspend fun fetchSnapshot(apiFactory: ApiFactory): WidgetSnapshot {
            val today = LocalDate.now().toString()
            val api = apiFactory.api()

            // Gamification stats are the core payload — a failure there
            // aborts the refresh. The rest degrade to "previous/empty".
            val stats = api.gamificationStats()

            val result = coroutineScope {
                val goalsR = async { runCatching { api.listGoals(limit = 200) } }
                val ritualR = async { runCatching { api.ritualToday() } }
                val assignR = async { runCatching { api.planningAssignments(today) } }
                val checksR = async { runCatching { api.goalDayChecks(today) } }
                FetchResult(
                    goals = goalsR.await(),
                    ritual = ritualR.await(),
                    assignments = assignR.await(),
                    dayChecks = checksR.await(),
                )
            }

            val selection = selectTodayGoals(
                goals = result.goals.getOrNull().orEmpty(),
                planIds = result.ritual.getOrNull()?.session?.plan?.orderedIds().orEmpty(),
                assignmentIds = result.assignments.getOrNull()?.goalIds.orEmpty(),
                checkedIds = result.dayChecks.getOrNull()?.goalIds?.toSet().orEmpty(),
            )

            return WidgetSnapshot(
                level = stats.level,
                totalXp = stats.totalXp,
                xpToNextLevel = stats.xpToNextLevel,
                levelProgress = stats.levelProgress.coerceIn(0.0, 1.0),
                currentStreak = stats.currentStreak,
                longestStreak = stats.longestStreak,
                plantStage = stats.plantStage.coerceIn(0, PLANT_STAGE_NAMES.size - 1),
                plantStageName = stats.plantStageName,
                xpToNextStage = stats.xpToNextStage,
                goals = selection.take(GOALS_SHOWN),
                goalsDone = selection.count { it.done },
                goalsTotal = selection.size,
                updatedAtMs = System.currentTimeMillis(),
            )
        }

        private class FetchResult(
            val goals: Result<List<GoalDto>>,
            val ritual: Result<com.joidy.app.net.RitualToday>,
            val assignments: Result<com.joidy.app.net.PlanningAssignments>,
            val dayChecks: Result<com.joidy.app.net.GoalDayChecks>,
        )
    }
}

// ── Today-goal derivation (mirrors frontend/src/lib/utils/today.ts and the
//    private helpers in TodayViewModel) ─────────────────────────────────────

private fun RitualPlan.orderedIds(): List<Int> =
    buildList {
        primaryGoalId?.let(::add)
        addAll(secondaryGoalIds)
        addAll(lightTaskIds)
    }.distinct()

/** The full today selection (up to 6, as the dashboard) reduced to widget
 *  rows; [WidgetSync.GOALS_SHOWN] caps what the widget renders. */
private fun selectTodayGoals(
    goals: List<GoalDto>,
    planIds: List<Int>,
    assignmentIds: List<Int>,
    checkedIds: Set<Int>,
    limit: Int = 6,
): List<WidgetGoal> {
    val byId = goals.associateBy { it.id }
    val selected = when {
        planIds.isNotEmpty() -> planIds.mapNotNull(byId::get).takeIf { it.isNotEmpty() }
        else -> null
    }
        ?: assignmentIds.mapNotNull(byId::get).takeIf { it.isNotEmpty() }
        ?: goals.filter { it.state == "ACTIVE" }
            .sortedByDescending { it.priority }
            .take(limit)

    return selected.take(limit).map {
        WidgetGoal(id = it.id, title = it.title, done = it.isCompleted || it.id in checkedIds)
    }
}
