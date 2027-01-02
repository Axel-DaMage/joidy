package com.joidy.app.net

import kotlinx.serialization.json.JsonElement
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.PUT
import retrofit2.http.Path
import retrofit2.http.Query

/**
 * Typed client for the endpoints the Android MVP consumes. The app is a thin
 * client — no business logic duplication; complex/heterogeneous payloads
 * (stats aggregates) stay JsonElement until a feature screen pins a shape.
 *
 * POST /ai/chat/stream is SSE and deliberately not here — Retrofit does not
 * speak SSE; [ChatStreamClient] handles it over plain OkHttp.
 */
interface JoidyApi {

    // ── Focus ──
    @POST("focus/sessions")
    suspend fun startSession(@Body body: SessionStart): FocusSession

    @GET("focus/sessions")
    suspend fun listSessions(
        @Query("limit") limit: Int = 50,
        @Query("offset") offset: Int = 0,
        /** Incremental sync pull (#2793): inclusive ISO-8601 cursor — rows
         *  changed since it, ordered `updated_at ASC, id ASC`. */
        @Query("updated_since") updatedSince: String? = null,
    ): List<FocusSession>

    @POST("focus/sessions/{id}/events")
    suspend fun recordEvent(
        @Path("id") sessionId: Int,
        @Body body: FocusEventIn,
    ): FocusEventResult

    @POST("focus/sessions/{id}/finish")
    suspend fun finishSession(
        @Path("id") sessionId: Int,
        @Body body: SessionFinish,
    ): FocusSession

    @GET("focus/stats")
    suspend fun focusStats(): JsonElement

    // ── Notes ──
    @POST("notes/")
    suspend fun createNote(@Body body: NoteCreate): NoteDto

    /** Response wrapper (not a bare List) so callers can read the
     *  X-Total-Count / X-Has-More pagination headers (services/pagination.py)
     *  and the body for sync pulls. List items defer `content` server-side
     *  unless [includeContent] is set. */
    @GET("notes/")
    suspend fun listNotes(
        @Query("skip") skip: Int = 0,
        @Query("limit") limit: Int = 100,
        @Query("tag") tag: String? = null,
        @Query("source_path") sourcePath: String? = null,
        /** Incremental sync pull (#2793): inclusive ISO-8601 cursor — rows
         *  changed since it, ordered `updated_at ASC, id ASC`. */
        @Query("updated_since") updatedSince: String? = null,
        /** `content` is deferred server-side by default; sync pulls need the
         *  full body so the local cache is self-sufficient offline. */
        @Query("include_content") includeContent: Boolean = false,
    ): Response<List<NoteDto>>

    /** Full note incl. markdown content. */
    @GET("notes/{id}")
    suspend fun getNote(@Path("id") noteId: Int): NoteDto
    @PUT("notes/{id}")
    suspend fun updateNote(
        @Path("id") noteId: Int,
        @Body body: NoteUpdate,
    ): NoteDto

    /** 204 on success; 404 surfaces as HttpException. */
    @DELETE("notes/{id}")
    suspend fun deleteNote(@Path("id") noteId: Int)

    /** Notes that [[wikilink]] to this one (list shape — no content). */
    @GET("notes/{id}/backlinks")
    suspend fun noteBacklinks(@Path("id") noteId: Int): List<NoteDto>
    // ── Goals ──
    @POST("goals/")
    suspend fun createGoal(@Body body: GoalCreate): GoalDto

    @GET("goals/")
    suspend fun listGoals(
        @Query("skip") skip: Int = 0,
        @Query("limit") limit: Int = 100,
        @Query("state") state: String? = null,
        @Query("context") context: String? = null,
        /** Incremental sync pull (#2793): inclusive ISO-8601 cursor — rows
         *  changed since it, ordered `updated_at ASC, id ASC`. */
        @Query("updated_since") updatedSince: String? = null,
    ): List<GoalDto>

    @GET("goals/{id}")
    suspend fun getGoal(@Path("id") goalId: Int): GoalDto

