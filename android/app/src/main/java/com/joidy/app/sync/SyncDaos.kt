package com.joidy.app.sync

import androidx.room.Dao
import androidx.room.Insert
import androidx.room.Query
import androidx.room.Update
import androidx.room.Upsert
import kotlinx.coroutines.flow.Flow

/** (id, updatedAtMs) projection used by the no-regression upsert guard —
 *  a pull applies a server row only when it is at least as new as the local
 *  copy (ties go to the server, matching the API's ordering contract). */
data class RowVersion(
    val id: Int,
    val updatedAtMs: Long,
)

@Dao
interface NoteDao {
    @Query("SELECT * FROM notes ORDER BY updatedAtMs DESC, id DESC")
    fun observeAll(): Flow<List<NoteEntity>>

    @Query("SELECT id, updatedAtMs FROM notes WHERE id IN (:ids)")
    suspend fun versions(ids: List<Int>): List<RowVersion>

    @Upsert
    suspend fun upsert(items: List<NoteEntity>)

    @Query("DELETE FROM notes WHERE id IN (:ids)")
    suspend fun deleteByIds(ids: List<Int>)
}

@Dao
interface GoalDao {
    // Same ordering as GET /goals/ (is_completed, priority DESC, created DESC)
    // so Room-fed lists match the server presentation.
    @Query("SELECT * FROM goals ORDER BY isCompleted ASC, priority DESC, createdAt DESC")
    fun observeAll(): Flow<List<GoalEntity>>

    @Query("SELECT id, updatedAtMs FROM goals WHERE id IN (:ids)")
    suspend fun versions(ids: List<Int>): List<RowVersion>

    @Upsert
    suspend fun upsert(items: List<GoalEntity>)

    @Query("DELETE FROM goals WHERE id IN (:ids)")
    suspend fun deleteByIds(ids: List<Int>)
}

@Dao
interface MoodDao {
    // History order, mirroring GET /mood/history (entry_date ASC).
    @Query("SELECT * FROM mood_entries ORDER BY entryDate ASC, id ASC")
    fun observeAll(): Flow<List<MoodEntryEntity>>

    @Query("SELECT id, updatedAtMs FROM mood_entries WHERE id IN (:ids)")
    suspend fun versions(ids: List<Int>): List<RowVersion>

    @Upsert
    suspend fun upsert(items: List<MoodEntryEntity>)

    @Query("DELETE FROM mood_entries WHERE id IN (:ids)")
    suspend fun deleteByIds(ids: List<Int>)
}

@Dao
interface FocusSessionDao {
    @Query("SELECT * FROM focus_sessions ORDER BY startedAt DESC, id DESC")
    fun observeAll(): Flow<List<FocusSessionEntity>>

    @Query("SELECT id, updatedAtMs FROM focus_sessions WHERE id IN (:ids)")
    suspend fun versions(ids: List<Int>): List<RowVersion>

    @Upsert
    suspend fun upsert(items: List<FocusSessionEntity>)

    @Query("DELETE FROM focus_sessions WHERE id IN (:ids)")
    suspend fun deleteByIds(ids: List<Int>)
}

@Dao
interface SyncCursorDao {
    @Query("SELECT cursor FROM sync_cursors WHERE name = :name")
    suspend fun get(name: String): String?

    @Upsert
    suspend fun set(cursor: SyncCursorEntity)
}

@Dao
interface MutationDao {
    @Insert
    suspend fun insert(mutation: SyncMutationEntity): Long

    @Update
    suspend fun update(mutation: SyncMutationEntity)

    @Query("SELECT * FROM sync_mutations WHERE id = :id")
    suspend fun byId(id: Long): SyncMutationEntity?

    @Query("SELECT * FROM sync_mutations WHERE status = 'pending' ORDER BY id ASC LIMIT 1")
    suspend fun nextPending(): SyncMutationEntity?

    /** Full queue, oldest first — drives the outbox/conflict UI surfaces. */
    @Query("SELECT * FROM sync_mutations ORDER BY id ASC")
    fun observeAll(): Flow<List<SyncMutationEntity>>

    @Query("DELETE FROM sync_mutations WHERE id = :id")
    suspend fun deleteById(id: Long)
}
