package com.joidy.app.data

/**
 * Cleartext policy (#2734): HTTP is allowed only for private/LAN hosts —
 * RFC1918 ranges, loopback, link-local, IPv6 local scopes, `.local` and
 * tailnet (`*.ts.net`) names — and only after a one-time user warning.
 * Every other host requires HTTPS.
 *
 * Enforced twice: at onboarding when the URL is validated/saved, and on every
 * request by the CleartextGate OkHttp interceptor so nothing bypasses it.
 */
object CleartextPolicy {

    sealed interface Decision {
        data object Https : Decision

        /** HTTP to a private host — allowed after the one-time warning. */
        data object CleartextPrivateHost : Decision

        /** HTTP to a public host — refused. */
        data object CleartextBlocked : Decision
    }

    fun decide(scheme: String, host: String): Decision = when {
        scheme.equals("https", ignoreCase = true) -> Decision.Https
        !scheme.equals("http", ignoreCase = true) -> Decision.CleartextBlocked
        isPrivateHost(host) -> Decision.CleartextPrivateHost
        else -> Decision.CleartextBlocked
    }

    fun isPrivateHost(rawHost: String): Boolean {
        val host = rawHost.trim().lowercase().removePrefix("[").removeSuffix("]")
        if (host.isEmpty()) return false

        if (host == "localhost" || host.endsWith(".local") ||
            host.endsWith(".ts.net") || host.endsWith(".lan")
        ) {
            return true
        }

        if (host.contains(":")) {
            // IPv6: loopback, link-local, unique-local.
            return host == "::1" || host.startsWith("fe80:") ||
                host.startsWith("fc") || host.startsWith("fd")
        }

        val ip = parseIpv4(host) ?: return false
        return when {
            ip[0] == 10 -> true // 10.0.0.0/8
            ip[0] == 127 -> true // loopback
            ip[0] == 172 && ip[1] in 16..31 -> true // 172.16.0.0/12
            ip[0] == 192 && ip[1] == 168 -> true // 192.168.0.0/16
            ip[0] == 169 && ip[1] == 254 -> true // link-local
            else -> false
        }
    }

    private fun parseIpv4(host: String): IntArray? {
        val parts = host.split(".")
        if (parts.size != 4) return null
        val bytes = IntArray(4)
        for (i in parts.indices) {
            val v = parts[i].toIntOrNull() ?: return null
            if (v < 0 || v > 255) return null
            bytes[i] = v
        }
        return bytes
    }
}
