package com.joidy.app.feature.today

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.joidy.app.net.ApiFactory
import com.joidy.app.net.FocusDayStats
import com.joidy.app.net.FocusStatsDto
import com.joidy.app.net.GamificationStats
import com.joidy.app.net.GoalDto
import com.joidy.app.net.StreakDto
import com.joidy.app.net.WsClient
import com.joidy.app.sync.SyncEngine
import java.io.IOException
import java.time.LocalDate
import kotlinx.coroutines.FlowPreview
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.debounce
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.decodeFromJsonElement

/**
 * Read-only "at-a-glance" dashboard (#2737): today's goals + streaks, XP/level
 * and plant stage, and today's focus stats.
 *
 * Goal selection mirrors the web /today derivation
 * (frontend/src/lib/utils/today.ts::selectTodayGoals): ritual plan → today's
 * planning assignments → top ACTIVE goals by priority. Streak ranking mirrors
 * `todayStreaks` (at-risk → grace → healthy, longest first).
 *
 * Real-time: the API only broadcasts `xp_gained`/`streak_updated` for the
 * domains this screen shows (api/routers/websocket.py —
 * gamification_engine.py is the single emitter); goal completion, streak
 * check-ins and clean focus sessions all funnel through those two types, so
 * those are the only events that invalidate the dashboard. Everything else is
 * covered by pull-to-refresh.
 */