    @PUT("goals/{id}")
    suspend fun updateGoal(
        @Path("id") goalId: Int,
        @Body body: GoalUpdate,
    ): GoalDto

    @DELETE("goals/{id}")
    suspend fun deleteGoal(@Path("id") goalId: Int)

    @GET("goals/execution-queue")
    suspend fun executionQueue(): JsonElement

    // Notification actions (#2738): "Mark done" maps to the terminal
    // /complete (terminal goals) or the per-day /checkin (recurring goals).
    @POST("goals/{id}/complete")
    suspend fun completeGoal(@Path("id") goalId: Int): JsonElement

    @POST("goals/{id}/checkin")
    suspend fun checkinGoal(
        @Path("id") goalId: Int,
        @Body body: GoalDayCheckIn = GoalDayCheckIn(),
    ): JsonElement

    /** Per-day check-off state for goals (#2518). `check_date` defaults
     *  server-side to the logical today when omitted. */
    @GET("goals/day-checks")
    suspend fun goalDayChecks(@Query("check_date") date: String? = null): GoalDayChecks

    // ── Planning ──
    @GET("planning/assignments")
    suspend fun planningAssignments(@Query("date") date: String): PlanningAssignments

    // ── Ritual ──
    /** Today's ritual session + plan — the first tier of the /today goal
     *  selection. `session.plan` is null while the Startup is pending. */
    @GET("ritual/today")
    suspend fun ritualToday(): RitualToday

    // ── Gamification ──
    @GET("gamification/stats")
    suspend fun gamificationStats(): GamificationStats

    // ── Personal streaks ──
    @GET("personal-streaks/")
    suspend fun listStreaks(
        @Query("include_history") includeHistory: Boolean = false,
        @Query("limit") limit: Int = 50,
        @Query("offset") offset: Int = 0,
    ): List<StreakDto>

    @GET("personal-streaks/stats")
    suspend fun streakStats(): JsonElement

    // Notification "Check in" action (#2738).
    @POST("personal-streaks/{id}/checkin")
    suspend fun checkinStreak(@Path("id") streakId: Int): JsonElement

    // ── Stats ──
    @GET("stats/activity")
    suspend fun activityStats(): JsonElement

    @GET("stats/system")
    suspend fun systemStats(): JsonElement

    // ── Mood ──
    @POST("mood/")
    suspend fun setMood(@Body body: MoodCreate): MoodEntry

    @GET("mood/today")
    suspend fun todayMood(): MoodEntry?

    @GET("mood/history")
    suspend fun moodHistory(
        @Query("days") days: Int = 30,
        /** Incremental sync pull (#2793): inclusive ISO-8601 cursor — the
         *  `days` window is dropped server-side and every changed entry is
         *  returned, ordered `updated_at ASC, id ASC`. */
        @Query("updated_since") updatedSince: String? = null,
    ): List<MoodEntry>

    @GET("mood/stats")
    suspend fun moodStats(): JsonElement

    // ── Client sync (#2793) ──
    /** Hard-delete records for incremental sync. `since` is inclusive;
     *  ordered `deleted_at ASC` + id tiebreak. Page until a short page —
     *  totals ride pagination headers the client doesn't need. */
    @GET("sync/tombstones")
    suspend fun listTombstones(
        @Query("since") since: String? = null,
        @Query("entity_type") entityType: String? = null,
        @Query("limit") limit: Int = 200,
        @Query("offset") offset: Int = 0,
    ): List<TombstoneDto>

    // ── AI chat ──
    @POST("ai/chat")
    suspend fun chat(@Body body: ChatRequest): ChatResponse

    /** Most recent chat session: `{"session_id": int?, "messages": [...]}`. */
    @GET("ai/chat/history")
    suspend fun chatHistory(): JsonElement

    /** Clears all server-side chat sessions (the web "clear conversation"
     *  action, api/routers/ai.py::clear_chat_history). */
    @DELETE("ai/chat/history")
    suspend fun clearChatHistory(): JsonElement
}
