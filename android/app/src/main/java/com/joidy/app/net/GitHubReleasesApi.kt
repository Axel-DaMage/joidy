package com.joidy.app.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import retrofit2.http.GET
import retrofit2.http.Path

// ── GitHub Releases (api.github.com) — app update channel (#2780) ─────────────
//
// NOT the Joidy server API. The Android client ships as a sideloaded APK
// attached to GitHub releases, so "is there a newer build?" is answered by the
// public releases endpoint: no backend changes, works for the self-hosted
// model, and forks can repoint it via -PjoidyUpdateRepo=owner/repo.
//
// Kept in its own file (not Dto.kt — that file mirrors api/ routers): these
// DTOs describe a foreign API owned by GitHub, not the Joidy backend.

@Serializable
data class GitHubRelease(
    @SerialName("tag_name") val tagName: String = "",
    @SerialName("html_url") val htmlUrl: String = "",
    val body: String = "",
    val draft: Boolean = false,
    val prerelease: Boolean = false,
    val assets: List<GitHubAsset> = emptyList(),
)

@Serializable
data class GitHubAsset(
    val name: String = "",
    @SerialName("browser_download_url") val browserDownloadUrl: String = "",
)

interface GitHubReleasesApi {

    /** GET /repos/{owner}/{repo}/releases/latest — 404 when the repo has no
     *  published release; callers must treat failure as "no update info". */
    @GET("repos/{owner}/{repo}/releases/latest")
    suspend fun latestRelease(
        @Path("owner") owner: String,
        @Path("repo") repo: String,
    ): GitHubRelease
}