@OptIn(FlowPreview::class) // debounce() on the WS event flow
class TodayViewModel(
    private val apiFactory: ApiFactory,
    private val wsClient: WsClient,
    private val sync: SyncEngine,
) : ViewModel() {

    enum class GoalSource { Ritual, Planned, Active }

    /** Mirrors frontend `StreakHealth`: today's check-in done → Healthy;
     *  unchecked with freeze credits left → Grace; otherwise AtRisk. */
    enum class StreakHealth { Healthy, Grace, AtRisk }

    data class TodayStreak(
        val streak: StreakDto,
        val health: StreakHealth,
    )

    data class UiState(
        /** First load in flight and nothing to show yet. */
        val loading: Boolean = true,
        /** A revalidation (pull-to-refresh / WS) is in flight. */
        val refreshing: Boolean = false,
        /** Hard failure with no data to show — full-screen retry. */
        val error: String? = null,
        /** Last revalidation failed but stale data is on screen. */
        val refreshFailed: Boolean = false,
        val gamification: GamificationStats? = null,
        val goals: List<GoalDto> = emptyList(),
        val goalSource: GoalSource = GoalSource.Active,
        val primaryGoalId: Int? = null,
        /** Goal ids checked off today (server day-checks + completed goals). */
        val checkedGoalIds: Set<Int> = emptySet(),
        /** False while the #2518 day-checks API is absent — goals render
         *  without per-day ticks instead of pretending everything is undone. */
        val dayChecksSupported: Boolean = true,
        val streaks: List<TodayStreak> = emptyList(),
        /** Raw streak count before eligibility filtering — drives the
         *  "no streaks yet" vs "all caught up" empty-state distinction. */
        val totalStreaks: Int = 0,
        val focusToday: FocusDayStats? = null,
        val focusStreak: Int = 0,
        // Raw unfiltered payloads — kept so a partial revalidation failure
        // reuses last-known data instead of collapsing to an empty state.
        val allGoals: List<GoalDto> = emptyList(),
        val allStreaks: List<StreakDto> = emptyList(),
        // Goal-selection tiers kept as inputs — the Room goals flow
        // re-derives the selection whenever the local cache changes (#2794).
        val planIds: List<Int> = emptyList(),
        val assignmentIds: List<Int> = emptyList(),
        val dayCheckGoalIds: List<Int>? = null,
    ) {
        val hasData: Boolean
            get() = gamification != null || allGoals.isNotEmpty() ||
                allStreaks.isNotEmpty() || focusToday != null
    }

    /** Re-run the /today goal selection for a new goal list using the stored
     *  plan/assignment/day-check inputs — called by both the Room flow and
     *  the refresh path. */
    private fun UiState.applyGoals(allGoals: List<GoalDto>): UiState {
        val selection = selectTodayGoals(allGoals, planIds, assignmentIds)
        return copy(
            goals = selection.goals,
            goalSource = selection.source,
            primaryGoalId = selection.primaryGoalId,
            checkedGoalIds = checkedIds(dayCheckGoalIds, selection.goals),
            allGoals = allGoals,
        )
    }

    private val _ui = MutableStateFlow(UiState())
    val ui: StateFlow<UiState> = _ui

    /** Latest Room goal snapshot — the offline read path (#2794): screens
     *  render the local cache while the sync engine keeps it convergent. */
    private var roomGoals: List<GoalDto> = emptyList()

    private var loadJob: Job? = null

    init {
        // Room is the read source for goals: every pull/upsert the sync
        // engine lands re-derives the selection with the latest
        // plan/assignment/day-check inputs.
        viewModelScope.launch {
            sync.goals.collect { entities ->
                roomGoals = entities.map { it.toDto() }
                _ui.update { it.applyGoals(roomGoals) }
            }
        }
        // WS invalidation: the only broadcast types that can change what this
        // screen shows (see class doc). Debounced so an XP burst collapses
        // into a single refetch.
        viewModelScope.launch {
            wsClient.events
                .debounce(WS_DEBOUNCE_MS)
                .collect { event ->
                    val type = (event["type"] as? JsonPrimitive)?.contentOrNull
                    if (type in INVALIDATING_EVENTS) refresh()
                }
        }
        refresh()
    }

    /** Full reload — pull-to-refresh (`manual`) or WS-driven invalidation. */
    fun refresh(manual: Boolean = false) {
        if (loadJob?.isActive == true) return
        loadJob = viewModelScope.launch { load() }
    }

    private suspend fun load() {
        _ui.update {
            it.copy(
                loading = !it.hasData,
                refreshing = true,
                refreshFailed = false,
                error = null,
            )
        }
        val today = LocalDate.now().toString()
        val api = try {
            apiFactory.api()
        } catch (e: Exception) {
            _ui.update { it.copy(loading = false, refreshing = false, error = e.message) }
            return
        }

        // Core payloads gate the error screen; the rest degrade per-card.
        val result = coroutineScope {
            val goalsR = async { runCatching { api.listGoals(limit = 200) } }
            val streaksR = async {
                runCatching { api.listStreaks(includeHistory = false, limit = 200) }
            }
            val gamiR = async { runCatching { api.gamificationStats() } }
            val focusR = async {
                runCatching {
                    apiFactory.json.decodeFromJsonElement<FocusStatsDto>(api.focusStats())
                }
            }
            val ritualR = async { runCatching { api.ritualToday() } }
            val assignR = async { runCatching { api.planningAssignments(today) } }
            val checksR = async { runCatching { api.goalDayChecks(today) } }
            FetchResult(
                goals = goalsR.await(),
                streaks = streaksR.await(),
                gamification = gamiR.await(),
                focus = focusR.await(),
                ritual = ritualR.await(),
                assignments = assignR.await(),
                dayChecks = checksR.await(),
            )
        }

        val fetchedGoals = result.goals.getOrNull()
        val allStreaks = result.streaks.getOrNull()
        // Keep the Room cache in step with a successful fetch; the synced flow
        // re-derives the selection below — and it's also the fallback read
        // path when the fetch fails (#2794).
        if (fetchedGoals != null) runCatching { sync.ingestGoals(fetchedGoals) }
        val allGoals = fetchedGoals ?: roomGoals.ifEmpty { null }
        val coreFailed = allGoals == null && allStreaks == null

        _ui.update { prev ->
            if (coreFailed && !prev.hasData) {
                return@update prev.copy(
                    loading = false,
                    refreshing = false,
                    error = errorMessage(result.goals.exceptionOrNull()),
                )
            }
            val goals = allGoals ?: prev.allGoals
            val streaksAll = allStreaks ?: prev.allStreaks
            val plan = result.ritual.getOrNull()?.session?.plan
            val focus = result.focus.getOrNull()
            prev.copy(
                loading = false,
                refreshing = false,
                // Keeping stale data beats blanking the screen (#2737 AC:
                // "retry, not stale-forever") — the banner offers the retry.
                // Optional tiers (ritual plan, assignments, day-checks) fail
                // soft: they degrade to the next selection tier, not to a
                // banner, so a 404 on an older server doesn't nag forever.
                refreshFailed = result.goals.isFailure || result.streaks.isFailure ||
                    result.gamification.isFailure || result.focus.isFailure,
                error = null,
                gamification = result.gamification.getOrNull() ?: prev.gamification,
                dayChecksSupported = result.dayChecks.isSuccess,
                streaks = todayStreaks(streaksAll),
                totalStreaks = streaksAll.size,
                focusToday = focus?.byDay?.find { it.day == today } ?: prev.focusToday,
                focusStreak = focus?.currentStreak ?: prev.focusStreak,
                allStreaks = streaksAll,
                planIds = plan?.orderedIds().orEmpty(),
                assignmentIds = result.assignments.getOrNull()?.goalIds.orEmpty(),
                dayCheckGoalIds = result.dayChecks.getOrNull()?.goalIds,
            ).applyGoals(goals)
        }
    }

    private class FetchResult(
        val goals: Result<List<GoalDto>>,
        val streaks: Result<List<StreakDto>>,
        val gamification: Result<GamificationStats>,
        val focus: Result<FocusStatsDto>,
        val ritual: Result<com.joidy.app.net.RitualToday>,
        val assignments: Result<com.joidy.app.net.PlanningAssignments>,
        val dayChecks: Result<com.joidy.app.net.GoalDayChecks>,
    )

    private fun errorMessage(t: Throwable?): String = when (t) {
        is IOException -> "Can't reach the server — check your connection."
        else -> "Server error${t?.message?.let { ": $it" } ?: ""}"
    }

    private companion object {
        /** Broadcast types that can change dashboard data
         *  (api/services/gamification_engine.py emitters). */
        val INVALIDATING_EVENTS = setOf("xp_gained", "streak_updated")
        const val WS_DEBOUNCE_MS = 600L
    }
}

