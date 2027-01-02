package com.joidy.app.sync

import android.content.Context
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import androidx.room.Room
import com.joidy.app.data.ProfileStore
import com.joidy.app.data.ServerProfile
import com.joidy.app.net.ApiFactory
import com.joidy.app.net.FocusSession
import com.joidy.app.net.GoalCreate
import com.joidy.app.net.GoalDto
import com.joidy.app.net.GoalUpdate
import com.joidy.app.net.JoidyApi
import com.joidy.app.net.MoodCreate
import com.joidy.app.net.MoodEntry
import com.joidy.app.net.NoteCreate
import com.joidy.app.net.NoteDto
import com.joidy.app.net.NoteUpdate
import com.joidy.app.net.TombstoneDto
import com.joidy.app.net.WsClient
import java.io.IOException
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.filter
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.flatMapLatest
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.encodeToJsonElement
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject
import retrofit2.HttpException

// The pre-Room capture outbox (#2777) lived in a Preferences DataStore. Its
// pending entries are migrated into the mutation queue on first sync so no
// offline capture is stranded by the upgrade.
private val Context.legacyOutboxStore by preferencesDataStore(name = "capture_outbox")

/**
 * Offline-first bidirectional sync engine (#2794).
 *
 * Room is the local source of truth; the server is reconciled against it in
 * two ordered halves:
 *
 *  - **Push** — every local write lands in `sync_mutations` FIFO with a
 *    `client_request_id` (the #2793 idempotency key — a retried write replays
 *    server-side, never duplicates). Drain happens on enqueue, on app start
 *    and on every WS `Connected` transition. Failure taxonomy inherited from
 *    CaptureOutbox: 401/403 poisons + stops the pass, other 4xx marks the
 *    entry FAILED, 409 marks it CONFLICTED (surfaced, never silently
 *    overwritten), 5xx/IO keeps it PENDING until [MAX_ATTEMPTS].
 *  - **Pull** — per-entity inclusive `updated_since` cursors in
 *    `sync_cursors` (empty cursor → epoch → paginated full pull, then cursor
 *    mode). Upserts never regress: a server row is applied only when its
 *    `updated_at` is at least the local one; ties go to the server, matching
 *    the API's `updated_at ASC, id ASC` contract. Tombstones hard-delete
 *    locally.
 *
 * Triggers: WS `Connected` transition, entity-relevant WS events
 * (`note_created`/`note_updated`/`vault_synced` → targeted refetch by id,
 * `vault_sync_complete`/`goal_completed` → cursor pull), app start, profile
 * switch, and [syncNow] for manual refresh.
 *
 * Data isolation: one Room file per server profile — each account keeps its
 * own cache, cursors and pending queue.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class SyncEngine(
    context: Context,
    private val profileStore: ProfileStore,
    private val apiFactory: ApiFactory,
    private val wsClient: WsClient,
) {
    private val appContext = context.applicationContext
    private val json = Json {
        ignoreUnknownKeys = true
        encodeDefaults = true
        explicitNulls = false
    }
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val dbs = ConcurrentHashMap<String, JoidyDatabase>()
    private val pullMutex = Mutex()
    private val drainMutex = Mutex()
    private val legacyMigrated = AtomicBoolean(false)

    private val _syncing = MutableStateFlow(false)
    val syncing: StateFlow<Boolean> = _syncing

    // ── Read path: screens observe Room via these flows (#2794 AC). ──

    val notes: Flow<List<NoteEntity>> = perProfile { it.noteDao().observeAll() }
    val goals: Flow<List<GoalEntity>> = perProfile { it.goalDao().observeAll() }
    val moodEntries: Flow<List<MoodEntryEntity>> = perProfile { it.moodDao().observeAll() }
    val focusSessions: Flow<List<FocusSessionEntity>> =
        perProfile { it.focusSessionDao().observeAll() }

    /** All queued writes (pending + failed + conflicted), FIFO — the honest
     *  outbox surface. */
    val queue: Flow<List<SyncMutationEntity>> = perProfile { it.mutationDao().observeAll() }

    /** Writes refused by the server's optimistic-concurrency check — the
     *  conflict surface UI resolves these, they never self-resolve. */
    val conflicts: Flow<List<SyncMutationEntity>> =
        queue.map { list -> list.filter { it.status == STATUS_CONFLICTED } }

    init {
        // App start + profile switch: one sync per distinct profile.
        scope.launch {
            profileStore.activeProfileId.distinctUntilChanged().collect { id ->
                if (id != null) syncProfile(id)
            }
        }
        // Reconnect trigger: every Connected transition is a fresh sync pass.
        scope.launch {
            wsClient.connection
                .filter { it == WsClient.Connection.Connected }
                .collect { profileStore.activeProfileNow()?.let { syncProfile(it.id) } }
        }
        // Realtime invalidation signals from /ws.
        scope.launch { wsClient.events.collect(::onWsEvent) }
    }

    // ── Public surface ─────────────────────────────────────────────────────

    /** Manual refresh — same full pass as a WS reconnect. */
    suspend fun syncNow() {
        profileStore.activeProfileNow()?.let { syncProfile(it.id) }
    }

    suspend fun enqueueNoteCreate(body: NoteCreate, label: String) =
        enqueue(ENTITY_NOTE, OP_CREATE, null, json.encodeToJsonElement(body).jsonObject, label)

    suspend fun enqueueNoteUpdate(noteId: Int, body: NoteUpdate, label: String) =
        enqueue(ENTITY_NOTE, OP_UPDATE, noteId, json.encodeToJsonElement(body).jsonObject, label)

    suspend fun enqueueNoteDelete(noteId: Int, label: String) =
        enqueue(ENTITY_NOTE, OP_DELETE, noteId, JsonObject(emptyMap()), label)

    suspend fun enqueueGoalCreate(body: GoalCreate, label: String) =
        enqueue(ENTITY_GOAL, OP_CREATE, null, json.encodeToJsonElement(body).jsonObject, label)

    suspend fun enqueueGoalUpdate(goalId: Int, body: GoalUpdate, label: String) =
        enqueue(ENTITY_GOAL, OP_UPDATE, goalId, json.encodeToJsonElement(body).jsonObject, label)

    suspend fun enqueueGoalDelete(goalId: Int, label: String) =
        enqueue(ENTITY_GOAL, OP_DELETE, goalId, JsonObject(emptyMap()), label)

    suspend fun enqueueMoodCreate(body: MoodCreate, label: String) =
        enqueue(ENTITY_MOOD, OP_CREATE, null, json.encodeToJsonElement(body).jsonObject, label)

    /** Immediate write-path upserts: a successful direct call lands in Room
     *  right away instead of waiting for the next pull. */
    suspend fun ingestNote(dto: NoteDto) = withDb { it.noteDao().upsert(listOf(dto.toEntity())) }

    suspend fun ingestGoal(dto: GoalDto) = withDb { it.goalDao().upsert(listOf(dto.toEntity())) }

    suspend fun ingestGoals(items: List<GoalDto>) =
        withDb { it.goalDao().upsert(items.map(GoalDto::toEntity)) }

    suspend fun ingestMood(dto: MoodEntry) = withDb { it.moodDao().upsert(listOf(dto.toEntity())) }

    /** Re-arm a FAILED mutation and give the queue another pass. */
    suspend fun retryMutation(id: Long) = withDb { db ->
        db.mutationDao().byId(id)?.let {
            db.mutationDao().update(it.copy(status = STATUS_PENDING, attempts = 0, lastError = null))
        }
    }.also { drainActive() }

    /** Drop a queued write entirely — the user-visible "discard". */
    suspend fun discardMutation(id: Long) = withDb { it.mutationDao().deleteById(id) }

    /**
     * Conflict resolution (#2794): a 409 means the server moved past the
     * `expected_updated_at` the write carried.
     *  - keepLocal=true  → strip the precondition and re-queue — the push
     *    becomes a plain last-writer-wins overwrite the user asked for.
     *  - keepLocal=false → drop the write and take the server copy
     *    unconditionally (404 → drop the local row too).
     */
    suspend fun resolveConflict(id: Long, keepLocal: Boolean) {
        val profile = profileStore.activeProfileNow() ?: return
        val db = dbFor(profile.id)
        val mutation = db.mutationDao().byId(id) ?: return
        if (keepLocal) {
            val payload = stripExpectedUpdatedAt(mutation.payload)
            db.mutationDao().update(
                mutation.copy(
                    payload = payload,
                    status = STATUS_PENDING,
                    attempts = 0,
                    lastError = null,
                ),
            )
            drain(profile, db)
        } else {
            db.mutationDao().deleteById(mutation.id)
            takeServerCopy(apiFactory.api(profile), db, mutation)
        }
    }

    // ── Wiring helpers ─────────────────────────────────────────────────────

    private fun dbFor(profileId: String): JoidyDatabase =
        dbs.getOrPut(profileId) {
            Room.databaseBuilder(
                appContext,
                JoidyDatabase::class.java,
                "joidy-sync-$profileId.db",
            ).build()
        }

    private fun <T> perProfile(block: (JoidyDatabase) -> Flow<List<T>>): Flow<List<T>> =
        profileStore.activeProfileId
            .distinctUntilChanged()
            .flatMapLatest { id -> if (id == null) flowOf(emptyList()) else block(dbFor(id)) }

    private suspend fun <T> withDb(block: suspend (JoidyDatabase) -> T): T? {
        val profile = profileStore.activeProfileNow() ?: return null
        return block(dbFor(profile.id))
    }

    private fun launchSynced(block: suspend (JoidyApi, JoidyDatabase) -> Unit) {
        scope.launch {
            val profile = profileStore.activeProfileNow() ?: return@launch
            runCatching { block(apiFactory.api(profile), dbFor(profile.id)) }
        }
    }

    // ── Sync pass ──────────────────────────────────────────────────────────

    private suspend fun syncProfile(profileId: String) {
        val profile = profileStore.activeProfileNow()?.takeIf { it.id == profileId }
            ?: return
        val db = dbFor(profileId)
        migrateLegacyOutboxOnce(db)
        val api = apiFactory.api(profile)
        _syncing.value = true
        try {
            // Push first: queued local writes land in FIFO order (409s still
            // surface as conflicts); the pull then catches up with the rest.
            drain(profile, db)
            pullMutex.withLock { pullAll(api, db) }
        } finally {
            _syncing.value = false
        }
    }

    private suspend fun drainActive() {
        val profile = profileStore.activeProfileNow() ?: return
        drain(profile, dbFor(profile.id))
    }

    private fun onWsEvent(event: JsonObject) {
        val type = (event["type"] as? JsonPrimitive)?.contentOrNull ?: return
        when (type) {
            // Targeted refetch: the frame carries the note id — one GET beats
            // a cursor pull and converges concurrent vault edits too.
            "note_created", "note_updated", "vault_synced" -> {
                val noteId = (event["note_id"] as? JsonPrimitive)?.intOrNull
                if (noteId != null) {
                    launchSynced { api, db -> refreshNote(api, db, noteId) }
                } else {
                    launchSynced { api, db -> pullMutex.withLock { pullNotes(api, db) } }
                }
            }
            // A vault sweep may have created, edited AND deleted notes.
            "vault_sync_complete" -> launchSynced { api, db ->
                pullMutex.withLock {
                    pullNotes(api, db)
                    pullTombstones(api, db)
                }
            }
            // Goal state moved server-side (complete/check-in paths).
            "goal_completed" -> launchSynced { api, db ->
                pullMutex.withLock { pullGoals(api, db) }
            }
        }
    }

    private suspend fun refreshNote(api: JoidyApi, db: JoidyDatabase, noteId: Int) {
        try {
            db.noteDao().upsert(listOf(api.getNote(noteId).toEntity()))
        } catch (e: HttpException) {
            // Gone server-side — drop the local copy so the UI doesn't show
            // a deleted note.
            if (e.code() == 404) db.noteDao().deleteByIds(listOf(noteId)) else throw e
        }
    }

    private suspend fun takeServerCopy(api: JoidyApi, db: JoidyDatabase, m: SyncMutationEntity) {
        val entityId = m.entityId ?: return
        try {
            when (m.entityType) {
                ENTITY_NOTE -> db.noteDao().upsert(listOf(api.getNote(entityId).toEntity()))
                ENTITY_GOAL -> db.goalDao().upsert(listOf(api.getGoal(entityId).toEntity()))
                else -> Unit
            }
        } catch (e: HttpException) {
            if (e.code() == 404) deleteLocal(db, m.entityType, entityId) else throw e
        }
    }

    // ── Pull engine ────────────────────────────────────────────────────────

    private suspend fun pullAll(api: JoidyApi, db: JoidyDatabase) {
        // Per-entity isolation: one failing surface must not starve the rest.
        runCatching { pullNotes(api, db) }
        runCatching { pullGoals(api, db) }
        runCatching { pullMood(api, db) }
        runCatching { pullFocusSessions(api, db) }
        runCatching { pullTombstones(api, db) }
    }

    /**
     * Fixed-window cursor paging: all pages of one pass share the same
     * `updated_since`, walked with `skip`/`offset` over the server's
     * `updated_at ASC, id ASC` ordering until a short page ends the pass.
     * The cursor then advances to the last row's timestamp (the global max);
     * inclusive cursor semantics replay that boundary row next pull — the
     * upsert guard dedupes it.
     */
    private suspend fun pullNotes(api: JoidyApi, db: JoidyDatabase) {
        val window = db.cursorDao().get(CURSOR_NOTE) ?: CURSOR_EPOCH
        var skip = 0
        var newest: String? = null
        while (true) {
            val response = api.listNotes(
                skip = skip,
                limit = PAGE_SIZE,
                updatedSince = window,
                includeContent = true,
            )
            val page = response.body()
                ?: throw java.io.IOException("notes pull failed: HTTP ${response.code()}")
            if (page.isEmpty()) break
            upsertNotes(db, page)
            newest = page.last().updatedAt ?: newest
            skip += page.size
            if (page.size < PAGE_SIZE) break
        }
        newest?.let { db.cursorDao().set(SyncCursorEntity(CURSOR_NOTE, it)) }
    }

    private suspend fun pullGoals(api: JoidyApi, db: JoidyDatabase) {
        val window = db.cursorDao().get(CURSOR_GOAL) ?: CURSOR_EPOCH
        var skip = 0
        var newest: String? = null
        while (true) {
            val page = api.listGoals(skip = skip, limit = PAGE_SIZE, updatedSince = window)
            if (page.isEmpty()) break
            upsertGoals(db, page)
            newest = page.last().updatedAt ?: newest
            skip += page.size
            if (page.size < PAGE_SIZE) break
        }
        newest?.let { db.cursorDao().set(SyncCursorEntity(CURSOR_GOAL, it)) }
    }

    private suspend fun pullMood(api: JoidyApi, db: JoidyDatabase) {
        val window = db.cursorDao().get(CURSOR_MOOD) ?: CURSOR_EPOCH
        // The endpoint returns the whole changed set in one shot (no paging).
        val items = api.moodHistory(updatedSince = window)
        upsertMoods(db, items)
        items.lastOrNull()?.updatedAt?.let {
            db.cursorDao().set(SyncCursorEntity(CURSOR_MOOD, it))
        }
    }

    private suspend fun pullFocusSessions(api: JoidyApi, db: JoidyDatabase) {
        val window = db.cursorDao().get(CURSOR_FOCUS_SESSION) ?: CURSOR_EPOCH
        var offset = 0
        var newest: String? = null
        while (true) {
            val page = api.listSessions(limit = PAGE_SIZE, offset = offset, updatedSince = window)
            if (page.isEmpty()) break
            upsertFocusSessions(db, page)
            newest = page.last().updatedAt ?: newest
            offset += page.size
            if (page.size < PAGE_SIZE) break
        }
        newest?.let { db.cursorDao().set(SyncCursorEntity(CURSOR_FOCUS_SESSION, it)) }
    }

    private suspend fun pullTombstones(api: JoidyApi, db: JoidyDatabase) {
        val window = db.cursorDao().get(CURSOR_TOMBSTONE) ?: CURSOR_EPOCH
        var offset = 0
        var newest: String? = null
        while (true) {
            val page = api.listTombstones(since = window, limit = PAGE_SIZE, offset = offset)
            if (page.isEmpty()) break
            applyTombstones(db, page)
            newest = page.last().deletedAt ?: newest
            offset += page.size
            if (page.size < PAGE_SIZE) break
        }
        newest?.let { db.cursorDao().set(SyncCursorEntity(CURSOR_TOMBSTONE, it)) }
    }

    // ── Upsert with no-regression guard ────────────────────────────────────

    private suspend fun upsertNotes(db: JoidyDatabase, items: List<NoteDto>) {
        if (items.isEmpty()) return
        val known = db.noteDao().versions(items.map { it.id })
            .associate { it.id to it.updatedAtMs }
        db.noteDao().upsert(
            items.filter { SyncTime.toEpochMs(it.updatedAt) >= (known[it.id] ?: 0) }
                .map(NoteDto::toEntity),
        )
    }

    private suspend fun upsertGoals(db: JoidyDatabase, items: List<GoalDto>) {
        if (items.isEmpty()) return
        val known = db.goalDao().versions(items.map { it.id })
            .associate { it.id to it.updatedAtMs }
        db.goalDao().upsert(
            items.filter { SyncTime.toEpochMs(it.updatedAt) >= (known[it.id] ?: 0) }
                .map(GoalDto::toEntity),
        )
    }

    private suspend fun upsertMoods(db: JoidyDatabase, items: List<MoodEntry>) {
        if (items.isEmpty()) return
        val known = db.moodDao().versions(items.map { it.id })
            .associate { it.id to it.updatedAtMs }
        db.moodDao().upsert(
            items.filter { SyncTime.toEpochMs(it.updatedAt) >= (known[it.id] ?: 0) }
                .map(MoodEntry::toEntity),
        )
    }

    private suspend fun upsertFocusSessions(db: JoidyDatabase, items: List<FocusSession>) {
        if (items.isEmpty()) return
        val known = db.focusSessionDao().versions(items.map { it.id })
            .associate { it.id to it.updatedAtMs }
        db.focusSessionDao().upsert(
            items.filter { SyncTime.toEpochMs(it.updatedAt) >= (known[it.id] ?: 0) }
                .map(FocusSession::toEntity),
        )
    }

    private suspend fun applyTombstones(db: JoidyDatabase, rows: List<TombstoneDto>) {
        rows.groupBy { it.entityType }.forEach { (type, group) ->
            val ids = group.map { it.entityId }
            when (type) {
                ENTITY_NOTE -> db.noteDao().deleteByIds(ids)
                ENTITY_GOAL -> db.goalDao().deleteByIds(ids)
            }
        }
    }

    private suspend fun deleteLocal(db: JoidyDatabase, entityType: String, entityId: Int?) {
        if (entityId == null) return
        when (entityType) {
            ENTITY_NOTE -> db.noteDao().deleteByIds(listOf(entityId))
            ENTITY_GOAL -> db.goalDao().deleteByIds(listOf(entityId))
            ENTITY_MOOD -> db.moodDao().deleteByIds(listOf(entityId))
            ENTITY_FOCUS_SESSION -> db.focusSessionDao().deleteByIds(listOf(entityId))
        }
    }

    // ── Push engine (ordered mutation queue) ───────────────────────────────

    private suspend fun enqueue(
        entityType: String,
        op: String,
        entityId: Int?,
        payload: JsonObject,
        label: String,
    ) {
        val profile = profileStore.activeProfileNow() ?: return
        val db = dbFor(profile.id)
        db.mutationDao().insert(
            SyncMutationEntity(
                entityType = entityType,
                op = op,
                entityId = entityId,
                payload = payload.toString(),
                clientRequestId = UUID.randomUUID().toString(),
                label = label,
                createdAtEpochMs = System.currentTimeMillis(),
            ),
        )
        drain(profile, db)
    }

    private sealed interface SendResult {
        data object Ok : SendResult

        /** Dead network / expired session / 5xx — every later entry would
         *  fail the same way; leave the queue PENDING and stop the pass. */
        data object Stop : SendResult

        /** Poison payload or exhausted retries — mark FAILED, keep going. */
        data class Failed(val error: String) : SendResult

        /** Optimistic-concurrency refusal — surface, never overwrite. */
        data class Conflict(val error: String) : SendResult
    }

    private suspend fun drain(profile: ServerProfile, db: JoidyDatabase) {
        drainMutex.withLock {
            val api = apiFactory.api(profile)
            while (true) {
                val next = db.mutationDao().nextPending() ?: break
                when (val result = send(api, db, next)) {
                    SendResult.Ok -> db.mutationDao().deleteById(next.id)
                    is SendResult.Failed ->
                        markStatus(db, next.id, STATUS_FAILED, result.error)
                    is SendResult.Conflict ->
                        markStatus(db, next.id, STATUS_CONFLICTED, result.error)
                    SendResult.Stop -> break
                }
            }
        }
    }

    private suspend fun send(api: JoidyApi, db: JoidyDatabase, m: SyncMutationEntity): SendResult {
        if (m.attempts >= MAX_ATTEMPTS) {
            return SendResult.Failed("Gave up after ${m.attempts} tries")
        }
        db.mutationDao().update(m.copy(attempts = m.attempts + 1))
        return try {
            when {
                m.entityType == ENTITY_NOTE && m.op == OP_CREATE -> {
                    val body = json.decodeFromString<NoteCreate>(m.payload)
                        .copy(clientRequestId = m.clientRequestId)
                    db.noteDao().upsert(listOf(api.createNote(body).toEntity()))
                }
                m.entityType == ENTITY_NOTE && m.op == OP_UPDATE -> {
                    val id = m.entityId ?: return SendResult.Failed("Missing entity id")
                    val body = json.decodeFromString<NoteUpdate>(m.payload)
                    db.noteDao().upsert(listOf(api.updateNote(id, body).toEntity()))
                }
                m.entityType == ENTITY_NOTE && m.op == OP_DELETE -> {
                    val id = m.entityId ?: return SendResult.Failed("Missing entity id")
                    api.deleteNote(id)
                    db.noteDao().deleteByIds(listOf(id))
                }
                m.entityType == ENTITY_GOAL && m.op == OP_CREATE -> {
                    val body = json.decodeFromString<GoalCreate>(m.payload)
                        .copy(clientRequestId = m.clientRequestId)
                    db.goalDao().upsert(listOf(api.createGoal(body).toEntity()))
                }
                m.entityType == ENTITY_GOAL && m.op == OP_UPDATE -> {
                    val id = m.entityId ?: return SendResult.Failed("Missing entity id")
                    val body = json.decodeFromString<GoalUpdate>(m.payload)
                    db.goalDao().upsert(listOf(api.updateGoal(id, body).toEntity()))
                }
                m.entityType == ENTITY_GOAL && m.op == OP_DELETE -> {
                    val id = m.entityId ?: return SendResult.Failed("Missing entity id")
                    api.deleteGoal(id)
                    db.goalDao().deleteByIds(listOf(id))
                }
                m.entityType == ENTITY_MOOD && m.op == OP_CREATE -> {
                    val body = json.decodeFromString<MoodCreate>(m.payload)
                        .copy(clientRequestId = m.clientRequestId)
                    db.moodDao().upsert(listOf(api.setMood(body).toEntity()))
                }
                else -> return SendResult.Failed("Unsupported ${m.entityType}/${m.op}")
            }
            SendResult.Ok
        } catch (e: HttpException) {
            when {
                // Session dead (the authenticator already tried refresh+retry)
                // — poison + stop: every later entry shares the same token.
                e.code() == 401 || e.code() == 403 -> {
                    markStatus(db, m.id, STATUS_FAILED, "Sign-in expired (HTTP ${e.code()})")
                    SendResult.Stop
                }
                // Entity already gone server-side — the write's goal state is
                // met; drop the local copy and keep the pass moving.
                e.code() == 404 && m.op != OP_CREATE -> {
                    deleteLocal(db, m.entityType, m.entityId)
                    SendResult.Ok
                }
                e.code() == 409 -> SendResult.Conflict(
                    "Changed on the server since your copy",
                )
                e.code() in 400..499 -> SendResult.Failed("Rejected by server (HTTP ${e.code()})")
                else -> SendResult.Stop // 5xx — server is down; retry later
            }
        } catch (e: IOException) {
            SendResult.Stop
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            SendResult.Failed("Couldn't decode queued write")
        }
    }

    private suspend fun markStatus(db: JoidyDatabase, id: Long, status: String, error: String) {
        db.mutationDao().byId(id)?.let {
            db.mutationDao().update(it.copy(status = status, lastError = error))
        }
    }

    /** Strip the optimistic precondition so a keep-local retry becomes the
     *  plain last-writer-wins write the user asked for. */
    private fun stripExpectedUpdatedAt(payload: String): String =
        runCatching {
            val obj = json.parseToJsonElement(payload).jsonObject.toMutableMap()
            obj.remove("expected_updated_at")
            JsonObject(obj).toString()
        }.getOrDefault(payload)

    // ── Legacy capture-outbox migration (#2777 → #2794) ────────────────────

    @Serializable
    private data class LegacyOutboxEntry(
        val id: String,
        val kind: String,
        val payload: JsonObject,
        val label: String,
        val createdAtEpochMs: Long,
        val attempts: Int = 0,
        val status: String = "PENDING",
        val lastError: String? = null,
    )

    /** Move surviving entries of the pre-Room DataStore outbox into the
     *  mutation queue once per process — their UUID becomes the
     *  `client_request_id`, upgrading them to idempotent sends for free. */
    private suspend fun migrateLegacyOutboxOnce(db: JoidyDatabase) {
        if (!legacyMigrated.compareAndSet(false, true)) return
        val raw = appContext.legacyOutboxStore.data.first()[LEGACY_ENTRIES_KEY] ?: return
        val entries = runCatching {
            json.decodeFromString<List<LegacyOutboxEntry>>(raw)
        }.getOrDefault(emptyList())
        entries.forEach { e ->
            val entityType = when (e.kind) {
                "NOTE" -> ENTITY_NOTE
                "GOAL" -> ENTITY_GOAL
                "MOOD" -> ENTITY_MOOD
                else -> null
            } ?: return@forEach
            db.mutationDao().insert(
                SyncMutationEntity(
                    entityType = entityType,
                    op = OP_CREATE,
                    entityId = null,
                    payload = e.payload.toString(),
                    clientRequestId = e.id,
                    label = e.label,
                    createdAtEpochMs = e.createdAtEpochMs,
                    attempts = e.attempts,
                    status = if (e.status == "FAILED") STATUS_FAILED else STATUS_PENDING,
                    lastError = e.lastError,
                ),
            )
        }
        appContext.legacyOutboxStore.edit { it.remove(LEGACY_ENTRIES_KEY) }
    }

    private companion object {
        val LEGACY_ENTRIES_KEY = stringPreferencesKey("entries")
        /** Sends before a PENDING entry is marked FAILED — same bound as the
         *  CaptureOutbox policy this queue replaces (#2777). */
        const val MAX_ATTEMPTS = 8
        const val PAGE_SIZE = 200
    }
}
