package com.joidy.app.feature.widgets

import android.content.Context
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map
import kotlinx.serialization.Serializable
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.json.Json

/** One goal row as the Today-goals widget renders it. `done` folds the
 *  server day-checks and the terminal `isCompleted` flag together — the
 *  widget has no opinion on which mechanism produced the tick. */
@Serializable
data class WidgetGoal(
    val id: Int,
    val title: String,
    val done: Boolean = false,
)

/**
 * Last-known gamification + today snapshot rendered by the home-screen
 * widgets (#2796). Local-first: widgets only ever read this cache, never
 * the network — [WidgetSync] is the single writer.
 *
 * Field meanings mirror `GamificationStats`/`GoalDto` in net/Dto.kt;
 * `plantStage` follows the web model — 7 stages with thresholds
 * [PLANT_STAGE_THRESHOLDS] (api/services/gamification_engine.py).
 */
@Serializable
data class WidgetSnapshot(
    val level: Int = 1,
    val totalXp: Int = 0,
    val xpToNextLevel: Int? = null,
    /** 0..1 fraction into the current level, straight from the server. */
    val levelProgress: Double = 0.0,
    val currentStreak: Int = 0,
    val longestStreak: Int = 0,
    val plantStage: Int = 0,
    /** Server-side localized name ("semilla"…"árbol"); [PLANT_STAGE_NAMES]
     *  is the index fallback when absent. */
    val plantStageName: String = "",
    val xpToNextStage: Int? = null,
    /** First goals of the today selection (ritual → planned → active). */
    val goals: List<WidgetGoal> = emptyList(),
    /** Done/total across the full today selection, for the "n/m" header. */
    val goalsDone: Int = 0,
    val goalsTotal: Int = 0,
    /** Epoch-millis of the last successful network refresh; 0 = never. */
    val updatedAtMs: Long = 0,
) {
    /** Stage display name with the engine's canonical 7-name fallback. */
    val stageLabel: String
        get() = plantStageName.ifBlank {
            PLANT_STAGE_NAMES.getOrElse(plantStage.coerceIn(0, 6)) { "seed" }
        }
}

/** XP thresholds of the 7 plant stages — the web
 *  `frontend/src/lib/stores/gamification.ts::STAGE_THRESHOLDS` port. */
val PLANT_STAGE_THRESHOLDS = intArrayOf(0, 300, 1_200, 4_000, 10_000, 25_000, 60_000)

/** api/services/gamification_engine.py::_PLANT_STAGE_NAMES. */
val PLANT_STAGE_NAMES = listOf(
    "semilla", "brote", "plantón", "joven", "madura", "floreciendo", "árbol",
)

// Same Preferences DataStore mechanism as ThemeStore/ProfileStore: a separate
// file so widget reads never contend with profile/settings writes. The
// snapshot is one JSON blob — the goals list is a nested structure that maps
// poorly onto flat preference keys.
private val Context.widgetStateDataStore by preferencesDataStore(name = "widget_state")

class WidgetStateStore(private val context: Context) {

    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true }

    val snapshot: Flow<WidgetSnapshot> =
        context.widgetStateDataStore.data.map { prefs ->
            prefs[KEY_SNAPSHOT]
                ?.let { runCatching { json.decodeFromString<WidgetSnapshot>(it) }.getOrNull() }
                ?: WidgetSnapshot()
        }

    suspend fun save(snapshot: WidgetSnapshot) {
        context.widgetStateDataStore.edit {
            it[KEY_SNAPSHOT] = json.encodeToString(WidgetSnapshot.serializer(), snapshot)
        }
    }

    private companion object {
        val KEY_SNAPSHOT = stringPreferencesKey("snapshot_json")
    }
}