// ── Selection/derivation helpers (mirrors frontend/src/lib/utils/today.ts) ───

private data class GoalSelection(
    val goals: List<GoalDto>,
    val source: TodayViewModel.GoalSource,
    val primaryGoalId: Int?,
)

private fun com.joidy.app.net.RitualPlan.orderedIds(): List<Int> =
    buildList {
        primaryGoalId?.let(::add)
        addAll(secondaryGoalIds)
        addAll(lightTaskIds)
    }.distinct()

private fun selectTodayGoals(
    goals: List<GoalDto>,
    planIds: List<Int>,
    assignmentIds: List<Int>,
    limit: Int = 6,
): GoalSelection {
    val byId = goals.associateBy { it.id }

    val fromPlan = planIds.mapNotNull(byId::get)
    if (fromPlan.isNotEmpty()) {
        return GoalSelection(
            fromPlan.take(limit),
            TodayViewModel.GoalSource.Ritual,
            planIds.firstOrNull(),
        )
    }

    val planned = assignmentIds.mapNotNull(byId::get)
    if (planned.isNotEmpty()) {
        return GoalSelection(planned.take(limit), TodayViewModel.GoalSource.Planned, null)
    }

    return GoalSelection(
        goals.filter { it.state == "ACTIVE" }
            .sortedByDescending { it.priority }
            .take(limit),
        TodayViewModel.GoalSource.Active,
        null,
    )
}

private fun streakHealth(s: StreakDto): TodayViewModel.StreakHealth = when {
    s.todayChecked -> TodayViewModel.StreakHealth.Healthy
    !s.isSystem && s.freezeCount - s.freezeUsed > 0 -> TodayViewModel.StreakHealth.Grace
    else -> TodayViewModel.StreakHealth.AtRisk
}

/** Web `isStreakCompleted`: a streak past its target date is finished. */
private fun isStreakCompleted(s: StreakDto, today: LocalDate): Boolean {
    val target = s.targetDate?.take(10)?.let {
        runCatching { LocalDate.parse(it) }.getOrNull()
    } ?: return false
    return !today.isBefore(target)
}

private fun todayStreaks(
    streaks: List<StreakDto>,
    today: LocalDate = LocalDate.now(),
    limit: Int = 5,
): List<TodayViewModel.TodayStreak> {
    val rank = mapOf(
        TodayViewModel.StreakHealth.AtRisk to 0,
        TodayViewModel.StreakHealth.Grace to 1,
        TodayViewModel.StreakHealth.Healthy to 2,
    )
    return streaks
        .filter { !it.isArchived && !isStreakCompleted(it, today) }
        .map { TodayViewModel.TodayStreak(it, streakHealth(it)) }
        .sortedWith(
            compareBy<TodayViewModel.TodayStreak> { rank.getValue(it.health) }
                .thenByDescending { it.streak.currentStreak },
        )
        .take(limit)
}

private fun checkedIds(dayCheckIds: List<Int>?, goals: List<GoalDto>): Set<Int> =
    buildSet {
        dayCheckIds?.let(::addAll)
        goals.filter { it.isCompleted }.forEach { add(it.id) }
    }
