package com.joidy.app.data

import android.content.Context
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.longPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.first

// Update-check persistence (#2780). Separate Preferences DataStore (same
// mechanism as ProfileStore/ThemeStore) so prompt state never contends with
// profile writes. Holds:
//   - the 24h remote-check throttle timestamp,
//   - the last known newer release (lets the prompt resurface once per
//     session without re-hitting api.github.com),
//   - the version the user chose to skip ("Don't remind for this version").
private val Context.updateDataStore by preferencesDataStore(name = "update_check")

/** Snapshot of a release that carries an installable APK newer than the
 *  installed build — everything the prompt needs without the network. */
data class KnownUpdate(
    val version: String,
    val tag: String,
    val apkUrl: String,
    val releaseUrl: String,
    val notes: String,
)

class UpdateStore(private val context: Context) {

    suspend fun lastCheckMs(): Long =
        context.updateDataStore.data.first()[KEY_LAST_CHECK_MS] ?: 0L

    suspend fun knownUpdate(): KnownUpdate? =
        context.updateDataStore.data.first().let { prefs ->
            val version = prefs[KEY_LATEST_VERSION] ?: return@let null
            KnownUpdate(
                version = version,
                tag = prefs[KEY_LATEST_TAG] ?: "",
                apkUrl = prefs[KEY_APK_URL] ?: "",
                releaseUrl = prefs[KEY_RELEASE_URL] ?: "",
                notes = prefs[KEY_NOTES] ?: "",
            )
        }

    suspend fun skippedVersion(): String? =
        context.updateDataStore.data.first()[KEY_SKIPPED_VERSION]

    /** Stores the outcome of a remote check — `null` clears the known update
     *  (latest release carries no APK, or is no longer newer). */
    suspend fun recordCheck(update: KnownUpdate?) {
        context.updateDataStore.edit { prefs ->
            prefs[KEY_LAST_CHECK_MS] = System.currentTimeMillis()
            if (update != null) {
                prefs[KEY_LATEST_VERSION] = update.version
                prefs[KEY_LATEST_TAG] = update.tag
                prefs[KEY_APK_URL] = update.apkUrl
                prefs[KEY_RELEASE_URL] = update.releaseUrl
                prefs[KEY_NOTES] = update.notes
            } else {
                prefs.remove(KEY_LATEST_VERSION)
                prefs.remove(KEY_LATEST_TAG)
                prefs.remove(KEY_APK_URL)
                prefs.remove(KEY_RELEASE_URL)
                prefs.remove(KEY_NOTES)
            }
        }
    }

    /** Failure path still bumps the timestamp — a flaky network must not turn
     *  every cold start into a request against api.github.com. */
    suspend fun recordFailedCheck() {
        context.updateDataStore.edit {
            it[KEY_LAST_CHECK_MS] = System.currentTimeMillis()
        }
    }

    suspend fun skipVersion(version: String) {
        context.updateDataStore.edit { it[KEY_SKIPPED_VERSION] = version }
    }

    private companion object {
        val KEY_LAST_CHECK_MS = longPreferencesKey("last_check_ms")
        val KEY_LATEST_VERSION = stringPreferencesKey("latest_version")
        val KEY_LATEST_TAG = stringPreferencesKey("latest_tag")
        val KEY_APK_URL = stringPreferencesKey("latest_apk_url")
        val KEY_RELEASE_URL = stringPreferencesKey("latest_release_url")
        val KEY_NOTES = stringPreferencesKey("latest_notes")
        val KEY_SKIPPED_VERSION = stringPreferencesKey("skipped_version")
    }
}
