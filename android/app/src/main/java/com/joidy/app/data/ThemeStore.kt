package com.joidy.app.data

import android.content.Context
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map

enum class ThemeMode(val label: String) {
    SYSTEM("System"),
    LIGHT("Light"),
    DARK("Dark"),
}

data class ThemeSettings(
    val mode: ThemeMode = ThemeMode.SYSTEM,
    // Defaults ON; only takes effect on API 31+ (gated at use site in
    // JoidyTheme — the preference itself is harmless on older devices).
    val dynamicColor: Boolean = true,
)

// App-wide UI preferences (#2775). Same Preferences DataStore mechanism as
// ProfileStore, in a separate file so theme reads never contend with profile
// writes and each store stays single-purpose.
private val Context.settingsDataStore by preferencesDataStore(name = "settings")

class ThemeStore(private val context: Context) {

    val settings: Flow<ThemeSettings> =
        context.settingsDataStore.data.map { prefs ->
            ThemeSettings(
                mode = prefs[KEY_MODE]
                    ?.let { runCatching { ThemeMode.valueOf(it) }.getOrNull() }
                    ?: ThemeMode.SYSTEM,
                dynamicColor = prefs[KEY_DYNAMIC_COLOR] ?: true,
            )
        }

    suspend fun setMode(mode: ThemeMode) {
        context.settingsDataStore.edit { it[KEY_MODE] = mode.name }
    }

    suspend fun setDynamicColor(enabled: Boolean) {
        context.settingsDataStore.edit { it[KEY_DYNAMIC_COLOR] = enabled }
    }

    private companion object {
        val KEY_MODE = stringPreferencesKey("theme_mode")
        val KEY_DYNAMIC_COLOR = booleanPreferencesKey("theme_dynamic_color")
    }
}
