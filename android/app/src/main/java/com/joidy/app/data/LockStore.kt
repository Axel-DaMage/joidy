package com.joidy.app.data

import android.content.Context
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map

// App lock (#2778): persisted opt-in flag for the biometric/device-credential
// gate. Separate file from "settings" (ThemeStore) — DataStore allows only one
// active instance per file, and each store stays single-purpose.
private val Context.lockDataStore by preferencesDataStore(name = "app_lock")

class LockStore(private val context: Context) {

    /** Whether the app lock gate is armed. Default off (opt-in). */
    val enabled: Flow<Boolean> =
        context.lockDataStore.data.map { it[KEY_ENABLED] ?: false }

    suspend fun setEnabled(enabled: Boolean) {
        context.lockDataStore.edit { it[KEY_ENABLED] = enabled }
    }

    private companion object {
        val KEY_ENABLED = booleanPreferencesKey("app_lock_enabled")
    }
}
