package com.joidy.app.net

import com.joidy.app.data.CleartextPolicy
import com.joidy.app.data.ProfileStore
import com.joidy.app.data.ServerProfile
import com.joidy.app.data.TokenStore
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import okhttp3.Interceptor
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.Route
import retrofit2.Retrofit
import com.jakewharton.retrofit2.converter.kotlinx.serialization.asConverterFactory

/**
 * Builds the app's OkHttp/Retrofit stack.
 *
 * Two client flavours:
 *  - authApi(): unauthenticated, used for login/refresh/logout/pair-redeem —
 *    deliberately separate so the token-refresh call cannot recurse through
 *    the 401 authenticator.
 *  - api()/authedClient(): active-profile calls carrying `Authorization:
 *    Bearer`, with 401 → refresh → single retry wired via OkHttp's
 *    Authenticator, and the cleartext gate applied to every request.
 */
class ApiFactory(
    private val profileStore: ProfileStore,
    private val tokenStore: TokenStore,
    private val sessionManager: SessionManager,
) {
    val json = Json {
        ignoreUnknownKeys = true
        coerceInputValues = true
        explicitNulls = false
    }

    private val jsonMediaType = "application/json".toMediaType()

    private fun baseClient(): OkHttpClient.Builder =
        OkHttpClient.Builder()
            .addInterceptor(CleartextGate)
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(30, TimeUnit.SECONDS)
            .writeTimeout(30, TimeUnit.SECONDS)

    private fun retrofitFor(client: OkHttpClient, baseUrl: String): Retrofit =
        Retrofit.Builder()
            .baseUrl(ensureTrailingSlash(baseUrl))
            .client(client)
            .addConverterFactory(json.asConverterFactory(jsonMediaType))
            .build()

    fun authApi(baseUrl: String): AuthApi =
        retrofitFor(baseClient().build(), baseUrl).create(AuthApi::class.java)

    /** Authenticated client for the active profile. */
    suspend fun api(): JoidyApi {
        val profile = profileStore.activeProfile.first()
            ?: error("No active server profile")
        return api(profile)
    }

    fun api(profile: ServerProfile): JoidyApi =
        retrofitFor(authedClient(profile), profile.baseUrl).create(JoidyApi::class.java)

    /** OkHttp client with auth + refresh — also used by ChatStreamClient (SSE). */
    fun authedClient(profile: ServerProfile): OkHttpClient =
        baseClient()
            .addInterceptor(AuthInterceptor(tokenStore, profile.id))
            .authenticator(TokenAuthenticator(profile))
            .build()

    private fun ensureTrailingSlash(baseUrl: String): String =
        if (baseUrl.endsWith("/")) baseUrl else "$baseUrl/"

    /** Refuse cleartext HTTP to non-private hosts on every request — the second
     *  enforcement layer after onboarding-time validation (CleartextPolicy). */
    object CleartextGate : Interceptor {
        override fun intercept(chain: Interceptor.Chain): Response {
            val url = chain.request().url
            if (url.scheme == "http" && !CleartextPolicy.isPrivateHost(url.host)) {
                throw IOException("Cleartext HTTP is only allowed for private hosts (${url.host} is public)")
            }
            return chain.proceed(chain.request())
        }
    }

    private class AuthInterceptor(
        private val tokenStore: TokenStore,
        private val profileId: String,
    ) : Interceptor {
        override fun intercept(chain: Interceptor.Chain): Response {
            val token = tokenStore.tokens(profileId)?.accessToken
            val request = if (token != null) {
                chain.request().newBuilder()
                    .header("Authorization", "Bearer $token")
                    .build()
            } else {
                chain.request()
            }
            return chain.proceed(request)
        }
    }

    /**
     * 401 → refresh → retry once. On refresh failure the stored session is
     *  expired and the UI is routed back to the login screen by
     *  [SessionManager.onSessionExpired].
     */
    private inner class TokenAuthenticator(
        private val profile: ServerProfile,
    ) : okhttp3.Authenticator {

        override fun authenticate(route: Route?, response: Response): Request? {
            if (response.request.header("Authorization") == null) return null
            if (responseCount(response) >= 2) return null

            val ok = runBlocking {
                sessionManager.refreshTokens(profile, this@ApiFactory)
            }
            if (!ok) {
                runBlocking { sessionManager.onSessionExpired() }
                return null
            }
            val newAccess = tokenStore.tokens(profile.id)?.accessToken ?: return null
            return response.request.newBuilder()
                .header("Authorization", "Bearer $newAccess")
                .build()
        }

        private fun responseCount(response: Response): Int {
            var count = 1
            var r = response.priorResponse
            while (r != null) {
                count++
                r = r.priorResponse
            }
            return count
        }
    }
}
