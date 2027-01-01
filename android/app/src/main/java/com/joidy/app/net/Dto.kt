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
)

@Serializable
data class FocusEventResult(
    @SerialName("session_id") val sessionId: Int,
    @SerialName("distraction_count") val distractionCount: Int = 0,
    @SerialName("nag_sent") val nagSent: Boolean = false,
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
    @SerialName("current_streak") val currentStreak: Int = 0,
    @SerialName("longest_streak") val longestStreak: Int = 0,
    @SerialName("total_checkins") val totalCheckins: Int = 0,
    @SerialName("days_remaining") val daysRemaining: Int? = null,
    @SerialName("completion_pct") val completionPct: Int? = null,
    @SerialName("today_checked") val todayChecked: Boolean = false,
    @SerialName("is_archived") val isArchived: Boolean = false,
    val history: List<JsonObject> = emptyList(),
)

// ── Mood (api/routers/mood.py) ───────────────────────────────────────────────

@Serializable
data class MoodCreate(
    val score: Int,
    val note: String? = null,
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

/** One SSE frame from POST /ai/chat/stream — event names are `session`,
 *  `meta`, `token`, `done`, `error` (api/routers/ai.py). */
data class SseEvent(
    val event: String,
    val data: String,
)
