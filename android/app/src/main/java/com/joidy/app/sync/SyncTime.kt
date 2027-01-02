package com.joidy.app.sync

import java.time.Instant
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZoneOffset

/**
 * ISO-8601 → epoch-millis for sync ordering and regression checks (#2794).
 *
 * Server payloads mix timestamp shapes: `note_to_response` emits
 * `isoformat() + "Z"` (aware UTC), mood emits a naive `isoformat()`
 * (implicit UTC), and fractional seconds are optional. Comparing the raw
 * strings lexicographically is unsafe — `"…T00:00:00Z"` sorts *after*
 * `"…T00:00:00.5Z"` — so every "is this row newer" decision goes through
 * parsed instants here. Returns `0` for blank/unparseable input so a missing
 * timestamp never wins a comparison.
 */
object SyncTime {

    fun toEpochMs(iso: String?): Long {
        if (iso.isNullOrBlank()) return 0L
        val trimmed = iso.trim()
        runCatching { return Instant.parse(trimmed).toEpochMilli() }
        runCatching { return OffsetDateTime.parse(trimmed).toInstant().toEpochMilli() }
        runCatching {
            // Naive ISO (no offset) — the API serializes naive UTC datetimes.
            return LocalDateTime.parse(trimmed).toInstant(ZoneOffset.UTC).toEpochMilli()
        }
        return 0L
    }
}
