package com.joidy.app.sync

import androidx.room.Database
import androidx.room.RoomDatabase

/**
 * Offline sync cache (#2794). One database file per server profile
 * (`joidy-sync-<profileId>.db`, see SyncEngine.dbFor) — cache, cursors and the
 * pending-write queue belong to the server/account they were synced from, so
 * switching profiles never leaks one account's data into another's UI.
 *
 * Versioning: schema JSON is exported to `app/schemas/` (KSP
 * `room.schemaLocation`) so every entity change is reviewable; schema changes
 * bump `version` and ship a migration (auto-migrations preferred where the
 * diff is additive).
 */
@Database(
    entities = [
        NoteEntity::class,
        GoalEntity::class,
        MoodEntryEntity::class,
        FocusSessionEntity::class,
        SyncCursorEntity::class,
        SyncMutationEntity::class,
    ],
    version = 1,
    exportSchema = true,
)
abstract class JoidyDatabase : RoomDatabase() {
    abstract fun noteDao(): NoteDao
    abstract fun goalDao(): GoalDao
    abstract fun moodDao(): MoodDao
    abstract fun focusSessionDao(): FocusSessionDao
    abstract fun cursorDao(): SyncCursorDao
    abstract fun mutationDao(): MutationDao
}
