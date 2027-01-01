package com.joidy.app.net

import com.joidy.app.data.ProfileStore
import com.joidy.app.data.ServerProfile
import com.joidy.app.data.TokenStore
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first

/** Where the app sits in the server/auth lifecycle — drives root navigation. */
sealed interface SessionState {
    data object Loading : SessionState

    /** No server profile saved yet → onboarding (QR or manual URL). */
    data object NeedsServer : SessionState

    /** A profile is active but has no (valid) session → login screen. */
    data class NeedsLogin(val profile: ServerProfile) : SessionState

    /** Profile + tokens present → main shell. */
    data class Active(val profile: ServerProfile) : SessionState
}

class SessionManager(
    private val profileStore: ProfileStore,
    private val tokenStore: TokenStore,
) {
    private val _state = MutableStateFlow<SessionState>(SessionState.Loading)
    val state: StateFlow<SessionState> = _state

    /** Resolve the initial state once at app start. */
    suspend fun bootstrap() {
        val profile = profileStore.activeProfileNow()
        _state.value = when {
            profile == null -> SessionState.NeedsServer
            tokenStore.tokens(profile.id) != null -> SessionState.Active(profile)
            else -> SessionState.NeedsLogin(profile)
        }
    }

    fun loggedIn(profile: ServerProfile, tokens: TokenResponse) {
        tokenStore.save(profile.id, tokens.accessToken, tokens.refreshToken)
        _state.value = SessionState.Active(profile)
    }

    /** Tokens cleared (refresh rejected / logout) → back to the login screen
     *  for the current profile; onboarding state is untouched. */
    suspend fun onSessionExpired() {
        val profile = profileStore.activeProfileNow()
        if (profile != null) tokenStore.clear(profile.id)
        _state.value = when {
            profile == null -> SessionState.NeedsServer
            else -> SessionState.NeedsLogin(profile)
        }
    }

    suspend fun logout(apiFactory: ApiFactory) {
        val profile = profileStore.activeProfileNow() ?: return
        val refresh = tokenStore.tokens(profile.id)?.refreshToken
        if (refresh != null) {
            runCatching {
                apiFactory.authApi(profile.baseUrl).logout(LogoutRequest(refresh))
            }
        }
        tokenStore.clear(profile.id)
        _state.value = SessionState.NeedsLogin(profile)
    }

    /** Route back to onboarding to add another server profile — the existing
     *  profiles remain listed there for switching. */
    fun addServer() {
        _state.value = SessionState.NeedsServer
    }

    suspend fun switchProfile(profile: ServerProfile) {
        profileStore.setActive(profile.id)
        _state.value = if (tokenStore.tokens(profile.id) != null) {
            SessionState.Active(profile)
        } else {
            SessionState.NeedsLogin(profile)
        }
    }

    /**
     * Refresh the token pair for [profile] against POST /auth/refresh.
     * Returns true when new tokens were minted and stored. Shared by the
     * OkHttp authenticator and the WS client's 4001 recovery path.
     */
    suspend fun refreshTokens(profile: ServerProfile, apiFactory: ApiFactory): Boolean {
        val current = tokenStore.tokens(profile.id) ?: return false
        val refreshed = runCatching {
            apiFactory.authApi(profile.baseUrl).refresh(RefreshRequest(current.refreshToken))
        }.getOrNull() ?: return false
        tokenStore.save(profile.id, refreshed.accessToken, refreshed.refreshToken)
        return true
    }

    suspend fun currentAccessToken(): String? {
        val profile = profileStore.activeProfile.first() ?: return null
        return tokenStore.tokens(profile.id)?.accessToken
    }
}
