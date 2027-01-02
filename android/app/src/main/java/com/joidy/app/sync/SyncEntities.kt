package com.joidy.app.sync

import androidx.room.Entity
import androidx.room.PrimaryKey
import com.joidy.app.net.FocusSession
import com.joidy.app.net.GoalDto
import com.joidy.app.net.MoodEntry
import com.joidy.app.net.NoteDto
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

/**
 * Room schema for the offline-first sync engine (#2794).
 *
 * Entities mirror the server DTOs one-to-one; `updatedAt` keeps the raw
 * ISO-8601 payload (the pull cursor is replayed to the server verbatim) while
 * `updatedAtMs` is its parsed epoch form used for ordering and the
 * no-regression upsert guard.
 *
 * `sync_mutations` is the ordered write queue (generalized CaptureOutbox,
 * #2777): every local write lands a row FIFO with a `clientRequestId` so a
 * retried push can never duplicate (#2793 idempotency contract).
 */

// entity_type values shared with the API's sync_tombstones rows.
const val ENTITY_NOTE = "note"
const val ENTITY_GOAL = "goal"
const val ENTITY_MOOD = "mood"
const val ENTITY_FOCUS_SESSION = "focus_session"

// Mutation ops.
const val OP_CREATE = "create"
const val OP_UPDATE = "update"
const val OP_DELETE = "delete"

// Mutation lifecycle.
const val STATUS_PENDING = "pending"
const val STATUS_FAILED = "failed"
const val STATUS_CONFLICTED = "conflicted"

// sync_cursors row names — one inclusive pull cursor per surface.
const val CURSOR_NOTE = "note"
const val CURSOR_GOAL = "goal"
const val CURSOR_MOOD = "mood"
const val CURSOR_FOCUS_SESSION = "focus_session"
const val CURSOR_TOMBSTONE = "tombstone"

/** Bootstrap cursor: no stored cursor → pull from the epoch, which turns the
 *  first sync into a paginated full pull before switching to cursor mode. */
const val CURSOR_EPOCH = "1970-01-01T00:00:00Z"

private val mapperJson = Json { ignoreUnknownKeys = true; encodeDefaults = true }

@Entity(tableName = "notes")
data class NoteEntity(
    @PrimaryKey val id: Int,
    val title: String,
    val content: String,
    val source: String,
    val sourcePath: String?,
    /** JSON array — list reads don't need relational tag queries yet. */
    val tagsJson: String,
    val createdAt: String?,
    val updatedAt: String?,
    val updatedAtMs: Long,
) {
    @get:androidx.room.Ignore
    val tags: List<String>
        get() = runCatching { mapperJson.decodeFromString<List<String>>(tagsJson) }.getOrDefault(emptyList())

    fun toDto() = NoteDto(
        id = id,
        title = title,
        content = content,
        source = source,
        sourcePath = sourcePath,
        tags = tags,
        createdAt = createdAt,
        updatedAt = updatedAt,
    )
}

@Entity(tableName = "goals")
data class GoalEntity(
    @PrimaryKey val id: Int,
    val title: String,
    val description: String?,
    val temporality: String?,
    val context: String?,
    val measurementType: String?,
    val targetValue: Double?,
    val currentValue: Double?,
    val state: String?,
    val color: String?,
    val priority: Int,
    val progressPct: Int,
    val pendingRemoval: Boolean,
    val isCompleted: Boolean,
    val completedAt: String?,
    val createdAt: String?,
    val updatedAt: String?,
    val updatedAtMs: Long,
) {
    fun toDto() = GoalDto(
        id = id,
        title = title,
        description = description,
        temporality = temporality,
        context = context,
        measurementType = measurementType,
        targetValue = targetValue,
        currentValue = currentValue,
        state = state,
        color = color,
        priority = priority,
        progressPct = progressPct,
        pendingRemoval = pendingRemoval,
        isCompleted = isCompleted,
        completedAt = completedAt,
        createdAt = createdAt,
        updatedAt = updatedAt,
    )
}

