package com.joidy.app.data

import android.content.Context
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import java.util.UUID
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

// Preferences DataStore over Room: a profile list is a handful of small records
// with no relational queries, no pagination and no migration surface — a single
// atomically-written JSON blob keeps it simpler and dependency-free.
private val Context.profileDataStore by preferencesDataStore(name = "server_profiles")

class ProfileStore(private val context: Context) {

    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true }

    val profiles: Flow<List<ServerProfile>> =
        context.profileDataStore.data.map { prefs ->
            prefs[KEY_PROFILES]
                ?.let { runCatching { json.decodeFromString<List<ServerProfile>>(it) }.getOrNull() }
                ?: emptyList()
        }

    val activeProfileId: Flow<String?> =
        context.profileDataStore.data.map { it[KEY_ACTIVE] }

    val activeProfile: Flow<ServerProfile?> =
        context.profileDataStore.data.map { prefs ->
            val id = prefs[KEY_ACTIVE] ?: return@map null
            prefs[KEY_PROFILES]
                ?.let { runCatching { json.decodeFromString<List<ServerProfile>>(it) }.getOrNull() }
                ?.firstOrNull { it.id == id }
        }

    /** Whether the user has acknowledged the one-time cleartext warning. */
    val cleartextWarningAcknowledged: Flow<Boolean> =
        context.profileDataStore.data.map { it[KEY_CLEARTEXT_ACK] ?: false }

    suspend fun addProfile(name: String, baseUrl: String): ServerProfile {
        val profile = ServerProfile(
            id = UUID.randomUUID().toString(),
            name = name.ifBlank { defaultName(baseUrl) },
            baseUrl = baseUrl,
            createdAtEpochMs = System.currentTimeMillis(),
        )
        context.profileDataStore.edit { prefs ->
            val list = prefs[KEY_PROFILES]
                ?.let { runCatching { json.decodeFromString<List<ServerProfile>>(it) }.getOrNull() }
                ?: emptyList()
            prefs[KEY_PROFILES] = json.encodeToString(list + profile)
            if (prefs[KEY_ACTIVE] == null) prefs[KEY_ACTIVE] = profile.id
        }
        return profile
    }

    suspend fun removeProfile(id: String) {
        context.profileDataStore.edit { prefs ->
            val list = prefs[KEY_PROFILES]
                ?.let { runCatching { json.decodeFromString<List<ServerProfile>>(it) }.getOrNull() }
                ?: emptyList()
            val remaining = list.filterNot { it.id == id }
            prefs[KEY_PROFILES] = json.encodeToString(remaining)
            if (prefs[KEY_ACTIVE] == id) {
                val next = remaining.firstOrNull()?.id
                if (next != null) prefs[KEY_ACTIVE] = next else prefs.remove(KEY_ACTIVE)
            }
        }
    }

    suspend fun setActive(id: String) {
        context.profileDataStore.edit { it[KEY_ACTIVE] = id }
    }

    suspend fun acknowledgeCleartextWarning() {
        context.profileDataStore.edit { it[KEY_CLEARTEXT_ACK] = true }
    }

    suspend fun activeProfileNow(): ServerProfile? = activeProfile.first()

    private fun defaultName(baseUrl: String): String =
        runCatching { android.net.Uri.parse(baseUrl).host }.getOrNull()
            ?: baseUrl

    companion object {
        private val KEY_PROFILES = stringPreferencesKey("profiles_json")
        private val KEY_ACTIVE = stringPreferencesKey("active_profile_id")
        private val KEY_CLEARTEXT_ACK = booleanPreferencesKey("cleartext_warning_acknowledged")
    }
}
