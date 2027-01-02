package com.joidy.app.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject

// ── Auth (api/routers/auth.py) ────────────────────────────────────────────────

@Serializable
data class LoginRequest(
    val password: String = "",
    val username: String = "user",
)

@Serializable
data class TokenResponse(
    @SerialName("access_token") val accessToken: String,
    @SerialName("refresh_token") val refreshToken: String,
    @SerialName("token_type") val tokenType: String = "bearer",
)

@Serializable
data class RefreshRequest(
    @SerialName("refresh_token") val refreshToken: String,
)

@Serializable
data class LogoutRequest(
    @SerialName("refresh_token") val refreshToken: String = "",
)

@Serializable
data class AuthStatus(val enabled: Boolean = true)

@Serializable
data class StatusResponse(val status: String = "ok")

/** Client side of POST /auth/pair/redeem (#2741): the QR carries a one-time
 *  pairing code the device redeems for a JWT pair. */
@Serializable
data class PairRedeemRequest(
    val code: String,
    @SerialName("device_name") val deviceName: String,
)

// ── Focus (api/routers/focus.py) ─────────────────────────────────────────────

@Serializable
data class SessionStart(
    @SerialName("client_session_id") val clientSessionId: String,
    @SerialName("note_id") val noteId: Int? = null,
    @SerialName("planned_minutes") val plannedMinutes: Int = 25,
)

@Serializable
data class SessionFinish(
    val status: String,
    @SerialName("elapsed_seconds") val elapsedSeconds: Int,
    @SerialName("pomodoros_done") val pomodorosDone: Int? = null,
)

@Serializable
data class FocusEventIn(
    val type: String,
    @SerialName("occurred_at") val occurredAt: String? = null,
    val metadata: JsonObject? = null,
)

@Serializable
data class FocusSession(
    val id: Int,
    @SerialName("user_id") val userId: Int? = null,
    @SerialName("note_id") val noteId: Int? = null,
    @SerialName("client_session_id") val clientSessionId: String? = null,
    @SerialName("started_at") val startedAt: String? = null,
    @SerialName("ended_at") val endedAt: String? = null,
    @SerialName("planned_minutes") val plannedMinutes: Int = 0,
    @SerialName("elapsed_seconds") val elapsedSeconds: Int = 0,
    @SerialName("pomodoros_done") val pomodorosDone: Int = 0,
    val status: String = "",
    @SerialName("distraction_count") val distractionCount: Int = 0,
    @SerialName("distraction_events") val distractionEvents: List<JsonObject> = emptyList(),
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
    // Present only on the POST /focus/sessions/{id}/finish response.
    @SerialName("xp_awarded") val xpAwarded: Int = 0,
    @SerialName("xp_events") val xpEvents: List<String> = emptyList(),
    val message: String = "",
)

@Serializable
data class FocusEventResult(
    @SerialName("session_id") val sessionId: Int,
    @SerialName("distraction_count") val distractionCount: Int = 0,
    @SerialName("nag_sent") val nagSent: Boolean = false,
)

/** Shape of GET /focus/stats (api/services/focus_service.py::get_stats).
 *  The endpoint stays JsonElement on JoidyApi for the Focus feature (#2735);
 *  the dashboard decodes that element into this type. */
@Serializable
data class FocusStatsDto(
    @SerialName("total_sessions") val totalSessions: Int = 0,
    @SerialName("active_sessions") val activeSessions: Int = 0,
    @SerialName("completed_sessions") val completedSessions: Int = 0,
    @SerialName("abandoned_sessions") val abandonedSessions: Int = 0,
    @SerialName("clean_sessions") val cleanSessions: Int = 0,
    @SerialName("total_minutes") val totalMinutes: Double = 0.0,
    @SerialName("total_distractions") val totalDistractions: Int = 0,
    @SerialName("completion_rate") val completionRate: Double = 0.0,
    @SerialName("current_streak") val currentStreak: Int = 0,
    @SerialName("longest_streak") val longestStreak: Int = 0,
    @SerialName("by_day") val byDay: List<FocusDayStats> = emptyList(),
)

/** One entry of FocusStatsDto.by_day: `{"day","sessions","minutes","distractions"}`. */
@Serializable
data class FocusDayStats(
    val day: String = "",
    val sessions: Int = 0,
    val minutes: Double = 0.0,
    val distractions: Int = 0,
)

// ── Goals (api/routers/goals.py::_serialize_goal) ─────────────────────────────

