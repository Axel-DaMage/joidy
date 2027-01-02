package com.joidy.app.sync

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The pull engine orders and de-dupes on parsed instants — server payloads
 * mix `+ "Z"` aware, offset and naive ISO shapes, and raw string comparison
 * would misorder fractional vs non-fractional seconds (#2794).
 */
class SyncTimeTest {

    @Test
    fun `fractional seconds parse and order correctly`() {
        val whole = SyncTime.toEpochMs("2026-01-02T03:00:00Z")
        val frac = SyncTime.toEpochMs("2026-01-02T03:00:00.500Z")
        // Lexicographically the whole-second string sorts *after* the
        // fractional one ('Z' > '.') — the parsed order must be the reverse.
        assertTrue(frac > whole)
    }

    @Test
    fun `aware and naive UTC parse to the same instant`() {
        assertEquals(
            SyncTime.toEpochMs("2026-01-02T03:00:00Z"),
            SyncTime.toEpochMs("2026-01-02T03:00:00"),
        )
    }

    @Test
    fun `offset shapes parse relative to UTC`() {
        assertEquals(
            SyncTime.toEpochMs("2026-01-02T03:00:00Z"),
            SyncTime.toEpochMs("2026-01-02T05:00:00+02:00"),
        )
    }

    @Test
    fun `microsecond precision is preserved`() {
        val a = SyncTime.toEpochMs("2026-01-02T03:00:00.123456Z")
        assertEquals(1_767_322_800_123L, a)
    }

    @Test
    fun `blank and invalid input never wins a comparison`() {
        assertEquals(0L, SyncTime.toEpochMs(null))
        assertEquals(0L, SyncTime.toEpochMs(""))
        assertEquals(0L, SyncTime.toEpochMs("not-a-date"))
        assertEquals(0L, SyncTime.toEpochMs("  "))
    }
}
