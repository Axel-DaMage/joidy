package com.joidy.app.data

import kotlinx.serialization.Serializable

/**
 * A saved Joidy server connection. Joidy is self-hosted and transport-agnostic:
 * LAN IP, port-forwarded domain, Tailscale/headscale, tunnel — the app stores a
 * base URL and does not care which transport the user chose.
 */
@Serializable
data class ServerProfile(
    val id: String,
    val name: String,
    /** Canonical base URL, scheme included, no trailing slash — e.g.
     *  `https://joidy.example.com` or `http://192.168.1.20:8000`. */
    val baseUrl: String,
    val createdAtEpochMs: Long,
)