@Entity(tableName = "mood_entries")
data class MoodEntryEntity(
    @PrimaryKey val id: Int,
    val score: Int,
    val note: String?,
    val entryDate: String?,
    val createdAt: String?,
    val updatedAt: String?,
    val updatedAtMs: Long,
) {
    fun toDto() = MoodEntry(
        id = id,
        score = score,
        note = note,
        entryDate = entryDate,
        createdAt = createdAt,
        updatedAt = updatedAt,
    )
}

@Entity(tableName = "focus_sessions")
data class FocusSessionEntity(
    @PrimaryKey val id: Int,
    val clientSessionId: String?,
    val noteId: Int?,
    val startedAt: String?,
    val endedAt: String?,
    val plannedMinutes: Int,
    val elapsedSeconds: Int,
    val pomodorosDone: Int,
    val status: String,
    val distractionCount: Int,
    val distractionEventsJson: String,
    val createdAt: String?,
    val updatedAt: String?,
    val updatedAtMs: Long,
)

/** Per-surface pull cursor: the max `updated_at` (or `deleted_at`) already
 *  consumed, replayed verbatim as the next `updated_since`/`since`. */
@Entity(tableName = "sync_cursors")
data class SyncCursorEntity(
    @PrimaryKey val name: String,
    val cursor: String,
)

/** One ordered offline write. `clientRequestId` rides every pushed write for
 *  server-side idempotency; `status` moves pending → failed/conflicted on the
 *  outbox failure taxonomy (4xx poison / 409 precondition vs retriable). */
@Entity(tableName = "sync_mutations")
data class SyncMutationEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val entityType: String,
    val op: String,
    /** Server id of the target row; null while a CREATE is unsent. */
    val entityId: Int?,
    /** Serialized request body (NoteCreate / NoteUpdate / GoalCreate / …). */
    val payload: String,
    val clientRequestId: String,
    /** Human label for queue/conflict surfaces (note title, "Mood 3/5"). */
    val label: String,
    val createdAtEpochMs: Long,
    val attempts: Int = 0,
    val status: String = STATUS_PENDING,
    val lastError: String? = null,
)

// ── DTO → entity mapping (pull/upsert path) ─────────────────────────────────

fun NoteDto.toEntity() = NoteEntity(
    id = id,
    title = title,
    content = content,
    source = source,
    sourcePath = sourcePath,
    tagsJson = mapperJson.encodeToString(tags),
    createdAt = createdAt,
    updatedAt = updatedAt,
    updatedAtMs = SyncTime.toEpochMs(updatedAt),
)

fun GoalDto.toEntity() = GoalEntity(
    id = id,
    title = title,
    description = description,
    temporality = temporality,
    context = context,
    measurementType = measurementType,
    targetValue = targetValue,
    currentValue = currentValue,
    state = state,
    color = color,
    priority = priority,
    progressPct = progressPct,
    pendingRemoval = pendingRemoval,
    isCompleted = isCompleted,
    completedAt = completedAt,
    createdAt = createdAt,
    updatedAt = updatedAt,
    updatedAtMs = SyncTime.toEpochMs(updatedAt),
)

fun MoodEntry.toEntity() = MoodEntryEntity(
    id = id,
    score = score,
    note = note,
    entryDate = entryDate,
    createdAt = createdAt,
    updatedAt = updatedAt,
    updatedAtMs = SyncTime.toEpochMs(updatedAt),
)

fun FocusSession.toEntity() = FocusSessionEntity(
    id = id,
    clientSessionId = clientSessionId,
    noteId = noteId,
    startedAt = startedAt,
    endedAt = endedAt,
    plannedMinutes = plannedMinutes,
    elapsedSeconds = elapsedSeconds,
    pomodorosDone = pomodorosDone,
    status = status,
    distractionCount = distractionCount,
    distractionEventsJson = mapperJson.encodeToString(distractionEvents),
    createdAt = createdAt,
    updatedAt = updatedAt,
    updatedAtMs = SyncTime.toEpochMs(updatedAt),
)
