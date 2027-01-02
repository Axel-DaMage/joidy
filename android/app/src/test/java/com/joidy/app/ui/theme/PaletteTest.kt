package com.joidy.app.ui.theme

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Fidelity tests for the `derivePalette()` Kotlin port (#2797). The
 * `EXPECTED_*` maps are the byte-for-byte output of the web's TS
 * implementation (`frontend/src/lib/stores/settings.ts`, executed under Node
 * `--experimental-strip-types`) on the same inputs — the port must match
 * exactly, rounding quirks included.
 */
class PaletteTest {

    /** Web output for `derivePalette(['#c8a96e'], 'dark')` (identical for the
     *  empty list — the default trio kicks in the same way). */
    private val expectedGoldDark = mapOf(
        "--accent" to "#c8a96e",
        "--primary-rgb" to "200, 169, 110",
        "--accent-gradient" to "linear-gradient(to right, #c8a96e, #d9c39a, #e4d5b8)",
        "--accent-contrast" to "#5b88dc",
        "--accent-contrast-text" to "#000000",
        "--xp" to "#c8a96e",
        "--xp-2" to "#d9c39a",
        "--xp-3" to "#e4d5b8",
        "--xp-dark" to "#786542",
        "--xp-text" to "#c8a96e",
        "--xp-2-text" to "#d9c39a",
        "--xp-3-text" to "#e4d5b8",
        "--xp-contrast-text" to "#000000",
        "--plant" to "#c8a96e",
        "--plant-secondary" to "#d9c39a",
        "--plant-tertiary" to "#e4d5b8",
        "--plant-glow" to "#d9c39a",
        "--plant-2" to "#d9c39a",
        "--plant-3" to "#e4d5b8",
        "--success" to "#1cab42",
        "--warning" to "#e39b1c",
        "--error" to "#e3634f",
        "--info" to "#17c588",
        "--link" to "#4ae4e8",
        "--today" to "#e9b434",
        "--target" to "#1cab42",
        "--chart-1" to "#c8a96e",
        "--chart-2" to "#d9c39a",
        "--chart-3" to "#e4d5b8",
        "--chart-4" to "#6fc8c7",
        "--chart-5" to "#9bd9d8",
        "--chart-6" to "#b9e4e4",
    )

    /** Web output for `derivePalette(['#9a7a45','#a07a44','#7a5f34'], 'light')`. */
    private val expectedGoldLight = mapOf(
        "--accent" to "#9a7a45",
        "--primary-rgb" to "154, 122, 69",
        "--accent-gradient" to "linear-gradient(to right, #9a7a45, #a07a44, #7a5f34)",
        "--accent-contrast" to "#3572d4",
        "--accent-contrast-text" to "#000000",
        "--xp" to "#9a7a45",
        "--xp-2" to "#a07a44",
        "--xp-3" to "#7a5f34",
        "--xp-dark" to "#c2af8f",
        "--xp-text" to "#8d6f3f",
        "--xp-2-text" to "#92703f",
        "--xp-3-text" to "#7a5f34",
        "--xp-contrast-text" to "#000000",
        "--plant" to "#9a7a45",
        "--plant-secondary" to "#a07a44",
        "--plant-tertiary" to "#7a5f34",
        "--plant-glow" to "#a07a44",
        "--plant-2" to "#a07a44",
        "--plant-3" to "#7a5f34",
        "--success" to "#178733",
        "--warning" to "#996815",
        "--error" to "#da3a25",
        "--info" to "#118359",
        "--link" to "#6d4ce6",
        "--today" to "#926b11",
        "--target" to "#178733",
        "--chart-1" to "#9a7a45",
        "--chart-2" to "#a07a44",
        "--chart-3" to "#7a5f34",
        "--chart-4" to "#469b97",
        "--chart-5" to "#45a199",
        "--chart-6" to "#347976",
    )

    @Test
    fun `default gold trio matches web output exactly`() {
        assertEquals(expectedGoldDark, derivePalette(listOf("#c8a96e"), PaletteTheme.DARK))
        assertEquals(expectedGoldDark, derivePalette(emptyList(), PaletteTheme.DARK))
    }

    @Test
    fun `light preset trio matches web output exactly`() {
        assertEquals(
            expectedGoldLight,
            derivePalette(listOf("#9a7a45", "#a07a44", "#7a5f34"), PaletteTheme.LIGHT),
        )
    }

    @Test
    fun `full dark trio spot checks`() {
        val p = derivePalette(listOf("#c8a96e", "#9f8660", "#7e6a4d"), PaletteTheme.DARK)
        assertEquals("#c8a96e", p["--xp"])
        assertEquals("#9f8660", p["--xp-2"])
        assertEquals("#7e6a4d", p["--xp-3"])
        assertEquals("#8b7655", p["--xp-3-text"]) // floored to ≥4.5:1 vs bg
        assertEquals("#20a742", p["--success"])
        assertEquals("#df6553", p["--error"])
    }

    @Test
    fun `contrast floors hold`() {
        // Near-black accent on a dark surface must be lifted to ≥3:1 for UI
        // tokens and ≥4.5:1 for text variants (web output: xp=#5c5c5c).
        val p = derivePalette(listOf("#0a0a0a"), PaletteTheme.DARK)
        assertEquals("#5c5c5c", p["--xp"])
        assertEquals("#757575", p["--xp-text"])
        assertTrue(contrastRatio(p.getValue("--xp"), "#000000") >= MIN_CONTRAST_UI)
        assertTrue(contrastRatio(p.getValue("--xp-text"), "#000000") >= MIN_CONTRAST_TEXT)
    }

    @Test
    fun `light theme darkens low-contrast picks`() {
        val p = derivePalette(listOf("#f0f0f0"), PaletteTheme.LIGHT)
        assertEquals("#949494", p["--xp"])
        assertTrue(contrastRatio(p.getValue("--xp"), "#ffffff") >= MIN_CONTRAST_UI)
        assertTrue(contrastRatio(p.getValue("--xp-text"), "#ffffff") >= MIN_CONTRAST_TEXT)
    }

    @Test
    fun `semantics are harmonized and floored`() {
        val p = derivePalette(listOf("#c8a96e"), PaletteTheme.DARK)
        for (token in listOf("--success", "--warning", "--error", "--info", "--link", "--today", "--target")) {
            val v = p.getValue(token)
            assertTrue("$token must be a hex color", isValidHex(v))
            assertTrue(
                "$token contrast ${contrastRatio(v, "#000000")}",
                contrastRatio(v, "#000000") >= MIN_CONTRAST_TEXT,
            )
        }
    }

    @Test
    fun `mixHex and rotateHue basics`() {
        assertEquals("#000000", mixHex("#000000", "#ffffff", 0.0))
        assertEquals("#ffffff", mixHex("#000000", "#ffffff", 1.0))
        assertEquals("#808080", mixHex("#000000", "#ffffff", 0.5))
        // Rotating hue by 360 is near-identity — the web returns #c8a96f too
        // (HSL channel rounding loses the last LSB).
        assertEquals("#c8a96f", rotateHue("#c8a96e", 360))
        assertEquals("#f59e0b", getComplementaryColor("not-a-color"))
    }

    @Test
    fun `getAccentWarnings flags low contrast`() {
        val warnings = getAccentWarnings(listOf("#0a0a0a", "#c8a96e"), PaletteTheme.DARK)
        assertEquals(1, warnings.size)
        assertEquals(0, warnings[0].index)
        assertTrue(getAccentWarnings(listOf("#c8a96e"), PaletteTheme.DARK).isEmpty())
    }
}
