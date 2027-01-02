package com.joidy.app.feature.update

import com.joidy.app.BuildConfig
import com.joidy.app.data.KnownUpdate
import com.joidy.app.data.UpdateStore
import com.joidy.app.net.ApiFactory
import com.joidy.app.net.GitHubReleasesApi
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.serialization.json.Json
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import retrofit2.Retrofit
import com.jakewharton.retrofit2.converter.kotlinx.serialization.asConverterFactory

/**
 * In-app update check (#2780).
 *
 * Source of truth: the *latest GitHub release* of BuildConfig.UPDATE_REPO.
 * Joidy's server API has no app-version endpoint and the project is
 * self-hosted — release assets are the distribution channel, so the check is
 * deliberately client-side and read-only.
 *
 * Semantics:
 *  - A release only counts when it carries an `.apk` asset. Today's releases
 *    are desktop-only (AppImage/deb/exe/msi): without an installable Android
 *    artifact there is nothing to update *to*, and the project tag (v2.7.x)
 *    does not share the Android versionName scheme (1.0.x), so comparing
 *    them would false-positive on every release.
 *  - The candidate version is parsed from the APK asset name first
 *    (`Joidy_1.1.0_android.apk` → `1.1.0`), falling back to `tag_name`
 *    (`v1.1.0`, `android-v1.1.0`).
 *  - Throttled: one remote check per [CHECK_INTERVAL_MS] (persisted), and at
 *    most one evaluation per process ([checkedOnce]). A fresh session inside
 *    the throttle window still surfaces the stored update — cheap and
 *    non-intrusive.
 *  - Fail-soft: any network/parse failure is swallowed after stamping the
 *    throttle so startup is never blocked and the API is never hammered.
 */
class UpdateChecker(
    private val store: UpdateStore,
    json: Json,
) {

    private val api: GitHubReleasesApi = Retrofit.Builder()
        .baseUrl(BuildConfig.JOIDY_UPDATE_API_BASE)
        .client(
            OkHttpClient.Builder()
                // Same defense-in-depth as the server API: no cleartext to
                // public hosts even if UPDATE_API_BASE is repointed.
                .addInterceptor(ApiFactory.CleartextGate)
                .connectTimeout(10, TimeUnit.SECONDS)
                .readTimeout(15, TimeUnit.SECONDS)
                .build(),
        )
        .addConverterFactory(
            json.asConverterFactory("application/json".toMediaType()),
        )
        .build()
        .create(GitHubReleasesApi::class.java)

    private val checkedOnce = AtomicBoolean(false)

    /** The update the dialog should offer, or null. UI clears it via
     *  [dismiss]; it is repopulated on the next session while still valid. */
    private val _pending = MutableStateFlow<KnownUpdate?>(null)
    val pending: StateFlow<KnownUpdate?> = _pending

    /** Called when the shell mounts — at most once per process. */
    suspend fun onSessionStart() {
        if (!checkedOnce.compareAndSet(false, true)) return
        if (isDue()) refreshSafely()
        evaluateStored()
    }

    fun dismiss() {
        _pending.value = null
    }

    /** "Don't remind for this version" — persists the snooze across installs
     *  and sessions until a *different* newer version appears. */
    suspend fun skipVersion(version: String) {
        store.skipVersion(version)
        dismiss()
    }

    private suspend fun isDue(): Boolean =
        System.currentTimeMillis() - store.lastCheckMs() >= CHECK_INTERVAL_MS

    private suspend fun refreshSafely() {
        runCatching {
            val repo = BuildConfig.JOIDY_UPDATE_REPO
            val owner = repo.substringBefore('/')
            val name = repo.substringAfter('/', "")
            require(name.isNotBlank()) { "JOIDY_UPDATE_REPO must be owner/repo" }

            val release = api.latestRelease(owner, name)
            store.recordCheck(extractUpdate(release))
        }.onFailure {
            // 404 (no releases yet), offline, DNS, GitHub ratelimit — all the
            // same to the user: nothing to show. Still stamp the throttle.
            store.recordFailedCheck()
        }
    }

    private suspend fun evaluateStored() {
        val known = store.knownUpdate() ?: return
        if (store.skippedVersion() == known.version) return
        // Re-validate against the *currently installed* build — the stored
        // record may predate a manual sideload.
        if (compareVersions(known.version, BuildConfig.JOIDY_VERSION_NAME) <= 0) return
        _pending.value = known
    }

    private companion object {
        val CHECK_INTERVAL_MS: Long = TimeUnit.HOURS.toMillis(24)
    }
}

/** First X.Y[.Z[.W]] run anywhere in the string. */
private val VERSION_RE = Regex("""\d+(\.\d+){1,3}""")

/** Release notes are truncated so a huge body cannot bloat DataStore or the
 *  dialog. */
private const val NOTES_LIMIT = 1200

/** Maps a release to a [KnownUpdate], or null when it carries no APK asset or
 *  no parseable version. */
internal fun extractUpdate(release: com.joidy.app.net.GitHubRelease): KnownUpdate? {
    if (release.draft) return null
    val apk = release.assets
        .firstOrNull { it.name.endsWith(".apk", ignoreCase = true) }
        ?: return null
    val version = VERSION_RE.find(apk.name)?.value
        ?: VERSION_RE.find(release.tagName)?.value
        ?: return null
    return KnownUpdate(
        version = version,
        tag = release.tagName,
        // Direct asset URL lets the browser start the download; the releases
        // page is the fallback when the field is somehow blank.
        apkUrl = apk.browserDownloadUrl.ifBlank { release.htmlUrl },
        releaseUrl = release.htmlUrl,
        notes = release.body.take(NOTES_LIMIT).trim(),
    )
}

/** Numeric component-wise compare of `X.Y.Z` strings; >0 when `a` is newer.
 *  Non-numeric tails (`-beta`) compare as 0 — release tags are plain semver. */
internal fun compareVersions(a: String, b: String): Int {
    val pa = a.split('.').map { it.toIntOrNull() ?: 0 }
    val pb = b.split('.').map { it.toIntOrNull() ?: 0 }
    for (i in 0 until maxOf(pa.size, pb.size)) {
        val diff = pa.getOrElse(i) { 0 } - pb.getOrElse(i) { 0 }
        if (diff != 0) return diff
    }
    return 0
}
