package com.joidy.app.data

import android.net.Uri

/**
 * Client side of the `joidy-pair://` pairing contract (#2741). The web
 * Settings surface renders a QR containing
 * `joidy-pair://v1?base=<url>&code=<code>`; the contract version (`v1`) rides
 * in the host segment so a scheme change can't be smuggled via query params.
 */
data class PairingPayload(
    val baseUrl: String,
    val code: String,
) {
    companion object {
        const val SCHEME = "joidy-pair"
        const val VERSION_HOST = "v1"

        /** Returns the payload for a valid v1 pairing link, null otherwise. */
        fun parse(raw: String): PairingPayload? {
            val uri = runCatching { Uri.parse(raw.trim()) }.getOrNull() ?: return null
            if (!uri.scheme.equals(SCHEME, ignoreCase = true)) return null
            if (uri.host != VERSION_HOST) return null
            val base = uri.getQueryParameter("base")?.takeIf { it.isNotBlank() } ?: return null
            val code = uri.getQueryParameter("code")?.takeIf { it.isNotBlank() } ?: return null
            return PairingPayload(baseUrl = base, code = code)
        }
    }
}