@Serializable
data class GoalDto(
    val id: Int,
    val title: String = "",
    val description: String? = null,
    val temporality: String? = null,
    val context: String? = null,
    @SerialName("measurement_type") val measurementType: String? = null,
    @SerialName("target_value") val targetValue: Double? = null,
    @SerialName("current_value") val currentValue: Double? = null,
    val state: String? = null,
    val color: String? = null,
    val priority: Int = 0,
    @SerialName("progress_pct") val progressPct: Int = 0,
    @SerialName("pending_removal") val pendingRemoval: Boolean = false,
    @SerialName("is_completed") val isCompleted: Boolean = false,
    @SerialName("completed_at") val completedAt: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
)

/** POST /goals/{id}/checkin body — marks the goal done for the local day
 *  (notification "Mark done" action, #2738). `source` is server-side
 *  Literal["manual","ritual","system"]. */
@Serializable
data class GoalDayCheckIn(
    @SerialName("check_date") val checkDate: String? = null,
    val source: String = "manual",
)

/** GET /goals/day-checks (api/routers/goals.py::list_day_checks, #2518): the
 *  goal ids checked off for one local day — the "done today" state the
 *  dashboard renders next to each goal. */
@Serializable
data class GoalDayChecks(
    val date: String = "",
    @SerialName("goal_ids") val goalIds: List<Int> = emptyList(),
    val total: Int = 0,
)

/** GET /planning/assignments?date=… (api/routers/planning.py): the goals the
 *  user planned into today — second tier of the web /today goal selection. */
@Serializable
data class PlanningAssignments(
    val date: String = "",
    @SerialName("goal_ids") val goalIds: List<Int> = emptyList(),
)

// ── Notes (api/routers/notes.py) ──────────────────────────────────────────────

/** POST /notes — quick capture sends `tags=["inbox"]` so the note routes into
 *  the managed vault inbox folder (#1811) instead of staying folderless.
 *  `clientRequestId` is the write idempotency key (#2793): retrying a POST
 *  with the same key replays the first response instead of duplicating. */
@Serializable
data class NoteCreate(
    val title: String,
    val content: String = "",
    val tags: List<String> = emptyList(),
    val source: String = "joidy",
    @SerialName("client_request_id") val clientRequestId: String? = null,
)

/** PUT /notes/{id} — nulls are dropped by the serializer, so only set fields
 *  are sent. `expectedUpdatedAt` is the optimistic-concurrency precondition
 *  (#2793): send the `updated_at` the client last saw; a mismatch answers
 *  409 instead of silently last-writer-wins. */
@Serializable
data class NoteUpdate(
    val title: String? = null,
    val content: String? = null,
    val tags: List<String>? = null,
    @SerialName("source_path") val sourcePath: String? = null,
    val source: String? = null,
    @SerialName("expected_updated_at") val expectedUpdatedAt: String? = null,
)

/** Response body of POST /notes (the `gamification` key is ignored) and of
 *  GET /notes/ + GET/PUT /notes/{id} (`note_to_response`). The list shape
 *  defers `content` server-side → "" unless `include_content=true`. */
@Serializable
data class NoteDto(
    val id: Int,
    val title: String = "",
    val content: String = "",
    val source: String = "",
    @SerialName("source_path") val sourcePath: String? = null,
    val tags: List<String> = emptyList(),
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
)

/** POST /goals — everything else defaults server-side (ONEOFF / COUNT / 1.0).
 *  `clientRequestId` is the write idempotency key (#2793). */
@Serializable
data class GoalCreate(
    val title: String,
    @SerialName("client_request_id") val clientRequestId: String? = null,
)

/** PUT /goals/{id} — nulls dropped on encode; only the commonly edited
 *  fields are modeled (the server accepts the rest of GoalUpdate too). */
@Serializable
data class GoalUpdate(
    val title: String? = null,
    val description: String? = null,
    val state: String? = null,
    val color: String? = null,
    val priority: Int? = null,
)

// ── Personal streaks (api/routers/personal_streaks.py::_streak_to_dict) ───────

@Serializable
data class StreakDto(
    val id: Int,
    val name: String = "",
    val emoji: String = "",
    val icon: String = "",
    val color: String = "",
    val category: String = "general",
    val frequency: String = "daily",
    @SerialName("start_date") val startDate: String? = null,
    @SerialName("target_date") val targetDate: String? = null,
    @SerialName("current_streak") val currentStreak: Int = 0,
    @SerialName("longest_streak") val longestStreak: Int = 0,
    @SerialName("total_checkins") val totalCheckins: Int = 0,
    @SerialName("freeze_count") val freezeCount: Int = 0,
    @SerialName("freeze_used") val freezeUsed: Int = 0,
    @SerialName("is_system") val isSystem: Boolean = false,
    @SerialName("days_remaining") val daysRemaining: Int? = null,
    @SerialName("completion_pct") val completionPct: Int? = null,
    @SerialName("today_checked") val todayChecked: Boolean = false,
    @SerialName("is_archived") val isArchived: Boolean = false,
    val history: List<JsonObject> = emptyList(),
)

