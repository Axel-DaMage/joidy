package com.joidy.app.onboarding

import android.os.Build
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.joidy.app.data.CleartextPolicy
import com.joidy.app.data.PairingPayload
import com.joidy.app.data.ProfileStore
import com.joidy.app.data.ServerProfile
import com.joidy.app.net.ApiFactory
import com.joidy.app.net.PairRedeemRequest
import com.joidy.app.net.SessionManager
import java.io.IOException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import retrofit2.HttpException

class OnboardingViewModel(
    private val profileStore: ProfileStore,
    private val sessionManager: SessionManager,
    private val apiFactory: ApiFactory,
) : ViewModel() {

    sealed interface UiState {
        data object Idle : UiState
        data object Validating : UiState
        data class Error(val message: String) : UiState

        /** HTTP on a private host: allowed, but requires the one-time
         *  warning acknowledgement before proceeding. */
        data class CleartextConfirm(val pending: PendingAction) : UiState
    }

    /** A normalized profile awaiting final validation/save. */
    data class ProfileDraft(val name: String, val baseUrl: String)

    /** What to do once the user accepts the cleartext warning. */
    sealed interface PendingAction {
        data class SaveProfile(val draft: ProfileDraft) : PendingAction
        data class RedeemPairing(val payload: PairingPayload) : PendingAction
    }

    private val _uiState = MutableStateFlow<UiState>(UiState.Idle)
    val uiState: StateFlow<UiState> = _uiState

    val profiles = profileStore.profiles

    fun dismissError() {
        if (_uiState.value is UiState.Error) _uiState.value = UiState.Idle
    }

    fun reset() {
        _uiState.value = UiState.Idle
    }

    // ── Manual base-URL flow ─────────────────────────────────────────────────

    fun submitManualUrl(input: String, name: String) {
        val base = normalizeBaseUrl(input)
        if (base == null) {
            _uiState.value = UiState.Error(
                "That doesn't look like a URL. Use e.g. https://joidy.example.com or http://192.168.1.20:8000",
            )
            return
        }
        val url = base.toHttpUrlOrNull()!!
        when (CleartextPolicy.decide(url.scheme, url.host)) {
            CleartextPolicy.Decision.Https -> validateAndSave(ProfileDraft(name, base))
            CleartextPolicy.Decision.CleartextBlocked -> _uiState.value = UiState.Error(
                "HTTPS is required for ${
                    url.host
                }. Plain HTTP is only allowed for private hosts (LAN, .local, tailnet).",
            )
            CleartextPolicy.Decision.CleartextPrivateHost -> viewModelScope.launch {
                if (profileStore.cleartextWarningAcknowledged.first()) {
                    validateAndSave(ProfileDraft(name, base))
                } else {
                    _uiState.value = UiState.CleartextConfirm(
                        PendingAction.SaveProfile(ProfileDraft(name, base)),
                    )
                }
            }
        }
    }

    /** User accepted the cleartext warning — run the pending action. */
    fun confirmCleartext(pending: PendingAction) {
        viewModelScope.launch {
            profileStore.acknowledgeCleartextWarning()
            when (pending) {
                is PendingAction.SaveProfile -> validateAndSave(pending.draft)
                is PendingAction.RedeemPairing -> redeem(pending.payload, skipCleartextGate = true)
            }
        }
    }

    private fun validateAndSave(draft: ProfileDraft) {
        viewModelScope.launch {
            _uiState.value = UiState.Validating
            // Reachability check: GET /auth/status is unauthenticated and only
            // answers on a Joidy API — it doubles as an identity check.
            try {
                apiFactory.authApi(draft.baseUrl).status()
            } catch (e: HttpException) {
                _uiState.value = UiState.Error(
                    "Server answered HTTP ${e.code()} on /auth/status — is this a Joidy server?",
                )
                return@launch
            } catch (e: IOException) {
                _uiState.value = UiState.Error(
                    "Can't reach ${draft.baseUrl} — check the address, port and that the server is running.",
                )
                return@launch
            }
            val profile = profileStore.addProfile(draft.name, draft.baseUrl)
            profileStore.setActive(profile.id)
            sessionManager.bootstrap() // → NeedsLogin(profile)
        }
    }

    // ── QR pairing flow (joidy-pair:// + POST /auth/pair/redeem, #2741) ──────

    fun onPairLink(raw: String) {
        val payload = PairingPayload.parse(raw)
        if (payload == null) {
            _uiState.value = UiState.Error("Unrecognized QR — expected a joidy-pair://v1 link from Joidy Settings.")
            return
        }
        redeem(payload)
    }

    private fun redeem(payload: PairingPayload, skipCleartextGate: Boolean = false) {
        viewModelScope.launch {
            _uiState.value = UiState.Validating
            val base = normalizeBaseUrl(payload.baseUrl)
            val url = base?.toHttpUrlOrNull()
            if (url == null) {
                _uiState.value = UiState.Error("The pairing link's server URL is invalid.")
                return@launch
            }
            when (CleartextPolicy.decide(url.scheme, url.host)) {
                CleartextPolicy.Decision.CleartextBlocked -> {
                    _uiState.value = UiState.Error(
                        "The pairing link points to plain HTTP on a public host — refused by the cleartext policy.",
                    )
                    return@launch
                }
                CleartextPolicy.Decision.CleartextPrivateHost ->
                    if (!skipCleartextGate && !profileStore.cleartextWarningAcknowledged.first()) {
                        _uiState.value = UiState.CleartextConfirm(PendingAction.RedeemPairing(payload))
                        return@launch
                    }
                CleartextPolicy.Decision.Https -> Unit
            }

            val profile = profileStore.addProfile("", base)
            profileStore.setActive(profile.id)

            try {
                val tokens = apiFactory.authApi(base).redeemPairing(
                    PairRedeemRequest(code = payload.code, deviceName = deviceName()),
                )
                sessionManager.loggedIn(profile, tokens) // zero-typing path complete
            } catch (e: HttpException) {
                when (e.code()) {
                    404 -> _uiState.value = UiState.Error(
                        "This server doesn't support device pairing yet. Sign in manually instead.",
                    )
                    401, 403 -> _uiState.value = UiState.Error(
                        "That pairing code has expired or was already used. Show a fresh QR in Settings.",
                    )
                    else -> _uiState.value = UiState.Error("Pairing failed (HTTP ${e.code()}).")
                }
            } catch (e: IOException) {
                _uiState.value = UiState.Error("Can't reach $base to redeem the pairing code.")
            }
        }
    }

    fun selectProfile(profile: ServerProfile) {
        viewModelScope.launch { sessionManager.switchProfile(profile) }
    }

    fun removeProfile(profile: ServerProfile) {
        viewModelScope.launch { profileStore.removeProfile(profile.id) }
    }

    /**
     * Accepts `host[:port][/path]` or a full URL; default scheme is HTTPS —
     * cleartext HTTP must be typed explicitly so it can be policy-checked.
     */
    private fun normalizeBaseUrl(input: String): String? {
        var s = input.trim()
        if (s.isEmpty()) return null
        if (!s.contains("://")) s = "https://$s"
        val url = s.toHttpUrlOrNull() ?: return null
        return url.toString().removeSuffix("/")
    }

    private fun deviceName(): String =
        "${Build.MANUFACTURER} ${Build.MODEL}".trim().ifBlank { "Android device" }
}