// ── Gamification (api/routers/gamification.py::get_stats) ────────────────────

@Serializable
data class GamificationStats(
    @SerialName("total_xp") val totalXp: Int = 0,
    @SerialName("current_streak") val currentStreak: Int = 0,
    @SerialName("longest_streak") val longestStreak: Int = 0,
    @SerialName("plant_stage") val plantStage: Int = 0,
    @SerialName("plant_stage_name") val plantStageName: String = "",
    @SerialName("xp_to_next_stage") val xpToNextStage: Int? = null,
    val level: Int = 1,
    @SerialName("xp_to_next_level") val xpToNextLevel: Int? = null,
    @SerialName("level_progress") val levelProgress: Double = 0.0,
    @SerialName("streak_freezes") val streakFreezes: Int = 0,
)

// ── Ritual (api/routers/ritual.py::get_today) ─────────────────────────────────

/** The ritual-day plan — first tier of the web /today goal selection
 *  (frontend `selectTodayGoals`). The dashboard reads it read-only. */
@Serializable
data class RitualPlan(
    @SerialName("plan_mode") val planMode: String? = null,
    @SerialName("primary_goal_id") val primaryGoalId: Int? = null,
    @SerialName("secondary_goal_ids") val secondaryGoalIds: List<Int> = emptyList(),
    @SerialName("light_task_ids") val lightTaskIds: List<Int> = emptyList(),
)

@Serializable
data class RitualSessionDto(
    val day: String? = null,
    @SerialName("startup_status") val startupStatus: String? = null,
    val plan: RitualPlan? = null,
)

@Serializable
data class RitualToday(
    val session: RitualSessionDto? = null,
)

// ── Mood (api/routers/mood.py) ───────────────────────────────────────────────

@Serializable
data class MoodCreate(
    val score: Int,
    val note: String? = null,
    @SerialName("client_request_id") val clientRequestId: String? = null,
)

@Serializable
data class MoodEntry(
    val id: Int,
    val score: Int,
    val note: String? = null,
    @SerialName("entry_date") val entryDate: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
)

// ── AI chat (api/routers/ai.py) ───────────────────────────────────────────────

@Serializable
data class ChatMessage(
    val role: String,
    val content: String,
)

@Serializable
data class ChatRequest(
    val messages: List<ChatMessage>,
    @SerialName("session_id") val sessionId: Int? = null,
)

@Serializable
data class ChatResponse(
    val response: String? = null,
    val status: String? = null,
    val suggestions: List<String> = emptyList(),
    @SerialName("session_id") val sessionId: Int? = null,
    val error: String? = null,
)

// ── Client sync (api/routers/sync.py::get_tombstones, #2793) ─────────────────

/** One hard-delete record a sync client replays on incremental pull. The
 *  entity row stays deleted — the tombstone only carries the identifiers
 *  needed to drop the local copy. `deletedBy` distinguishes `api`/`vault`/
 *  `inbox` delete paths. */
@Serializable
data class TombstoneDto(
    @SerialName("entity_type") val entityType: String,
    @SerialName("entity_id") val entityId: Int,
    @SerialName("deleted_by") val deletedBy: String = "api",
    @SerialName("deleted_at") val deletedAt: String? = null,
)

/** One SSE frame from POST /ai/chat/stream — event names are `session`,
 *  `meta`, `token`, `done`, `error` (api/routers/ai.py). */
data class SseEvent(
    val event: String,
    val data: String,
)

// ── Chat history (GET /ai/chat/history) ───────────────────────────────────────

/** Stored turn inside `chat_sessions.messages` — `ts` is epoch-millis and
 *  `error` marks a failed assistant exchange (#1460). */
@Serializable
data class ChatHistoryMessage(
    val role: String,
    val content: String,
    val ts: Long? = null,
    val error: Boolean = false,
)

@Serializable
data class ChatHistoryResponse(
    @SerialName("session_id") val sessionId: Int? = null,
    val messages: List<ChatHistoryMessage> = emptyList(),
)
